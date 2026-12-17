import base64
import io
import logging
from types import SimpleNamespace

import pytest
from PIL import Image

from local_tools import supervisor
from local_tools.runtime import state_summary


@pytest.fixture
def controller(tmp_path):
    args = SimpleNamespace(port=8000, manual=False, profile='qwen2b', scaffold='simple',
                           resume=False, max_seconds=0, limit_decisions=1, start_state=None)
    c = supervisor.Controller(args, tmp_path, logging.getLogger('test-controller'))
    c.save = lambda: None
    c.initialise_agent = lambda: None
    c.bound_logs = lambda: None
    c.idle = lambda: {}
    yield c
    for handler in list(c.decision_log.handlers):
        c.decision_log.removeHandler(handler)
        handler.close()


def observation(mode='overworld', hp=14):
    image = io.BytesIO()
    Image.new('RGB', (240, 160), 'white').save(image, 'PNG')
    return {
        'visual': {'screenshot_base64': base64.b64encode(image.getvalue()).decode()},
        'player': {'name': 'TEO', 'position': {'x': 4, 'y': 5}, 'party': [{'current_hp': hp}]},
        'map': {'map_bank': 1, 'map_number': 2},
        'game': {'game_state': mode, 'is_in_battle': mode == 'battle', 'party': None},
    }


def stub_agent(c, propose=lambda: None):
    outcomes = []

    def step(state):
        propose()
        return {'action': ['RIGHT'], 'reasoning': 'pick a direction'}

    c.agent = SimpleNamespace(step=step, vlm=SimpleNamespace(backend=object()),
                              agent_impl=SimpleNamespace(record_action_outcome=lambda *args: outcomes.append(args)))
    return outcomes


def test_mode_change_on_same_tile_drops_pending_input(controller):
    c = controller
    outcomes = stub_agent(c)
    states = iter([observation(), observation('battle'), observation('battle')])
    sent = []

    def state():
        value = next(states)
        if value['game']['is_in_battle']:
            c.commands.put(('stop', None))  # End after testing the in-flight choice.
        return value

    c.state = state
    c.apply = lambda *args, **kwargs: sent.append((args, kwargs))
    c.cycle()
    assert sent == []
    assert outcomes == []
    assert c.count == 0


@pytest.mark.parametrize('play_again', [False, True])
def test_pause_during_recheck_invalidates_pending_input(controller, play_again):
    c = controller
    outcomes = stub_agent(c)
    sample = observation()
    calls = 0
    sent = []

    def state():
        nonlocal calls
        calls += 1
        if calls == 2:
            # Invoke the actual browser control handler without a listening socket.
            handler = supervisor.Handler.__new__(supervisor.Handler)
            handler.controller = c
            handler.server = SimpleNamespace(server_port=8001)
            handler.headers = {}
            handler.rfile = io.BytesIO()
            handler.send = lambda *args, **kwargs: None
            handler.path = '/pause'
            handler.do_POST()
            if play_again:
                handler.path = '/play'
                handler.do_POST()
            c.commands.put(('stop', None))
        return sample.copy()

    c.state = state
    c.apply = lambda *args, **kwargs: sent.append((args, kwargs))
    c.cycle()
    assert sent == []
    assert outcomes == []
    assert c.count == 0


@pytest.mark.parametrize('receipt_status', ['applied', 'stale'])
def test_only_matching_applied_receipt_commits_policy_outcome(controller, monkeypatch, receipt_status):
    c = controller
    outcomes = stub_agent(c)
    calls = []
    before = observation()
    after = observation(hp=12)
    after['player']['position']['x'] = 5
    states = iter([before, before.copy(), after])
    c.state = lambda: next(states)

    def transport(url, data):
        calls.append(data)
        if receipt_status == 'stale':
            c.commands.put(('stop', None))
        return {'status': 'success', 'actions_queued': 1}

    def idle():
        if not calls:
            return {}
        return {'last_action_result': {'action_id': calls[-1].get('action_id'), 'status': receipt_status}}

    monkeypatch.setattr(supervisor, 'request_json', transport)
    c.idle = idle
    c.cycle()
    assert calls[0]['buttons'] == ['RIGHT']
    assert calls[0]['action_id']
    assert calls[0]['expected_scene']
    if receipt_status == 'applied':
        assert len(outcomes) == c.count == 1
        assert outcomes[0][0]['player']['position']['x'] == 4
        assert outcomes[0][1]['player']['position']['x'] == 5
        assert outcomes[0][2] == ['RIGHT']
    else:
        assert outcomes == []
        assert c.count == 0


def test_state_summary_uses_party_from_actual_producer():
    assert state_summary(observation('battle', hp=14))['party'] == [{'current_hp': 14}]
    assert state_summary(observation('battle', hp=6))['party'] == [{'current_hp': 6}]
