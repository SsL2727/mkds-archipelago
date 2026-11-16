# test_client.py
#
# Drives client.py's check-detection logic against a fake block of game memory (no
# emulator), replaying the sequences of memory states a real play session produces.
# Added 2026-11-16 with the cup/mission detection rewrite - each scenario here is one of
# the real reported failures (see client.py's _check_cup_result/_check_mission_result/
# _send_checks docstrings).

import asyncio
import unittest
from unittest import mock

from NetUtils import NetworkItem

from .. import client as client_module
from .. import rom_addresses as ra
from ..client import MKDSClient
from ..items import item_table
from ..locations import CUPS, MISSIONS, TRACKS_BY_CUP, location_table

RACE_STATUS = 0x02200000
RACE_CONFIG = 0x02210000
B488 = 0x02050000


class FakeMemory:
    def __init__(self) -> None:
        self.data: dict[int, int] = {}

    def write(self, address: int, value: int, size: int = 4) -> None:
        for i, byte in enumerate(value.to_bytes(size, "little", signed=value < 0)):
            self.data[address + i] = byte

    def write_bytes(self, address: int, raw: bytes) -> None:
        for i, byte in enumerate(raw):
            self.data[address + i] = byte

    def read(self, address: int, size: int) -> bytes:
        return bytes(self.data.get(address + i, 0) for i in range(size))


class FakeContext:
    """Just the parts of BizHawkClientContext that client.py touches."""

    def __init__(self, slot_data: dict) -> None:
        self.bizhawk_ctx = None
        self.slot_data = slot_data
        self.items_received: list = []
        self.locations_checked: set = set()
        self.checked_locations: set = set()
        self.missing_locations: set = {data.code for data in location_table.values()}
        self.server_seed_name = None  # keeps the on-disk record out of unit tests
        self.slot = 1
        self.connected = True
        self.sent: list = []
        self.finished_game = False

    async def send_msgs(self, msgs: list) -> None:
        if not self.connected:
            return  # exactly what CommonContext.send_msgs does with no open socket
        for msg in msgs:
            if msg["cmd"] == "LocationChecks":
                self.sent.extend(msg["locations"])
                self.checked_locations.update(msg["locations"])
                self.missing_locations.difference_update(msg["locations"])
            else:
                self.sent.append(msg)


def names(ctx: FakeContext) -> list:
    by_code = {data.code: name for name, data in location_table.items()}
    return [by_code[code] for code in ctx.sent if isinstance(code, int)]


class ClientTestBase(unittest.TestCase):
    slot_data = {
        "active_cups_in_order": list(CUPS),
        "required_cup_win_count": 2,
        "active_time_trials_in_order": [],
        "required_time_trial_win_count": 0,
        "active_missions_in_order": list(MISSIONS),
        "required_mission_win_count": 0,
        "required_race_tracks": sorted(t for tracks in TRACKS_BY_CUP.values() for t in tracks),
        "character_unlock_order": [],
        "kart_unlock_order": [],
    }

    def setUp(self) -> None:
        self.mem = FakeMemory()
        self.ctx = FakeContext(dict(self.slot_data))
        self.client = MKDSClient()

        async def fake_read(_ctx, reads):
            return [self.mem.read(address, size) for address, size, _domain in reads]

        async def fake_guarded_write(_ctx, writes, _guards):
            for address, values, _domain in writes:
                self.mem.write_bytes(address, bytes(values))
            return True

        patches = [
            mock.patch.object(client_module.bizhawk, "read", fake_read),
            mock.patch.object(client_module.bizhawk, "guarded_write", fake_guarded_write),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

        self.mem.write(ra.RACECONFIGMANAGER_ADDRESS, RACE_CONFIG)
        self.mem.write(ra.GLOBAL_B488_POINTER_ADDRESS, B488)
        self.course_id_by_track = {name: cid for cid, name in ra.CONFIRMED_COURSE_IDS.items()}

    def poll(self, times: int = 1) -> None:
        for _ in range(times):
            asyncio.run(self.client.game_watcher(self.ctx))

    # --- game-state helpers ---------------------------------------------------------
    def set_race(self, mode: int, track: str = "Figure-8 Circuit", cup_idx: int = 0) -> None:
        self.mem.write(ra.GLOBAL_MV_POINTER_ADDRESS, RACE_STATUS)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_INTERNAL_COURSE_ID, self.course_id_by_track[track])
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUP_IDX, cup_idx)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_RACE_MODE, mode)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_PLAYER_DRIVER_ID, 0, 1)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUR_MISSION_LEVEL, 255, 1)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUR_MISSION_STAGE, 255, 1)
        self.set_race_running()

    def set_race_running(self) -> None:
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_RACE_ENDED, 0)
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_DRIVERS_ARRAY, 0)  # player not finished

    def finish_race(self, player_place: int) -> None:
        order = [1, 2, 3, 4, 5, 6, 7]
        order.insert(player_place - 1, 0)
        self.mem.write_bytes(RACE_STATUS + ra.RACESTATUS_OFFSET_PLACE_DRIVER_IDS, bytes(order))
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_RACE_ENDED, 1)

    def race_cup(self, cup_idx: int, mode: int = ra.RACE_MODE_GRAND_PRIX, tracks=None) -> None:
        for track in tracks or TRACKS_BY_CUP[CUPS[cup_idx]]:
            self.set_race(mode, track, cup_idx)
            self.poll(2)
            self.finish_race(1)
            self.poll(2)

    def write_gp_result(self, cup_idx: int, rank: int, time_seed: int = 1) -> None:
        """What the game's Grand-Prix-finished handler writes into StructB488."""
        self.mem.write(B488 + ra.B488_OFFSET_PLAYER_GLOBAL_RANK, rank)
        self.mem.write(B488 + ra.B488_OFFSET_CUP_IDX, cup_idx)
        self.mem.write(B488 + ra.B488_OFFSET_PLAYER_CHARACTER_ID, 0)
        self.mem.write(B488 + ra.B488_OFFSET_PLAYER_KART_ID, 0)
        for i in range(4):
            self.mem.write(B488 + ra.B488_OFFSET_TIMES + 4 * i, 0x00010000 * (i + 1) + time_seed)
        self.mem.write(B488 + ra.B488_OFFSET_PLAYER_TOTAL_RANKPOINTS, 40 - rank, 2)

    def set_mission(self, level: int, stage: int) -> None:
        self.set_race(ra.RACE_MODE_MISSION_RUN)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUR_MISSION_LEVEL, level, 1)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUR_MISSION_STAGE, stage, 1)

    def end_mission(self, cleared: bool) -> None:
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_MISSION_RESULT, 0 if cleared else 4)
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_DRIVERS_ARRAY, 1 if cleared else 3)


