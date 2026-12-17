"""Offline server contracts; never load a ROM, model or launch a server."""
import asyncio
import importlib
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(REPO))
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")
    monkeypatch.delenv("ROM_PATH", raising=False)
    # The installed Python binding may lack its native library. Only replace
    # that unavailable hardware boundary; execute real app/emulator methods.
    try:
        import mgba.core
    except ImportError:
        package = types.ModuleType("mgba")
        package.__path__ = []
        for name in ("core", "log", "image", "_pylib"):
            module = types.ModuleType("mgba." + name)
            if name == "_pylib":
                module.ffi = MagicMock()
                module.lib = MagicMock()
            setattr(package, name, module)
            monkeypatch.setitem(sys.modules, "mgba." + name, module)
        monkeypatch.setitem(sys.modules, "mgba", package)
    app = importlib.import_module("server.app")
    monkeypatch.setattr(app, "env", None)
    monkeypatch.setattr(app, "action_queue", [])
    monkeypatch.setattr(app, "current_action", None)
    monkeypatch.setattr(app, "action_frames_remaining", 0)
    monkeypatch.setattr(app, "release_frames_remaining", 0)
    monkeypatch.setattr(app, "anticheat_tracker", None)
    return app


def request(server, method, path, **kwargs):
    async def perform():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1"
        ) as client:
            return await client.request(method, path, **kwargs)
    return asyncio.run(perform())


@pytest.mark.parametrize("path", [
    "/execute_code", "/generate_code", "/mcp/web_fetch",
    "/mcp/google_web_search", "/mcp/lookup_pokemon_info",
    "/mcp/run_shell_command", "/mcp/read_file", "/future_external_route",
    "/playground", "/docs", "/checkpoint", "/load_checkpoint",
])
def test_offline_routes_fail_closed(server, path):
    response = request(server, "POST", path, json={})
    assert response.status_code == 403
    assert "offline" in response.json()["detail"].lower()


def test_offline_local_health_is_available(server):
    assert request(server, "GET", "/health").status_code == 200
    assert request(server, "GET", "/queue_status").json()["queue_empty"] is True


@pytest.mark.parametrize("body", [
    {}, {"buttons": "A"}, {"buttons": None}, {"buttons": [1]},
    {"buttons": [["A"]]}, {"buttons": ["X"]}, {"buttons": ["a"]},
    {"buttons": ["A"] * 11}, {"buttons": {"A": True}},
])
def test_invalid_buttons_are_rejected_before_enqueue(server, monkeypatch, body):
    monkeypatch.setattr(server, "env", object())
    response = request(server, "POST", "/action", json=body)
    assert response.status_code == 422
    assert server.action_queue == []


def test_all_whitelisted_buttons_can_be_queued(server, monkeypatch):
    monkeypatch.setattr(server, "env", object())
    buttons = ["A", "B", "START", "SELECT", "UP", "DOWN", "LEFT", "RIGHT", "L", "R"]
    assert request(server, "POST", "/action", json={"buttons": buttons}).status_code == 200
    assert server.action_queue == buttons
    assert request(server, "POST", "/action", json={"buttons": ["WAIT"]}).status_code == 200
    assert server.action_queue[-1] == "WAIT"


@pytest.mark.parametrize("endpoint", ["/save_state", "/load_state"])
@pytest.mark.parametrize("busy", [
    {"action_queue": ["A"]}, {"current_action": "A"},
    {"action_frames_remaining": 1}, {"release_frames_remaining": 1},
])
def test_state_operations_reject_busy_game(server, monkeypatch, endpoint, busy):
    emulator = MagicMock()
    monkeypatch.setattr(server, "env", emulator)
    Path("state.bin").write_bytes(b"state")
    for key, value in busy.items():
        monkeypatch.setattr(server, key, value)
    assert request(server, "POST", endpoint, json={"filepath": "state.bin"}).status_code == 409
    emulator.save_state.assert_not_called()
    emulator.load_state.assert_not_called()


@pytest.mark.parametrize("endpoint", ["/save_state", "/load_state"])
@pytest.mark.parametrize("filepath", ["../escape.state", "/etc/passwd", None, 42])
def test_offline_state_paths_stay_under_runtime(server, monkeypatch, endpoint, filepath):
    monkeypatch.setattr(server, "env", MagicMock())
    response = request(server, "POST", endpoint, json={"filepath": filepath})
    assert response.status_code in (403, 422)


