"""Checkpoint regressions; native smoke test opts in via POKEAGENT_TEST_ROM."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

from pokemon_env.emulator import EmeraldEmulator
from pokemon_env.memory_reader import PokemonEmeraldReader


class RawStateCore:
    memory = None

    def add_frame_callback(self, callback):
        pass

    def save_raw_state(self):
        return b"raw state bytes"

    def load_raw_state(self, data):
        return data == self.save_raw_state()

    def run_frame(self):
        pass


@pytest.fixture
def make_emulator(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("POKEAGENT_OFFLINE", "1")

    def make():
        emu = EmeraldEmulator("unused.gba")
        emu.core = RawStateCore()
        emu.memory_reader = PokemonEmeraldReader(emu.core, emu.milestone_tracker)
        emu.memory_reader._map_buffer_addr = 0x02001000
        return emu

    return make


def test_normal_checkpoint_has_sidecars_before_map_discovery(make_emulator):
    emu = make_emulator()
    emu.save_state("checkpoint.state")
    assert json.loads(Path("checkpoint_map_stitcher.json").read_text()) == {
        "map_areas": {}, "location_connections": {},
    }
    assert json.loads(Path("checkpoint_milestones.json").read_text())["milestones"] == {}


def observe_area(emu, number, name):
    # A controlled observation through the real stitcher, not a played route.
    emu.memory_reader._map_stitcher.update_map_area(
        0, number, name, [[(1, 0)]], (4, 5), timestamp=1,
    )


def test_rewind_replaces_runtime_map_and_milestones(make_emulator):
    emu = make_emulator()
    emu.save_state("opening.state")
    observe_area(emu, 9, "Littleroot Town")
    emu.milestone_tracker.mark_completed("LITTLEROOT_TOWN")
    emu.save_state("checkpoint.state")
    observe_area(emu, 10, "Oldale Town")
    emu.milestone_tracker.mark_completed("OLDALE_TOWN")
    emu.memory_reader._map_stitcher.save_to_file()

    emu.load_state("checkpoint.state")
    assert set(emu.memory_reader._map_stitcher.map_areas) == {9}
    assert set(emu.milestone_tracker.milestones) == {"LITTLEROOT_TOWN"}

    emu.load_state("opening.state")
    assert emu.memory_reader._map_stitcher.map_areas == {}
    assert emu.milestone_tracker.milestones == {}
    assert emu.milestone_tracker.get_latest_milestone_info() == ("NONE", "00:00:00", "00:00:00")


def test_generation_sidecars_restore_into_new_emulator(make_emulator):
    emu = make_emulator()
    emu.save_state("opening.state")
    observe_area(emu, 9, "Littleroot Town")
    observe_area(emu, 10, "Oldale Town")
    emu.milestone_tracker.mark_completed("LITTLEROOT_TOWN")
    emu.save_state("checkpoint.state")
    cache = Path(".pokeagent_cache/map_stitcher_data.json")
    cache.unlink(missing_ok=True)
    Path(".pokeagent_cache/milestones_progress.json").unlink()

    resumed = make_emulator()
    resumed.load_state("checkpoint.state")
    assert set(resumed.memory_reader._map_stitcher.map_areas) == {9, 10}
    assert resumed.milestone_tracker.is_completed("LITTLEROOT_TOWN")
    assert json.loads(cache.read_text()) == json.loads(Path("checkpoint_map_stitcher.json").read_text())
    resumed.save_state("resaved.state")
    assert json.loads(Path("resaved_map_stitcher.json").read_text()) == json.loads(cache.read_text())


def test_restored_map_accepts_new_observations_without_house_split(make_emulator, monkeypatch):
    emu = make_emulator()
    emu.save_state("opening.state")
    observe_area(emu, 9, "Littleroot Town")
    emu.save_state("checkpoint.state")

    resumed = make_emulator()
    resumed.load_state("checkpoint.state")
    reader = resumed.memory_reader
    monkeypatch.setattr(reader, "_read_u8", lambda address: 10 if address == reader.addresses.MAP_NUMBER else 0)
    monkeypatch.setattr(reader, "read_coordinates", lambda: (4, 5))
    reader._update_map_stitcher([[(1, 0)]], {"player": {"location": "Oldale Town"}})
    assert set(reader._map_stitcher.map_areas) == {9, 10}


def test_legacy_raw_state_does_not_inherit_missing_metadata(make_emulator):
    emu = make_emulator()
    Path("legacy.state").write_bytes(emu.save_state())
    emu.save_state("checkpoint.state")
    observe_area(emu, 10, "Oldale Town")
    emu.memory_reader._map_stitcher.save_to_file()
    emu.milestone_tracker.mark_completed("OLDALE_TOWN")

    emu.load_state("legacy.state")
    assert emu.milestone_tracker.milestones == {}
    assert emu.milestone_tracker.latest_milestone is None
    assert emu.memory_reader._map_stitcher.map_areas == {}
    assert emu.memory_reader._map_stitcher.last_map_id is None
    cache = Path(".pokeagent_cache")
    assert json.loads((cache / "milestones_progress.json").read_text())["milestones"] == {}
    assert json.loads((cache / "map_stitcher_data.json").read_text())["map_areas"] == {}
    assert not list(Path.cwd().glob("legacy_*.json"))


@pytest.mark.parametrize("sidecar", ["map_stitcher", "milestones"])
def test_checkpoint_raises_on_sidecar_write_error(make_emulator, sidecar):
    emu = make_emulator()
    Path(f"checkpoint_{sidecar}.json").mkdir()
    with pytest.raises(OSError):
        emu.save_state("checkpoint.state")
    assert not Path("checkpoint.state").exists()


def test_native_emerald_checkpoint_round_trip(tmp_path):
    rom_path = os.environ.get("POKEAGENT_TEST_ROM", "")
    if not rom_path:
        pytest.skip("set POKEAGENT_TEST_ROM to an English Emerald rev 0 ROM")
    # Native mGBA state is process-global. Do not mix it with the unit tests'
    # module substitutes or previous native callbacks, and bound a hung frame.
    subprocess.run(
        [sys.executable, "-m", "tests.test_native_checkpoint_lineage",
         str(Path(rom_path).resolve()), str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1], check=True, timeout=30,
    )


def native_emerald_checkpoint_round_trip(rom_path, tmp_path):
    rom = tmp_path / "test.gba"
    shutil.copyfile(rom_path, rom)
    os.chdir(tmp_path)
    os.environ["POKEAGENT_OFFLINE"] = "1"
    tempfile.tempdir = str(tmp_path)

    # Check opcodes in the actual ROM at addresses from pret/pokeemerald's
    # symbols/pokeemerald.sym, independently of the Python flag decoder.
    rom_bytes = rom.read_bytes()
    assert b"\x29\x61\x08" in rom_bytes[0x1FA3AC:0x1FA3C0]  # ReceivePokedex: setflag 0x861
    assert b"\x5c\x03\x0a\x00" in rom_bytes[0x22DFD7:0x22E065]  # trainerbattle_no_intro #10
    assert b"\x16\x85\x40\x02\x00" in rom_bytes[0x2049A4:0x204A00]  # ReturnFromWallyTutorial
    assert b"\x29\x67\x08" in rom_bytes[0x212F66:0x212F90]  # RoxanneDefeated: setflag 0x867

    emu = EmeraldEmulator(str(rom))
    emu.initialize()
    assert emu.core is not None
    for _ in range(600):
        emu.core.run_frame()
    screenshot = emu.get_screenshot()
    assert screenshot is not None and screenshot.size == (240, 160)
    assert emu.save_state("opening.state")
    observe_area(emu, 9, "Littleroot Town")
    emu.milestone_tracker.mark_completed("LITTLEROOT_TOWN")
    emu.save_state("checkpoint.state")

    resumed = EmeraldEmulator(str(rom))
    resumed.initialize()
    reader = resumed.memory_reader
    assert reader is not None
    resumed.load_state("checkpoint.state")
    assert reader._map_stitcher is not None
    assert set(reader._map_stitcher.map_areas) == {9}
    assert resumed.milestone_tracker.is_completed("LITTLEROOT_TOWN")
    resumed.load_state("opening.state")
    assert reader._map_stitcher.map_areas == {}
    assert resumed.milestone_tracker.milestones == {}

    # Exercise native RAM reads with controlled evidence; this is not gameplay.
    core = resumed.core
    assert core is not None
    save_block = core.memory.u32[0x03005D8C]
    assert 0x02000000 <= save_block < 0x02040000
    assert reader.read_story_evidence() == set()
    for flag in (0x861, 0x50A, 0x867):
        address = save_block + 0x1270 + flag // 8
        core.memory.u8[address] |= 1 << (flag % 8)
    core.memory.u16[save_block + 0x139C + 2 * 0x85] = 2
    reader._invalidate_mem_cache()
    assert reader.read_badges() == ["Stone"]
    resumed.check_and_update_milestones({"player": {"location": "Rustboro City"}})
    assert {
        "RECEIVED_POKEDEX", "TEAM_AQUA_GRUNT_DEFEATED", "DAD_FIRST_MEETING",
        "GYM_EXPLANATION", "STONE_BADGE", "ROXANNE_DEFEATED", "FIRST_GYM_COMPLETE",
    }.issubset(resumed.milestone_tracker.milestones)


if __name__ == "__main__":
    native_emerald_checkpoint_round_trip(sys.argv[1], Path(sys.argv[2]))
