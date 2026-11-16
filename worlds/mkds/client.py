# client.py
#
# BizHawk client integration. Structure follows worlds/_bizhawk's documented pattern
# (see reference/Archipelago/worlds/_bizhawk/README.md).
#
# READ THIS FIRST (2026-11-16, world_version 0.28.0): the history below this paragraph
# describes cup detection via StructM/g_GlobalM and mission detection via
# mission_win_delay_counter. BOTH were replaced - _check_cup_result now reads the game's
# own finished-Grand-Prix record (StructB488) and _check_mission_result uses the game's
# own "mission beaten" test; see those two methods' docstrings and rom_addresses.py.
# Every check is now sent through _send_checks (survives a server disconnect), and
# _check_race_result only counts Grand Prix races. The older notes are kept for the
# reasoning behind the parts that did not change.
#
# DESIGN CHANGE (2026-08-05): an extensive ASM-patch investigation to suppress vanilla's
# always-available baseline content (8 starter characters, base karts, 4 free cups - none
# of which any save flag gates) failed to find a patch point - see NOTES_ARCHIVE.md for
# the full investigation. Rather than continue chasing that, the game is now forced FULLY
# unlocked (_apply_received_items writes UNLOCK_MASK_EVERYTHING unconditionally, once -
# nothing left to incrementally restrict at the game level), and enforcement moved
# entirely to the check-sending side: every check now additionally requires that the
# character AND kart actually used for the run were legitimately received as items
# (_is_run_legitimate), not just that the cup/track/mission itself is goal-required. This
# trades "physically impossible to cheat" for "no incentive to cheat" - content is still
# technically selectable without earning it, but doing so no longer earns a check.
# Characters and Karts (both Useful, not Progression - see items.py) have NO presence in
# rules.py's access rules at all; both are "one free by name per seed, everything else
# needs its own item," enforced entirely here in _is_run_legitimate - see that method's
# own docstring, including a real fill-deadlock bug found and fixed getting to this
# design (items.py's Karts section has the full account).
#
# Race-win/mission-win/cup-win DETECTION mechanisms themselves are unchanged and remain
# solid (RACECONFIGMANAGER_ADDRESS, GLOBAL_MV_POINTER_ADDRESS, StructTrophyResult - see
# rom_addresses.py for the verification history of each). This file's changes are: (1)
# the unlock-write rewrite above, (2) a validity gate added in front of every existing
# send, (3) a new _check_time_trial_result for Staff Ghost Beaten detection - CONFIRMED
# LIVE end-to-end 2026-08-06 (a real Time Trial finish sent its check). Mission Mode
# detection (_check_mission_result) was believed CONFIRMED LIVE as of 2026-08-06, after
# two real bugs found via a live memory probe (see that method's docstring): the win
# signal itself was a per-driver flag too transient to poll, and cur_mission_level/stage
# turned out to be 1-indexed in-game, not 0-indexed as first assumed. That confirmation
# turned out to be incomplete - a THIRD bug (missions sending their check immediately on
# start, not on completion) was still present as of 2026-08-07, reproducing on every
# mission - see _check_mission_result's own docstring for the current, still-unconfirmed
# theory and the defensive tightening + debug logging added to help diagnose it further.
#
# A separate real bug also fixed 2026-08-07: _is_run_legitimate's character/kart read
# used a hardcoded rom_addresses.PLAYER_DRIVER_ID=0 constant that turned out to be wrong
# for at least some races (false-negative legitimacy failures reported across multiple
# cups despite the player having actually received the items shown) - see
# _read_player_driver_id's docstring for the fix (read RaceConfig.player_driver_id LIVE
# instead of trusting the constant). A second, bigger contributor to that same symptom
# was found right after: validate_rom's items_handling was 0b001 ("other worlds" only),
# silently missing every self-found Character/Kart item - see validate_rom's own comment.
#
# FOUR MORE real bugs found and fixed the same day (2026-08-07), all from direct live
# playtesting after the above shipped:
# (1) _check_cup_result identified the WRONG cup after winning Lightning Cup (and
#     separately, Banana Cup) - both misidentified as Mushroom Cup. TROPHYRESULT_OFFSET_
#     CUP_IDX had only ever been confirmed against Mushroom Cup itself (idx 0), which
#     can't distinguish "reads correctly" from "always reads 0" - it was the latter. Now
#     reads cup_idx from RaceConfig instead - see that method's own THIRD bug section.
# (2) _check_mission_result could still send a check immediately on entering a mission,
#     specifically when going straight from one mission into another without leaving
#     Mission Mode, or retrying after a fail - see that method's FOURTH bug section.
# (3) _check_time_trial_result had no way to tell a Mission Mode race-end (on a track
#     that reuses a real course layout) from a genuine Time Trial finish, so completing
#     a mission set on a real track could send that track's "Staff Ghost Beaten" too -
#     see that method's own real-bug section.
# (4) _check_goal_complete relied on ctx.checked_locations directly, and a report of
#     another player's goal completion immediately goaling this player's own game (never
#     having played the needed cup) suggests that trust may not always be warranted -
#     see that method's own real-bug section for the defense-in-depth fix.
#
# TWO NEW VALIDATION LAYERS ADDED 2026-08-09, per user direction, tightening the same
# check-sending gate described at the top of this file (still "no incentive to cheat",
# not "physically impossible" - see that paragraph's own framing):
# (1) _check_time_trial_result now ALSO requires a POSITIVE "the game is actually in
#     Time Trial mode" signal, on top of its existing by-elimination detection (not a
#     mission, not a real Grand-Prix-shaped placement, <=1 driver finished). That
#     elimination logic has a known hole: MKDS's VS mode allows a CPU count of 0, and a
#     solo 0-CPU VS race produces the exact same signature (race_ended, no real 8-driver
#     placement, one driver finished) without the player ever entering Time Trial mode.
#     Uses RaceConfig.race_mode (RACECONFIG_OFFSET_RACE_MODE, u32, offset 0x8 -
#     struct-confirmed via mkds-re, same as every other RACECONFIG_OFFSET_* here)
#     compared against RACE_MODE_TIME_TRIAL - see rom_addresses.py's own comment on that
#     constant for how its value (1, RaceMode_TimeAttack) was resolved directly from
#     mkds-re's generated headers, corroborated by direct structural adjacency to two
#     already-live-confirmed fields in the same struct.
# (2) _check_cup_result now additionally requires that the 4 races immediately preceding
#     the cup ceremony were actually the specific 4 tracks belonging to that cup, cross-
#     checked against locations.TRACKS_BY_CUP[cup_name] and a new rolling
#     ctx.mkds_recent_race_tracks history that _check_race_result now maintains on every
#     genuine race finish. Directly motivated by the THIRD bug above
#     (TROPHYRESULT_OFFSET_CUP_IDX always reading 0 despite looking "confirmed" against
#     one cup) - RACECONFIG_OFFSET_CUP_IDX, its replacement, has itself only really been
#     confirmed by one similar user report, so this adds a second, independently-
#     detected signal the ceremony's own cup_idx read can be cross-checked against.
#     (First implemented against a hand-maintained local copy of this cup/track grouping,
#     cross-checked line-by-line against rom_addresses.CONFIRMED_COURSE_IDS/
#     STAFF_GHOST_TIMES - confirmed byte-for-byte identical to locations.TRACKS_BY_CUP,
#     which already existed and is the real source of truth, so imports that directly
#     instead of keeping a second hand-maintained copy that could drift.)
#
# 2026-08-11, per direct user direction, three more changes:
# (1) All slot_data reads of required_cups_in_order/required_time_trials_in_order/
#     required_missions_in_order renamed to active_cups_in_order/active_time_trials_in_
#     order/active_missions_in_order, and every check-sending gate (_check_cup_result/
#     _check_mission_result/_check_time_trial_result) now checks membership in that
#     ACTIVE list rather than a goal-required one - see rules.py's module docstring for
#     the full active/required split this answers ("modes can be on and randomized
#     without counting towards the goal"). _check_goal_complete reworked to match: gates
#     each category's leg on its own required_*_win_count being > 0, not on the active
#     list being non-empty (the two are no longer the same thing).
# (2) REAL BUG FIXED in _check_race_result: a regression from the 2026-08-09 track-
#     history validation ("After clearing mushroom cup, no checks sent") - see that
#     method's own bug section.
# (3) SIXTH REAL BUG FIXED in _check_mission_result: boss missions (Level N Mission 9,
#     all seven) still sending their check on entry rather than on clear - see that
#     method's own bug section.
# (4) SEVENTH REAL BUG FIXED in _check_goal_complete/_record_own_check: goal-completion
#     tracking now persists to a small local file (Utils.cache_path) instead of ever
#     reseeding from ctx.checked_locations, closing a real gap that let another
#     player's /collect (or auto-collect-on-goal) mark THIS player's own locations
#     checked without them ever being played - see _check_goal_complete's own bug
#     section for the full mechanism.
#
# SAME DAY, per a direct user debug report against the 0.20.0 build above, two more
# fixes:
# (5) SEVENTH REAL BUG FIXED (within _check_mission_result's own numbering) in
#     _check_mission_result: the zero-confirm mechanism the SIXTH fix still relied on
#     turned out to be unable to ever confirm for at least some boss missions (a real
#     completion showed zero_confirmed=False after 67 polls) - replaced with a
#     sustained-won-streak requirement instead of layering another condition on top of
#     a precondition that structurally couldn't be satisfied. See that method's own bug
#     section.
# (6) BACKWARD-COMPAT SHIM added (_get_active_list): a seed generated with an apworld
#     from before this same day's active/required split has required_cups_in_order/
#     required_time_trials_in_order/required_missions_in_order in its slot_data, not
#     the new active_cups_in_order/etc. this file now reads everywhere - every read of
#     an active-category list now falls back to the old key name if the new one is
#     absent, so a client running today's code still works correctly against an
#     already-generated older seed (confirmed necessary via a real debug report showing
#     active_cups=[] despite the player's own YAML setting randomize_cups: true and
#     having just won a cup live) - see that method's own docstring for why the
#     fallback is semantically exact, not an approximation.
#
# 2026-08-12, per direct user report + request, two more changes:
# (1) REAL BUG FIXED in _check_race_result: mkds_race_last_processed_key (the fix for
#     races 2-4 of a cup being skipped) never cleared once set, so retrying the same
#     track within one cup attempt (same race pointer, same course_id) would be
#     silently skipped on the second finish - see that method's own bug section.
# (2) _check_cup_result reverted from Gold-only back to cumulative Bronze/Silver/Gold
#     checks, per direct user request ("I also want to implement the checks for
#     finishing 2nd, and 3rd in a cup") - see that method's own bug section for why the
#     original Gold-only workaround is very likely no longer necessary, now that every
#     other bug found since it shipped is already fixed.
#
# SAME DAY, per a direct follow-up report that cup checks were STILL not sending after
# the above: (3) FOURTH REAL BUG FIXED in _check_cup_result - the entire cup_idx/player_
# rank detection was reading from GLOBAL_TROPHY_RESULT_POINTER_ADDRESS, which turns out
# to have NEVER been a real mkds-re symbol (found by checking mkds-re directly, per
# direct user direction - see that method's own bug section for the full account).
# Replaced with StructM (g_GlobalM, EU 0x02174E20) - a genuinely confirmed extern symbol
# whose fields include cup_idx/gp_rank/player_global_rank directly. Not yet live-
# verified.
#
# SAME DAY, per a direct follow-up report ("cup result confirmed stable" debug lines now
# showing correct data, but still no check for a Bronze finish, and none at all for a
# Gold win): (4) FIFTH REAL BUG FIXED in _check_cup_result - mkds_cup_last_processed_
# result was committed BEFORE the send was guaranteed to succeed, so any exception in
# between (a transient bizhawk.RequestFailedError) could permanently strand a cup result
# behind the dedup commit. Wrapped in a try/except that resets the commit and logs the
# exception on failure - see that method's own bug section.
#
# SAME DAY, per a direct report with a debug log showing Wario Stadium evicted from
# Special Cup's track-history window by a duplicate Peach Gardens (a mid-cup retry): (5)
# SIXTH REAL BUG FIXED in _check_race_result - the fixed-size deque(maxlen=4) "last 4
# races" window could never tolerate a retry of any of the 4 tracks. Replaced with a set
# of DISTINCT tracks raced since cup_idx last changed - see that method's own bug section.
#
# SAME DAY, per two more direct reports against the above: (6) SEVENTH REAL BUG FIXED in
# _check_race_result - "GCN Luigi Circuit sent its 3 checks before the race started":
# RaceStatus's race_ended/place_driver_ids don't necessarily reset at the same instant
# RaceConfig's course_id updates to the next track, so a poll could catch a stale
# race_ended=True (leftover from the JUST-FINISHED race) together with the NEXT track's
# already-updated course_id, sending checks for a race that hadn't started. Fixed with a
# "seen in progress" gate requiring the (race_status_ptr, course_id) key to have actually
# been observed in a not-yet-ended state before its own race_ended=True is trusted - see
# that method's own bug section. (7) EIGHTH REAL BUG FIXED in _check_cup_result -
# "Mushroom Cup still doesn't send checks for completion, the individual tracks do" (and,
# per direct follow-up, "Mushroom cup in particular has been broken for many versions"):
# a garbage/uninitialized StructM read is indistinguishable from a genuine (cup_idx=0,
# player_rank=0) reading - Mushroom Cup, 1st place - the same "reads as zero" trap that
# has fooled two earlier trophy-detection mechanisms in this file. If such a reading ever
# got "confirmed stable" before the player's real first Mushroom Cup Gold finish, it
# permanently consumed that exact dedup slot. Fixed by requiring cup_idx to match
# ctx.mkds_current_cup_idx (a cup _check_race_result has actually seen real races for)
# BEFORE a StructM reading is allowed to enter the debounce pipeline at all - see that
# method's own bug section.

