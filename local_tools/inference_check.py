"""One actual local vision inference and real fork parser, diagnostics only."""
from pathlib import Path
import json
import os
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.runtime import child_environment
run=ROOT/'.local-runtime/inference-test'
if os.environ.get('LOCAL_TEST_READY')!='1':
    (run/'tmp').mkdir(parents=True,exist_ok=True)
    env=child_environment(ROOT,run)
    env['LOCAL_TEST_READY']='1'
    os.execve(str(ROOT/'.venv/bin/python'),[str(ROOT/'.venv/bin/python'),__file__],env)
os.chdir(run)
from PIL import Image
from utils.vlm import VLM
from agent.simple import SimpleAgent
import torch
start=time.monotonic()
vlm=VLM(backend='local',model_name=os.environ['POKEAGENT_MODEL_DIR'])
load=time.monotonic()-start
torch.cuda.reset_peak_memory_stats()
image=Image.open(ROOT/'.local-runtime/boot-test/boot.png').convert('RGB')
response=vlm.get_query(image,
    'You control Pokemon Emerald. Observe the actual screen and choose one GBA button. '
    'Return exactly two short lines: ANALYSIS: a brief observation\nACTION: one of A, B, START, SELECT, UP, DOWN, LEFT, RIGHT, WAIT. '
    'No markdown and no explanation after the action.', 'local_installation_check')
(run/'actual-model-output.txt').write_text(response+'\n')
actions,reasoning=SimpleAgent(vlm)._parse_structured_response(response)
assert actions and len(actions)<=10
result={'model_load_seconds':round(load,3),'validated_actions':actions,
        'metrics':vlm.backend.last_metrics,'hip':torch.version.hip,
        'gpu_arch':torch.cuda.get_device_properties(0).gcnArchName,
        'peak_allocated_bytes':torch.cuda.max_memory_allocated(),
        'network_attempts':(run/'network-denied.jsonl').exists()}
(run/'result.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2),flush=True)
