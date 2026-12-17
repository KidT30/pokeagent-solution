"""Exercise the local HTTP control seam without a ROM, save or live server."""
import base64
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.test_local_server_contract import request, server
from utils.control_scene import scene_identity
from utils import llm_logger


class SceneEmulator:
    """Change game mode in response to a frame, with map and tile unchanged."""

    addresses = SimpleNamespace(
        MAP_BANK=1, MAP_NUMBER=2, SAVESTATE_OBJECT_POINTER=3,
        SAVESTATE_PLAYER_X_OFFSET=0, SAVESTATE_PLAYER_Y_OFFSET=2,
    )
    milestone_tracker = None
    _ocr_enabled = True
    _dialog_detection_enabled = True

    def __init__(self, server):
        self.server = server
        self.memory_reader = self
        self.mode = "overworld"
        self.mode_after_b = "battle"
        self.position = (0, 7)
        self.save_block = 0x02001000
        self.frames = []
        self._ocr_detector = self

    def _read_u8(self, address):
        assert self.server.memory_lock._is_owned()
        return {self.addresses.MAP_BANK: 1, self.addresses.MAP_NUMBER: 2}[address]

    def read_coordinates(self):
        return self.position if self.save_block else (0, 0)

    def _read_u32(self, address):
        assert self.server.memory_lock._is_owned() and address == self.addresses.SAVESTATE_OBJECT_POINTER
        return self.save_block

    def _read_u16(self, address):
        assert self.server.memory_lock._is_owned() and self.save_block
        return {self.save_block: self.position[0], self.save_block + 2: self.position[1]}[address]

    def get_game_state(self):
        return "overworld" if self.mode == "dialog" else self.mode

    def is_in_battle(self):
        return self.mode == "battle"

    def is_in_dialog(self, *, for_control=False):
        assert for_control
        return self.mode == "dialog"

    def get_current_fps(self, base_fps):
        return base_fps

    def get_screenshot(self):
        assert self.server.memory_lock._is_owned()
        return Image.new("RGB", (1, 1), "blue" if self.mode == "dialog" else "red")

    def get_comprehensive_state(self, screenshot=None):
        assert self.server.memory_lock._is_owned()
        assert screenshot is None, "Passing pixels to the RAM reader enables OCR"
        state = self.observation()
        state["game"]["game_state"] = self.get_game_state()
        state["visual"] = {}
        return state

    def detect_dialogue_from_screenshot(self, screenshot):
        assert not self.server.memory_lock._is_owned()
        return "A dialogue read from the captured screenshot." if screenshot.getpixel((0, 0)) == (0, 0, 255) else ""

    def _is_ocr_meaningful_dialogue(self, text):
        return bool(text)

    def step(self, buttons):
        assert self.server.memory_lock._is_owned()
        self.frames.append(list(buttons))
        if buttons == ["B"]:
            self.mode = self.mode_after_b

    def observation(self):
        x, y = self.read_coordinates()
        return {
            "game": {"game_state": self.mode},
            "map": {"map_bank": 1, "map_number": 2},
            "player": {"position": {"x": x, "y": y}},
        }


@pytest.fixture
def emulator(server, monkeypatch):
    emu = SceneEmulator(server)
    monkeypatch.setattr(server, "env", emu)
    monkeypatch.setattr(server, "step_environment", emu.step)
    monkeypatch.setattr(server, "time", SimpleNamespace(time=time.time, sleep=lambda _: None))
    monkeypatch.setattr(server, "step_count", 0)
    monkeypatch.setattr(server, "recent_button_presses", [])
    monkeypatch.setattr(server, "latest_metrics", {})
    monkeypatch.setattr(server, "active_action_id", None)
    monkeypatch.setattr(server, "last_action_result", None)
    monkeypatch.setattr(server, "last_action_time", None)
    monkeypatch.setattr(server, "step_counter", 0)
    monkeypatch.setattr(llm_logger, "get_llm_logger", lambda: None)
    return emu


def run_frames(emulator, monkeypatch, count):
    server = emulator.server
    step = server.step_environment
    until = len(emulator.frames) + count

    def stop_after_step(buttons):
        step(buttons)
        if len(emulator.frames) == until:
            server.running = False

    with monkeypatch.context() as patch:
        patch.setattr(server, "running", True)
        patch.setattr(server, "step_environment", stop_after_step)
        server.game_loop()


