#!/usr/bin/env python3
"""User-level commands for the standalone local Emerald installation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.runtime import child_environment


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['fresh','resume','play','manual','pause','save','stop','status','diagnostics'])
    parser.add_argument('--run',default='playthrough')
    parser.add_argument('--fresh',action='store_true',help='Explicit fresh start for manual mode')
    parser.add_argument('--port',type=int,default=8000)
    parser.add_argument('--profile',choices=['qwen2b','qwen7b'],default='qwen2b')
    parser.add_argument('--scaffold',choices=['simple','react'],default='simple')
    parser.add_argument('--limit-decisions',type=int,default=0)
    parser.add_argument('--max-seconds',type=int,default=0)
    args=parser.parse_args()
    if args.command in ('pause','save','stop','status'):
        active=ROOT/'.local-runtime/active.json'
        if not active.exists():
            parser.exit(1,'No local Pokemon session is running.\n')
        data=json.loads(active.read_text())
        route='status' if args.command=='status' else args.command
        request=urllib.request.Request(f'http://127.0.0.1:{data["port"]}/{route}',
            data=None if route=='status' else b'{}', headers={'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(request,timeout=15) as result:
                print(json.dumps(json.load(result),indent=2))
        except Exception as exc:
            parser.exit(1,f'Local controller unavailable: {exc}\n')
        return 0
    if args.command=='diagnostics':
        run=ROOT/'.local-runtime/diagnostics'
        (run/'tmp').mkdir(parents=True,exist_ok=True)
        env=child_environment(ROOT,run)
        code="""import torch,torchvision,mgba,mgba.core,json
print(json.dumps({'torch':torch.__version__,'torchvision':torchvision.__version__,'hip':torch.version.hip,'gpu_available':torch.cuda.is_available(),'gpu_arch':torch.cuda.get_device_properties(0).gcnArchName if torch.cuda.is_available() else None}))
assert torch.cuda.is_available() and torch.version.hip
x=torch.ones((256,256),device='cuda'); assert (x@x)[0,0].item()==256
print('HIP matrix test passed; native mGBA import passed')
"""
        return subprocess.run([str(ROOT/'.venv/bin/python'),'-c',code],env=env,cwd=ROOT).returncode
    fresh=args.command=='fresh' or (args.command=='manual' and args.fresh)
    command=[str(ROOT/'.venv/bin/python'),str(ROOT/'local_tools/supervisor.py'),
             '--fresh' if fresh else '--resume','--run',args.run,'--port',str(args.port),
             '--profile',args.profile,'--scaffold',args.scaffold,'--limit-decisions',str(args.limit_decisions),'--max-seconds',str(args.max_seconds)]
    if args.command=='manual':
        command.append('--manual')
    os.execv(command[0],command)


if __name__=='__main__':
    raise SystemExit(main())
