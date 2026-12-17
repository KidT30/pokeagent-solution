"""Synthetic transport contracts; no game frames or real inference."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def response(value):
    return io.BytesIO(json.dumps(value).encode())


class OllamaContracts(unittest.TestCase):
    def test_local_vision_model_real_schema_and_image_transport(self):
        path=ROOT/'utils/local_ollama.py'
        self.assertTrue(path.exists(),'stronger local adapter is missing')
        from PIL import Image
        from utils.local_ollama import LocalOllamaBackend
        with patch('urllib.request.urlopen',side_effect=[
            response({'details':{'format':'gguf'},'capabilities':['completion','vision']}),
            response({'done':True,'done_reason':'stop','message':{'content':json.dumps({'actions':['START'],'reasoning':'synthetic test'})},'eval_count':12,'eval_duration':500000000})
        ]) as call:
            backend=LocalOllamaBackend('qwen2.5vl:7b')
            result=backend.get_query(Image.new('RGB',(240,160),'white'),'original observations','simple_mode')
            self.assertIn('ACTION: START',result)
            payload=json.loads(call.call_args.args[0].data)
            self.assertEqual(payload['model'],'qwen2.5vl:7b')
            self.assertTrue(payload['messages'][-1]['images'])
            self.assertIn('original observations',payload['messages'][-1]['content'])
            self.assertFalse(payload['stream'])
            self.assertNotIn('think',payload)
            self.assertEqual(payload['format']['type'],'object')
            self.assertEqual(backend.last_metrics['status'],'ok')

    def test_remote_models_and_invalid_actions_fail_closed(self):
        self.assertTrue((ROOT/'utils/local_ollama.py').exists(),'stronger local adapter is missing')
        from utils.local_ollama import LocalOllamaBackend
        for name in ['some-model:cloud','https://example.com/model']:
            with self.assertRaises(ValueError):
                LocalOllamaBackend(name)
        with patch('urllib.request.urlopen',return_value=response({'details':{'format':'gguf'},'capabilities':['vision'],'remote_host':'example.com'})):
            with self.assertRaises(ValueError):
                LocalOllamaBackend('qwen2.5vl:7b')
        for content in ['not json',json.dumps({'actions':['BOGUS']}),json.dumps({'actions':[]}),json.dumps({'actions':['A']*5})]:
            with self.subTest(content=content), patch('urllib.request.urlopen',side_effect=[response({'details':{'format':'gguf'},'capabilities':['vision']}),response({'done':True,'done_reason':'stop','message':{'content':content}})]):
                backend=LocalOllamaBackend('qwen2.5vl:7b')
                with self.assertRaises(ValueError):
                    backend.get_text_query('test','simple_mode')
    def test_explicit_local_engine_and_profile_flags(self):
        import os
        import subprocess
        from utils.vlm import VLM
        with patch.dict(os.environ,{'POKEAGENT_OFFLINE':'1','POKEAGENT_LOCAL_ENGINE':'ollama'}), patch('utils.local_ollama.LocalOllamaBackend') as adapter:
            vlm=VLM(backend='local',model_name='qwen2.5vl:7b')
            adapter.assert_called_once_with('qwen2.5vl:7b')
            self.assertIs(vlm.backend,adapter.return_value)
        for name in ['cli.py','supervisor.py']:
            result=subprocess.run([sys.executable,str(ROOT/'local_tools'/name),'--help'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('--profile',result.stdout)


if __name__=='__main__':
    unittest.main()
