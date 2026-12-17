import hashlib
import json
import logging
import pickle
from types import SimpleNamespace

import pytest

from local_tools import supervisor


RAW = b'raw state fixture' * 1000


@pytest.fixture
def setup_run(tmp_path, monkeypatch):
    first = tmp_path / 'saves' / 'previous'
    first.mkdir(parents=True)
    (first / 'checkpoint.state').write_bytes(RAW)
    (first / 'manifest.json').write_text(json.dumps({
        'state_sha256': hashlib.sha256(RAW).hexdigest(),
        'scaffold': 'simple', 'model_profile': 'qwen2b',
    }))
    history = pickle.dumps({'test': 'prior policy memory'})
    (first / 'agent-state.pkl').write_bytes(history)
    (tmp_path / 'CURRENT').write_text('previous\n')
    args = SimpleNamespace(port=8000, manual=True, profile='qwen2b', scaffold='simple',
                           resume=True, start_state=None)
    controller = supervisor.Controller(args, tmp_path, logging.getLogger('test-checkpoint'))
    monkeypatch.setattr(controller, 'idle', lambda: {})
    monkeypatch.setattr(controller, 'state', lambda: {})
    yield controller, history
    for handler in list(controller.decision_log.handlers):
        controller.decision_log.removeHandler(handler)
        handler.close()


def fake_emulator_save(url, payload, *, write_map=True):
    from pathlib import Path
    raw = Path(payload['filepath'])
    raw.write_bytes(RAW)
    raw.with_name('checkpoint_milestones.json').write_text('{"milestones": {}}')
    if write_map:
        raw.with_name('checkpoint_map_stitcher.json').write_text('{"map_areas": {}}')
    return {'status': 'success'}


def test_manual_save_keeps_policy_history_without_loading_the_model(setup_run, monkeypatch):
    c, history = setup_run
    monkeypatch.setattr(supervisor, 'request_json', fake_emulator_save)
    c.save()
    raw, manifest = supervisor.checkpoint_for(c.run)
    assert raw.parent.name != 'previous'
    assert c.agent is None
    assert (raw.parent / 'agent-state.pkl').is_file(), 'selected generation dropped saved agent history'
    assert (raw.parent / 'agent-state.pkl').read_bytes() == history
    assert manifest['files_sha256']['agent-state.pkl'] == hashlib.sha256(history).hexdigest()


def test_incomplete_generation_does_not_replace_current(setup_run, monkeypatch):
    c, _ = setup_run
    monkeypatch.setattr(supervisor, 'request_json', lambda url, payload: fake_emulator_save(url, payload, write_map=False))
    with pytest.raises(RuntimeError, match='checkpoint_map_stitcher.json'):
        c.save()
    assert (c.run / 'CURRENT').read_text() == 'previous\n'


def test_changed_sidecar_fails_resume_even_with_intact_raw_state(setup_run, monkeypatch):
    c, _ = setup_run
    monkeypatch.setattr(supervisor, 'request_json', fake_emulator_save)
    c.save()
    raw, _ = supervisor.checkpoint_for(c.run)
    raw.with_name('checkpoint_milestones.json').write_text('{"milestones": {"later": true}}')
    with pytest.raises(RuntimeError, match='checkpoint_milestones.json'):
        supervisor.checkpoint_for(c.run)


def test_shutdown_save_failure_surfaces_in_result(setup_run, monkeypatch):
    c, _ = setup_run
    c.stop_requested = True

    def no_space():
        raise OSError('synthetic disk full')

    monkeypatch.setattr(c, 'save', no_space)
    c.cycle()
    assert 'synthetic disk full' in json.loads((c.run / 'session-result.json').read_text())['error']
    assert (c.run / 'CURRENT').read_text() == 'previous\n'