@pytest.mark.parametrize("endpoint", ["/save_state", "/load_state"])
def test_state_errors_propagate_under_memory_lock(server, monkeypatch, endpoint):
    Path("state.bin").write_bytes(b"old")
    def fail(_):
        assert server.memory_lock._is_owned() if hasattr(server.memory_lock, "_is_owned") else server.memory_lock.locked()
        raise OSError("disk/core failure")
    emulator = types.SimpleNamespace(save_state=fail, load_state=fail)
    monkeypatch.setattr(server, "env", emulator)
    response = request(server, "POST", endpoint, json={"filepath": "state.bin"})
    assert response.status_code == 500
    assert "disk/core failure" in response.json()["error"]


@pytest.mark.parametrize("existing", [False, True])
def test_save_does_not_report_success_without_a_new_nonempty_file(server, monkeypatch, existing):
    if existing:
        Path("state.bin").write_bytes(b"old state")
    monkeypatch.setattr(server, "env", types.SimpleNamespace(save_state=lambda _: None))
    response = request(server, "POST", "/save_state", json={"filepath": "state.bin"})
    assert response.status_code == 500


def test_successful_save_is_verified_under_memory_lock(server, monkeypatch):
    def save(path):
        assert server.memory_lock._is_owned() if hasattr(server.memory_lock, "_is_owned") else server.memory_lock.locked()
        Path(path).write_bytes(b"new state")
        return b"new state"
    monkeypatch.setattr(server, "env", types.SimpleNamespace(save_state=save))
    response = request(server, "POST", "/save_state", json={"filepath": "state.bin"})
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert Path("state.bin").read_bytes() == b"new state"


def test_game_loop_serializes_queue_selection_and_frame(server, monkeypatch):
    import threading
    lock = threading.RLock()
    monkeypatch.setattr(server, "memory_lock", lock)
    class CheckedQueue(list):
        def pop(self, index):
            assert lock._is_owned(), "Queue selection must be atomic with the frame"
            return super().pop(index)
    monkeypatch.setattr(server, "action_queue", CheckedQueue(["A"]))
    monkeypatch.setattr(server, "running", True)
    monkeypatch.setattr(server, "env", types.SimpleNamespace(get_current_fps=lambda _: 80))
    def step(_):
        assert lock._is_owned()
        server.running = False
    monkeypatch.setattr(server, "step_environment", step)
    server.game_loop()


def test_stream_is_module_relative_and_has_no_remote_font(server):
    response = request(server, "GET", "/stream")
    assert response.status_code == 200
    assert "fonts.googleapis.com" not in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_server_only_binds_loopback(server, monkeypatch):
    runner = MagicMock()
    monkeypatch.setattr(server.uvicorn, "run", runner)
    server.run_fastapi_server(8181)
    assert runner.call_args.kwargs["host"] == "127.0.0.1"


def test_setup_uses_explicit_rom(server, monkeypatch):
    rom = "/user/roms/emerald.gba"
    monkeypatch.setenv("POKEAGENT_ROM", rom)
    monkeypatch.setattr(server.os.path, "exists", lambda path: path == rom)
    emulator = MagicMock(width=2, height=2)
    emulator.get_screenshot.return_value = None
    constructor = MagicMock(return_value=emulator)
    monkeypatch.setattr(server, "EmeraldEmulator", constructor)
    monkeypatch.setattr(server, "AntiCheatTracker", MagicMock())
    assert server.setup_environment(skip_initial_state=True)
    constructor.assert_called_once_with(rom_path=rom)


def prepare_main(server, monkeypatch, state=None):
    monkeypatch.setattr(sys, "argv", ["server.app"] + (["--load-state", state] if state else []))
    monkeypatch.delenv("LOAD_STATE", raising=False)
    monkeypatch.setenv("LOAD_CHECKPOINT_MODE", "false")
    monkeypatch.setattr(server, "setup_environment", lambda **_: True)
    monkeypatch.setattr(server.signal, "signal", lambda *_: None)
    monkeypatch.setattr(server, "init_video_recording", lambda *_: None)
    threads = MagicMock()
    monkeypatch.setattr(server.threading, "Thread", threads)
    monkeypatch.setattr(server, "game_loop", lambda **_: None)
    module = types.ModuleType("utils.get_local_ip")
    module.get_local_ip = MagicMock(side_effect=AssertionError("External UDP probe forbidden"))
    monkeypatch.setitem(sys.modules, "utils.get_local_ip", module)
    return threads, module.get_local_ip


def test_offline_startup_never_probes_external_ip(server, monkeypatch):
    _, probe = prepare_main(server, monkeypatch)
    monkeypatch.setattr(server, "env", MagicMock())
    server.main()
    probe.assert_not_called()


