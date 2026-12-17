#!/usr/bin/env python3
"""Download pinned public Qwen files during setup; no gameplay data leaves host."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / '.local-models/Qwen2-VL-2B-Instruct'
REVISION = '1860c46f12b7449d0f5b426a7474ab715342bc65'
FILES = ['config.json', 'generation_config.json', 'preprocessor_config.json',
         'tokenizer.json', 'tokenizer_config.json', 'chat_template.json',
         'vocab.json', 'merges.txt', 'model.safetensors.index.json',
         'model-00001-of-00002.safetensors', 'model-00002-of-00002.safetensors']


def download(name):
    MODEL.mkdir(parents=True, exist_ok=True)
    dst = MODEL / name
    if not dst.exists():
        partial = dst.with_name(name + '.partial')
        url = f'https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct/resolve/{REVISION}/{name}'
        subprocess.run(['curl', '--fail', '--location', '--retry', '2', '--connect-timeout', '20',
                        '--output', str(partial), url], check=True)
        partial.replace(dst)
    sha = hashlib.sha256()
    with dst.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(chunk)
    print(name, dst.stat().st_size, sha.hexdigest(), flush=True)
    return {'file': name, 'bytes': dst.stat().st_size, 'sha256': sha.hexdigest()}


if __name__ == '__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(download, FILES))
    (MODEL / 'LOCAL_REVISION.json').write_text(json.dumps({
        'repo': 'Qwen/Qwen2-VL-2B-Instruct', 'revision': REVISION, 'files': records,
    }, indent=2) + '\n')
    print('Pinned local model download complete.', flush=True)
