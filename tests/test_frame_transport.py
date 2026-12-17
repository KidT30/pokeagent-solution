"""Synthetic transport tests: no emulator/model, intentionally unavailable main API."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.supervisor import Controller, Handler


class FrameTransport(unittest.TestCase):
    def test_frame_and_status_do_not_call_blocking_game_api(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            run=Path(directory)
            cache=run/'.pokeagent_cache/frame_cache.json'
            cache.parent.mkdir()
            output=io.BytesIO()
            Image.new('RGB',(240,160),'red').save(output,format='PNG')
            png=output.getvalue()
            cache.write_text(json.dumps({'frame_data':base64.b64encode(png).decode(),
                                        'frame_counter':42,'timestamp':time.time()}))
            fake=SimpleNamespace(run=run,url='http://127.0.0.1:1',
                state=lambda:(_ for _ in ()).throw(AssertionError('blocking game read')),
                status=lambda:{'mode':'paused','decisions':0},
                display_state=lambda:{'game':{'game_state':'synthetic'},'state_age_seconds':.1})
            class TestHandler(Handler):
                controller=fake
            server=ThreadingHTTPServer(('127.0.0.1',0),TestHandler)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                url='http://127.0.0.1:'+str(server.server_port)
                with patch('local_tools.supervisor.request_json',side_effect=AssertionError('frame proxy must not call main API')):
                    try:
                        frame=urllib.request.urlopen(url+'/frame',timeout=2)
                    except urllib.error.HTTPError as error:
                        frame=error
                    body=frame.read()
                    self.assertEqual(frame.status,200,body)
                    self.assertEqual(body,png)
                    self.assertEqual(frame.headers['X-Frame-Sequence'],'42')
                    try:
                        status=urllib.request.urlopen(url+'/status',timeout=2)
                    except urllib.error.HTTPError as error:
                        status=error
                    self.assertEqual(status.status,200)
                    self.assertEqual(json.load(status)['game']['game_state'],'synthetic')
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_display_state_uses_last_observation_without_new_ram_read(self):
        c=Controller.__new__(Controller)
        c.url='http://127.0.0.1:1'
        self.assertTrue(hasattr(c,'display_state'),'cached display-state accessor missing')
        with patch('local_tools.supervisor.request_json',return_value={'player':{'position':{'x':2,'y':3}},'game':{'game_state':'synthetic'}}) as read:
            c.state()
            before=read.call_count
            for _ in range(20):
                snapshot=c.display_state()
            self.assertEqual(read.call_count,before)
            self.assertEqual(snapshot['game']['position'],{'x':2,'y':3})
            self.assertGreaterEqual(snapshot['state_age_seconds'],0)


if __name__=='__main__':
    unittest.main()
