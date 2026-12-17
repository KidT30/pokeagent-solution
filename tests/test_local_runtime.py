import importlib.util
import os
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LocalRuntimeTests(unittest.TestCase):
    def test_child_environment_is_offline_and_has_no_credentials(self):
        path = ROOT / 'local_tools/runtime.py'
        self.assertTrue(path.exists(), 'offline runtime environment helper is missing')
        spec = importlib.util.spec_from_file_location('local_runtime', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        env = mod.child_environment(ROOT, ROOT / '.local-runtime/test', {
            'HOME': '/home/teo', 'PATH': '/usr/bin', 'OPENAI_API_KEY': 'test-only',
            'LOAD_STATE': 'wrong.state', 'PYTHONPATH': '/wrong', 'HTTPS_PROXY': 'wrong',
        })
        self.assertNotIn('OPENAI_API_KEY', env)
        self.assertNotIn('LOAD_STATE', env)
        self.assertNotIn('HTTPS_PROXY', env)
        self.assertEqual(env['PYTHONPATH'].split(os.pathsep)[-1], str(ROOT))
        self.assertEqual(env['HF_HUB_OFFLINE'], '1')
        self.assertEqual(env['POKEAGENT_OFFLINE'], '1')
        self.assertEqual(env['LOAD_CHECKPOINT_MODE'], 'false')
        self.assertTrue(Path(env['TMPDIR']).is_absolute())

    def test_summary_excludes_frames_and_keeps_real_progress(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from local_tools import runtime
        self.assertTrue(hasattr(runtime, 'state_summary'), 'state summary is missing')
        summary = runtime.state_summary({
            'player': {'position': {'x': 7, 'y': 3}, 'name': 'TEST'},
            'map': {'location': 'Room', 'map_id': 4},
            'game': {'is_in_battle': False, 'party': [{'species': 'Test'}], 'badges': 0},
            'milestones': {'CLOCK_SET': {'completed': True}},
            'visual': {'screenshot_base64': 'must-never-be-logged'},
        })
        self.assertEqual(summary['position'], {'x': 7, 'y': 3})
        self.assertEqual(summary['map']['map_id'], 4)
        self.assertNotIn('must-never-be-logged', str(summary))
        self.assertTrue(summary['milestones']['CLOCK_SET']['completed'])

    def test_supervisor_exposes_safe_launch_and_bounded_test_modes(self):
        import subprocess
        import sys
        path = ROOT / 'local_tools/supervisor.py'
        self.assertTrue(path.exists(), 'standalone local supervisor is missing')
        result = subprocess.run([sys.executable, str(path), '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for token in ('--resume', '--fresh', '--manual', '--limit-decisions', '--max-seconds'):
            self.assertIn(token, result.stdout)

    def test_external_socket_is_blocked_before_syscall(self):
        import subprocess
        import sys
        path = ROOT / 'local_tools/offline_guard/sitecustomize.py'
        self.assertTrue(path.exists(), 'offline process-tree socket guard missing')
        env = dict(os.environ, POKEAGENT_OFFLINE='1', PYTHONPATH=str(path.parent))
        code = '''import socket
s=socket.socket()
try:
    s.connect(('203.0.113.1',443))
except PermissionError:
    print('blocked before connect')
else:
    raise SystemExit('external connection was allowed')
server=socket.socket()
server.bind(('127.0.0.1',0))
server.listen(1)
client=socket.create_connection(server.getsockname(),timeout=1)
peer,_=server.accept()
client.sendall(b'ok')
assert peer.recv(2)==b'ok'
print('loopback works')
'''
        result = subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('loopback works',result.stdout)
        self.assertIn('blocked before connect',result.stdout)

    def test_stall_detection_does_not_hide_recent_loops_behind_old_movement(self):
        import sys
        sys.path.insert(0,str(ROOT))
        from local_tools import runtime
        self.assertTrue(hasattr(runtime,'stalled_fingerprints'),'recent-cycle detector is missing')
        self.assertTrue(runtime.stalled_fingerprints(['old-a','old-b']+['stuck']*28))
        self.assertFalse(runtime.stalled_fingerprints(['stuck']*29))
        self.assertFalse(runtime.stalled_fingerprints([str(x) for x in range(30)]))
        self.assertTrue(runtime.stalled_fingerprints(['a','b']*15))


if __name__ == '__main__':
    unittest.main()