class TestCupDetection(ClientTestBase):
    def test_mushroom_cup_gold_sends_all_three(self) -> None:
        self.poll()
        self.race_cup(0)
        self.write_gp_result(cup_idx=0, rank=0)
        self.poll()
        sent = names(self.ctx)
        for suffix in ("Bronze", "Silver", "Win"):
            self.assertIn(f"Mushroom Cup - {suffix}", sent)
        self.assertEqual(sum(1 for name in sent if name.startswith("Mushroom Cup")), 3)

    def test_mushroom_cup_after_another_cup(self) -> None:
        """The reported failure: by the time Mushroom Cup is played, an earlier ceremony
        has left the old trophy-screen pointer dangling over zeroed memory."""
        self.mem.write(ra.GLOBAL_M_POINTER_ADDRESS, 0x02300000)  # stale; target reads all zero
        self.poll()
        self.race_cup(1)
        self.write_gp_result(cup_idx=1, rank=2, time_seed=1)
        self.poll(3)
        self.race_cup(0)
        self.poll(5)  # ceremony not reached yet - nothing may be sent for the cup itself
        self.assertNotIn("Mushroom Cup - Win", names(self.ctx))
        self.write_gp_result(cup_idx=0, rank=0, time_seed=2)
        self.poll()
        sent = names(self.ctx)
        self.assertIn("Flower Cup - Bronze", sent)
        self.assertNotIn("Flower Cup - Silver", sent)
        self.assertIn("Mushroom Cup - Win", sent)

    def test_same_cup_same_placement_twice(self) -> None:
        self.ctx.slot_data["character_unlock_order"] = ["Luigi", "Mario"]
        self.poll()
        self.race_cup(0)
        self.write_gp_result(cup_idx=0, rank=0, time_seed=1)  # as Mario, not yet received
        self.poll()
        self.assertNotIn("Mushroom Cup - Win", names(self.ctx))
        self.ctx.items_received.append(NetworkItem(item_table["Mario"].code, 0, 0, 0))
        self.race_cup(0)
        self.write_gp_result(cup_idx=0, rank=0, time_seed=2)
        self.poll()
        self.assertIn("Mushroom Cup - Win", names(self.ctx))

    def test_fourth_place_sends_nothing_and_ends_attempt(self) -> None:
        self.poll()
        self.race_cup(0)
        self.write_gp_result(cup_idx=0, rank=3)
        self.poll()
        self.assertFalse([name for name in names(self.ctx) if name.startswith("Mushroom Cup")])
        self.assertEqual(self.ctx.mkds_current_cup_tracks, set())

    def test_result_without_the_four_races_is_ignored(self) -> None:
        self.poll()
        self.race_cup(0, tracks=TRACKS_BY_CUP["Mushroom Cup"][:2])
        self.write_gp_result(cup_idx=0, rank=0)
        self.poll(3)
        self.assertNotIn("Mushroom Cup - Win", names(self.ctx))

    def test_result_from_before_the_client_started_is_only_a_baseline(self) -> None:
        self.write_gp_result(cup_idx=0, rank=0)
        self.poll(3)
        self.assertEqual(names(self.ctx), [])

    def test_console_reset_is_not_a_mushroom_cup_win(self) -> None:
        self.poll()
        self.race_cup(1)
        self.write_gp_result(cup_idx=1, rank=0)
        self.poll()
        self.race_cup(0)
        self.mem.write_bytes(B488, bytes(0x130))  # reboot re-zeroes the struct: cup 0, rank 0
        self.poll(3)
        self.assertNotIn("Mushroom Cup - Win", names(self.ctx))

    def test_vs_races_do_not_count(self) -> None:
        self.poll()
        self.race_cup(0, mode=ra.RACE_MODE_VS)
        self.assertEqual(names(self.ctx), [])
        self.assertEqual(self.ctx.mkds_current_cup_tracks, set())

    def test_goal_after_required_cup_wins(self) -> None:
        self.poll()
        for seed, cup_idx in enumerate((0, 5), start=1):
            self.race_cup(cup_idx)
            self.write_gp_result(cup_idx=cup_idx, rank=0, time_seed=seed)
            self.poll()
        self.assertTrue(self.ctx.finished_game)


