"""Run from a network namespace: actual offline controller + viewer + resume.
Writes only a compact diagnostic result to stdout; all game data stays local.
"""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.supervisor import request_json, checkpoint_for


def wait_ready(proc,port,timeout=60):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if proc.poll() is not None:
            raise RuntimeError(f'Controller exited before ready: {proc.returncode}')
        try:
            return request_json(f'http://127.0.0.1:{port}/status',timeout=2)
        except Exception:
            time.sleep(.5)
    raise TimeoutError('Viewer startup timeout')


def launch(name,fresh,manual,decisions,seconds,start_state=None):
    cmd=[str(ROOT/'.venv/bin/python'),str(ROOT/'local_tools/supervisor.py'),
         '--fresh' if fresh else '--resume','--run',name,
         '--limit-decisions',str(decisions),'--max-seconds',str(seconds)]
    if manual:
        cmd+=['--manual']
    if start_state:
        cmd+=['--start-state',str(start_state)]
    logs=ROOT/'.local-runtime/test-launches'
    logs.mkdir(parents=True,exist_ok=True)
    target=logs/(name+'-'+str(time.time_ns())+'.log')
    with target.open('w') as stream:
        return subprocess.Popen(cmd,stdout=stream,stderr=subprocess.STDOUT)


def stop(proc):
    if proc.poll() is None:
        try:
            request_json('http://127.0.0.1:8001/stop',{})
        except Exception:
            proc.terminate()
        try:
            proc.wait(timeout=110)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',default='offline-playtest')
    parser.add_argument('--manual-only',action='store_true')
    parser.add_argument('--start-state',help='Explicit disposable assisted fixture, never default user startup')
    args=parser.parse_args()
    routes=json.loads(subprocess.check_output(['ip','-j','route'],text=True))
    interfaces=json.loads(subprocess.check_output(['ip','-j','link'],text=True))
    assert not routes, 'Test requires a network namespace with no external route'
    assert {x['ifname'] for x in interfaces}=={'lo'},'Non-loopback device visible'
    print('Namespace: loopback only, no external route.',flush=True)
    run=ROOT/'.local-runtime'/args.run
    proc=launch(args.run,True,args.manual_only,0 if args.manual_only else 30,900,args.start_state)
    report={'external_routes':routes,'interfaces':[x['ifname'] for x in interfaces],
            'assisted_start_state':args.start_state}
    try:
        ready=wait_ready(proc,8001)
        with urllib.request.urlopen('http://127.0.0.1:8001/frame') as stream:
            frame=stream.read()
        assert frame[:8]==b'\x89PNG\r\n\x1a\n'
        report['viewer_png_bytes']=len(frame)
        import io
        from PIL import Image
        hashes=set()
        color_counts=[]
        for _ in range(6):
            with urllib.request.urlopen('http://127.0.0.1:8001/frame') as stream:
                current_frame=stream.read()
            image=Image.open(io.BytesIO(current_frame)).convert('RGB')
            assert image.size==(240,160)
            hashes.add(hashlib.sha256(image.tobytes()).hexdigest())
            color_counts.append(len(image.getcolors(240*160) or []))
            time.sleep(.5)
        report['viewer_distinct_frames']=len(hashes)
        report['viewer_max_colors']=max(color_counts)
        assert max(color_counts)>10,'Viewer frames are blank'
        if args.manual_only:
            request_json('http://127.0.0.1:8001/manual',{'buttons':['START']})
            time.sleep(2)
            request_json('http://127.0.0.1:8001/save',{})
            for _ in range(60):
                if (run/'CURRENT').exists():
                    break
                time.sleep(.5)
            assert (run/'CURRENT').exists(),'No actual checkpoint created'
            stop(proc)
        else:
            proc.wait(timeout=960)
        raw,saved=checkpoint_for(run)
        records=[]
        for path in sorted(run.glob('decisions.jsonl*')):
            records += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        records=sorted({x['decision']:x for x in records}.values(),key=lambda x:x['decision'])
        report['autonomous_decisions']=len(records)
        report['decision_limit_met']=len(records)>=30 if not args.manual_only else None
        report['median_decision_seconds']=statistics.median(x['latency_seconds'] for x in records) if records else None
        report['session_exit_code']=proc.returncode
        report['network_attempts']= (run/'network-denied.jsonl').read_text() if (run/'network-denied.jsonl').exists() else []
        result=json.loads((run/'session-result.json').read_text())
        report['gameplay_error']=result.get('error')
        maps={json.dumps(record['after']['map'],sort_keys=True) for record in records}
        positions={json.dumps([record['after']['map'],record['after']['position']],sort_keys=True) for record in records}
        report['distinct_maps']=len(maps)
        report['distinct_map_positions']=len(positions)
        report['first_milestone_names']=list((records[0]['before'].get('milestones') or {}).keys()) if records else []
        report['last_milestone_names']=list((records[-1]['after'].get('milestones') or {}).keys()) if records else []
        # Cold restart includes emulator; model is loaded lazily when Play is requested.
        resume=launch(args.run,False,True,0,180)
        try:
            restored=wait_ready(resume,8001)
            actual=restored['game']
            expected=saved['summary']
            report['resume_match']={key:actual[key]==expected[key] for key in ('map','position','party','badges')}
            assert all(report['resume_match'].values()),'Decoded resume state differs from saved state'
            if not args.manual_only:
                request_json('http://127.0.0.1:8001/play',{})
                until=time.monotonic()+180
                current=restored
                while time.monotonic()<until:
                    current=request_json('http://127.0.0.1:8001/status')
                    if current['decisions']>=1 or current['error']:
                        break
                    time.sleep(1)
                report['resumed_model_decisions']=current['decisions']
                report['resumed_model_error']=current['error']
        finally:
            stop(resume)
        report['ports_released']=True
        for port in (8000,8001):
            with socket.socket() as test:
                test.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                test.bind(('127.0.0.1',port))
        report['checkpoint_sha256']=hashlib.sha256(raw.read_bytes()).hexdigest()
        (run/'offline-acceptance.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report,indent=2),flush=True)
    finally:
        stop(proc)


if __name__=='__main__':
    main()
