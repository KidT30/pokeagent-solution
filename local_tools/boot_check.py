"""Exercise the actual ROM/core without exposing frames to a remote model."""
from pathlib import Path
import hashlib
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
run = ROOT / '.local-runtime/boot-test'
run.mkdir(parents=True, exist_ok=True)
os.chdir(run)
from pokemon_env.emulator import EmeraldEmulator
emu = EmeraldEmulator(str(ROOT / '.local-runtime/rom.gba'))
emu.initialize()
for _ in range(600):
    emu.run_frame_with_buttons([])
frame = emu.get_screenshot().convert('RGB')
colors = frame.getcolors(frame.width * frame.height)
assert frame.size == (240,160)
assert colors is not None and len(colors) > 10, 'Frame is blank or invalid'
frame.save(run / 'boot.png')
print(json.dumps({'test':'actual ROM boot','dimensions':frame.size,'colors':len(colors),
                  'sha256':hashlib.sha256(frame.tobytes()).hexdigest()}), flush=True)
raw = emu.save_state(str(run / 'boot.state'))
assert raw and len(raw) > 10000
emu.load_state(str(run / 'boot.state'))
print('Actual core save/load completed; state bytes',len(raw),flush=True)
emu.stop()