def test_offline_startup_load_error_aborts_without_fresh_fallback(server, monkeypatch):
    threads, _ = prepare_main(server, monkeypatch, "/explicit/start.state")
    emulator = MagicMock()
    emulator.load_state.side_effect = ValueError("bad state")
    monkeypatch.setattr(server, "env", emulator)
    with pytest.raises((RuntimeError, ValueError), match="bad state"):
        server.main()
    threads.assert_not_called()


@pytest.fixture
def emulator(server):
    instance = server.EmeraldEmulator.__new__(server.EmeraldEmulator)
    instance.core = MagicMock()
    instance.memory_reader = None
    instance._current_state_file = None
    return instance


@pytest.mark.parametrize("method", ["save_state", "load_state"])
def test_offline_emulator_missing_core_is_an_error(emulator, method):
    emulator.core = None
    with pytest.raises(RuntimeError, match="initialized"):
        getattr(emulator, method)()


@pytest.mark.parametrize("data", [None, b""])
def test_offline_emulator_rejects_empty_saved_data(emulator, data):
    emulator.core.save_raw_state.return_value = data
    with pytest.raises((RuntimeError, ValueError)):
        emulator.save_state()


@pytest.mark.parametrize("kwargs", [{}, {"state_bytes": b""}, {"path": "missing.state"}])
def test_offline_emulator_rejects_missing_load_data(emulator, kwargs):
    with pytest.raises((RuntimeError, ValueError, OSError)):
        emulator.load_state(**kwargs)


@pytest.mark.parametrize("result", [False, 0, None])
def test_offline_emulator_checks_native_load_result(emulator, result):
    emulator.core.load_raw_state.return_value = result
    with pytest.raises((RuntimeError, ValueError), match="state"):
        emulator.load_state(state_bytes=b"invalid")
    assert emulator._current_state_file is None


@pytest.mark.parametrize("method", ["save_state", "load_state"])
def test_offline_emulator_propagates_core_errors(emulator, method):
    emulator.core.save_raw_state.side_effect = OSError("native failure")
    emulator.core.load_raw_state.side_effect = OSError("native failure")
    with pytest.raises(OSError, match="native failure"):
        if method == "save_state":
            emulator.save_state()
        else:
            emulator.load_state(state_bytes=b"state")


def test_offline_successful_load_invalidates_caches(emulator):
    emulator.core.load_raw_state.return_value = True
    emulator._cached_state = {"old": True}
    emulator._cached_state_time = 100
    emulator._mem_cache = {1: b"old"}
    emulator._cached_dialog_state = True
    emulator.load_state(state_bytes=b"state")
    assert not hasattr(emulator, "_cached_state")
    assert emulator._mem_cache == {}
    assert emulator._cached_dialog_state is False


def test_legacy_emulator_keeps_swallowing_native_errors(emulator, monkeypatch):
    monkeypatch.delenv("POKEAGENT_OFFLINE", raising=False)
    emulator.core.save_raw_state.side_effect = OSError("native failure")
    emulator.core.load_raw_state.side_effect = OSError("native failure")
    assert emulator.save_state() is None
    assert emulator.load_state(state_bytes=b"state") is None


def test_offline_multiprocess_startup_does_not_fall_back_to_fresh(server, monkeypatch):
    monkeypatch.setenv("ROM_PATH", "/legacy/rom.gba")
    monkeypatch.setenv("POKEAGENT_ROM", "/explicit/rom.gba")
    monkeypatch.setenv("LOAD_STATE", "/explicit/resume.state")
    monkeypatch.setattr(server.os.path, "exists", lambda _: True)
    instance = MagicMock()
    instance.load_state.side_effect = ValueError("bad resume")
    constructor = MagicMock(return_value=instance)
    monkeypatch.setattr(server, "EmeraldEmulator", constructor)
    threads = MagicMock()
    monkeypatch.setattr(server.threading, "Thread", threads)
    with pytest.raises(ValueError, match="bad resume"):
        server.init_for_multiprocess()
    constructor.assert_called_once_with(rom_path="/explicit/rom.gba")
    threads.assert_not_called()


@pytest.mark.parametrize("endpoint", ["/save_state", "/load_state"])
def test_offline_state_symlinks_cannot_escape_runtime(server, monkeypatch, tmp_path, endpoint):
    # The target is outside cwd, but remains inside pytest's disposable area.
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    target = tmp_path / "outside.state"
    target.write_bytes(b"outside")
    (runtime / "link.state").symlink_to(target)
    monkeypatch.chdir(runtime)
    monkeypatch.setattr(server, "env", MagicMock())
    assert request(server, "POST", endpoint, json={"filepath": "link.state"}).status_code == 403
