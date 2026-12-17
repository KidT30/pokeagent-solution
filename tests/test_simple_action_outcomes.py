"""Exercise the local Simple policy with production-shaped state and no inference server."""

import base64
import io

import pytest
from PIL import Image

from agent.simple import SimpleAgent


class Replies:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.prompts = []

    def get_query(self, frame, prompt, mode):
        self.prompts.append(prompt)
        return next(self.responses)


def observation(*, position=(4, 5), bank=1, number=2, mode="overworld", right=(1, 0, 0, 0)):
    floor = (1, 0, 0, 0)
    return {
        "frame": Image.new("RGB", (28, 28), "white"),
        "player": {"name": "MAY", "position": dict(zip(("x", "y"), position))},
        "game": {"game_state": mode, "is_in_battle": False,
                 "dialogue_detected": {"has_dialogue": False, "confidence": 0.0}},
        "map": {"map_bank": bank, "map_number": number,
                "tiles": [[floor, floor, floor], [floor, floor, right], [floor, floor, floor]]},
    }


def test_offline_proposals_do_not_record_execution(monkeypatch):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    monkeypatch.setattr("agent.simple.update_server_metrics", lambda: None)
    agent = SimpleAgent(Replies("ACTION: RIGHT", "ACTION: UP"))
    state = observation()

    assert agent.step(state)["action"] == ["RIGHT"]
    assert agent.step(state)["action"] == ["UP"]
    assert list(agent.state.history) == []
    assert list(agent.state.recent_actions) == []
    assert agent.state.failed_movements == {}
    assert agent.state.stuck_detection == {}
    assert agent.state.step_counter == 0
    assert agent.state.movement_memory_action_counter == 0


@pytest.mark.parametrize("mode, flags, expected", [
    ("menu", {}, "menu"),
    ("dialog", {}, "dialogue"),
    ("overworld", {"dialogue_detected": {"has_dialogue": True}}, "dialogue"),
    ("battle", {}, "battle"),
    ("unknown", {}, "unknown"),
    ("transition", {}, "unknown"),
])
def test_current_context_uses_production_mode(mode, flags, expected):
    state = observation(mode=mode)
    state["game"].update(flags)
    assert SimpleAgent(None).get_game_context(state) == expected


def test_production_room_identity_uses_bank_and_number():
    state = observation(bank=0, number=0)
    state["map"]["id"] = 99
    agent = SimpleAgent(None)
    assert agent.get_map_id(state) == 0
    assert agent.get_map_id(observation(bank=1, number=2)) == 0x0102
    assert agent.get_map_id({"map": {"stitched_map_info": {"current_area": {"id": "0102"}}}}) == 0x0102


def test_settled_direction_not_next_proposal_is_remembered(monkeypatch):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    agent = SimpleAgent(Replies("REASONING: Try the path.\nACTION: RIGHT", "ACTION: UP"))
    state = observation()
    proposed = agent.step(state)

    agent.record_action_outcome(state, observation(), proposed["action"], proposed["reasoning"])
    assert agent.step(state)["action"] == ["UP"]

    assert list(agent.state.recent_actions) == ["RIGHT"]
    assert len(agent.state.history) == 1
    assert "Try the path." in agent.state.history[-1].action_taken
    assert agent.state.history[-1].map_id == 0x0102
    assert "(4,5): Failed moves: RIGHT:no_displacement" in agent.vlm.prompts[-1]


def test_movement_memory_only_shows_the_current_room(monkeypatch):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    agent = SimpleAgent(Replies("ACTION: A", "ACTION: A"))
    state = observation()
    agent.record_action_outcome(state, observation(), "RIGHT")

    agent.step(observation(bank=2))
    agent.step(state)
    assert "RIGHT:no_displacement" not in agent.vlm.prompts[-2]
    assert "RIGHT:no_displacement" in agent.vlm.prompts[-1]


@pytest.mark.parametrize("mode", ["battle", "dialog", "menu", "transition", "unknown", None])
def test_stationary_non_overworld_result_does_not_teach_a_wall(mode):
    agent = SimpleAgent(None)
    agent.record_action_outcome(observation(), observation(mode=mode), "RIGHT")

    assert list(agent.state.recent_actions) == ["RIGHT"]
    assert agent.state.failed_movements == {}