class TestMissionDetection(ClientTestBase):
    L3M5 = "Level 3 Mission 5 - Drive through numbered gates in order - Clear"

    def test_clear_sends_once(self) -> None:
        self.set_mission(3, 5)
        self.poll(2)
        self.end_mission(cleared=True)
        self.poll(6)
        self.assertEqual(names(self.ctx), [self.L3M5])

    def test_fast_clear_is_not_dropped(self) -> None:
        """Cleared a few polls after loading, results screen left almost immediately."""
        self.set_mission(3, 5)
        self.poll(1)
        self.end_mission(cleared=True)
        self.poll(2)
        self.mem.write(ra.GLOBAL_MV_POINTER_ADDRESS, 0)
        self.poll(2)
        self.assertEqual(names(self.ctx), [self.L3M5])

    def test_clear_without_the_win_delay_counter(self) -> None:
        """The old signal (mission_win_delay_counter) stays 0 - the game still counts it."""
        self.set_mission(3, 5)
        self.poll(2)
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER, 0, 2)
        self.end_mission(cleared=True)
        self.poll(3)
        self.assertEqual(names(self.ctx), [self.L3M5])

    def test_failure_sends_nothing(self) -> None:
        self.set_mission(3, 5)
        self.poll(2)
        self.end_mission(cleared=False)
        self.poll(5)
        self.assertEqual(names(self.ctx), [])

    def test_stale_clear_is_not_credited_to_the_next_mission(self) -> None:
        self.set_mission(3, 5)
        self.poll(2)
        self.end_mission(cleared=True)
        self.poll(3)
        # Next mission selected; RaceStatus still holds the previous attempt's end state
        # (and a stale non-zero win-delay counter) until the new one is initialised.
        self.mem.write(RACE_STATUS + ra.RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER, 121, 2)
        self.mem.write(RACE_CONFIG + ra.RACECONFIG_OFFSET_CUR_MISSION_STAGE, 6, 1)
        self.poll(30)
        self.assertEqual(names(self.ctx), [self.L3M5])
        self.set_race_running()
        self.poll(2)
        self.end_mission(cleared=True)
        self.poll(3)
        self.assertEqual(len(names(self.ctx)), 2)

    def test_fail_then_retry_and_clear(self) -> None:
        self.set_mission(3, 5)
        self.poll(2)
        self.end_mission(cleared=False)
        self.poll(3)
        self.set_race_running()
        self.poll(2)
        self.end_mission(cleared=True)
        self.poll(3)
        self.assertEqual(names(self.ctx), [self.L3M5])


class TestDelivery(ClientTestBase):
    def test_check_detected_while_disconnected_is_delivered_later(self) -> None:
        self.set_mission(1, 1)
        self.poll(2)
        self.ctx.connected = False
        self.end_mission(cleared=True)
        self.poll(3)
        self.assertEqual(names(self.ctx), [])
        code = location_table[f"{MISSIONS[0]} - Clear"].code
        self.assertIn(code, self.ctx.locations_checked)  # CommonClient re-sends this set on connect
        self.ctx.connected = True
        self.poll(12)
        self.assertEqual(names(self.ctx), [f"{MISSIONS[0]} - Clear"])