@pytest.mark.parametrize("mode", ["battle", "dialog", "menu"])
def test_queued_action_is_rechecked_after_same_tile_mode_transition(server, emulator, monkeypatch, mode):
    emulator.mode_after_b = mode
    scene = scene_identity(emulator.observation())
    assert request(server, "POST", "/action", json={"buttons": ["B"]}).status_code == 200
    assert request(server, "POST", "/action", json={
        "buttons": ["RIGHT"], "action_id": "observed-overworld", "expected_scene": scene,
    }).status_code == 200

    # The scene still matches when POST returns. The manual B changes only the
    # mode during the frames before RIGHT reaches the head of the queue.
    assert scene_identity(emulator.observation()) == scene
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + server.ACTION_RELEASE_DELAY + 2)
    assert scene_identity(emulator.observation()) == {**scene, "mode": mode}
    assert ["RIGHT"] not in emulator.frames
    assert server.latest_metrics["total_actions"] == 1
    assert [entry["button"] for entry in server.recent_button_presses] == ["B"]
    status = request(server, "GET", "/queue_status").json()
    assert status["queue_empty"] is True
    assert status["last_action_result"] == {"action_id": "observed-overworld", "status": "stale"}


def test_missing_save_block_does_not_match_an_observed_zero_tile(server, emulator, monkeypatch):
    emulator.position = (0, 0)
    scene = scene_identity(emulator.observation())
    assert request(server, "POST", "/action", json={
        "buttons": ["RIGHT"], "action_id": "observed-zero-tile", "expected_scene": scene,
    }).status_code == 200
    emulator.save_block = 0
    run_frames(emulator, monkeypatch, 1)
    assert emulator.frames == [[]]
    assert request(server, "GET", "/queue_status").json()["last_action_result"] == {
        "action_id": "observed-zero-tile", "status": "stale",
    }


def test_title_controls_can_settle_without_initialized_player_coordinates(server, emulator, monkeypatch):
    emulator.mode = "title"
    emulator.save_block = 0
    state = request(server, "GET", "/state").json()
    scene = scene_identity(state)
    assert scene["position"] is None
    assert request(server, "POST", "/action", json={
        "buttons": ["A"], "action_id": "press-title", "expected_scene": scene,
    }).status_code == 200
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + server.ACTION_RELEASE_DELAY)
    assert request(server, "GET", "/queue_status").json()["last_action_result"] == {
        "action_id": "press-title", "status": "applied",
    }


def test_manual_action_holds_for_exactly_the_configured_frames(server, emulator, monkeypatch):
    assert request(server, "POST", "/action", json={"buttons": ["RIGHT"]}).status_code == 200
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + 1)
    assert emulator.frames == [["RIGHT"]] * server.ACTION_HOLD_FRAMES + [[]]


def test_state_publishes_the_same_scene_that_queue_start_checks(server, emulator, monkeypatch):
    emulator.mode = "dialog"
    reply = request(server, "GET", "/state")
    assert reply.status_code == 200
    state = reply.json()
    screenshot = Image.open(io.BytesIO(base64.b64decode(state["visual"]["screenshot_base64"])))
    assert screenshot.getpixel((0, 0)) == (0, 0, 255)
    assert state["game"]["game_state"] == "dialog"
    assert state["game"]["dialog_text"] == "A dialogue read from the captured screenshot."
    assert state["control_scene"] == scene_identity(emulator.observation())
    assert request(server, "POST", "/action", json={
        "buttons": ["A"], "action_id": "observed-dialogue", "expected_scene": scene_identity(state),
    }).status_code == 200
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + server.ACTION_RELEASE_DELAY)
    assert request(server, "GET", "/queue_status").json()["last_action_result"] == {
        "action_id": "observed-dialogue", "status": "applied",
    }


