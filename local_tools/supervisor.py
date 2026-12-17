#!/usr/bin/env python3
"""Standalone local controller around the fork's actual emulator and Agent.
No Hermes session, credential, hosted inference or external frontend is used.
"""
import argparse
import base64
from collections import Counter, deque
from datetime import datetime
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import pickle
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_tools.runtime import child_environment, state_summary, stalled_fingerprints

CHECKPOINT_SIDECARS = ('checkpoint_map_stitcher.json', 'checkpoint_milestones.json')
AGENT_HISTORY = 'agent-state.pkl'


def request_json(url, payload=None, timeout=30):
    body = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def atomic_json(path, value):
    temp = path.with_suffix(path.suffix + '.new')
    temp.write_text(json.dumps(value, indent=2, default=str) + '\n')
    temp.replace(path)


def checkpoint_digest(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f'Missing or empty checkpoint file: {path.name}')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checkpoint_for(run):
    pointer = run / 'CURRENT'
    if not pointer.exists():
        raise RuntimeError(f'No saved run at {run}; use fresh explicitly.')
    name = pointer.read_text().strip()
    target = run / 'saves' / name
    if not name or Path(name).name != name or name in ('.', '..') or target.is_symlink():
        raise RuntimeError('Invalid checkpoint pointer')
    manifest = json.loads((target / 'manifest.json').read_text())
    raw = target / 'checkpoint.state'
    if checkpoint_digest(raw) != manifest['state_sha256']:
        raise RuntimeError('Checkpoint hash mismatch; previous generations are in saves/.')
    if 'files_sha256' in manifest:
        files = manifest['files_sha256']
        required = set(CHECKPOINT_SIDECARS)
        if not isinstance(files, dict) or not required <= files.keys() <= required | {AGENT_HISTORY}:
            raise RuntimeError('Invalid checkpoint sidecar manifest')
        for filename, digest in files.items():
            if checkpoint_digest(target / filename) != digest:
                raise RuntimeError(f'Checkpoint hash mismatch: {filename}')
    return raw, manifest


