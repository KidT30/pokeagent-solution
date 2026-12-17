"""Check stock Emerald story evidence and the normal milestone update path."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from pokemon_env.emulator import EmeraldEmulator
from pokemon_env.memory_reader import PokemonEmeraldReader


# US Emerald layout from pret symbols, include/global.h, and constants/*.h.
SAVE_BLOCK1_PTR = 0x03005D8C
SAVE_BLOCK1 = 0x02026000  # An intentionally relocated fixture, not a fixed in-game address.
FLAGS = SAVE_BLOCK1 + 0x1270
PETALBURG_GYM_STATE = SAVE_BLOCK1 + 0x139C + 2 * (0x4085 - 0x4000)


class SparseMemory(dict):
    def __getitem__(self, address):
        if isinstance(address, slice):
            return bytes(self.get(i, 0) for i in range(address.start, address.stop))
        return self.get(address, 0)

    def write(self, address, data):
        self.update({address + i: value for i, value in enumerate(data)})

    def flag(self, flag_id):
        address = FLAGS + flag_id // 8
        self[address] = self[address] | 1 << (flag_id % 8)


@pytest.fixture
def story(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    emu = EmeraldEmulator("unused.gba")
    ram = SparseMemory()
    ram.write(0x080000AC, b"BPEE")
    ram.write(SAVE_BLOCK1_PTR, SAVE_BLOCK1.to_bytes(4, "little"))
    core = SimpleNamespace(memory=SimpleNamespace(u8=ram), add_frame_callback=lambda _: None)
    emu.memory_reader = PokemonEmeraldReader(core, emu.milestone_tracker)
    monkeypatch.setattr(emu.memory_reader, "read_memory", lambda address, size: ram[address:address + size])
    return emu, ram


def state(location, *, pos=(4, 5), badges=None):
    return {
        "player": {"location": location, "position": {"x": pos[0], "y": pos[1]}},
        "game": {"badges": badges},
    }


@pytest.mark.parametrize("milestone,location,prior", [
    ("RECEIVED_POKEDEX", "Littleroot Town Professor Birchs Lab", "ROUTE_103"),
    ("TEAM_AQUA_GRUNT_DEFEATED", "Petalburg Woods", "PETALBURG_WOODS"),
    ("DAD_FIRST_MEETING", "Petalburg City Gym", "PETALBURG_CITY"),
    ("GYM_EXPLANATION", "Petalburg City Gym", "DAD_FIRST_MEETING"),
])
def test_location_and_prior_observations_do_not_prove_story_completion(story, milestone, location, prior):
    emu, _ = story
    emu.milestone_tracker.mark_completed(prior)
    emu.check_and_update_milestones(state(location, pos=(26, 23)))
    assert not emu.milestone_tracker.is_completed(milestone)


@pytest.mark.parametrize("milestone,flag_id", [
    ("RECEIVED_POKEDEX", 0x861),         # FLAG_SYS_POKEDEX_GET (Birch's ReceivePokedex script)
    ("TEAM_AQUA_GRUNT_DEFEATED", 0x50A), # TRAINER_FLAGS_START + TRAINER_GRUNT_PETALBURG_WOODS
])
def test_story_flags_are_recognized_from_any_location_without_split_history(story, milestone, flag_id):
    emu, ram = story
    ram.flag(flag_id)
    emu.check_and_update_milestones(state("Route 110"))
    assert emu.milestone_tracker.is_completed(milestone)


def test_dad_story_state_distinguishes_first_meeting_and_explanation(story):
    emu, ram = story
    ram.write(PETALBURG_GYM_STATE, b"\x01\x00")
    emu.check_and_update_milestones(state("Petalburg City"))
    assert emu.milestone_tracker.is_completed("DAD_FIRST_MEETING")
    assert not emu.milestone_tracker.is_completed("GYM_EXPLANATION")

    ram.write(PETALBURG_GYM_STATE, b"\x02\x00")
    emu.check_and_update_milestones(state("Petalburg City Gym"))
    assert emu.milestone_tracker.is_completed("GYM_EXPLANATION")


def test_stone_badge_and_roxanne_flow_with_no_early_milestones(story):
    emu, ram = story
    ram.flag(0x867)  # FLAG_BADGE01_GET, set by RoxanneDefeated.
    emu.check_and_update_milestones(state("Rustboro City Gym"))
    assert emu.memory_reader.read_badges() == ["Stone"]
    assert emu.milestone_tracker.is_completed("STONE_BADGE")
    assert emu.milestone_tracker.is_completed("ROXANNE_DEFEATED")
    assert not emu.milestone_tracker.is_completed("FIRST_GYM_COMPLETE")
    emu.check_and_update_milestones(state("Rustboro City"))
    assert emu.milestone_tracker.is_completed("FIRST_GYM_COMPLETE")


def test_badge_count_and_other_badges_do_not_prove_stone_badge(story):
    emu, ram = story
    ram.flag(0x868)
    emu.check_and_update_milestones(state("Rustboro City", badges=1))
    assert emu.memory_reader.read_badges() == ["Knuckle"]
    assert not emu.milestone_tracker.is_completed("STONE_BADGE")
    assert not emu.milestone_tracker.is_completed("ROXANNE_DEFEATED")


@pytest.mark.parametrize("unsupported", ["ROM", "uninitialized SaveBlock1"])
def test_unreadable_story_evidence_does_not_block_route_observations(story, unsupported):
    emu, ram = story
    ram.flag(0x861)
    ram.flag(0x50A)
    ram.write(PETALBURG_GYM_STATE, b"\x02\x00")
    if unsupported == "ROM":
        ram.write(0x080000AC, b"BPGE")
    else:
        ram.write(SAVE_BLOCK1_PTR, b"\x00" * 4)
    emu.check_and_update_milestones(state("Route 102"))
    assert emu.milestone_tracker.is_completed("ROUTE_102")
    assert not emu.milestone_tracker.is_completed("RECEIVED_POKEDEX")
    assert not emu.milestone_tracker.is_completed("TEAM_AQUA_GRUNT_DEFEATED")
    assert not emu.milestone_tracker.is_completed("GYM_EXPLANATION")


def test_legacy_false_flags_do_not_seed_live_story_completion(story):
    emu, _ = story
    tracker = emu.milestone_tracker
    tracker.mark_completed("OLDALE_TOWN")
    invalid = {
        "RECEIVED_POKEDEX", "TEAM_AQUA_GRUNT_DEFEATED", "DAD_FIRST_MEETING",
        "GYM_EXPLANATION", "STONE_BADGE", "ROXANNE_DEFEATED", "FIRST_GYM_COMPLETE",
    }
    for key in sorted(invalid):
        tracker.mark_completed(key)
    filename = Path(tracker.save_milestones_for_state("legacy.state"))
    original = filename.read_bytes()
    emu._restore_checkpoint_metadata("legacy.state")
    assert invalid.isdisjoint(tracker.milestones)
    assert tracker.is_completed("OLDALE_TOWN")
    assert tracker.latest_milestone == "OLDALE_TOWN"
    assert filename.read_bytes() == original


def test_route104_north_observation_does_not_depend_on_grunt_completion(story):
    emu, _ = story
    emu.milestone_tracker.mark_completed("PETALBURG_WOODS")
    emu.check_and_update_milestones(state("Route 104", pos=(11, 45)))
    assert not emu.milestone_tracker.is_completed("ROUTE_104_NORTH")
    emu.check_and_update_milestones(state("Route 104", pos=(11, 29)))
    assert emu.milestone_tracker.is_completed("ROUTE_104_NORTH")
    assert not emu.milestone_tracker.is_completed("TEAM_AQUA_GRUNT_DEFEATED")