def test_success_is_not_published_before_final_release_frame(server, emulator, monkeypatch):
    assert request(server, "POST", "/action", json={
        "buttons": ["RIGHT"], "action_id": "wait-for-release", "expected_scene": scene_identity(emulator.observation()),
    }).status_code == 200
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + server.ACTION_RELEASE_DELAY - 1)
    before_release = request(server, "GET", "/queue_status").json()
    assert before_release["queue_empty"] is False
    assert before_release.get("last_action_result") is None
    assert before_release["release_frames_remaining"] == 1

    entered = threading.Event()
    finish = threading.Event()
    query_started = threading.Event()

    def final_frame(buttons):
        assert buttons == []
        entered.set()
        assert finish.wait(3)
        emulator.step(buttons)

    def read_status():
        query_started.set()
        return request(server, "GET", "/queue_status").json()

    monkeypatch.setattr(server, "step_environment", final_frame)
    with ThreadPoolExecutor(max_workers=2) as pool:
        frame = pool.submit(run_frames, emulator, monkeypatch, 1)
        try:
            assert entered.wait(3)
            status = pool.submit(read_status)
            assert query_started.wait(3)
            with pytest.raises(FutureTimeoutError):
                status.result(timeout=0.1)
        finally:
            finish.set()
        frame.result(timeout=3)
        after_release = status.result(timeout=3)
    assert after_release["queue_empty"] is True
    assert after_release["last_action_result"] == {"action_id": "wait-for-release", "status": "applied"}
    assert emulator.frames == [["RIGHT"]] * server.ACTION_HOLD_FRAMES + [[]] * server.ACTION_RELEASE_DELAY


def test_conditional_submission_log_only_records_issued_inputs(server, emulator, monkeypatch):
    submitted = []
    monkeypatch.setattr(server, "anticheat_tracker", SimpleNamespace(
        log_submission_data=lambda **entry: submitted.append(entry),
    ))
    scene = scene_identity(emulator.observation())
    assert request(server, "POST", "/action", json={
        "buttons": ["RIGHT"], "action_id": "stale", "expected_scene": {**scene, "mode": "battle"},
    }).status_code == 200
    run_frames(emulator, monkeypatch, 1)
    assert submitted == []

    assert request(server, "POST", "/action", json={
        "buttons": ["RIGHT"], "action_id": "match", "expected_scene": scene,
    }).status_code == 200
    run_frames(emulator, monkeypatch, server.ACTION_HOLD_FRAMES + server.ACTION_RELEASE_DELAY)
    assert [(entry["action_taken"], entry["manual_mode"]) for entry in submitted] == [("RIGHT", False)]


def test_scene_identity_normalizes_the_producer_shape():
    state = {
        "game": {"game_state": "overworld"},
        "map": {"map_bank": 1, "map_number": 2},
        "player": {"position": {"x": 0, "y": 7}},
    }
    scene = scene_identity(state)
    assert scene == {"mode": "overworld", "map_id": 0x0102, "position": {"x": 0, "y": 7}}
    assert json.loads(json.dumps(scene)) == scene

    for mode in ("battle", "menu", "dialog"):
        changed = deepcopy(state)
        changed["game"]["game_state"] = mode
        assert scene_identity(changed) != scene
    changed = deepcopy(state)
    changed["map"]["map_number"] += 1
    assert scene_identity(changed) != scene

    state["control_scene"] = {**scene, "mode": "battle"}
    assert scene_identity(state) == state["control_scene"]
    assert scene_identity({}) == {"mode": None, "map_id": None, "position": None}


def test_control_dialogue_does_not_expire_with_fps_boost():
    import time
    from types import SimpleNamespace

    from pokemon_env.memory_reader import MemoryAddresses, PokemonEmeraldReader

    addresses = MemoryAddresses()
    line = "The field dialogue is still visible."
    reader = SimpleNamespace(
        addresses=addresses,
        _dialog_detection_enabled=True,
        _current_state_file=None,
        _detect_script_context_dialog=lambda: False,
        _read_u8=lambda address: int(address == addresses.DIALOG_STATE),
        read_dialog=lambda: line,
        is_in_battle=lambda: False,
        _last_dialog_content=line,
        _dialog_fps_start_time=time.time() - 10,
        _dialog_fps_duration=5,
    )
    assert PokemonEmeraldReader.is_in_dialog(reader) is False
    assert PokemonEmeraldReader.is_in_dialog(reader, for_control=True) is True
    reader._read_u8 = lambda _: 0
    assert PokemonEmeraldReader.is_in_dialog(reader, for_control=True) is False
