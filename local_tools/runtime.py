"""Local-only runtime helpers; no API credential or inherited provider settings."""
from pathlib import Path
import os


def child_environment(root: Path, run: Path, inherited=None):
    source = os.environ if inherited is None else inherited
    allowed = ('HOME', 'PATH', 'LANG', 'LC_ALL', 'USER', 'LOGNAME', 'SHELL',
               'DISPLAY', 'WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')
    env = {key: source[key] for key in allowed if key in source}
    env.update({
        'PYTHONPATH': str(root / 'local_tools/offline_guard') + os.pathsep + str(root), 'PYTHONUNBUFFERED': '1',
        'LD_LIBRARY_PATH': str(root / '.local-tools/mgba/lib'),
        'HIP_VISIBLE_DEVICES': '0', 'ROCR_VISIBLE_DEVICES': '0',
        'POKEAGENT_NETWORK_LOG': str(run / 'network-denied.jsonl'),
        'POKEAGENT_OFFLINE': '1', 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
        'HF_HUB_DISABLE_TELEMETRY': '1', 'DO_NOT_TRACK': '1', 'WANDB_MODE': 'disabled',
        'HF_HUB_DISABLE_IMPLICIT_TOKEN': '1', 'HF_HUB_DISABLE_PROGRESS_BARS': '1',
        'LOAD_CHECKPOINT_MODE': 'false', 'TOKENIZERS_PARALLELISM': 'false',
        'POKEAGENT_ROM': str(root / '.local-runtime/rom.gba'),
        'POKEAGENT_MODEL_DIR': str(root / '.local-models/Qwen2-VL-2B-Instruct'),
        'TMPDIR': str(run / 'tmp'), 'SDL_VIDEODRIVER': 'dummy', 'SDL_AUDIODRIVER': 'dummy',
        'OMP_NUM_THREADS': '8', 'MKL_NUM_THREADS': '8',
        'POKEAGENT_MAX_NEW_TOKENS': '256', 'POKEAGENT_MAX_TIME': '90',
    })
    return env


def state_summary(state):
    """Keep decoded progress fields, never screenshots or invented defaults."""
    player = state.get('player') or {}
    game = state.get('game') or {}
    map_data = state.get('map') or {}
    return {
        'position': player.get('position'),
        'map': {key: map_data.get(key) for key in ('map_id', 'map_bank', 'map_number', 'location')},
        'player_name': player.get('name'), 'party': player.get('party', game.get('party')),
        'battle': game.get('is_in_battle'), 'game_state': game.get('game_state'),
        'badges': game.get('badges'), 'milestones': state.get('milestones'),
        'dialogue': game.get('dialog_text'),
    }


def stalled_fingerprints(history):
    values=list(history)
    return len(values)>=30 and len(set(values[-12:]))<=2