@pytest.mark.parametrize("after", [
    {"number": 3}, {"position": (5, 5)}, {"number": None},
    {"position": (None, None)}, {"right": (1023, 0, 0, 0)},
])
def test_outcome_does_not_learn_from_displacement_or_unreliable_tile(after):
    agent = SimpleAgent(None)
    agent.record_action_outcome(observation(), observation(**after), ["RIGHT"])

    assert agent.state.failed_movements == {}


def test_wait_and_multi_token_outcomes_do_not_teach_a_direction():
    agent = SimpleAgent(None)
    state = observation()
    agent.record_action_outcome(state, state, "WAIT")
    agent.record_action_outcome(state, state, ["RIGHT", "A"])

    assert list(agent.state.recent_actions) == ["WAIT", "RIGHT", "A"]
    assert agent.state.failed_movements == {}


def test_settled_collision_is_distinct_from_no_displacement():
    agent = SimpleAgent(None)
    state = observation(right=(5, 0, 1, 0))
    agent.record_action_outcome(state, state, "RIGHT")

    assert agent.get_movement_memory((4, 5), map_id=0x0102) == "Failed moves: RIGHT:movement_blocked"


def test_atomic_scene_is_used_when_present():
    state = observation()
    state["control_scene"] = {"mode": "menu", "map_id": 0, "position": {"x": 1, "y": 2}}
    agent = SimpleAgent(None)
    assert agent.get_game_context(state) == "menu"
    assert agent.get_map_id(state) == 0
    assert agent.get_player_coords(state) == (1, 2)


def test_stuck_warning_uses_only_settled_actions_on_this_map():
    agent = SimpleAgent(None)
    here = observation()
    elsewhere = observation(number=3)
    for _ in range(8):
        agent.record_action_outcome(here, here, "WAIT")

    assert agent.get_stuck_warning((4, 5), "overworld", here)
    assert not agent.get_stuck_warning((4, 5), "overworld", elsewhere)
    agent.record_action_outcome(here, elsewhere, "DOWN")
    assert not agent.get_stuck_warning((4, 5), "overworld", here)


def test_stationary_black_transition_does_not_teach_a_wall():
    before, after = observation(), observation()
    after.pop("frame")
    image = io.BytesIO()
    Image.new("RGB", (28, 28), "black").save(image, format="PNG")
    after["visual"] = {"screenshot_base64": base64.b64encode(image.getvalue()).decode()}
    agent = SimpleAgent(None)

    agent.record_action_outcome(before, after, ["RIGHT"])

    assert agent.state.failed_movements == {}


@pytest.mark.parametrize("reply, expected", [("RIGHT", "WAIT"), ("RIGHT, A", "WAIT"), ("A, RIGHT", "A")])
def test_offline_validates_the_first_token_without_discarding_leading_a(monkeypatch, reply, expected):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    agent = SimpleAgent(Replies("ACTION: " + reply))
    assert agent.step(observation(right=(5, 0, 1, 0)))["action"] == [expected]


@pytest.mark.parametrize("mode", ["menu", "dialog", "battle", "unknown"])
def test_non_overworld_directions_ignore_stale_map_collision(monkeypatch, mode):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    agent = SimpleAgent(Replies("ACTION: RIGHT, A"))
    assert agent.step(observation(mode=mode, right=(5, 0, 1, 0)))["action"] == ["RIGHT"]


@pytest.mark.parametrize("center, right", [
    ((1, 0, 0, 0), (1023, 0, 0, 0)),  # unreadable map edge, not a confirmed wall
    ((1, 0, 0, 0), (3, 97, 1, 0)),   # ladder destination
    ((3, 101, 0, 0), (5, 0, 1, 0)),  # exit from a warp tile
])
def test_single_step_can_explore_unknown_tiles_or_warps(monkeypatch, center, right):
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    state = observation(right=right)
    state["map"]["tiles"][1][1] = center
    agent = SimpleAgent(Replies("ACTION: RIGHT, RIGHT"))
    assert agent.step(state)["action"] == ["RIGHT"]
    agent.record_action_outcome(state, state, "RIGHT")
    assert agent.state.failed_movements == {}
