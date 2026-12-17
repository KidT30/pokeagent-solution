"""Actual missing-model and forbidden-cloud checks in an offline process."""
from pathlib import Path
import json
import os
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.runtime import child_environment
run=ROOT/'.local-runtime/negative-test'
if os.environ.get('LOCAL_TEST_READY')!='1':
    (run/'tmp').mkdir(parents=True,exist_ok=True)
    env=child_environment(ROOT,run)
    env['LOCAL_TEST_READY']='1'
    os.execve(str(ROOT/'.venv/bin/python'),[str(ROOT/'.venv/bin/python'),__file__],env)
os.chdir(run)
from utils.vlm import VLM
results={}
for backend,model in [('local',str(ROOT/'.local-models/intentionally-unavailable')),('gemini','must-not-start')]:
    try:
        VLM(backend=backend,model_name=model)
    except ValueError as exc:
        results[backend]={'failed_explicitly':True,'error':str(exc)}
    else:
        raise AssertionError(f'{backend} unexpectedly loaded')
results['network_attempts']=(run/'network-denied.jsonl').exists()
assert results['network_attempts'] is False
(run/'result.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results,indent=2))