class Controller:
    def __init__(self, args, run, log, *, resume_bundle=None):
        self.args, self.run, self.log = args, run, log
        self.url = f'http://127.0.0.1:{args.port}'
        self.mode = 'paused' if args.manual else 'running'
        self.control_lock = threading.RLock()
        self.control_epoch = 0
        self.commands = queue.Queue()
        self.stop_requested = False
        self.agent = None
        self.initial_history = None
        if args.resume:
            raw, manifest = resume_bundle if resume_bundle is not None else checkpoint_for(run)
            history = raw.with_name(AGENT_HISTORY)
            if (manifest.get('scaffold') == args.scaffold
                    and manifest.get('model_profile', 'qwen2b') == args.profile
                    and history.is_file()
                    and ('files_sha256' not in manifest or AGENT_HISTORY in manifest['files_sha256'])):
                data = history.read_bytes()
                if 'files_sha256' in manifest and hashlib.sha256(data).hexdigest() != manifest['files_sha256'][AGENT_HISTORY]:
                    raise RuntimeError(f'Checkpoint hash mismatch: {AGENT_HISTORY}')
                self.initial_history = data
        self.count = 0
        self.error = None
        self.last_save = None
        self.last_decision = None
        self.started = time.monotonic()
        self.positions = deque(maxlen=30)
        self.latencies = []
        self._display_observation = None
        self.decision_log = logging.getLogger('decisions')
        handler = RotatingFileHandler(run / 'decisions.jsonl', maxBytes=5_000_000, backupCount=3)
        handler.setFormatter(logging.Formatter('%(message)s'))
        self.decision_log.addHandler(handler)
        self.decision_log.setLevel(logging.INFO)
        self.decision_log.propagate = False

    def state(self):
        value = request_json(self.url + '/state')
        # Publish one immutable observation for the display, not another RAM/OCR
        # query for every browser status poll. AI decisions still read real state.
        from copy import deepcopy
        self._display_observation = (deepcopy(state_summary(value)), time.time())
        return value

    def display_state(self):
        observation = getattr(self, '_display_observation', None)
        if observation is None:
            return {'game': state_summary({}), 'state_observed_at': None, 'state_age_seconds': None}
        summary, observed = observation
        return {'game': summary, 'state_observed_at': observed,
                'state_age_seconds': max(0, time.time() - observed)}

    def idle(self, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            data = request_json(self.url + '/queue_status')
            if data.get('queue_empty') and not data.get('current_action') and not data.get('release_frames_remaining', 0):
                return data
            time.sleep(.1)
        raise TimeoutError('Emulator action queue did not settle')

    def status(self):
        return {'mode': self.mode, 'decisions': self.count, 'error': self.error,
                'profile':self.args.profile, 'model':os.environ.get('POKEAGENT_OLLAMA_MODEL','Qwen/Qwen2-VL-2B-Instruct'),
                'last_save': self.last_save, 'last_decision': self.last_decision,
                'run': str(self.run), 'viewer': f'http://127.0.0.1:{self.args.port+1}/',
                'uptime_seconds': round(time.monotonic()-self.started, 2)}

    def resume(self):
        """Explicit Play starts a fresh stall window; preserve model/game state."""
        with self.control_lock:
            self.control_epoch += 1
            self.positions.clear()
            self.error = None
            self.mode = 'running'

    def pause(self):
        with self.control_lock:
            self.control_epoch += 1
            self.mode = 'paused'

    def save(self):
        self.idle()
        generation = datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
        dest = self.run / 'saves' / generation
        dest.mkdir(parents=True)
        raw = dest / 'checkpoint.state'
        result = request_json(self.url + '/save_state', {'filepath': str(raw)})
        if result.get('status') != 'success' or not raw.is_file() or raw.stat().st_size < 10000:
            raise RuntimeError('Emulator checkpoint was not saved: ' + str(result))
        files = {name: checkpoint_digest(dest / name) for name in CHECKPOINT_SIDECARS}
        snapshot = state_summary(self.state())
        history = None
        agent_state = getattr(getattr(self.agent, 'agent_impl', None), 'state', None)
        if agent_state is not None:
            history = pickle.dumps(agent_state)
        elif self.agent is None:
            # Manual mode keeps the resume generation's memory without loading a model.
            history = self.initial_history
        if history is not None:
            (dest / AGENT_HISTORY).write_bytes(history)
            files[AGENT_HISTORY] = checkpoint_digest(dest / AGENT_HISTORY)
        manifest = {'state_sha256': checkpoint_digest(raw), 'files_sha256': files,
                    'summary': snapshot, 'decisions_this_session': self.count,
                    'scaffold': self.args.scaffold, 'model_profile':self.args.profile, 'saved_at': datetime.now().isoformat(),
                    'assisted_start_state': self.args.start_state}
        atomic_json(dest / 'manifest.json', manifest)
        pointer = self.run / 'CURRENT.new'
        pointer.write_text(generation + '\n')
        pointer.replace(self.run / 'CURRENT')
        self.last_save = str(raw)
        # Keep all independent generation bundles; never overwrite the sole good save.
        self.log.info('Saved checkpoint %s (%s)', generation, raw.stat().st_size)
        return manifest

    def initialise_agent(self):
        if self.agent is not None:
            return
        from types import SimpleNamespace
        from agent import Agent
        model_name=os.environ.get('POKEAGENT_OLLAMA_MODEL',os.environ['POKEAGENT_MODEL_DIR'])
        self.log.info('Loading local model profile %s: %s',self.args.profile,model_name)
        agent = Agent(SimpleNamespace(backend='local', model_name=model_name, scaffold=self.args.scaffold))
        if self.initial_history is not None:
            # Local, user-owned checkpoint only; never load a third-party pickle.
            if not hasattr(agent.agent_impl, 'state'):
                raise RuntimeError('Selected scaffold does not support persisted agent memory')
            setattr(agent.agent_impl, 'state', pickle.loads(self.initial_history))
            self.log.info('Restored local agent memory from the selected resume generation')
        self.agent = agent

    def apply(self, buttons, *, expected_scene=None, action_id=None):
        allowed = {'A','B','START','SELECT','UP','DOWN','LEFT','RIGHT','L','R','WAIT'}
        if isinstance(buttons, str):
            buttons = [x.strip().upper() for x in buttons.split(',')]
        if not isinstance(buttons, list) or not 1 <= len(buttons) <= 10 or any(x not in allowed for x in buttons):
            raise ValueError(f'Invalid parsed action: {buttons!r}')
        self.idle()
        payload: dict[str, object] = {'buttons': buttons}
        if action_id is not None:
            payload.update(expected_scene=expected_scene, action_id=action_id)
        response = request_json(self.url + '/action', payload)
        if response.get('status') != 'success' or response.get('actions_queued') != len(buttons):
            raise RuntimeError('Emulator did not acknowledge the submitted input')
        settled = self.idle()
        if action_id is None:
            return True
        receipt = settled.get('last_action_result') or {}
        if receipt.get('action_id') != action_id or receipt.get('status') not in ('applied', 'stale'):
            raise RuntimeError('No matching final receipt for emulator input')
        return receipt['status'] == 'applied'

    def cycle(self):
        while not self.stop_requested:
            if self.args.max_seconds and time.monotonic()-self.started >= self.args.max_seconds:
                self.stop_requested = True
                break
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                command = None
            try:
                if command:
                    name, payload = command
                    if name == 'save':
                        self.save()
                    elif name == 'manual':
                        self.pause()
                        self.apply(payload['buttons'])
                        self.state()  # Refresh the display after a manual input.
                    elif name == 'stop':
                        self.stop_requested = True
                    continue
                if self.mode != 'running':
                    time.sleep(.1)
                    continue
                self.initialise_agent()
                agent = self.agent
                if agent is None:
                    raise RuntimeError('Local agent did not initialize')
                with self.control_lock:
                    if self.mode != 'running' or self.stop_requested:
                        continue
                    epoch = self.control_epoch
                self.idle()
                before = self.state()
                from PIL import Image
                encoded = (before.get('visual') or {}).get('screenshot_base64')
                if not encoded:
                    raise RuntimeError('Actual emulator screenshot is missing')
                from utils.control_scene import scene_identity

                expected_scene = scene_identity(before)
                frame = Image.open(io.BytesIO(base64.b64decode(encoded))).convert('RGB')
                before['frame'] = frame
                start = time.monotonic()
                result = agent.step(before)
                latency = time.monotonic()-start
                if not isinstance(result, dict) or not result.get('action'):
                    raise RuntimeError('Agent returned no validated action dictionary')
                with self.control_lock:
                    if self.control_epoch != epoch or self.mode != 'running' or self.stop_requested:
                        self.log.info('Controls changed during inference; discarded pending action')
                        continue
                observed = self.state()
                if scene_identity(observed) != expected_scene:
                    self.log.info('Scene changed during inference; discarding stale action')
                    continue
                buttons = result['action']
                if isinstance(buttons, str):
                    buttons = [token.strip().upper() for token in buttons.split(',')]
                # One input per observation. Pause acknowledges only after any already
                # submitted input has reached its frame boundary, never mid-dispatch.
                buttons = buttons[:1] if isinstance(buttons, list) else buttons
                action_id = uuid.uuid4().hex
                with self.control_lock:
                    if self.control_epoch != epoch or self.mode != 'running' or self.stop_requested:
                        self.log.info('Controls changed during recheck; discarded pending action')
                        continue
                    if not self.apply(buttons, expected_scene=expected_scene, action_id=action_id):
                        self.log.info('Emulator scene changed before input; action discarded')
                        continue
                after_state = self.state()
                feedback = getattr(agent.agent_impl, 'record_action_outcome', None)
                if feedback is not None:
                    feedback(observed, after_state, buttons, result.get('reasoning'))
                pre = state_summary(observed)
                after = state_summary(after_state)
                self.count += 1
                self.latencies.append(latency)
                backend = agent.vlm.backend
                record = {'decision': self.count, 'time': datetime.now().isoformat(),
                          'mode': self.mode, 'before': pre, 'action': buttons, 'action_id': action_id, 'after': after,
                          'latency_seconds': round(latency, 3), 'reasoning': result.get('reasoning'),
                          'device': str(getattr(backend, 'device', None)),
                          'metrics': getattr(backend, 'last_metrics', None)}
                self.last_decision = record
                self.decision_log.info(json.dumps(record, default=str))
                fingerprint = json.dumps([after['map'], after['position'], after['milestones'],
                                          after['game_state'], after['dialogue'], after['party']], sort_keys=True)
                self.positions.append(fingerprint)
                self.log.info('Decision %d action=%s latency=%.2fs map=%s position=%s',
                              self.count, buttons, latency, after['map'], after['position'])
                if self.count % 5 == 0:
                    self.save()
                # An unchanged progress cycle is a visible pause, not fake success.
                if stalled_fingerprints(self.positions):
                    self.error = 'Stall: 30 decisions; recent map/position/mode/dialogue/party/progress cycles unchanged'
                    self.mode = 'paused'
                    self.log.error(self.error)
                if self.args.limit_decisions and self.count >= self.args.limit_decisions:
                    self.stop_requested = True
                self.bound_logs()
            except Exception as exc:
                self.error = f'{type(exc).__name__}: {exc}'
                self.pause()
                self.log.exception('Visible pause: %s', self.error)
                atomic_json(self.run / 'last-error.json', {'error': self.error, 'time': datetime.now().isoformat()})
                if self.args.limit_decisions:
                    self.stop_requested = True
        try:
            self.save()
        except Exception as exc:
            failure = f'Shutdown save failed: {type(exc).__name__}: {exc}'
            self.error = f'{self.error}; {failure}' if self.error else failure
            self.log.exception('Shutdown save failed; previous generation remains intact')
        atomic_json(self.run / 'session-result.json', self.status())

    def bound_logs(self):
        for folder in (self.run / 'llm_logs', self.run / '.pokeagent_cache'):
            if not folder.exists():
                continue
            for path in folder.glob('*.jsonl'):
                if path.stat().st_size > 8_000_000:
                    backup = path.with_suffix(path.suffix + '.previous')
                    path.replace(backup)


class Handler(BaseHTTPRequestHandler):
    controller: Controller  # Assigned before the HTTP server is started.
    def log_message(self, fmt, *args):
        return
    def send(self, value, code=200, content_type='application/json', headers=None):
        body = value if isinstance(value, bytes) else json.dumps(value, default=str).encode()
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        for name, value in (headers or {}).items():
            self.send_header(name, str(value))
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        try:
            if self.path.split('?')[0] in ('/', '/stream'):
                return self.send((ROOT/'local_tools/viewer.html').read_bytes(), content_type='text/html')
            if self.path.split('?')[0] == '/frame':
                # The emulator already atomically publishes PNGs. Do not proxy
                # through its API event loop: expensive state/OCR blocks that path.
                path = self.controller.run / '.pokeagent_cache/frame_cache.json'
                data = json.loads(path.read_bytes())
                png = base64.b64decode(data['frame_data'], validate=True)
                if not png.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise ValueError('Frame cache did not contain a valid PNG')
                return self.send(png, content_type='image/png', headers={
                    'X-Frame-Sequence': data['frame_counter'],
                    'X-Frame-Timestamp': data['timestamp'],
                    'X-Frame-Age-Ms': round(max(0, time.time()-data['timestamp'])*1000, 3)})
            if self.path == '/status':
                value = self.controller.status()
                value.update(self.controller.display_state())
                return self.send(value)
            return self.send({'error':'not found'}, 404)
        except Exception as exc:
            self.send({'error':str(exc)}, 503)
    def do_POST(self):
        origin = self.headers.get('Origin')
        allowed_origin = f'http://127.0.0.1:{self.server.server_port}'
        if origin and origin not in (allowed_origin, allowed_origin.replace('127.0.0.1','localhost')):
            return self.send({'error':'Cross-origin control rejected'}, 403)
        try:
            data = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length','0')),4096)) or b'{}')
            name = self.path.strip('/')
            if name == 'pause':
                self.controller.pause()
            elif name == 'play':
                self.controller.resume()
            elif name in ('save','manual','stop'):
                with self.controller.control_lock:
                    if name in ('manual','stop'):
                        self.controller.pause()
                    self.controller.commands.put((name,data))
            else:
                return self.send({'error':'not found'},404)
            self.send({'accepted':name,'mode':self.controller.mode},202)
        except Exception as exc:
            self.send({'error':str(exc)},400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    launch = parser.add_mutually_exclusive_group(required=True)
    launch.add_argument('--fresh', action='store_true', help='Create a new run; refuses existing run data')
    launch.add_argument('--resume', action='store_true', help='Load hash-verified independent save')
    parser.add_argument('--manual', action='store_true', help='Start paused with local manual controls; model loads lazily')
    parser.add_argument('--run', default='playthrough')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--profile', choices=['qwen2b','qwen7b'], default='qwen2b')
    parser.add_argument('--scaffold', choices=['simple','react'], default='simple')
    parser.add_argument('--limit-decisions', type=int, default=0)
    parser.add_argument('--max-seconds', type=int, default=0)
    parser.add_argument('--start-state', help='Explicit assisted fixture for testing; never a hidden intro skip')
    args = parser.parse_args()
    if '/' in args.run or args.run in ('.','..'):
        parser.error('run must be a simple directory name')
    root_runtime = ROOT / '.local-runtime'
    run = root_runtime / args.run
    environment = child_environment(ROOT,run)
    if args.profile == 'qwen7b':
        environment.update(POKEAGENT_LOCAL_ENGINE='ollama', POKEAGENT_OLLAMA_MODEL='qwen2.5vl:7b')
    # Re-exec before creating fresh-run data; native loader reads its path only at startup.
    if os.environ.get('POKEAGENT_SUPERVISOR_READY') != '1':
        environment['POKEAGENT_SUPERVISOR_READY'] = '1'
        os.execve(str(ROOT/'.venv/bin/python'), [str(ROOT/'.venv/bin/python'),__file__,*sys.argv[1:]], environment)
    if args.fresh and run.exists() and any(run.iterdir()):
        parser.error(f'Refusing to overwrite existing run: {run}')
    resume_bundle = checkpoint_for(run) if args.resume else None
    restore = resume_bundle[0] if resume_bundle is not None else None
    run.mkdir(parents=True, exist_ok=True)
    (run/'tmp').mkdir(exist_ok=True)
    lock = (root_runtime/'session.lock').open('a+')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('A local Pokemon session is already running')
    for port in (args.port,args.port+1):
        with socket.socket() as test:
            test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            test.bind(('127.0.0.1',port))
    os.chdir(run)
    handler = RotatingFileHandler(run/'runtime.log', maxBytes=5_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log = logging.getLogger('local-runtime')
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    log.addHandler(logging.StreamHandler())
    control = Controller(args, run, log, resume_bundle=resume_bundle)
    cmd = [sys.executable,'-m','server.app','--port',str(args.port)]
    if restore or args.start_state:
        cmd += ['--load-state',str(restore or Path(args.start_state).resolve())]
    proc = subprocess.Popen(cmd, cwd=run, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    def pump():
        for line in proc.stdout:
            log.info('server: %s',line.rstrip())
    threading.Thread(target=pump,daemon=True).start()
    Handler.controller = control
    web = None
    def stop(signum,frame):
        with control.control_lock:
            control.pause()
            control.stop_requested = True
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    try:
        for _ in range(120):
            if proc.poll() is not None:
                raise RuntimeError(f'Emulator server exited with {proc.returncode}; see {run}/runtime.log')
            try:
                request_json(control.url+'/health',timeout=1)
                break
            except Exception:
                time.sleep(.5)
        else:
            raise RuntimeError('Emulator startup timeout')
        web = ThreadingHTTPServer(('127.0.0.1',args.port+1),Handler)
        threading.Thread(target=web.serve_forever,daemon=True).start()
        atomic_json(root_runtime/'active.json',{'pid':os.getpid(),'run':args.run,'port':args.port+1})
        log.info('Local viewer http://127.0.0.1:%s/ | run %s | mode %s',args.port+1,args.run,control.mode)
        atomic_json(run/'startup-summary.json',state_summary(control.state()))
        control.cycle()
    finally:
        if web:
            web.shutdown()
            web.server_close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGKILL)
            proc.wait()
        active = root_runtime/'active.json'
        if active.exists() and json.loads(active.read_text()).get('pid')==os.getpid():
            active.unlink()
        log.info('Stopped owned server and inference process; checkpoint retained')
        lock.close()
    return 1 if control.error else 0


if __name__ == '__main__':
    raise SystemExit(main())
