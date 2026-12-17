"""Vision inference through the existing loopback Ollama worker, never cloud."""
import base64
import io
import json
import re
import time
import urllib.error
import urllib.request

from utils.llm_logger import log_llm_interaction

BUTTONS=('A','B','START','SELECT','UP','DOWN','LEFT','RIGHT','WAIT')
SCHEMA={'type':'object','properties':{
    'actions':{'type':'array','items':{'type':'string','enum':list(BUTTONS)},'minItems':1,'maxItems':4},
    'reasoning':{'type':'string'}},'required':['actions','reasoning'],'additionalProperties':False}


class LocalOllamaBackend:
    def __init__(self,model_name,**kwargs):
        if not isinstance(model_name,str) or not re.fullmatch(r'[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+',model_name) or 'cloud' in model_name.lower():
            raise ValueError('An installed local Ollama model tag is required; cloud/URL models are forbidden')
        self.model_name=model_name
        self.device='local-ollama'
        self.timeout=90
        self.last_metrics={}
        info=self._post('/api/show',{'model':model_name})
        if info.get('remote_host') or info.get('remote_model') or (info.get('details') or {}).get('format')!='gguf':
            raise ValueError('Only locally stored GGUF models are allowed')
        if 'vision' not in info.get('capabilities',[]):
            raise ValueError('The selected local model does not support vision')
        self.details=info['details']

    def _post(self,path,payload):
        request=urllib.request.Request('http://127.0.0.1:11434'+path,
            data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        # Do not honor inherited HTTP proxies, credentials, or remote endpoints.
        with urllib.request.urlopen(request,timeout=self.timeout) as result:
            value=json.load(result)
        if value.get('error'):
            raise RuntimeError('Local Ollama: '+str(value['error']))
        return value

    def get_query(self,img,text,module_name='Unknown'):
        from PIL import Image
        if hasattr(img,'convert'):
            image=img.convert('RGB')
        elif hasattr(img,'shape'):
            image=Image.fromarray(img).convert('RGB')
        else:
            raise ValueError('Expected an actual local game image')
        if image.size==(240,160):
            image=image.resize((720,480),Image.Resampling.NEAREST)
        buffer=io.BytesIO()
        image.save(buffer,format='PNG')
        return self._query(text,module_name,base64.b64encode(buffer.getvalue()).decode())

    def get_text_query(self,text,module_name='Unknown'):
        return self._query(text,module_name)

    def _query(self,text,module_name,image=None):
        start=time.monotonic()
        structured=module_name=='simple_mode'
        messages=[]
        if structured:
            messages.append({'role':'system','content':
                'You control Pokemon Emerald from the attached real image and decoded state. '
                'Choose actions that advance the current screen and goals. Do not copy examples or repeat ineffective buttons. '
                'Output JSON with actions (1-4 valid GBA buttons) and one brief reasoning string. '
                'The JSON schema overrides older prose-format instructions in the observation.'})
        user={'role':'user','content':text}
        if image is not None:
            user['images']=[image]
        messages.append(user)
        payload={'model':self.model_name,'messages':messages,'stream':False,'keep_alive':'5m',
                 'options':{'temperature':0,'num_ctx':8192,'num_predict':256,'seed':0}}
        if structured:
            payload['format']=SCHEMA
        try:
            data=self._post('/api/chat',payload)
            if data.get('done_reason')=='length' or not data.get('done'):
                raise ValueError('Local Ollama returned truncated/incomplete output')
            content=(data.get('message') or {}).get('content','').strip()
            if not content:
                raise ValueError('Local Ollama returned empty output')
            if structured:
                try:
                    parsed=json.loads(content)
                except json.JSONDecodeError as exc:
                    raise ValueError('Local model did not return valid action JSON') from exc
                actions=parsed.get('actions') if isinstance(parsed,dict) else None
                if not isinstance(actions,list) or not 1<=len(actions)<=4 or any(action not in BUTTONS for action in actions):
                    raise ValueError('Invalid local model action list')
                reason=parsed.get('reasoning','')
                if not isinstance(reason,str):
                    raise ValueError('Invalid local model reasoning')
                reason=' '.join(reason.split())[:1000]
                result='ANALYSIS: '+reason+'\nACTION: '+', '.join(actions)
            else:
                result=content
            self.last_metrics={'status':'ok','device':'local-ollama','model':self.model_name,
                'latency_seconds':time.monotonic()-start,'prompt_tokens':data.get('prompt_eval_count'),
                'completion_tokens':data.get('eval_count'),'eval_duration_ns':data.get('eval_duration')}
            log_llm_interaction(interaction_type='local_ollama_'+module_name,prompt=text,response=result,
                duration=self.last_metrics['latency_seconds'],metadata=self.last_metrics,
                model_info={'model':self.model_name,'backend':'local-ollama'})
            return result
        except Exception as exc:
            self.last_metrics={'status':'error','device':'local-ollama','model':self.model_name,
                'latency_seconds':time.monotonic()-start,'error':str(exc)}
            raise