import json
import logging
from collections import Counter
from pathlib import Path
from typing import Optional, TYPE_CHECKING

import Utils
import worlds._bizhawk as bizhawk
from worlds._bizhawk.client import BizHawkClient
from NetUtils import ClientStatus

from . import rom_addresses
from .items import item_table
from .locations import location_table, MISSION_OBJECTIVES_BY_LEVEL, CUPS, TRACKS_BY_CUP

if TYPE_CHECKING:
    from worlds._bizhawk.context import BizHawkClientContext

logger = logging.getLogger("Client")


class MKDSClient(BizHawkClient):
    game = "Mario Kart DS"
    system = "NDS"
    patch_suffix = ".apmkds"  # TODO: not a real patch format yet - no ROM patch exists,
    # this client currently only intends to read/write live RAM. Revisit once/if a ROM
    # patch turns out to be necessary (see NOTES.md's "read/write native struct vs. ship
    # a custom patch" open question).

    async def validate_rom(self, ctx: "BizHawkClientContext") -> bool:
        try:
            # NDS cartridge header layout confirmed via GBATEK (problemkaputt.de/gbatek-ds-
            # cartridge-header.htm), 2026-08-04: gamecode is 4 bytes at offset 0x00C,
            # uppercase ASCII. Must be read from rom_addresses.ROM_DOMAIN ("ROM"), NOT
            # rom_addresses.DOMAIN ("ARM9 System Bus") - confirmed live that the header
            # does not reliably appear at a fixed low address on the System Bus domain
            # (Instruction TCM remapping can shadow it), while the ROM domain gives it
            # directly and reliably. "AMCP" is Mario Kart DS (EU, En/Fr/De/Es/It) - this
            # project switched its primary target from USA to EU, 2026-08-04, since
            # mkds-re's decompile directly provides verified EU addresses for structures
            # (RaceConfigManager especially) that were only reachable via unreliable
            # empirical guessing for USA. Exact match required, not just a prefix, since
            # even same-alphabet regional variants (e.g. USA "AMCE") have shifted static
            # data layouts that would silently misbehave if wrongly accepted.
            game_code = (await bizhawk.read(
                ctx.bizhawk_ctx, [(0x0C, 4, rom_addresses.ROM_DOMAIN)]
            ))[0].decode("ascii", errors="replace")
            if game_code != "AMCP":
                return False
        except bizhawk.RequestFailedError:
            return False

        ctx.game = self.game
        # REAL BUG FIXED 2026-08-07, per direct user report (is_run_legitimate=False
        # despite confirming both the character AND kart were actually received/unlocked,
        # driver-slot reading now separately confirmed correct via debug output): 0b001
        # only means "receive items sent from OTHER worlds" (see docs/network
        # protocol.md's items_handling table) - it does NOT include items placed within
        # THIS player's own MKDS world, which requires 0b010 as well. Every
        # Character/Kart item _is_run_legitimate checks for could be placed at ANY
        # reachable location, including this player's own (ordinary Fill placement,
        # nothing keeps a Character/Kart item out of its own world) - with only 0b001,
        # ctx.items_received silently never included any self-found copy, so
        # _is_run_legitimate's received_counts lookup would incorrectly read 0 and fail
        # legitimacy for a genuinely-received item. In a single-player game specifically,
        # ALL items are "from your own world", so 0b001 alone would receive nothing at
        # all beyond the free bootstrap entries - matching the reported "which is
        # broadly wrong across many cups/karts" symptom exactly. Now 0b111 (also adds
        # 0b100, starting inventory), matching the "receive everything" pattern already
        # used elsewhere in this codebase (see CommonClient.py's own SNIClient defaults).
        ctx.items_handling = 0b111
        ctx.want_slot_data = True

        # Force a fresh ctx.mkds_goal_confirmed_locations baseline on every (re)connect -
        # see _check_goal_complete's docstring. validate_rom runs before the server
        # handshake populates ctx.seed_name/ctx.slot (needed to locate this seed's local
        # persistence file - see _load_confirmed_locations), so this can't reseed it
        # directly here; deleting the attribute makes _record_own_check/_check_goal_
        # complete's own lazy "if not hasattr" seed logic reseed from disk the next time
        # either runs post-handshake, instead of reusing a stale set left over from a
        # previous connection this same process.
        if hasattr(ctx, "mkds_goal_confirmed_locations"):
            del ctx.mkds_goal_confirmed_locations

        return True

    async def game_watcher(self, ctx: "BizHawkClientContext") -> None:
        try:
            await self._apply_received_items(ctx)
            # Cup BEFORE race, deliberately: the game records a finished Grand Prix
            # (see _check_cup_result) before it loads the trophy ceremony, and
            # _check_race_result is what resets the per-attempt track history the cup
            # check validates against - the cup check must always see that history
            # before anything about the next scene can touch it.
            await self._check_cup_result(ctx)
            await self._check_race_result(ctx)
            await self._resend_unacknowledged_checks(ctx)
            await self._check_goal_complete(ctx)
        except bizhawk.RequestFailedError:
            # Connector didn't respond - let the main loop retry.
            pass

    async def _apply_received_items(self, ctx: "BizHawkClientContext") -> None:
        """Forces the game fully unlocked - one idempotent write, completely decoupled
        from which items have actually been received (see module docstring for why).
        Recomputes/re-checks every call (cheap, self-correcting) rather than tracking
        whether it's "already been done", in case something else in the game ever
        touches this address (nothing is currently known to, but this costs nothing).
        """
        current = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.UNLOCK_FLAGS_ADDRESS, 4, rom_addresses.DOMAIN)]
        ))[0]
        current_value = int.from_bytes(current, "little")

        if current_value != rom_addresses.UNLOCK_MASK_EVERYTHING:
            await bizhawk.guarded_write(
                ctx.bizhawk_ctx,
                [(rom_addresses.UNLOCK_FLAGS_ADDRESS,
                  list(rom_addresses.UNLOCK_MASK_EVERYTHING.to_bytes(4, "little")),
                  rom_addresses.DOMAIN)],
                [(rom_addresses.UNLOCK_FLAGS_ADDRESS, current, rom_addresses.DOMAIN)],
            )

    def _is_run_legitimate(
        self, ctx: "BizHawkClientContext", character_name: Optional[str],
        kart_name: Optional[str],
    ) -> bool:
        """A check only counts if BOTH the character and kart actually used were
        legitimately received as items - see module docstring for the design rationale.
        Characters and Karts are checked identically (both are "one free by name per
        seed, everything else needs its own item" - see rules.py's
        choose_character_unlock_order/choose_kart_unlock_order and items.py, where both
        are classified Useful, not Progression: neither gates a LOCATION's reachability,
        only whether a real run's check gets honored here).

        Called by _check_race_result and _check_cup_result (Cups/Races) and
        _check_time_trial_result (Time Trial) - NOT by _check_mission_result anymore
        (removed 2026-08-06, per user direction): Mission Mode's character/kart are
        predetermined by the game per mission, not freely player-chosen, so this gate
        doesn't apply there - see _check_mission_result's own docstring.

        Characters: one random character is free per seed (character_unlock_order[0] in
        slot_data); every other character needs its own item. Skipped entirely when
        Randomize Characters is off this seed (character_unlock_order is then empty).
        Fixes a real bug from an early (STARTER_CHARACTERS-based) version of this check:
        it never consulted the Randomize Characters option at all, so turning that option
        off never actually removed the character requirement the way its own options.py
        docstring promised ("off = no checks tied to them").

        Karts: one random kart (of all 36 real karts - items.py's KARTS) is free per
        seed (kart_unlock_order[0]); every other kart needs its own item, checked by the
        SPECIFIC kart_name actually used (resolved by the caller via
        rom_addresses.KART_ID_TO_NAME). Skipped entirely when Randomize Karts is off.
        Supersedes two earlier designs in turn: (1) a single "Standard Kart" item that
        only ever asked "is this the driven character's own standard-tier kart"
        (rom_addresses.is_standard_kart, since removed) - the other 24 of 36 real karts
        could never legitimize a run no matter what was received; (2) a
        location-based bootstrap exemption (kart_bootstrap_exempt_locations, since
        removed) that caused a real, provable fill deadlock for thin categories
        (missions/time trials) - see items.py's Karts section for the full account.

        CONFIRMED LIVE, 2026-08-06: correctly returned False for a run as Mario on a
        seed whose free character was Daisy (Mario's item not yet received) and for a
        kart not yet granted by its placed location; correctly returned True (check
        sent) for legitimate Time Trial runs on multiple character/kart/track combos.
        """
        if character_name is None:
            return False  # couldn't identify the driver - fail safe, send nothing

        received_counts = Counter(network_item.item for network_item in ctx.items_received)
        slot_data = ctx.slot_data or {}

        character_unlock_order = slot_data.get("character_unlock_order", [])
        if character_unlock_order and character_name != character_unlock_order[0]:
            char_item = item_table.get(character_name)
            if char_item is None or received_counts.get(char_item.code, 0) == 0:
                return False

        kart_unlock_order = slot_data.get("kart_unlock_order", [])
        if kart_unlock_order and kart_name != kart_unlock_order[0]:
            if kart_name is None:
                return False
            kart_item = item_table.get(kart_name)
            if kart_item is None or received_counts.get(kart_item.code, 0) == 0:
                return False

        return True

    async def _read_player_driver_id(self, ctx: "BizHawkClientContext", race_config_addr: int) -> int:
        """Reads RaceConfig.player_driver_id (RACECONFIG_OFFSET_PLAYER_DRIVER_ID, a u8)
        LIVE - the AUTHORITATIVE "which drivers[]/racer_entries[] index is the player"
        signal, per rom_addresses.py's own comment on that offset.

        REAL BUG FIXED 2026-08-07, per direct user report: every callsite here used to
        trust the hardcoded rom_addresses.PLAYER_DRIVER_ID=0 constant instead - that
        constant was only ever confirmed live for 2 races, both of which happened to read
        back 0 (see its own caveat in rom_addresses.py: "if client.py ever needs this in a
        context where it could plausibly differ, read RACECONFIG_OFFSET_PLAYER_DRIVER_ID
        live instead"). Live debug output showed is_run_legitimate=False for a Mushroom
        Cup run despite the user having actually received both the character AND kart
        items shown in that debug line - and the same false-legitimacy-failure was then
        reported on every subsequent cup, not just that one. Strong evidence the
        hardcoded 0 was reading a CPU racer's slot instead of the player's own for races
        where the player isn't grid position 0 - which also affects
        _check_race_result's own place_driver_ids lookup (same slot index decides BOTH
        "which place did the player finish in" and "which character/kart did the player
        use"), so a wrong constant here could in principle have been silently
        misidentifying finish placement too, not just character/kart legitimacy.
        """
        driver_id_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx,
            [(race_config_addr + rom_addresses.RACECONFIG_OFFSET_PLAYER_DRIVER_ID, 1, rom_addresses.DOMAIN)],
        ))[0]
        return driver_id_bytes[0]

    async def _read_driver_character_and_kart(
        self, ctx: "BizHawkClientContext", race_config_addr: int, driver_id: int,
    ) -> tuple[Optional[str], Optional[str]]:
        """Grand Prix / Time Trial path: reads racer_entries[driver_id].character_id/
        .kart_id (u32 fields - DRIVERCONFIG_OFFSET_*, see rom_addresses.py) and resolves
        them via mkds-re's confirmed CharacterId/KartId enums (rom_addresses.
        CHARACTER_ID_TO_NAME / KART_ID_TO_NAME). NOT YET LIVE-VERIFIED that these read
        the PLAYER's own car during a real race the way expected - the offsets/enum
        values themselves are confirmed DATA (reliable per this project's established
        pattern), but this specific read has not been cross-checked against what's
        visibly on screen yet.
        """
        driver_addr = (
            race_config_addr
            + rom_addresses.RACECONFIG_OFFSET_RACER_ENTRIES
            + driver_id * rom_addresses.DRIVERCONFIG_SIZE
        )
        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (driver_addr + rom_addresses.DRIVERCONFIG_OFFSET_CHARACTER_ID, 4, rom_addresses.DOMAIN),
            (driver_addr + rom_addresses.DRIVERCONFIG_OFFSET_KART_ID, 4, rom_addresses.DOMAIN),
        ])
        character_id = int.from_bytes(fields[0], "little")
        kart_id = int.from_bytes(fields[1], "little")
        character_name = rom_addresses.CHARACTER_ID_TO_NAME.get(character_id)
        kart_name = rom_addresses.KART_ID_TO_NAME.get(kart_id)
        return character_name, kart_name

    async def _check_race_result(self, ctx: "BizHawkClientContext") -> None:
        """Detects when the player finishes a race in 3rd place or better, and sends the
        corresponding placement check(s) - cumulative, per user direction 2026-08-06:
        3rd or better earns "{track} - 3rd Place", 2nd or better ALSO earns "{track} -
        2nd Place", 1st ALSO earns "{track} - 1st Place" (so an actual 1st-place finish
        sends all three). Only sent if the track's internal_course_id is one of the ones
        mapped in rom_addresses.CONFIRMED_COURSE_IDS (see that constant's docstring - all
        32 tracks are mapped, via mkds-re's course-id lookup table rather than racing
        each one individually; an unrecognized course_id is still handled as "nothing to
        send" rather than an error, as a defense-in-depth fallback only), AND the
        character/kart used were legitimately received (see _is_run_legitimate).

        NOT YET LIVE-CONFIRMED for 2nd/3rd place specifically (only 1st place has been -
        see the module docstring) - please report back once tested.

        ADDED 2026-08-09: also appends every genuinely-finished race's track_name to a
        new rolling ctx.mkds_recent_race_tracks history (last 4 only, oldest first) -
        unconditionally, regardless of the required_tracks gate further down, since
        _check_cup_result's new track validation needs every real race recorded here,
        not just the ones this method itself happens to send a check for.

        REAL BUG FIXED, 2026-08-11, per direct user report ("After clearing mushroom
        cup, no checks sent" - a regression introduced by the 2026-08-09 track-history
        validation above): the per-race dedup (formerly a single mkds_race_check_sent
        boolean, reset only when race_status_ptr itself changed) assumed each of a cup's
        4 races gets its own freshly-(re)allocated RaceStatus instance. That assumption
        was never actually confirmed - g_GlobalMV plausibly stays the SAME persistent
        allocation across all 4 races of one Grand Prix attempt (only reallocated on a
        return to the main menu), in which case race 1 finishing sets
        mkds_race_check_sent=True and races 2-4 are then silently skipped by the `if
        ctx.mkds_race_check_sent: pass` early-out for the rest of the cup - never
        recorded into mkds_recent_race_tracks, and (a pre-existing, previously invisible
        version of the same bug) never sending their own "- 1st/2nd/3rd Place" checks
        either. With at most 1 track ever recorded, _check_cup_result's Counter-based
        4-track validation could never match TRACKS_BY_CUP[cup_name], permanently
        blocking every cup's Win/Silver/Bronze checks - exactly the reported symptom.
        Fixed by keying "already processed this race" on (race_status_ptr, course_id)
        together instead of race_status_ptr alone - each of a cup's 4 races necessarily
        has a distinct course_id, so a genuinely new race is now recognized by its own
        identity regardless of whether the pointer itself also changed. race_ended/
        place_driver_ids are now read every poll (cheap, 2 small fields) rather than
        skipped once already processed - only the expensive/stateful part (course_id,
        character/kart legitimacy, sending) stays gated behind the new key check, same
        as before.

        SIXTH REAL BUG FIXED, 2026-08-12, per direct user report with a debug log:
        winning Special Cup produced `recent_tracks=['Peach Gardens', 'Peach Gardens',
        "Bowser's Castle", 'Rainbow Road']` against the cup's real roster
        `['Wario Stadium', 'Peach Gardens', "Bowser's Castle", 'Rainbow Road']` -
        `tracks_match=False`, blocking the win. Wario Stadium (the cup's actual FIRST
        track) had been pushed out of the window entirely, replaced by a duplicate Peach
        Gardens. Root cause: ctx.mkds_recent_race_tracks was a fixed-size
        `deque(maxlen=4)` holding the literal last 4 finishes regardless of what they
        were - an ordinary mid-cup retry (MKDS lets you restart a GP race) produces TWO
        real finishes for the SAME track, consuming two of the four slots and evicting
        the genuinely earliest track, even though the player legitimately completed all
        4 real tracks of the cup (just with one repeat). Any retry of ANY of the 4 tracks
        broke this validation by construction - not an edge case, ordinary play.

        Replaced with a different invariant: track the DISTINCT tracks raced during the
        CURRENT cup ATTEMPT (ctx.mkds_current_cup_tracks, a set - a retry is a no-op add,
        never an eviction of something else), reset only when RACECONFIG_OFFSET_CUP_IDX
        itself changes (a genuinely different cup, read alongside course_id above - MKDS
        only lets the player race the current cup's own 4 tracks while its cup_idx is
        fixed, so nothing outside that roster should ever land in the set regardless of
        retries). This also drops the Counter()-based multiset comparison
        _check_cup_result used to need - a set has no order or multiplicity to begin
        with, so plain set comparison is both simpler and correct for the same reason a
        fixed window never was.
        """
        if not hasattr(ctx, "mkds_seen_race_ptr"):
            ctx.mkds_seen_race_ptr = None
            ctx.mkds_race_last_processed_key = None
            ctx.mkds_race_confirmed_in_progress_key = None
        if not hasattr(ctx, "mkds_current_cup_tracks"):
            # SIXTH bug fix, 2026-08-12 (see this method's own bug section below) -
            # replaces the old fixed-size "last 4 races" deque. Not reset on reconnect
            # (unlike mkds_goal_confirmed_locations in validate_rom) - a cup attempt
            # spanning a reconnect should still validate correctly against
            # _check_cup_result's own check, so this should keep accumulating across
            # reconnects rather than losing history.
            ctx.mkds_current_cup_idx = None
            ctx.mkds_current_cup_tracks = set()

        ptr_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.GLOBAL_MV_POINTER_ADDRESS, 4, rom_addresses.DOMAIN)]
        ))[0]
        race_status_ptr = int.from_bytes(ptr_bytes, "little")

        heap_lo, heap_hi = rom_addresses.HEAP_RANGE
        if not (heap_lo <= race_status_ptr <= heap_hi):
            # Not a plausible heap pointer - no race currently active.
            ctx.mkds_seen_race_ptr = None
            ctx.mkds_race_last_processed_key = None
            ctx.mkds_race_confirmed_in_progress_key = None
            return

        if race_status_ptr != ctx.mkds_seen_race_ptr:
            # New race instance (freshly (re)allocated) - track it, but deliberately do
            # NOT reset mkds_race_last_processed_key here anymore (see bug section
            # above): keying it on (race_status_ptr, course_id) together means a
            # genuinely new race within the SAME instance is already distinguished by
            # its own distinct course_id, so there's nothing to lose by leaving the old
            # key in place across an instance change too - a stale key just won't match
            # the new race's own (different) key anyway.
            ctx.mkds_seen_race_ptr = race_status_ptr

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_RACE_ENDED, 4, rom_addresses.DOMAIN),
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_PLACE_DRIVER_IDS, 8, rom_addresses.DOMAIN),
        ])
        race_ended = int.from_bytes(fields[0], "little")
        place_driver_ids = fields[1]

        # Require place_driver_ids to be a genuine permutation of 0-7, not just the
        # right byte length - a real multi-racer Grand Prix result should always be
        # one; a degenerate Time Trial state (no real CPU opponents) is less likely to
        # accidentally satisfy this, which is a useful (if soft) signal this was
        # actually a Grand Prix finish - see _check_time_trial_result for the
        # Time-Trial-specific counterpart to this check.
        is_real_placement = len(place_driver_ids) == 8 and sorted(place_driver_ids) == list(range(8))

        # REAL BUG FIXED, 2026-08-12, found via code review while implementing cumulative
        # cup checks (see _check_cup_result's own EIGHTH bug section): mkds_race_last_
        # processed_key was never cleared once set - fine for the ORIGINAL problem it
        # fixed (races 2-4 of a cup being skipped because race_status_ptr doesn't change
        # between them - see the REAL BUG section above), but it also means RETRYING the
        # same track within one cup attempt (same race_status_ptr, same course_id) would
        # silently be skipped on the second finish, since its key would match the first
        # attempt's already-processed one forever. Reset it here whenever we're not
        # currently looking at a genuinely-finished Grand Prix race - the results screen
        # for a given race only stays in this state briefly, so a later finish (even a
        # retry of the identical track) always passes through a "not race_ended" state
        # first (loading screen, driving), naturally clearing any stale key before the
        # next real finish needs to be trusted again.
        if not (race_ended and is_real_placement):
            ctx.mkds_race_last_processed_key = None

        # place_driver_ids[i] is the driver ID currently in place i+1 (0 = 1st) - so
        # the player's OWN place is the POSITION where the player's driver ID
        # appears, not the driver ID found at some position. The previous version had
        # this backwards (used each value as an index into the array instead of
        # searching for where PLAYER_DRIVER_ID's own value sits), which only ever
        # coincidentally produced a right answer for specific permutations - found
        # and fixed 2026-08-06 while reviewing this new placement-tier code.
        #
        # player_driver_id is read LIVE (see _read_player_driver_id's docstring for
        # the real bug this fixes, 2026-08-07) rather than trusting the old hardcoded
        # rom_addresses.PLAYER_DRIVER_ID=0 constant - needed here too, not just for
        # the character/kart read below, since the wrong slot could misidentify which
        # place the player finished in.
        #
        # course_id/cup_idx are now read from RaceConfig UNCONDITIONALLY every poll
        # (not just when race_ended) - needed for the SEVENTH bug fix's "seen in
        # progress" gate directly below.
        race_config_addr = await self._read_race_config_base(ctx)
        course_id = None
        cup_idx = None
        race_mode = None
        if race_config_addr is not None:
            course_fields = await bizhawk.read(ctx.bizhawk_ctx, [
                (race_config_addr + rom_addresses.RACECONFIG_OFFSET_INTERNAL_COURSE_ID, 4, rom_addresses.DOMAIN),
                (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUP_IDX, 4, rom_addresses.DOMAIN),
                (race_config_addr + rom_addresses.RACECONFIG_OFFSET_RACE_MODE, 4, rom_addresses.DOMAIN),
            ])
            course_id = int.from_bytes(course_fields[0], "little")
            cup_idx = int.from_bytes(course_fields[1], "little")
            race_mode = int.from_bytes(course_fields[2], "little")

        # REAL BUG FIXED 2026-11-16: nothing here ever checked the race MODE, so any
        # 8-racer finish counted - a VS race (free track choice, adjustable CPU
        # difficulty) sent that track's Grand Prix "1st/2nd/3rd Place" checks and was
        # recorded into the cup-attempt track history. Only RaceMode_GrandPrix counts
        # now. Starting any other kind of race also abandons whatever cup attempt was in
        # progress, so its track history is dropped (the ceremony scene itself is not
        # one of these modes' races, and _check_cup_result has already run this poll -
        # see game_watcher).
        is_grand_prix = race_mode == rom_addresses.RACE_MODE_GRAND_PRIX
        if race_mode in rom_addresses.NON_GRAND_PRIX_RACE_MODES:
            ctx.mkds_current_cup_idx = None
            ctx.mkds_current_cup_tracks = set()

        current_key = (race_status_ptr, course_id)

        # SEVENTH bug fix, 2026-08-12, per direct user report: "GCN Luigi Circuit sent
        # its 3 checks before the race started." Root cause: g_GlobalMV plausibly stays
        # the SAME persistent RaceStatus allocation across all 4 races of one GP attempt
        # (already established - see the REAL BUG section above), and RaceStatus's
        # race_ended/place_driver_ids don't necessarily get reset at the exact same
        # instant RaceConfig's course_id updates to the NEXT track when the player
        # proceeds from one race to the next. In the gap between those two updates, a
        # poll can catch race_ended=True/place_driver_ids=[leftover from the JUST-
        # FINISHED race] together with course_id ALREADY showing the next track - the
        # old code had no way to tell that apart from a genuine finish ON that next
        # track, and (race_status_ptr, course_id) being a brand new key made it look
        # exactly like one.
        #
        # Fixed with a "seen in progress" gate: ctx.mkds_race_confirmed_in_progress_key
        # is updated to the CURRENT (race_status_ptr, course_id) pair every time this
        # poll does NOT look like a genuine finish (mirrors the mkds_race_last_processed_
        # key reset just above) - i.e., every time we're looking at "this exact track is
        # currently loading/racing, not yet ended". A race_ended=True reading is now only
        # trusted if its OWN (race_status_ptr, course_id) key matches what was last seen
        # in that not-yet-ended state - meaning we actually watched THIS track's own race
        # in progress before trusting its finish, so a stale leftover race_ended from a
        # DIFFERENT (previous) course_id can never be laundered into a fresh-looking key
        # for a track whose own race was never observed in progress at all.
        if not (race_ended and is_real_placement):
            ctx.mkds_race_confirmed_in_progress_key = current_key

        player_place = None
        player_driver_id = None
        seen_in_progress = current_key == ctx.mkds_race_confirmed_in_progress_key
        if (
            race_ended and is_real_placement and race_config_addr is not None and seen_in_progress
            and is_grand_prix and ctx.slot_data
        ):
            player_driver_id = await self._read_player_driver_id(ctx, race_config_addr)
            logger.info(f"[MKDS debug] player_driver_id={player_driver_id}")
            for position, driver_id in enumerate(place_driver_ids):
                if driver_id == player_driver_id:
                    player_place = position + 1
                    break

        if race_ended and is_real_placement and player_place is not None and course_id is not None:
            race_key = current_key
            if race_key == ctx.mkds_race_last_processed_key:
                pass  # already handled this specific race's outcome - still fall through
                # to the other checks below, which are independent.
            else:
                ctx.mkds_race_last_processed_key = race_key

                # REAL BUG FIXED, 2026-08-24, per direct user report ("checks stopped
                # sending mid playthrough"): unlike _check_cup_result (see its own
                # FIFTH bug fix), nothing after the dedup commit just above was ever
                # wrapped in a try/except here - game_watcher's own try/except only
                # catches bizhawk.RequestFailedError, so ANY other exception raised by
                # one of the several more bizhawk.read()/ctx.send_msgs() calls still to
                # come (a transient lag/timeout, a dropped connection mid-send, etc.)
                # would propagate all the way out of game_watcher uncaught - capable of
                # halting ALL further polling for the rest of the session (every check
                # type, not just races - _check_mission_result/_check_time_trial_result
                # are called from the tail of this same method and would never run
                # again either), matching the reported symptom exactly. Mirrors
                # _check_cup_result's own fix: snapshot the cup-track-tracking state
                # mutated below so it can be rolled back, wrap the rest in try/except
                # Exception, log explicitly via logger.exception rather than ever
                # silently eating it, and reset the dedup commit on failure so the next
                # poll retries this exact race from scratch instead of it being
                # silently and permanently marked "already handled".
                cup_idx_snapshot = ctx.mkds_current_cup_idx
                cup_tracks_snapshot = set(ctx.mkds_current_cup_tracks)
                try:
                    logger.info(
                        f"[MKDS debug] race result detected: race_ended={race_ended}, "
                        f"place_driver_ids={list(place_driver_ids)}, player_place={player_place}"
                    )
                    track_name = rom_addresses.CONFIRMED_COURSE_IDS.get(course_id)

                    # SIXTH bug fix, 2026-08-12, per direct user report with a debug log
                    # showing recent_race_tracks=['Peach Gardens', 'Peach Gardens',
                    # "Bowser's Castle", 'Rainbow Road'] against Special Cup's real roster
                    # ['Wario Stadium', 'Peach Gardens', "Bowser's Castle", 'Rainbow Road'] -
                    # Wario Stadium (the cup's actual FIRST track) had been pushed out
                    # entirely, replaced by a duplicate Peach Gardens. Root cause: the old
                    # ctx.mkds_recent_race_tracks was a fixed-size deque(maxlen=4) - a
                    # perfectly ordinary mid-cup retry (finishing a track, then racing it
                    # again - MKDS allows restarting a GP race) records TWO real finishes for
                    # that one track, which consumes two of the deque's four slots and evicts
                    # the genuinely earliest track in the window, even though the player did
                    # legitimately complete all 4 real tracks of the cup. A "last 4 races,
                    # unconditionally" window can never be robust against retries by
                    # construction - any retry of ANY of the 4 tracks breaks it.
                    #
                    # Replaced with a DIFFERENT invariant: track the DISTINCT tracks raced
                    # during the current cup ATTEMPT (ctx.mkds_current_cup_tracks, a set - a
                    # retry of the same track is a no-op add, not an eviction of something
                    # else), reset only when cup_idx itself changes (a genuinely different
                    # cup - RACECONFIG_OFFSET_CUP_IDX, read alongside course_id above). This
                    # also removes the ORDER-independence Counter() used to need (a set has
                    # no order to begin with) - simpler and correct for the same reason: MKDS
                    # only lets the player race the current cup's own 4 tracks while cup_idx
                    # is fixed, so nothing outside that cup's own roster should ever end up in
                    # the set, retries or not.
                    if cup_idx != ctx.mkds_current_cup_idx:
                        ctx.mkds_current_cup_idx = cup_idx
                        ctx.mkds_current_cup_tracks = set()
                    if track_name is not None:
                        ctx.mkds_current_cup_tracks.add(track_name)

                    required_tracks = (ctx.slot_data or {}).get("required_race_tracks", [])
                    logger.info(
                        f"[MKDS debug] course_id={course_id}, track_name={track_name!r}, "
                        f"required={track_name in required_tracks if track_name else False}, "
                        f"current_cup_idx={ctx.mkds_current_cup_idx}, "
                        f"current_cup_tracks={sorted(ctx.mkds_current_cup_tracks)!r}"
                    )
                    if track_name is not None and track_name in required_tracks:
                        # race_config_addr/player_driver_id are guaranteed non-None here -
                        # player_place can only be non-None if that block above already ran.
                        character_name, kart_name = await self._read_driver_character_and_kart(
                            ctx, race_config_addr, player_driver_id
                        )
                        legitimate = self._is_run_legitimate(ctx, character_name, kart_name)
                        logger.info(
                            f"[MKDS debug] character={character_name!r}, kart={kart_name!r}, "
                            f"is_run_legitimate={legitimate}"
                        )
                        if legitimate:
                            # Cumulative, not exclusive - a 1st-place finish also counts
                            # as 3rd-or-better and 2nd-or-better, so all three checks send
                            # together. (Independent ifs, not elif - elif would only ever
                            # match the FIRST true branch, which since <=3 is checked
                            # first would've silently swallowed 2nd/1st place entirely;
                            # found and fixed 2026-08-06 alongside the player_place bug.)
                            locations_to_send = []
                            if player_place <= 3:
                                locations_to_send.append(f"{track_name} - 3rd Place")
                            if player_place <= 2:
                                locations_to_send.append(f"{track_name} - 2nd Place")
                            if player_place == 1:
                                locations_to_send.append(f"{track_name} - 1st Place")
                            await self._send_checks(ctx, locations_to_send)
                except Exception:
                    logger.exception(
                        "[MKDS debug] _check_race_result failed after marking race "
                        "processed - resetting mkds_race_last_processed_key so the next "
                        "poll retries"
                    )
                    ctx.mkds_race_last_processed_key = None
                    ctx.mkds_current_cup_idx = cup_idx_snapshot
                    ctx.mkds_current_cup_tracks = cup_tracks_snapshot

        await self._check_mission_result(ctx, race_status_ptr)
        await self._check_time_trial_result(ctx, race_status_ptr)

    async def _check_cup_result(self, ctx: "BizHawkClientContext") -> None:
        """Detects a completed Grand Prix cup and sends the cumulative cup checks
        (Bronze-or-better -> "{cup} - Bronze", Silver-or-better also "{cup} - Silver",
        Gold also "{cup} - Win").

        REWRITTEN 2026-11-16 (world_version 0.28.0). Every earlier version of this
        method read the trophy ceremony's own screen object (StructM, via g_GlobalM).
        Disassembling the EU ROM shows why that could never be made reliable: g_GlobalM
        is written exactly once per ceremony (InstanceStructM) and is NEVER cleared
        afterwards, so from the first ceremony of a session onwards it is a dangling
        pointer into freed heap memory that the game immediately reuses. Whatever
        happens to be there gets read as (cup_idx, player_rank) - and recycled/zeroed
        memory reads as (0, 0), which is exactly "Mushroom Cup, 1st place". Combined
        with the old permanent (cup_idx, player_rank) dedup slot, one such garbage
        reading while racing Mushroom Cup consumed the (0, 0) slot for the rest of the
        session, so the real Mushroom Cup win was then treated as "already handled".
        That is the "Mushroom Cup never sends, the other cups do" bug. (The same dedup
        also meant re-winning ANY cup with the same placement never re-sent - e.g. a
        first attempt with an unowned character, then a legitimate retry.)

        The ceremony only ever COPIES its data from somewhere else: InstanceStructM
        reads cup_idx/player_global_rank out of StructB488 (g_GlobalB488), a persistent
        game-session struct allocated once at boot and never freed. Those fields are
        written by the game's own "Grand Prix finished" handler (EU 0x02045BD4), in a
        single frame, together with the player's character/kart ids and the four race
        times - see rom_addresses.py's StructB488 section. This method now reads that
        source directly:

        * TRIGGER: the "result" part of StructB488 (rank + character + kart + 4 race
          times + rank points) changing since the last poll. Only the GP-finished
          handler writes those fields, so a change means a cup was just completed. The
          cup/cc/mirror fields are deliberately NOT part of the trigger - the cup
          select menu writes those too.
        * No dedup-by-value and no pointer lifetime to reason about: a re-win of the
          same cup produces new race times, hence a new trigger.
        * The very first reading after the client starts is only a baseline (it may be
          a result from before this client was watching) and never sends anything.
        * Still cross-checked against the races this client itself watched (all 4 of
          the cup's tracks finished during this attempt - see _check_race_result), per
          the 2026-08-09 user request. A reading that fails that check is ignored.
        * Character/kart legitimacy uses the ids the game itself recorded for the
          finished Grand Prix (StructB488), not whatever RaceConfig holds by then.
        """
        if not ctx.slot_data:
            return  # not connected yet - can't tell which cups are active; don't consume the event

        ptr_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.GLOBAL_B488_POINTER_ADDRESS, 4, rom_addresses.DOMAIN)]
        ))[0]
        b488_ptr = int.from_bytes(ptr_bytes, "little")
        ram_lo, ram_hi = rom_addresses.MAIN_RAM_RANGE
        if not (ram_lo <= b488_ptr < ram_hi):
            return  # game still booting

        block_offset = rom_addresses.B488_OFFSET_PLAYER_GLOBAL_RANK
        block = (await bizhawk.read(ctx.bizhawk_ctx, [
            (b488_ptr + block_offset, rom_addresses.B488_GP_RESULT_BLOCK_SIZE, rom_addresses.DOMAIN)
        ]))[0]

        def field(offset: int, size: int = 4) -> bytes:
            start = offset - block_offset
            return block[start:start + size]

        times = field(rom_addresses.B488_OFFSET_TIMES, 16)
        result_key = (
            field(rom_addresses.B488_OFFSET_PLAYER_GLOBAL_RANK)
            + field(rom_addresses.B488_OFFSET_PLAYER_CHARACTER_ID, 8)
            + times
            + field(rom_addresses.B488_OFFSET_PLAYER_TOTAL_RANKPOINTS, 2)
        )

        if not hasattr(ctx, "mkds_cup_last_result_key"):
            ctx.mkds_cup_last_result_key = result_key  # baseline only - see docstring
            return
        if result_key == ctx.mkds_cup_last_result_key:
            return

        player_rank = int.from_bytes(field(rom_addresses.B488_OFFSET_PLAYER_GLOBAL_RANK), "little", signed=True)
        cup_idx = int.from_bytes(field(rom_addresses.B488_OFFSET_CUP_IDX), "little")
        character_id = int.from_bytes(field(rom_addresses.B488_OFFSET_PLAYER_CHARACTER_ID), "little")
        kart_id = int.from_bytes(field(rom_addresses.B488_OFFSET_PLAYER_KART_ID), "little")
        logger.info(
            f"[MKDS debug] Grand Prix result changed: cup_idx={cup_idx}, player_rank={player_rank}, "
            f"character_id={character_id}, kart_id={kart_id}"
        )

        tracks_snapshot = set(getattr(ctx, "mkds_current_cup_tracks", set()))
        try:
            if not (0 <= cup_idx < len(CUPS)) or not (0 <= player_rank <= 7) or not any(times):
                # Not a real finished-cup record (e.g. the console was reset and the
                # struct re-zeroed). Remember it so it isn't re-examined every poll.
                logger.info("[MKDS debug] Grand Prix result ignored: not a plausible finished cup")
                ctx.mkds_cup_last_result_key = result_key
                return

            cup_name = CUPS[cup_idx]
            expected_tracks = TRACKS_BY_CUP[cup_name]
            current_cup_idx = getattr(ctx, "mkds_current_cup_idx", None)
            tracks_match = current_cup_idx == cup_idx and set(expected_tracks) <= tracks_snapshot
            logger.info(
                f"[MKDS debug] cup track validation: cup={cup_name!r}, current_cup_idx={current_cup_idx}, "
                f"current_cup_tracks={sorted(tracks_snapshot)!r}, match={tracks_match}"
            )
            if not tracks_match:
                ctx.mkds_cup_last_result_key = result_key
                return

            # This attempt is concluded either way - a later re-attempt of the same cup
            # must collect its own 4 races.
            ctx.mkds_current_cup_tracks = set()

            cup_result = rom_addresses.CUP_RESULT_BY_RANK[player_rank]
            active_cups = self._get_active_list(ctx, "active_cups_in_order", "required_cups_in_order")
            character_name = rom_addresses.CHARACTER_ID_TO_NAME.get(character_id)
            kart_name = rom_addresses.KART_ID_TO_NAME.get(kart_id)
            legitimate = self._is_run_legitimate(ctx, character_name, kart_name)
            logger.info(
                f"[MKDS debug] cup_result={cup_result} (GOLD=0), is_active={cup_name in active_cups}, "
                f"character={character_name!r}, kart={kart_name!r}, is_run_legitimate={legitimate}"
            )

            locations_to_send = []
            if cup_name in active_cups and legitimate:
                if cup_result <= rom_addresses.CUP_RESULT_BRONZE:
                    locations_to_send.append(f"{cup_name} - Bronze")
                if cup_result <= rom_addresses.CUP_RESULT_SILVER:
                    locations_to_send.append(f"{cup_name} - Silver")
                if cup_result == rom_addresses.CUP_RESULT_GOLD:
                    locations_to_send.append(f"{cup_name} - Win")
            logger.info(f"[MKDS debug] locations_to_send={locations_to_send!r}")
            await self._send_checks(ctx, locations_to_send)
            ctx.mkds_cup_last_result_key = result_key
        except Exception:
            # Leave mkds_cup_last_result_key untouched so the next poll retries this
            # exact result from scratch.
            logger.exception("[MKDS debug] _check_cup_result failed - will retry next poll")
            ctx.mkds_current_cup_tracks = tracks_snapshot

    async def _read_race_config_base(self, ctx: "BizHawkClientContext") -> Optional[int]:
        """Dereferences RACECONFIGMANAGER_ADDRESS to the live RaceConfigManager base
        (cur_race - the actual active race's RaceConfig - is at offset 0 of this; see
        rom_addresses.py's RaceConfig section). Heap-allocated, so re-read fresh every
        call rather than caching. Returns None if the pointer doesn't look
        heap-allocated, matching this module's general "skip rather than risk a wrong
        read" pattern (mirrors _check_race_result's own GLOBAL_MV_POINTER_ADDRESS check).
        """
        ptr_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.RACECONFIGMANAGER_ADDRESS, 4, rom_addresses.DOMAIN)]
        ))[0]
        race_config_addr = int.from_bytes(ptr_bytes, "little")

        heap_lo, heap_hi = rom_addresses.HEAP_RANGE
        if not (heap_lo <= race_config_addr <= heap_hi):
            return None
        return race_config_addr

    async def _read_internal_course_id(self, ctx: "BizHawkClientContext") -> Optional[int]:
        """Reads RaceConfig.internal_course_id via the direct RACECONFIGMANAGER_ADDRESS
        pointer (see rom_addresses.py's RaceConfig section - verified live across
        multiple races, byte-identical on repeated reads, unlike the abandoned empirical-
        offset mechanism this replaced). Also reads cup_idx as a cheap plausibility
        guard (real races always have cup_idx 0-7) and returns None if it's out of
        range, purely as defense in depth - callers already treat a None/unrecognized
        course_id as "nothing to send", not an error.
        """
        race_config_addr = await self._read_race_config_base(ctx)
        if race_config_addr is None:
            return None

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_INTERNAL_COURSE_ID, 4, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUP_IDX, 4, rom_addresses.DOMAIN),
        ])
        course_id = int.from_bytes(fields[0], "little")
        cup_idx = int.from_bytes(fields[1], "little")
        if not (0 <= cup_idx <= 7):
            return None
        return course_id

    async def _check_mission_result(self, ctx: "BizHawkClientContext", race_status_ptr: int) -> None:
        """Detects a Mission Mode clear and sends "{mission} - Clear".

        REWRITTEN 2026-11-16 (world_version 0.28.0) to use the game's OWN "was this
        mission beaten" test instead of a heuristic. The EU ROM's routine that marks a
        mission as beaten in the save file (0x0203B230) does exactly this:

            RaceConfig.race_mode == MissionRun
            and the player's DriverStatus.race_finish_status is 1, 2 or 3 (finished)
            and RaceStatus.mission_result == 0

        (level/stage are RaceConfig.cur_mission_level/_stage, 1-indexed - the save
        index is (level - 1) * 9 + (stage - 1).) mission_result is written (0 = cleared,
        non-zero = failed) before the player is marked finished, so the pair is never
        observable in a half-updated state.

        Every previous version instead polled RaceStatus.mission_win_delay_counter,
        which is only a frame counter for the short "mission cleared" pause: it is never
        reset when a new mission starts on a recycled RaceStatus (the long history of
        "check sends on mission start" reports), and it is only ever started by ONE of
        the game's code paths for ending a mission. A mission whose clear goes through
        a different path never touches the counter at all, and the 20-poll "grace
        period" added to paper over the stale-counter problem additionally dropped any
        mission cleared and exited inside roughly the first 15 seconds. Either is enough
        to make an individual mission (reported: Level 3 Mission 5) never send.

        Stale data is handled structurally rather than by timing: a "finished" reading
        is only trusted after this same (RaceStatus, level, stage) attempt has been seen
        NOT finished at least once ("armed"), so a leftover finished state from the
        previous attempt can never be credited to a mission that has only just loaded.
        A failed attempt disarms until the mission is seen running again.

        Character/kart legitimacy is deliberately not checked here (2026-08-06, per user
        direction): Mission Mode's character/kart are fixed by the game per mission.
        """
        race_config_addr = await self._read_race_config_base(ctx)
        if race_config_addr is None:
            return

        if not hasattr(ctx, "mkds_mission_seen_key"):
            ctx.mkds_mission_seen_key = None
        if not hasattr(ctx, "mkds_mission_armed"):
            ctx.mkds_mission_armed = False
            ctx.mkds_mission_won_streak = 0

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_RACE_MODE, 4, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_LEVEL, 1, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_STAGE, 1, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_PLAYER_DRIVER_ID, 1, rom_addresses.DOMAIN),
        ])
        race_mode = int.from_bytes(fields[0], "little")
        level, stage, player_driver_id = fields[1][0], fields[2][0], fields[3][0]
        in_mission = (
            race_mode == rom_addresses.RACE_MODE_MISSION_RUN
            and 1 <= level <= len(MISSION_OBJECTIVES_BY_LEVEL)
            and 1 <= stage <= len(MISSION_OBJECTIVES_BY_LEVEL[level - 1])
            and player_driver_id < 8
        )
        if not in_mission or not ctx.slot_data:
            ctx.mkds_mission_seen_key = None
            ctx.mkds_mission_armed = False
            ctx.mkds_mission_won_streak = 0
            return

        mission_key = (race_status_ptr, level, stage)
        if mission_key != ctx.mkds_mission_seen_key:
            ctx.mkds_mission_seen_key = mission_key
            ctx.mkds_mission_armed = False
            ctx.mkds_mission_won_streak = 0

        driver_addr = (
            race_status_ptr
            + rom_addresses.RACESTATUS_OFFSET_DRIVERS_ARRAY
            + player_driver_id * rom_addresses.DRIVERSTATUS_SIZE
        )
        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (driver_addr + rom_addresses.DRIVERSTATUS_OFFSET_RACE_FINISH_STATUS, 4, rom_addresses.DOMAIN),
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_MISSION_RESULT, 4, rom_addresses.DOMAIN),
        ])
        finish_status = int.from_bytes(fields[0], "little")
        mission_result = int.from_bytes(fields[1], "little")
        finished = finish_status in rom_addresses.DRIVER_FINISHED_STATUSES

        if not finished:
            ctx.mkds_mission_armed = True  # this attempt has now been seen in progress
            ctx.mkds_mission_won_streak = 0
            return
        if not ctx.mkds_mission_armed:
            return  # finished state left over from before this attempt - or already handled

        logger.info(
            f"[MKDS debug] mission ended: level={level}, stage={stage}, "
            f"finish_status={finish_status}, mission_result={mission_result} (0 = cleared)"
        )
        if mission_result != rom_addresses.MISSION_RESULT_CLEARED:
            ctx.mkds_mission_armed = False  # failed - wait for the next attempt to start
            ctx.mkds_mission_won_streak = 0
            return

        MISSION_WON_CONFIRM_THRESHOLD = 2  # consecutive polls agreeing, purely against a torn read
        ctx.mkds_mission_won_streak += 1
        if ctx.mkds_mission_won_streak < MISSION_WON_CONFIRM_THRESHOLD:
            return

        objective = MISSION_OBJECTIVES_BY_LEVEL[level - 1][stage - 1]
        mission_name = f"Level {level} Mission {stage} - {objective}"
        active_missions = self._get_active_list(ctx, "active_missions_in_order", "required_missions_in_order")
        try:
            if mission_name in active_missions:
                await self._send_checks(ctx, [f"{mission_name} - Clear"])
            ctx.mkds_mission_armed = False  # handled - re-arms when the next attempt starts
            ctx.mkds_mission_won_streak = 0
        except Exception:
            logger.exception("[MKDS debug] _check_mission_result failed while sending - will retry next poll")

    async def _check_time_trial_result(self, ctx: "BizHawkClientContext", race_status_ptr: int) -> None:
        """Detects a completed Time Trial run and sends "{track} - Staff Ghost Beaten" if
        the player's own finish time beat the reference time in
        rom_addresses.STAFF_GHOST_TIMES - comparing against a hardcoded reference time,
        NOT reading real in-game staff-ghost data, per user direction (the times
        themselves are sourced from mariokart.fandom.com/wiki/Staff_Ghosts, see
        rom_addresses.py).

        Finish-time decode CONFIRMED LIVE, 2026-08-05: DriverStatus.total_time_ms (offset
        0x2C, NOT total_time at 0x20 - see rom_addresses.py) is a plain total-milliseconds
        u32, no packed format - verified by reading it right after a real Time Trial
        finish showing "1:54:042" on screen and getting exactly 114042.

        End-of-run detection: Time Trial has no CPU racers, so _check_race_result's own
        is_real_placement permutation check (which Grand Prix relies on) never fires for
        it. This method instead treats "race_ended, NOT a real Grand-Prix-shaped
        place_driver_ids, for a course_id matching a required Time Trial track, with at
        most 1 driver finished" as the signal. Believed CONFIRMED LIVE end-to-end,
        2026-08-06, on multiple tracks/character/kart combos.

        REAL BUG FIXED 2026-08-07, per direct user report: completing "Level 6 Mission 6"
        (a Mission Mode stage that takes place ON the real GCN Yoshi Circuit track) ALSO
        sent "GCN Yoshi Circuit - Staff Ghost Beaten", despite the player never having
        run an actual Time Trial there. Root cause: this method's own end-of-run signal
        (race ended, not Grand-Prix-shaped, <=1 finished driver) is equally satisfiable by
        a Mission Mode race ending on a track that happens to reuse one of the 32 real
        course layouts - nothing here previously checked that we were actually IN Time
        Trial mode as opposed to Mission Mode. First fixed with a level/stage-based
        in_mission exclusion (cur_mission_level/cur_mission_stage in valid range implies
        Mission Mode - mirroring _check_mission_result's own THIRD bug fix), which
        worked but was only ever an indirect proxy - it could in principle still be
        fooled by some OTHER non-Time-Trial mode (Battle/VS) that also happens to
        satisfy the race-end shape checks below, without ever actually being Mission
        Mode.

        NEW VALIDATION ADDED 2026-08-09, per user direction ("insure the player was in a
        time trial before sending the check"): the in_mission gate above rules out
        Mission Mode specifically, but the remaining by-elimination logic still has at
        least one other known hole - MKDS's VS mode allows a CPU count of 0, and a solo
        0-CPU VS race produces this exact same signature without the player ever
        touching Time Trial. Closed by ADDITIONALLY requiring a POSITIVE mode signal:
        RaceConfig.race_mode (RACECONFIG_OFFSET_RACE_MODE, u32, offset 0x8 - a real,
        struct-confirmed field via mkds-re, sitting right next to cup_idx/course_id; see
        rom_addresses.py) must equal RACE_MODE_TIME_TRIAL, read in the same batched call
        as level/stage and gated immediately alongside in_mission - kept as a SEPARATE
        check from in_mission (not a replacement for it) deliberately: two independent
        signals that must both agree is strictly harder to satisfy by accident than
        either alone, and level/stage is already being read here regardless.

        RACE_MODE_TIME_TRIAL's value RESOLVED 2026-08-08 (was a deliberate None
        placeholder while unknown - see rom_addresses.py's own comment on that constant
        for the full resolution): 1 (RaceMode_TimeAttack in mkds-re's enum RaceMode -
        "TimeAttack" is MKDS's internal name for what the western localization calls
        "Time Trial"), corroborated by direct structural adjacency to two already-live-
        confirmed fields in the same RaceConfig struct (internal_course_id, cup_idx),
        not itself independently live-read yet - still flagged as unconfirmed until
        re-tested, same as everything else in this file that hasn't had its own
        dedicated live probe.
        """
        # REAL BUG FIXED, 2026-08-24, per direct user report ("my last three checks
        # that should have sent were the Time Trials for Cheep Cheep Beach, Luigi's
        # Mansion, and Delfino Square but the checks didn't send"): this dedup used
        # to be a single ctx.mkds_tt_check_sent boolean, reset only when race_status_
        # ptr itself changed - the exact same assumption _check_race_result's own
        # REAL BUG fix (2026-08-11) already disproved for Grand Prix races: g_GlobalMV
        # can stay the SAME persistent allocation across multiple consecutive
        # attempts (there, across a cup's 4 races; here, plausibly across back-to-
        # back Time Trial runs done without returning to the main menu in between).
        # Once one run's check sent, mkds_tt_check_sent latched True and the `if
        # ctx.mkds_tt_check_sent: return` guard below would silently skip every
        # later run for the rest of that race_status_ptr's lifetime - never fixed
        # here when _check_race_result got its own fix, even though the underlying
        # RaceStatus-allocation behavior is identical for both. Fixed the same way:
        # key on (race_status_ptr, course_id) together instead of race_status_ptr
        # alone, so a genuinely different track is recognized by its own identity
        # regardless of whether the pointer itself also changed. course_id is read
        # further down (needs race_config_addr/mode/race_ended checks to pass
        # first) - the key is finalized and checked there, not here.
        if not hasattr(ctx, "mkds_tt_seen_race_ptr"):
            ctx.mkds_tt_seen_race_ptr = None
            ctx.mkds_tt_last_processed_key = None

        heap_lo, heap_hi = rom_addresses.HEAP_RANGE
        if not (heap_lo <= race_status_ptr <= heap_hi):
            ctx.mkds_tt_seen_race_ptr = None
            ctx.mkds_tt_last_processed_key = None
            return

        if race_status_ptr != ctx.mkds_tt_seen_race_ptr:
            ctx.mkds_tt_seen_race_ptr = race_status_ptr
            # Deliberately NOT resetting mkds_tt_last_processed_key here - see the
            # bug note above; a genuinely new attempt is already distinguished by
            # its own (race_status_ptr, course_id) key regardless.

        # REDESIGNED 2026-08-11 (see rules.py's module docstring's active/required
        # split): gated on active_time_trials_in_order (every track Randomize Time
        # Trial makes part of the economy), not a goal-required subset - see
        # _check_cup_result's own note for the same change.
        active_tracks = self._get_active_list(ctx, "active_time_trials_in_order", "required_time_trials_in_order")
        if not active_tracks:
            return  # Time Trial isn't part of this seed - nothing to check for

        race_config_addr = await self._read_race_config_base(ctx)
        if race_config_addr is None:
            return

        mode_fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_LEVEL, 1, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_STAGE, 1, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_RACE_MODE, 4, rom_addresses.DOMAIN),
        ])
        level, stage = mode_fields[0][0], mode_fields[1][0]
        # race_mode is u32, unlike level/stage's u8 - must decode properly rather than
        # index [0] (which would silently only read the low byte).
        race_mode = int.from_bytes(mode_fields[2], "little")
        in_mission = 1 <= level <= len(MISSION_OBJECTIVES_BY_LEVEL) and 1 <= stage <= len(MISSION_OBJECTIVES_BY_LEVEL[level - 1])
        if in_mission:
            return  # a Mission Mode race-end, not a real Time Trial run - see docstring

        logger.info(
            f"[MKDS debug] time trial mode check: level={level}, stage={stage}, "
            f"race_mode={race_mode}, expected={rom_addresses.RACE_MODE_TIME_TRIAL}"
        )
        if race_mode != rom_addresses.RACE_MODE_TIME_TRIAL:
            return  # not actually in Time Trial mode - see docstring's new section

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_RACE_ENDED, 4, rom_addresses.DOMAIN),
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_PLACE_DRIVER_IDS, 8, rom_addresses.DOMAIN),
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_FINISHED_DRIVER_COUNT, 2, rom_addresses.DOMAIN),
        ])
        race_ended = int.from_bytes(fields[0], "little")
        place_driver_ids = fields[1]
        finished_driver_count = int.from_bytes(fields[2], "little")
        is_real_placement = len(place_driver_ids) == 8 and sorted(place_driver_ids) == list(range(8))
        if not race_ended or is_real_placement:
            return  # not ended, or looks like a real Grand Prix finish instead (see docstring)
        if finished_driver_count > 1:
            return  # more than one driver finished - not a solo Time Trial run

        course_id = await self._read_internal_course_id(ctx)
        track_name = rom_addresses.CONFIRMED_COURSE_IDS.get(course_id)
        if track_name is None or track_name not in active_tracks:
            return

        current_key = (race_status_ptr, course_id)
        if current_key == ctx.mkds_tt_last_processed_key:
            return  # already sent this exact attempt's check

        # player_driver_id read LIVE (see _read_player_driver_id's docstring, 2026-08-07
        # fix) rather than the old hardcoded rom_addresses.PLAYER_DRIVER_ID=0 constant -
        # Time Trial has no CPU opponents so this was less likely to differ from 0 in
        # practice, but there's no reason to trust the constant here either now that it's
        # confirmed unreliable elsewhere. race_config_addr already read above (needed for
        # the in_mission gate) - reuse instead of re-reading.
        player_driver_id = await self._read_player_driver_id(ctx, race_config_addr)

        driver_addr = (
            race_status_ptr
            + rom_addresses.RACESTATUS_OFFSET_DRIVERS_ARRAY
            + player_driver_id * rom_addresses.DRIVERSTATUS_SIZE
        )
        time_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx,
            [(driver_addr + rom_addresses.DRIVERSTATUS_OFFSET_TOTAL_TIME_MS, 4, rom_addresses.DOMAIN)],
        ))[0]
        finish_time = self._decode_finish_time(time_bytes)
        if finish_time > rom_addresses.STAFF_GHOST_TIMES[track_name]:
            return  # didn't beat the ghost

        ctx.mkds_tt_last_processed_key = current_key

        # REAL BUG FIXED, 2026-08-24, per direct user report ("checks stopped sending
        # mid playthrough") - see _check_race_result's own matching fix for the full
        # account: nothing after the dedup commit above was ever wrapped in a try/
        # except, so any exception from the reads/send below (other than bizhawk.
        # RequestFailedError, the only thing game_watcher's own try/except catches)
        # would propagate out of game_watcher uncaught, capable of halting ALL
        # further polling for the rest of the session. On failure, reset the commit
        # so the next poll retries this exact run instead of silently and
        # permanently treating it as already handled.
        try:
            character_name, kart_name = await self._read_driver_character_and_kart(
                ctx, race_config_addr, player_driver_id
            )
            location_name = f"{track_name} - Staff Ghost Beaten"
            if self._is_run_legitimate(ctx, character_name, kart_name):
                await self._send_checks(ctx, [location_name])
        except Exception:
            logger.exception(
                "[MKDS debug] _check_time_trial_result failed after marking check "
                "sent - resetting mkds_tt_last_processed_key so the next poll retries"
            )
            ctx.mkds_tt_last_processed_key = None

    def _decode_finish_time(self, raw: bytes) -> tuple[int, int, int]:
        """Decodes DriverStatus.total_time_ms (4-byte u32, NOT total_time - see
        rom_addresses.py) into (minutes, seconds, milliseconds), matching
        rom_addresses.STAFF_GHOST_TIMES's format for direct tuple comparison (lexical
        tuple comparison is correct here - minutes compare first, then seconds, then
        milliseconds, exactly matching real time ordering). CONFIRMED LIVE, 2026-08-05:
        this field is a plain total-milliseconds count, no packed format - see
        _check_time_trial_result's docstring for the verification.
        """
        total_ms = int.from_bytes(raw, "little")
        minutes, remainder_ms = divmod(total_ms, 60_000)
        seconds, milliseconds = divmod(remainder_ms, 1_000)
        return minutes, seconds, milliseconds

    def _get_active_list(self, ctx: "BizHawkClientContext", new_key: str, old_key: str) -> list:
        """Reads an active-category slot_data list, falling back to the pre-2026-08-11
        key name if the new one isn't present - BACKWARD-COMPAT SHIM added 2026-08-11,
        per direct user report: a seed generated with an apworld from before today's
        active/required split (rules.py's module docstring) has required_cups_in_order/
        required_time_trials_in_order/required_missions_in_order baked into its
        slot_data, not the new active_cups_in_order/active_time_trials_in_order/
        active_missions_in_order this file now reads everywhere else - a client
        connecting to such a seed with today's code would otherwise see every category
        as empty/inactive (`.get(new_key, [])` silently returning the default), even
        though cups/tracks/missions clearly work in-game and slot_data genuinely has the
        data under its old name. Confirmed via a real debug report: `active_cups=[]`
        despite the player's own YAML setting `randomize_cups: true` and having just won
        a cup live.

        Safe because of what the OLD key always meant: pre-split, a category was only
        ever in required_cups_in_order/etc. if it was part of the AP economy at all (the
        active/required distinction didn't exist yet - see rules.py's module docstring's
        very first "REDESIGNED 2026-08-06" note) - so for an old seed, "required" and
        "active" were always the exact same set, and reading the old key as this
        client's "active" list is exactly correct, not an approximation. Only the LIST
        itself falls back this way - required_cup_win_count/etc. (the win TARGET) were
        never renamed, so no fallback is needed for those.
        """
        slot_data = ctx.slot_data or {}
        value = slot_data.get(new_key)
        if value is not None:
            return value
        return slot_data.get(old_key, [])

    def _confirmed_locations_cache_path(self, ctx: "BizHawkClientContext") -> Optional[Path]:
        """Stable per-seed-per-slot path for this client's own persisted "confirmed via
        live detection" location set (SEVENTH bug fix, 2026-08-11 - see
        _load_confirmed_locations' docstring for why this exists at all). Uses
        Utils.cache_path (the standard AP per-user cache directory - see Utils.py), not a
        path relative to the current working directory, so it's found consistently
        regardless of where the client happens to be launched from.

        REAL BUG FIXED, 2026-08-24, per direct user report ("after restarting the
        BizHawk Client it said I had completed 0/8 cups when it should say 7/8"):
        this read `ctx.seed_name`, which is a plain CommonContext attribute that
        BizHawkClientContext (worlds/_bizhawk/context.py) never actually populates -
        it always stays None, inherited straight from CommonClient's own `self.
        seed_name = None` default. The BizHawk context instead stores the server's
        seed name under a DIFFERENT attribute, `server_seed_name` (set from the
        Connected packet's own "seed_name" field - see context.py). With the wrong
        attribute name, `getattr(ctx, "seed_name", None)` was ALWAYS None for this
        client, so this method ALWAYS returned None - meaning _persist_confirmed_
        locations silently no-opped on every single call (never even attempting
        the mkdir/write) and _load_confirmed_locations always returned an empty
        set. Confirmed live: the on-disk cache directory (Utils.cache_path(
        "mkds_confirmed_locations")) existed but contained zero files despite an
        extensive playthrough that legitimately won several cups - exactly the
        "0/8 instead of 7/8 after a restart" symptom, since a full client restart
        is the ONE case that can't fall back on the in-memory
        ctx.mkds_goal_confirmed_locations set surviving within one running process.

        Returns None if ctx.server_seed_name/ctx.slot aren't populated yet (before
        the server handshake completes) - callers already treat None as "nothing to
        load/save yet".
        """
        seed_name = getattr(ctx, "server_seed_name", None)
        slot = getattr(ctx, "slot", None)
        if not seed_name or slot is None:
            return None
        return Path(Utils.cache_path("mkds_confirmed_locations", f"{seed_name}_{slot}.json"))

    def _load_confirmed_locations(self, ctx: "BizHawkClientContext") -> set:
        """Loads this client's own persisted "confirmed via live detection" location set
        from disk - see _record_own_check's docstring for how it's written, and
        _check_goal_complete's docstring for why this exists instead of trusting
        ctx.checked_locations. Returns an empty set if there's no file yet (a genuinely
        fresh seed/slot) or if it can't be read for any reason (corrupt/missing file
        fails safe to "nothing confirmed yet", never to trusting server state instead).
        """
        path = self._confirmed_locations_cache_path(ctx)
        if path is None or not path.exists():
            return set()
        try:
            with open(path, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except (OSError, ValueError):
            return set()

    def _persist_confirmed_locations(self, ctx: "BizHawkClientContext") -> None:
        """Writes ctx.mkds_goal_confirmed_locations to disk - see _record_own_check.
        Best-effort: a write failure (e.g. a read-only cache directory) just means this
        session's progress won't survive a full client restart, which is strictly no
        worse than this feature not existing at all - never raises.

        REAL BUG FIXED, 2026-08-24, per direct user report ("after restarting the
        BizHawk Client it said I had completed 0/8 cups when it should say 7/8"):
        found via direct inspection that Utils.cache_path("mkds_confirmed_locations")
        existed on disk (so the mkdir line below has run at least once) but contained
        ZERO files - meaning every actual write has been silently failing since this
        feature was added, with no way to ever find out why, since only OSError was
        caught (and logged nowhere even then). Widened to catch and log ANY exception
        (still never raises further, same contract as before) so the next failure
        actually shows up in the client's own log instead of vanishing - if it's
        something other than a plain OSError (a bad path, a serialization issue,
        etc.), this is the only way to ever find out what.
        """
        path = self._confirmed_locations_cache_path(ctx)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sorted(ctx.mkds_goal_confirmed_locations), f)
        except Exception:
            logger.exception(
                f"[MKDS debug] failed to persist confirmed locations to {path} - "
                "progress won't survive a full client restart until this is fixed"
            )

    async def _send_checks(self, ctx: "BizHawkClientContext", location_names: list) -> None:
        """The one place every check this client detects gets sent from.

        REAL BUG FIXED 2026-11-16: each detector used to call ctx.send_msgs directly and
        treat the check as delivered. CommonContext.send_msgs silently returns without
        sending anything whenever the server socket isn't open, and every detected event
        here is a one-off (a finished race is never re-detected), so a check detected
        during even a momentary server disconnect was lost for good - with the client
        log still saying it was sent.

        Now each check is recorded locally BEFORE the send is attempted: in
        ctx.locations_checked (CommonClient itself re-sends that set every time it
        (re)connects) and in this client's own on-disk record (_record_own_check, which
        also survives a full client restart). _resend_unacknowledged_checks then keeps
        re-sending anything the server hasn't acknowledged yet.
        """
        if not location_names:
            return
        location_ids = [location_table[name].code for name in location_names]
        for location_id in location_ids:
            ctx.locations_checked.add(location_id)
            self._record_own_check(ctx, location_id)
        await ctx.send_msgs([{"cmd": "LocationChecks", "locations": location_ids}])
        logger.info(f"[MKDS debug] sent checks for {location_names!r}")

    async def _resend_unacknowledged_checks(self, ctx: "BizHawkClientContext") -> None:
        """Re-sends any check this client has detected (this session or, via the on-disk
        record, an earlier one) that the connected server still lists as missing - see
        _send_checks. Throttled; a duplicate LocationChecks is a documented no-op."""
        if not ctx.slot_data or not ctx.missing_locations:
            return
        ctx.mkds_resend_countdown = getattr(ctx, "mkds_resend_countdown", 0) - 1
        if ctx.mkds_resend_countdown > 0:
            return
        ctx.mkds_resend_countdown = 10  # polls
        if not hasattr(ctx, "mkds_goal_confirmed_locations"):
            ctx.mkds_goal_confirmed_locations = self._load_confirmed_locations(ctx)
        unacknowledged = sorted(
            (ctx.mkds_goal_confirmed_locations | ctx.locations_checked) & ctx.missing_locations
        )
        if unacknowledged:
            logger.info(f"[MKDS debug] re-sending {len(unacknowledged)} unacknowledged check(s)")
            await ctx.send_msgs([{"cmd": "LocationChecks", "locations": unacknowledged}])

    def _record_own_check(self, ctx: "BizHawkClientContext", location_code: int) -> None:
        """Marks a location as confirmed via THIS client's own live game-state detection
        - called right after every LocationChecks send this file makes (races, cups,
        missions, time trials). See _check_goal_complete's docstring for why goal
        completion counts against this set instead of trusting ctx.checked_locations
        directly on every poll.

        REDESIGNED 2026-08-11 (SEVENTH bug fix, per direct user direction: "Update the
        logic to force the player to complete the event for it to count towards the
        goal. This is to prevent /collect when somebody else goals their game and takes
        the item for winning a cup or clearing a mission/time trial"): the lazy seed
        below now loads from this client's own on-disk record (_load_confirmed_
        locations) instead of ctx.checked_locations - see that method's docstring for
        the real gap this closes. Also persists to disk after every add, so genuine
        progress survives a full client restart (not just a reconnect within the same
        running process, which is all the in-memory ctx.mkds_goal_confirmed_locations
        set on its own could ever survive).
        """
        if not hasattr(ctx, "mkds_goal_confirmed_locations"):
            ctx.mkds_goal_confirmed_locations = self._load_confirmed_locations(ctx)
        ctx.mkds_goal_confirmed_locations.add(location_code)
        self._persist_confirmed_locations(ctx)

    async def _check_goal_complete(self, ctx: "BizHawkClientContext") -> None:
        """Sends ClientStatus.CLIENT_GOAL once enough of each active category's REQUIRED
        locations show up as CONFIRMED - REDESIGNED 2026-08-06, removing a real design
        flaw (see items.py's module docstring): an earlier version counted a received
        fungible "Trophy" item instead, but since Trophy copies were ordinary shuffled
        Progression items, the fill algorithm could place any given copy at ANY reachable
        location - not necessarily the specific cup/track/mission it was "for" - so the
        goal could in principle be satisfied without the player actually completing that
        many cups/tracks/missions themselves.

        REAL BUG FIXED 2026-08-07, per direct user report ("another player goaled their
        game, and it sent me the cup I need to beat my game but instead of letting me
        play the cup to goal, it immediately goaled my game"): this used to read
        ctx.checked_locations directly on every poll - server-synced state that is
        SUPPOSED to be scoped to only this player's own checked locations per
        Archipelago's protocol (CommonClient.py's Connected/RoomUpdate handling), but
        clearly wasn't behaving that way here. Rather than rely on that scoping being
        correct (this file had no way to independently verify it, and had no debug
        logging on this path at all until now - added below for future diagnosis),
        goal-completion now counts against ctx.mkds_goal_confirmed_locations instead: a
        set seeded ONCE (via _record_own_check, on first use) from whatever
        ctx.checked_locations already contained - i.e. progress legitimately earned via
        THIS SAME client's own detection logic in a PRIOR session, which is the only way
        one of these specific top-tier locations can ever have been checked for this
        player - and grown ONLY by this client's own confirmed sends from then on. A
        location that becomes "checked" server-side mid-session through any means OTHER
        than this client's own live detection can no longer count toward the goal until
        a fresh reconnect re-establishes the baseline. This is a defense-in-depth fix
        matching the user's literal request; the underlying mechanism that let another
        player's action affect this player's checked_locations was not itself
        identified (no debug log exists for this path from before this fix), so please
        report back if this still happens - the new debug logging below should make the
        exact numbers visible next time.

        SEVENTH REAL BUG FIXED, 2026-08-11, per direct user direction ("Update the logic
        to force the player to complete the event for it to count towards the goal. This
        is to prevent /collect when somebody else goals their game and takes the item
        for winning a cup or clearing a mission/time trial"): the mechanism behind the
        earlier cross-player report is now understood - Archipelago's server-side
        `/collect` command (and collect_mode "auto"/"auto-enabled", which runs it
        automatically the moment ANY player using it goals) marks EVERY location across
        the WHOLE multiworld that holds an item destined for the collecting player as
        CHECKED, in whichever player's world that location actually lives in
        (MultiServer.py's collect_player -> register_location_checks) - not just the
        collecting player's own locations. If the fill algorithm ever placed another
        player's item at, say, this player's own "Mushroom Cup - Win", that OTHER
        player collecting their remaining items marks "Mushroom Cup - Win" checked in
        THIS player's ctx.checked_locations, with no connection to this player ever
        having played it.

        The existing mkds_goal_confirmed_locations defense (seeded once from
        ctx.checked_locations, grown only by this client's own detected sends) already
        blocks a /collect event that happens WHILE this client is connected - it never
        re-syncs from ctx.checked_locations mid-session. The gap was at the SEED itself:
        validate_rom deletes mkds_goal_confirmed_locations on every reconnect, forcing
        a reseed from ctx.checked_locations the next time this method or
        _record_own_check runs - and ctx.checked_locations is a persistent, server-side,
        per-slot set that already reflects any /collect event that happened BEFORE this
        connection (a previous session, or even before this player ever connected at
        all). A full client restart (not just a reconnect within one running process)
        would trust that server state again with no way to tell genuine progress apart
        from a collected one.

        Fixed by moving the seed source off ctx.checked_locations entirely:
        _load_confirmed_locations now reads a small on-disk JSON file
        (Utils.cache_path("mkds_confirmed_locations", ...)), written by
        _record_own_check every time THIS client's own live RAM-based detection
        actually fires a send - never populated by anything else. A location only ever
        counts toward goal completion if this exact client detected the player
        genuinely doing it at some point, in this session or an earlier one - a
        /collect-derived checked_locations entry, however it got there, is structurally
        incapable of ever appearing in this file. The tradeoff (disclosed, not hidden):
        genuine progress made through some OTHER means (a different client, or this
        cache file lost/moved) won't be recognized either - accepted deliberately,
        since "only count what I detected myself" is exactly what closes the /collect
        hole, and there's no way to have both without some form of local record like
        this one.

        REDESIGNED 2026-08-11 (see rules.py's module docstring's active/required split):
        used to treat "this category's active list is non-empty" as "this category is
        goal-required" (the two were always the same thing under the old design). Now
        gates each category's leg on its own required_*_win_count being > 0 instead -
        a category can have a non-empty active_*_in_order (randomized, sending checks)
        while its win_count is 0 (not part of THIS seed's goal), and that category must
        no longer block/gate completion at all in that case.
        """
        if getattr(ctx, "mkds_goal_sent", False):
            return

        slot_data = ctx.slot_data or {}
        active_cups = self._get_active_list(ctx, "active_cups_in_order", "required_cups_in_order")
        active_time_trials = self._get_active_list(ctx, "active_time_trials_in_order", "required_time_trials_in_order")
        active_missions = self._get_active_list(ctx, "active_missions_in_order", "required_missions_in_order")
        cup_target = slot_data.get("required_cup_win_count", 0)
        time_trial_target = slot_data.get("required_time_trial_win_count", 0)
        mission_target = slot_data.get("required_mission_win_count", 0)
        if not (cup_target or time_trial_target or mission_target):
            return  # slot_data not populated yet (not connected), or nothing is goal-required

        if not hasattr(ctx, "mkds_goal_confirmed_locations"):
            ctx.mkds_goal_confirmed_locations = self._load_confirmed_locations(ctx)
        checked = ctx.mkds_goal_confirmed_locations

        if cup_target > 0:
            done = sum(1 for cup in active_cups if location_table[f"{cup} - Win"].code in checked)
            logger.info(f"[MKDS debug] goal check: cups done={done}, target={cup_target}")
            if done < cup_target:
                return
        if time_trial_target > 0:
            done = sum(
                1 for track in active_time_trials
                if location_table[f"{track} - Staff Ghost Beaten"].code in checked
            )
            logger.info(f"[MKDS debug] goal check: time trials done={done}, target={time_trial_target}")
            if done < time_trial_target:
                return
        if mission_target > 0:
            done = sum(1 for mission in active_missions if location_table[f"{mission} - Clear"].code in checked)
            logger.info(f"[MKDS debug] goal check: missions done={done}, target={mission_target}")
            if done < mission_target:
                return

        ctx.mkds_goal_sent = True
        ctx.finished_game = True  # CommonClient re-sends CLIENT_GOAL on every (re)connect once set
        logger.info("[MKDS debug] goal complete - sending CLIENT_GOAL")
        await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
