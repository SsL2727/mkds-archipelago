# client.py
#
# BizHawk client integration. Structure follows worlds/_bizhawk's documented pattern
# (see reference/Archipelago/worlds/_bizhawk/README.md).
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
            await self._check_race_result(ctx)
            await self._check_cup_result(ctx)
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
        if race_config_addr is not None:
            course_fields = await bizhawk.read(ctx.bizhawk_ctx, [
                (race_config_addr + rom_addresses.RACECONFIG_OFFSET_INTERNAL_COURSE_ID, 4, rom_addresses.DOMAIN),
                (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUP_IDX, 4, rom_addresses.DOMAIN),
            ])
            course_id = int.from_bytes(course_fields[0], "little")
            cup_idx = int.from_bytes(course_fields[1], "little")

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
        if race_ended and is_real_placement and race_config_addr is not None and seen_in_progress:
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
                            for name in locations_to_send:
                                location_id = location_table[name].code
                                await ctx.send_msgs([{"cmd": "LocationChecks", "locations": [location_id]}])
                                self._record_own_check(ctx, location_id)
                                logger.info(f"[MKDS debug] sent check for {name!r}")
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
        """Detects an overall Grand Prix CUP result and sends the corresponding cumulative
        checks - a DIFFERENT event from _check_race_result's individual "{track} - 1st
        Place" (a cup's result is a points total across all 4 races, so winning the cup
        doesn't require winning every individual race, and vice versa). Confirmed live
        2026-08-04 against a real completed Mushroom Cup - see rom_addresses.py's
        StructTrophyResult section for the verification.

        REDESIGNED 2026-08-06, per user direction ("make winning a cup give 3 checks as
        well"): briefly cumulative across all three cup standings (Bronze-or-better,
        Silver-or-better, Gold each independently earning their own check), mirroring
        _check_race_result's own 3rd/2nd/1st Place pattern.

        REDESIGNED AGAIN 2026-08-06, per direct user bug report ("I finish third in a
        cup and didn't receive any checks. Just make first place get 3 checks."):
        Bronze/Silver-only finishes now send NOTHING - only an actual Gold (1st place
        overall) finish sends a check, and it sends all three ("{cup} - Bronze"/
        "Silver"/"Win") together. This sidesteps whatever was wrong with the
        Bronze-alone/Silver-alone paths (never root-caused - the report was "zero
        checks", not "wrong check") rather than chasing it, since the simpler
        Gold-only-but-all-three-at-once shape was what the player actually wanted here.
        The "{cup} - Bronze"/"Silver" locations still exist and still need their own
        unlock item to be reachable (rules.py) - only the CLIENT-side send condition
        changed, not the location table or access rules.

        The character/kart validity check (_is_run_legitimate) reads RaceConfig's
        racer_entries at the moment the ceremony is detected, same as
        _check_race_result - NOT YET LIVE-VERIFIED that RaceConfig.cur_race is still the
        just-finished race's data by the time the trophy ceremony shows (plausible, since
        nothing else should have loaded in between, but unconfirmed).

        REAL BUG FIXED (found via a live memory probe, 2026-08-06, against a real
        completed Leaf Cup that got no check): the range check allowed cup_idx up to 8
        inclusive, but CUPS (locations.py) only has 8 entries, valid indices 0-7 - a
        cup_idx of exactly 8 would have made `CUPS[cup_idx]` raise IndexError, uncaught
        by this method's only try/except (which is scoped to bizhawk.RequestFailedError
        in game_watcher). Fixed to <= 7.

        SECOND REAL BUG FIXED (found via three more live probes, 2026-08-06 - Shell Cup
        and Lightning Cup both won with correct gold/legitimate data yet produced zero
        debug output, meaning this method was returning before even its first log line):
        GLOBAL_TROPHY_RESULT_POINTER_ADDRESS dereferences to the SAME heap address across
        completely different cup ceremonies within one play session (confirmed live -
        Leaf, Shell, and Lightning Cup ceremonies all read trophy_ptr=0x02389040), so the
        old "trophy_ptr != last-seen-pointer" dedup could never detect a NEW ceremony
        after the first one it ever saw - once mkds_cup_check_sent latched True for cup
        A, every later cup B/C/etc. read the exact same trophy_ptr and got silently
        skipped by the `if ctx.mkds_cup_check_sent: return` guard, forever, for the rest
        of the session. (The trophy_ptr==0 "no ceremony showing" reset was meant to catch
        this in between ceremonies, but apparently doesn't reliably fire either - not
        confirmed why, only that relying on it was wrong in practice.) Dedup is now keyed
        on the (cup_idx, player_rank) VALUE PAIR itself instead of pointer identity - a
        genuinely different cup or placement is a different pair regardless of what
        address it's stored at, and re-reading the SAME already-handled pair on
        subsequent polls (the common case, since the results screen doesn't change frame
        to frame) is now what gets skipped instead. Debouncing (needing the same pair on
        two consecutive polls before acting, from the first fix) is preserved and applies
        BEFORE checking against the already-processed pair.

        THIRD REAL BUG FIXED, 2026-08-07, per direct user report: winning Lightning Cup
        (and separately, Banana Cup) both sent/logged "Mushroom Cup" instead. Root cause:
        TROPHYRESULT_OFFSET_CUP_IDX (StructTrophyResult's own cup_idx field) was NEVER
        actually confirmed against any cup other than Mushroom Cup itself (idx 0) - see
        its own comment in rom_addresses.py, "Confirmed live: read 0 for a real Mushroom
        Cup completion" - which is indistinguishable from "always reads 0 regardless of
        input", exactly the trap that turned out to be true. This ALSO silently broke the
        (cup_idx, player_rank) dedup key above: with cup_idx stuck at 0, two DIFFERENT
        cups finishing with the SAME player_rank would look like the exact same
        already-processed pair, meaning a later cup could be silently skipped entirely
        rather than misidentified - a second, worse consequence of the same bug. Fixed by
        reading cup_idx from RaceConfig instead (RACECONFIG_OFFSET_CUP_IDX, via the same
        race_config_addr already relied on for character/kart legitimacy at this exact
        moment - the user's own report confirmed "the car and driver are correct" at
        ceremony time, which is direct live evidence RaceConfig's data is still valid and
        fresh then, so its cup_idx should be equally trustworthy). This read now happens
        BEFORE the debounce/dedup check (not after, as character/kart legitimacy does),
        since the dedup key itself now depends on it.

        NEW VALIDATION ADDED 2026-08-09, per user direction ("make sure the previous 4
        tracks raced are the four in that cup before sending a check for winning it"):
        cross-checks the 4 races immediately preceding this ceremony against
        locations.TRACKS_BY_CUP[cup_name]. A new rolling ctx.mkds_recent_race_tracks
        history, which _check_race_result now maintains on every genuine race finish
        (see that method's own new section), is compared as a multiset (Counter,
        order-independent) rather than exact sequence against TRACKS_BY_CUP[cup_name]'s
        4 entries.

        Directly motivated by the THIRD bug above: RACECONFIG_OFFSET_CUP_IDX, read just
        above, replaced a field that turned out to always read 0 despite looking
        confirmed, and has itself only really been confirmed by one similar user report
        ("the car and driver are correct"). This adds a second, INDEPENDENTLY-detected
        signal - actual races, detected via a completely different code path in
        _check_race_result - that the ceremony's own cup_idx read can be cross-checked
        against, so the same category of always-reads-the-same-value bug can no longer
        silently slip through a second time undetected.

        REDESIGNED BACK TO CUMULATIVE, 2026-08-12, per direct user direction ("I also
        want to implement the checks for finishing 2nd, and 3rd in a cup"): Bronze-or-
        better now sends "{cup} - Bronze", Silver-or-better ALSO sends "{cup} - Silver",
        and an actual Gold ALSO sends "{cup} - Win" - restoring the FIRST redesign's
        original cumulative shape (mirrors _check_race_result's own cumulative 3rd/2nd/
        1st Place pattern), reverting the SECOND redesign's Gold-only restriction. That
        restriction was a workaround for a report of zero checks on a Bronze finish that
        was NEVER actually root-caused (see that redesign's own docstring - "This
        sidesteps whatever was wrong... rather than chasing it"). Every genuinely
        different bug found and fixed SINCE that report - the cup_idx misread (THIRD
        bug), the trophy-ceremony dedup keying (SECOND bug), and the 2026-08-09/2026-08-
        12 track-history validation and its own dedup-staleness fix (see
        _check_race_result's own bug section) - are all plausible actual causes of that
        original "zero checks" report, none of which are specific to Bronze/Silver
        finishes over Gold ones. Restoring cumulative sends now, with all of those fixes
        already in place, rather than continuing to avoid a class of bug that's likely
        already resolved.

        No new memory research was needed for this - CUP_RESULT_GOLD/SILVER/BRONZE/LOST
        (rom_addresses.py) were already defined and already being read into cup_result
        below; only the send condition itself needed to change.

        FOURTH REAL BUG FIXED, 2026-08-12, per direct user report ("redo the logic for
        sending checks for finishing 1st, 2nd, 3rd in a cup, still no checks send" -
        after the cumulative redesign directly above did NOT fix it) plus direct
        direction to check mkds-re ("look through the data mine"). Root cause: this
        method's entire cup-idx/player-rank detection was reading from
        GLOBAL_TROPHY_RESULT_POINTER_ADDRESS, which turns out to have NEVER been a real
        mkds-re symbol - searching re-export/include/mkds-eu.h for that address (or
        anything near it) finds nothing; it falls in a gap between two real documented
        globals (g_BankEgg1MapObject/g_Shine16MapObject) surrounded on every side by
        StructMapObject* pointers for unrelated map decoration props. The original 2026-
        08-04 "live confirmation" (Mushroom Cup, 1st place: cup_idx=0, player_global_
        rank=0, both "matching" the screen) is now understood to have been the exact same
        trap that separately fooled TROPHYRESULT_OFFSET_CUP_IDX's own later-debunked
        confirmation (THIRD bug above) - testing only the one case where "real data" and
        "zeroed/garbage memory" read identically. See rom_addresses.py's own comment on
        GLOBAL_TROPHY_RESULT_POINTER_ADDRESS for the full account.

        Replaced with StructM (mkds-re, g_GlobalM - a REAL confirmed extern symbol at EU
        0x02174E20) - a heap-allocated, 2-player-aware results-screen controller
        (constructed via InstanceStructM per mkds-re, confirming it's freshly allocated
        per screen instance, same pattern as RaceConfigManager/RaceStatus) whose own
        fields include some_cup_idx/gp_rank/player_global_rank (offsets 0x40/0x44/0x48)
        directly, immediately followed by the on-screen message pointers and unlock-
        notification state for that same ceremony - exactly the right field cluster for
        "the trophy ceremony", not a coincidental resemblance. Neither RaceConfig (0x1E8
        bytes) nor RaceStatus (0x524 bytes) has any field resembling an overall cup
        result at all - confirmed by reading their complete real layouts in mkds-re
        first, before concluding StructM was the right place to look. cup_idx is now
        read from StructM directly too (replacing the THIRD bug's RaceConfig-based
        workaround, which was only ever confirmed by one similar user report) - StructM's
        own cup_idx and RaceConfig's should normally agree during a real ceremony, but
        StructM's is authoritative here since it's the field actually tied to the result
        being displayed, not just "whatever RaceConfig still happens to hold".

        NOT YET LIVE-VERIFIED - this is a static-analysis-only fix (no live BizHawk
        access in this environment) - please report back after testing.

        FIFTH REAL BUG FIXED, 2026-08-12, per direct user report against the StructM fix
        directly above: BOTH a Bronze (3rd place) finish AND a Gold (winning) finish still
        sent no check. The Bronze report's own debug log showed every gate (is_active,
        tracks_match, is_run_legitimate) reading True all the way through - the log simply
        stops right where the send should have logged next. The Gold report's log was even
        more telling: not a single line from this method appeared that poll, yet the
        following _check_goal_complete call already showed a cup counted done - direct
        evidence a PRIOR poll's processing was cut short partway through, silently.

        Root cause: `ctx.mkds_cup_last_processed_result = current_result` was committed
        immediately after reading cup_result - BEFORE cup_name/active_cups is even looked
        up, let alone before race_config_addr/character/kart are read or the send is
        attempted. Several more bizhawk.read() calls (any of which can raise
        bizhawk.RequestFailedError on a transient lag/timeout) still happen between that
        commit and the actual `ctx.send_msgs`. game_watcher's own try/except only catches
        RequestFailedError and, on catching it, aborts the REST of that game_watcher call
        too (matching the Gold report's log - _check_cup_result produced no output, but
        _check_goal_complete DID run on a later, unaffected poll). Once
        mkds_cup_last_processed_result is set, EVERY subsequent poll re-reads the same
        (cup_idx, player_rank) pair (the ceremony screen hasn't changed) and immediately
        matches it at the top of this method, returning silently forever - the send is
        never retried. This is the same "mark done before actually done" trap already found
        and removed elsewhere in this file (see _check_mission_result's FIFTH bug section,
        the win_seen latch).

        Fixed by wrapping everything from just after that commit to the end of the method
        in a try/except: on any exception, mkds_cup_last_processed_result is reset back to
        None (so the NEXT poll retries the whole thing fresh - mkds_cup_pending_result is
        untouched and will still match current_result, so the debounce doesn't need to
        re-confirm) and the exception is logged explicitly via logger.exception rather than
        ever silently eaten. Also added an explicit `locations_to_send` log line right
        before the send loop, so a future report can show conclusively whether the list was
        ever populated, independent of whether the "sent check for..." lines happen to get
        included in whatever the user pastes. If this still isn't the actual root cause,
        the next report will now carry either a concrete exception/traceback or definitive
        proof the send loop ran with an empty list - real progress either way, not another
        guess.

        SIXTH REAL BUG FIXED, 2026-08-12, per direct user report: "Mushroom Cup still
        doesn't send checks for completion, the individual tracks do." Root cause: a
        garbage/uninitialized StructM read is indistinguishable from a genuine (cup_idx=0,
        player_rank=0) reading - Mushroom Cup, 1st place - the EXACT same "reads as zero"
        trap that has already fooled TWO earlier trophy-detection mechanisms in this file
        (the THIRD and FOURTH bug sections above). If such a spurious reading ever gets
        "confirmed stable" (two consecutive matching polls) at ANY point before the
        player's real first Mushroom Cup Gold finish this session - e.g. during boot,
        menu navigation, or any other moment g_GlobalM happens to be a stale non-null
        pointer over zeroed/garbage content (the pointer check here is deliberately not a
        HEAP_RANGE check, see this method's own note on that) - it PERMANENTLY consumes
        the (0, 0) slot in mkds_cup_last_processed_result, so the genuine completion later
        producing that exact same pair is silently treated as "already handled" and never
        sent. Only Mushroom Cup combined with 1st place is exposed to this specific trap
        (every other cup/placement combination isn't all-zero, so garbage data can't
        collide with it) - matching the reported symptom exactly.

        Fixed by requiring cup_idx to match ctx.mkds_current_cup_idx - the cup
        _check_race_result has actually seen real races for this session (see that
        method's own SIXTH bug section) - BEFORE a StructM reading is even allowed to
        enter the pending/confirmed debounce pipeline. A ceremony should always correspond
        to the cup the player just finished racing, so this is a strictly safe assumption:
        a spurious reading occurring before any real race this session
        (ctx.mkds_current_cup_idx is still None) can never match, and so can never consume
        the dedup slot a later genuine completion would need.

        NINTH REAL BUG FIXED, 2026-08-12, per direct user report against the SIXTH/SEVENTH/
        EIGHTH fixes above: "First place worked, but second and third sent after the first
        2 races." (A Silver/2nd-place Mushroom Cup finish, following an earlier successful
        Gold Mushroom Cup finish in the same session, sent Bronze/Silver checks after only
        2 of the 4 races of that SECOND attempt.) tracks_match passed anyway - ctx.
        mkds_current_cup_tracks had never been cleared after the FIRST attempt concluded.
        Since cup_idx stayed the same (0) across both attempts, _check_race_result's own
        "reset on cup_idx change" (SIXTH bug fix) never fired between them, so the set
        still held all 4 tracks from attempt #1 - unioned with just 2 real races of
        attempt #2, still trivially "contains all 4". The SIXTH bug section's own docstring
        called carrying stale same-cup_idx data "harmless" - this report disproves that for
        TIMING specifically (it's still correct for VALUES - retries never corrupt WHICH
        tracks are recorded - but a ceremony validating against tracks from a DIFFERENT,
        already-concluded attempt is exactly the kind of false positive this whole
        validation exists to prevent).

        Fixed by clearing ctx.mkds_current_cup_tracks the moment tracks_match confirms a
        reading genuinely reflects a complete 4-track attempt (and also on a CUP_RESULT_
        LOST outcome, which equally concludes an attempt) - so a LATER re-attempt of the
        same cup_idx always starts its own fresh count, never inheriting an earlier one's.
        A snapshot (cup_tracks_snapshot) is taken before the try block and restored in the
        except handler alongside mkds_cup_last_processed_result, so the FIFTH bug fix's
        retry-on-exception guarantee still has the correct historical tracks available if
        this exact reading needs to be retried after a transient failure.
        """
        if not hasattr(ctx, "mkds_cup_last_processed_result"):
            ctx.mkds_cup_last_processed_result = None
            ctx.mkds_cup_pending_result = None

        ptr_bytes = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.GLOBAL_M_POINTER_ADDRESS, 4, rom_addresses.DOMAIN)]
        ))[0]
        global_m_ptr = int.from_bytes(ptr_bytes, "little")

        # Deliberately NOT a HEAP_RANGE check (mirrors GLOBAL_TROPHY_RESULT_POINTER_
        # ADDRESS's own documented lesson - see rom_addresses.py - a real user playtest
        # once showed that assumption wrong for this exact kind of pointer). A plain
        # non-zero check is the "probably nothing to look at" fast path; cup_idx/player_
        # global_rank plausibility plus the already-processed check below are what
        # actually protect against acting on stale/idle data.
        if global_m_ptr == 0:
            ctx.mkds_cup_pending_result = None
            return

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (global_m_ptr + rom_addresses.STRUCTM_OFFSET_CUP_IDX, 4, rom_addresses.DOMAIN),
            (global_m_ptr + rom_addresses.STRUCTM_OFFSET_PLAYER_GLOBAL_RANK, 4, rom_addresses.DOMAIN),
        ])
        cup_idx = int.from_bytes(fields[0], "little")
        player_rank = int.from_bytes(fields[1], "little")
        logger.info(f"[MKDS debug] StructM read: cup_idx={cup_idx}, player_rank={player_rank}")
        if not (0 <= cup_idx <= 7) or not (0 <= player_rank <= 7):
            ctx.mkds_cup_pending_result = None
            return  # doesn't look like real trophy data yet (struct may still be initializing)

        # EIGHTH bug fix, 2026-08-12, per direct user report: "Mushroom Cup still
        # doesn't send checks for completion, the individual tracks do." A garbage/
        # uninitialized StructM read is indistinguishable from a genuine (cup_idx=0,
        # player_rank=0) reading - Mushroom Cup, 1st place - the EXACT same "reads as
        # zero" trap that has already fooled TWO earlier trophy-detection mechanisms in
        # this file (see the THIRD and FOURTH bug sections above). If such a spurious
        # reading ever happens to get "confirmed stable" (two consecutive matching
        # polls) at ANY point before the player's real first Mushroom Cup Gold finish
        # this session, it PERMANENTLY consumes the (0, 0) slot in mkds_cup_last_
        # processed_result - so when the genuine completion later produces the exact
        # same pair, it's silently treated as "already handled" and never sent. Only
        # Mushroom Cup (cup_idx=0) combined with 1st place (player_rank=0) is exposed to
        # this specific trap, which matches the reported symptom exactly (other cups,
        # and other placements, aren't all-zero and so can't collide with garbage data
        # this way).
        #
        # Fixed by requiring cup_idx to match ctx.mkds_current_cup_idx - the cup
        # _check_race_result has actually seen real races for this session (see that
        # method's own SIXTH bug section) - BEFORE this reading is even allowed to enter
        # the pending/confirmed debounce pipeline at all. A ceremony should always
        # correspond to the cup the player just finished racing, so this is a strictly
        # safe assumption, not a loosening: a spurious reading occurring before any real
        # race this session (ctx.mkds_current_cup_idx is still None) can never match, and
        # so can never consume the dedup slot a later genuine completion would need.
        if cup_idx != ctx.mkds_current_cup_idx:
            ctx.mkds_cup_pending_result = None
            return

        current_result = (cup_idx, player_rank)
        if current_result == ctx.mkds_cup_last_processed_result:
            return  # already decided this exact outcome - avoid re-processing every poll

        if ctx.mkds_cup_pending_result != current_result:
            # Seen for the first time this poll - don't trust it yet (see docstring's
            # first fix). Wait for the NEXT poll to confirm the exact same pair.
            ctx.mkds_cup_pending_result = current_result
            return

        logger.info(f"[MKDS debug] cup result confirmed stable: cup_idx={cup_idx}, player_rank={player_rank}")

        result_table = (await bizhawk.read(
            ctx.bizhawk_ctx, [(rom_addresses.RACER_POSITION_TO_CUP_RESULT_TABLE_ADDRESS, 8, rom_addresses.DOMAIN)]
        ))[0]
        cup_result = result_table[player_rank]
        logger.info(f"[MKDS debug] cup_result={cup_result} (GOLD=0)")

        ctx.mkds_cup_last_processed_result = current_result

        # NINTH bug fix's rollback point (see below) - snapshot taken BEFORE the try
        # block, so it's always available in the except handler regardless of exactly
        # where within the try an exception happens to occur.
        cup_tracks_snapshot = ctx.mkds_current_cup_tracks

        # FIFTH bug fix (see this method's own docstring section): everything below is
        # wrapped in a try/except so a transient failure anywhere in here (most plausibly
        # a bizhawk.RequestFailedError from one of the several more reads still to come)
        # can never permanently strand this cup result behind the commit just above -
        # on any exception, the commit is undone and the exception is logged explicitly
        # instead of silently vanishing.
        try:
            if cup_result == rom_addresses.CUP_RESULT_LOST:
                # NINTH bug fix (see this method's own docstring section) - a real
                # ceremony concluded this attempt even though it wasn't a podium finish;
                # clear the track history so a later re-attempt of this same cup starts
                # its own tracking fresh rather than inheriting this attempt's.
                ctx.mkds_current_cup_tracks = set()
                return  # ceremony seen, but not a podium finish - nothing to send

            cup_name = CUPS[cup_idx]
            # REDESIGNED 2026-08-11 (see rules.py's module docstring's active/required
            # split): gated on active_cups_in_order (every cup Randomize Cups makes part
            # of the economy), NOT a goal-required subset - a cup can be randomized and
            # giving checks even when the seed's Goal doesn't use Cups at all. Whether a
            # cup ALSO counts toward the goal is now a separate question, handled entirely
            # by _check_goal_complete reading required_cup_win_count - this method's job
            # is just "did the player legitimately win this cup", unconditionally on that.
            active_cups = self._get_active_list(ctx, "active_cups_in_order", "required_cups_in_order")
            logger.info(
                f"[MKDS debug] cup_name={cup_name!r}, active_cups={active_cups!r}, "
                f"is_active={cup_name in active_cups}"
            )
            if cup_name not in active_cups:
                return

            # NEW 2026-08-09, per user direction ("make sure the previous 4 tracks raced
            # are the four in that cup before sending a check for winning it") - see
            # module docstring's second validation-layer section. Validates WHICH races
            # happened (independent of, and checked before, character/kart legitimacy
            # below, which validates WHO/WHAT was driven in them). A missing/incomplete
            # TRACKS_BY_CUP entry fails safe (the len(expected_tracks) == 4 check), so an
            # unpopulated or mismatched entry blocks that cup's checks rather than
            # wrongly sending one.
            #
            # REDESIGNED 2026-08-12 (_check_race_result's own SIXTH bug section has the
            # full account): used to compare a fixed-size "last 4 races" window
            # (Counter-based multiset equality) against expected_tracks, which a
            # completely ordinary mid-cup retry could break by evicting a genuinely
            # earlier track. Now compares against ctx.mkds_current_cup_tracks (a set of
            # every DISTINCT track raced since cup_idx last changed, OR since the last
            # ceremony for this cup_idx concluded - see this method's own NINTH bug
            # section for why the latter reset was also needed, on top of the cup_idx-
            # change one - a superset check, not equality, since retries are no-op adds,
            # not evictions). Also requires ctx.mkds_current_cup_idx to actually match
            # this ceremony's own cup_idx, as
            # a fail-safe: if _check_race_result never saw this cup's races at all
            # (current_cup_idx is still None or some other cup), the set can't possibly
            # satisfy this and the check correctly blocks rather than comparing against
            # an unrelated cup's leftover tracks.
            expected_tracks = TRACKS_BY_CUP.get(cup_name, [])
            current_cup_tracks = ctx.mkds_current_cup_tracks
            tracks_match = (
                len(expected_tracks) == 4
                and ctx.mkds_current_cup_idx == cup_idx
                and set(expected_tracks) <= current_cup_tracks
            )
            logger.info(
                f"[MKDS debug] cup track validation: current_cup_idx={ctx.mkds_current_cup_idx}, "
                f"current_cup_tracks={sorted(current_cup_tracks)!r}, "
                f"expected_tracks={expected_tracks!r}, match={tracks_match}"
            )
            if not tracks_match:
                return

            # NINTH bug fix, 2026-08-12, per direct user report: a Silver (2nd place)
            # Mushroom Cup finish sent its Bronze/Silver checks after only 2 of the 4
            # races of THAT attempt - tracks_match above passed anyway, because
            # ctx.mkds_current_cup_tracks had never been cleared after the PREVIOUS
            # (successful Gold) Mushroom Cup attempt earlier in the same session. Since
            # cup_idx stayed the same (0) across both attempts, _check_race_result's own
            # "reset on cup_idx change" never fired between them, so the set still held
            # all 4 tracks from attempt #1 - which, unioned with just 2 real races of
            # attempt #2, still trivially satisfied "contains all 4". The SIXTH bug
            # section's own docstring called this "harmless" - this report disproves
            # that: it's only harmless for VALUES (which tracks got raced), not for
            # TIMING (when a ceremony is allowed to validate against them). A genuinely
            # complete cup ceremony for THIS SPECIFIC attempt should only ever validate
            # against races that happened SINCE the previous ceremony for this same cup,
            # never carried over from an earlier, already-concluded one.
            #
            # Fixed by clearing ctx.mkds_current_cup_tracks here, immediately once
            # tracks_match confirms this reading genuinely reflects a complete 4-track
            # attempt - so ANY later re-attempt of this same cup_idx (ceremony or not)
            # starts its own fresh count, never inheriting this attempt's. Rolled back
            # (restored from cup_tracks_snapshot, taken before the try block) in the
            # except handler below alongside mkds_cup_last_processed_result, so the
            # FIFTH bug fix's retry-on-exception guarantee still has the correct
            # historical tracks available if this exact reading needs to be retried.
            ctx.mkds_current_cup_tracks = set()

            # race_config_addr is now read here rather than earlier (cup_idx no longer
            # comes from RaceConfig - see this method's own FOURTH bug section) - only
            # needed for character/kart legitimacy at this point.
            race_config_addr = await self._read_race_config_base(ctx)
            if race_config_addr is None:
                return
            player_driver_id = await self._read_player_driver_id(ctx, race_config_addr)
            logger.info(f"[MKDS debug] player_driver_id={player_driver_id}")
            character_name, kart_name = await self._read_driver_character_and_kart(
                ctx, race_config_addr, player_driver_id
            )
            legitimate = self._is_run_legitimate(ctx, character_name, kart_name)
            logger.info(
                f"[MKDS debug] character={character_name!r}, kart={kart_name!r}, is_run_legitimate={legitimate}"
            )
            if not legitimate:
                return

            # Cumulative, per the 2026-08-12 redesign above - Bronze-or-better/Silver-or-
            # better/Gold each independently earn their own check, same shape as
            # _check_race_result's own cumulative 3rd/2nd/1st Place pattern. Lower
            # cup_result value = better placement (GOLD=0, SILVER=1, BRONZE=2, LOST=3 -
            # see rom_addresses.py), so "at least as good as X" is cup_result <= X.
            locations_to_send = []
            if cup_result <= rom_addresses.CUP_RESULT_BRONZE:
                locations_to_send.append(f"{cup_name} - Bronze")
            if cup_result <= rom_addresses.CUP_RESULT_SILVER:
                locations_to_send.append(f"{cup_name} - Silver")
            if cup_result == rom_addresses.CUP_RESULT_GOLD:
                locations_to_send.append(f"{cup_name} - Win")
            logger.info(f"[MKDS debug] locations_to_send={locations_to_send!r}")

            for location_name in locations_to_send:
                location_data = location_table.get(location_name)
                logger.info(f"[MKDS debug] location_name={location_name!r}, found_in_table={location_data is not None}")
                if location_data is not None:
                    await ctx.send_msgs([{"cmd": "LocationChecks", "locations": [location_data.code]}])
                    self._record_own_check(ctx, location_data.code)
                    logger.info(f"[MKDS debug] sent check for {location_name!r}")
        except Exception:
            logger.exception(
                "[MKDS debug] _check_cup_result failed after marking cup result "
                "processed - resetting mkds_cup_last_processed_result so the next poll "
                "retries"
            )
            ctx.mkds_cup_last_processed_result = None
            ctx.mkds_current_cup_tracks = cup_tracks_snapshot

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
        """Detects a Mission Mode win via RaceStatus.mission_win_delay_counter
        (RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER, a u16 on RaceStatus itself - NOT
        per-driver) being nonzero. Sends the "- Clear" check (only - "3 Stars" tracking
        was dropped entirely, see locations.py/rules.py) unconditionally once the mission
        is confirmed goal-required. Reads cur_mission_level/cur_mission_stage via the
        same direct RACECONFIGMANAGER_ADDRESS pointer as _read_internal_course_id.

        Character/kart legitimacy REMOVED here, 2026-08-06, per user direction - unlike
        Cups/Races/Time Trials (freely player-chosen), Mission Mode's character/kart are
        predetermined by the game itself per mission (see mariokart.fandom.com/wiki/
        Mission_Mode - "only the starting characters each in their respective standard
        karts"), not something the player picks to legitimize, so gating on _is_run_
        legitimate no longer applies here. (This also retires the PopTracker "out of
        logic" mission overlay feature, which existed specifically to warn about this
        gate - see mkds-poptracker/README.md.)

        CONFIRMED LIVE end-to-end, 2026-08-06, after two real bugs found via a live
        memory probe (reference/ram_probe/probe.lua's READPTR command) against a real
        completed mission's results screen:
        (1) Originally kept a DriverStatus.flags_and_respawn_id bit
        (DRIVERSTATUS_FLAG_MISSION_WIN_DELAY) on the player's own driver-array slot. The
        probe showed that bit had ALREADY cleared back to 0 by the time this method could
        poll it (confirmed driver_id=0 was in fact the right slot - its IS_PLAYER bit was
        set - the bit itself is just too transient to catch by polling).
        RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER, by contrast, read a stable nonzero
        value across two probes taken seconds apart on that same results screen - this is
        what's used now, and it also means player_driver_id/the drivers[8] array aren't
        needed for mission win-detection at all anymore.
        (2) cur_mission_level/cur_mission_stage turned out to be 1-indexed in-game
        (level=1 IS "Level 1"), not 0-indexed as first assumed - a live win read back
        level=1/stage=1, confirmed by playtest to be "Level 1 Mission 1", not "Level 2
        Mission 2" as the old +1 formula produced. MISSION_OBJECTIVES_BY_LEVEL itself is
        still a plain 0-indexed Python list (see locations.py), so the raw 1-indexed
        values need -1 to index it, while the DISPLAY name uses them directly.

        Resets mkds_mission_win_seen whenever race_status_ptr changes (a new race/mission
        instance), not just when the counter reads back to 0 - guards against the
        possibility that this counter doesn't reset to 0 between attempts (unconfirmed
        either way; resetting on the instance boundary is correct regardless).

        REAL BUG FIXED, 2026-08-06, per direct user report ("some mission send a check
        when starting not completing"): a freshly-allocated RaceStatus's
        mission_win_delay_counter isn't reliably zero for every mission - for at least
        some of them, the very first read after entering already comes back nonzero
        (originally assumed to be leftover heap content, not a real win). Fixed by
        requiring an explicit CONFIRMED-ZERO reading for this race_status_ptr before a
        nonzero reading is ever trusted as a real win (mkds_mission_zero_confirmed,
        reset alongside mkds_mission_win_seen on every new instance).

        STILL BROKEN as of 2026-08-07, per direct user report ("missions are sending
        their check when the mission is started instead of after completion") - the
        "confirmed-zero" guard above did not hold. The FIRST attempted fix (require
        several consecutive zero polls instead of just one) was also shipped and ALSO
        did not hold. User-supplied debug output finally identified the real root cause:
        `[MKDS debug] mission win detected: level=255, stage=255` - 255 is not a valid
        level/stage (MISSION_LEVEL_COUNT=7, MISSIONS_PER_LEVEL=9), and the user
        separately confirmed these debug lines were appearing WHILE NOT EVEN IN A
        MISSION. This method was called unconditionally every tick regardless of game
        mode (game_watcher -> _check_race_result -> _check_mission_result, using
        whatever race_status_ptr happens to be active for ANY current race type), so
        RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER was being read - and trusted - even
        during Grand Prix/Time Trial races where that offset's contents mean something
        else entirely (or nothing at all). REAL FIX 2026-08-07: read cur_mission_level/
        cur_mission_stage FIRST, unconditionally, and only proceed with the win-delay
        counter (and all its dedup/confirmation bookkeeping) when they're in valid
        range - i.e. only trust this signal while genuinely inside Mission Mode. This
        directly explains BOTH halves of the reported bug: the false-positive lines the
        user saw came from a NON-mission race context where the "counter" was
        meaningless data, and any dedup state a false positive left behind is no longer
        possible to accidentally carry into a real mission attempt, since
        mkds_mission_win_seen/zero_confirmed/zero_streak are now reset (not just left
        alone) on every tick spent outside Mission Mode, not only when race_status_ptr
        changes.

        FOURTH REAL BUG FIXED, 2026-08-07, per direct user report: entering a NEW
        mission right after another, without ever leaving Mission Mode entirely (level/
        stage go straight from one valid mission to another, never through the invalid-
        255 "not in mission" state above), or retrying the SAME mission after failing
        it, could still send a check immediately on entry. Two contributing bugs fixed
        together:
        (1) The reset above only fired on a `race_status_ptr` change - if the game
        reuses the same RaceStatus allocation across back-to-back missions (plausible,
        since you never leave Mission Mode's own menu flow), a genuinely NEW mission
        (different level/stage) wouldn't reset the dedup state at all. Now keyed on
        (race_status_ptr, level, stage) together - ANY of the three changing resets.
        (2) Once `mkds_mission_zero_confirmed` became True, it stayed true FOREVER for
        that key (only a full reset ever cleared it) - so after a real mission's
        legitimate zero-then-nonzero win sequence played out once, literally ANY later
        nonzero blip sharing that same key (e.g. a failed attempt's own end-of-attempt
        sequence, or a retry's brief startup blip, neither of which necessarily changes
        the key) would be trusted immediately, with no fresh confirmation required. Now
        `zero_confirmed` is consumed (reset to False) on EVERY poll where the counter
        reads nonzero, whether or not that poll actually resulted in a send - a fresh
        MISSION_ZERO_CONFIRM_THRESHOLD-poll streak of zeros is required before trusting
        the NEXT nonzero reading, every time, not just once per key. This is a real
        improvement (removes a genuine "confirm once, trust forever" bug) but - given
        two previous attempts at this same underlying issue each missed something -
        NOT claimed to fully resolve the retry-after-fail case, since without a live
        probe there's no way to confirm failing a mission doesn't ALSO trigger the same
        counter (in which case the true fix would need a way to distinguish WIN from
        LOSE that hasn't been found yet).

        FIFTH REAL BUG FIXED, 2026-08-08, per direct user report ("when clearing
        mission 7-9 no check sent" - the same Wiggler boss mission that previously
        false-fired on entry): the FOURTH fix above only addressed dedup state leaking
        ACROSS different (ptr, level, stage) keys - it did nothing for a false-positive
        WITHIN a single fresh instance, which boss missions specifically still show
        (per that earlier report: the counter reads a real zero streak almost
        immediately on entering a boss stage, then goes nonzero as part of what's
        apparently the boss encounter's own intro/setup, well before the fight is
        actually won). The old `mkds_mission_win_seen` latch, once set by that early
        false trigger, was only ever cleared by observing `won` read False again - fine
        for regular missions (where the counter is 0 throughout ordinary gameplay), but
        if a BOSS mission's counter stays nonzero for the remainder of the encounter
        after that first false blip (plausible - never confirmed live either way),
        `win_seen` would latch True once and never unlatch, permanently blocking the
        real completion's send for the rest of that mission instance. Removed the
        `win_seen` latch entirely - replaced with a direct check against
        `ctx.checked_locations` (the real, server-confirmed state) immediately before
        sending: if the location isn't already checked, attempt the send, no matter how
        many times `won` has already read True for this same instance. A location
        that's already genuinely checked gets a harmless redundant LocationChecks
        message at worst (the protocol explicitly documents duplicates as a no-op - see
        docs/network protocol.md) - this can never again *permanently* block a real
        completion behind a stuck local flag, which is the guarantee that actually
        matters here. The zero-streak confirmation heuristic (still an imperfect guess
        at what actually distinguishes a real win from other transient nonzero states)
        is unchanged and still governs WHEN a send is attempted - it just no longer
        determines whether a LATER legitimate attempt remains possible.

        SIXTH REAL BUG FIXED, 2026-08-11, per direct user report ("when entering the
        missions 1-9 through 7-9 the check sends as soon as the mission start instead of
        when it is cleared" - all seven boss missions, not just 7-9): the zero-streak
        confirmation heuristic itself turned out to be satisfiable almost immediately on
        entering a boss mission specifically (a genuine zero reading right at entry,
        followed almost immediately by a false nonzero blip from the boss encounter's
        own intro/setup, well before the fight is won) - added a minimum elapsed-poll
        grace period since mission entry (mkds_mission_poll_count) as an ADDITIONAL,
        orthogonal gate on top of the existing zero-confirm mechanism.

        SEVENTH REAL BUG FIXED, same day, per direct user report with debug output that
        disproved the SIXTH fix's own premise: "No checks sent after winning a race,
        cup, mission or time trial", with `[MKDS debug] mission poll: level=2, stage=9,
        win_delay_value=121, won=True, zero_streak=0, zero_confirmed=False,
        poll_count=67 (min=20)` - a Level 2 Mission 9 (Eyerok boss) completion. Despite
        67 polls (well past the SIXTH fix's own 20-poll minimum) and a genuine win
        (won=True, a large win_delay_value consistent with a just-started results-screen
        countdown), zero_confirmed was STILL False - meaning win_delay_value had
        apparently never sustained 3 CONSECUTIVE zero readings at any point across the
        entire ~33+ second mission attempt. This directly contradicts the SIXTH fix's own
        working theory (a brief false nonzero blip near entry, with the counter
        otherwise reading a clean 0 the rest of the time) - the real picture, at least
        for this boss mission, looks more like the counter reads nonzero/noisy through
        much of ordinary gameplay, not just briefly at the start, which means the
        "confirm zero, then trust the next nonzero" precondition can permanently block a
        real completion's send instead of merely firing early - strictly worse than the
        FIFTH bug's original failure mode (checks never sending for some boss missions).

        Replaced the zero-confirm mechanism entirely (not layered further - a
        precondition that structurally can't be satisfied isn't made safer by adding
        more conditions alongside it, mirroring the FIFTH bug fix's own "remove, don't
        patch" reasoning for `win_seen`) with a SUSTAINED-WON requirement instead:
        `mkds_mission_won_streak` counts consecutive polls reading `won=True` (reset to 0
        on any `won=False` poll), and a send is attempted once that streak reaches
        MISSION_WON_CONFIRM_THRESHOLD - a symmetric idea to the removed zero-streak, just
        confirming the OPPOSITE transition (a brief nonzero blip won't sustain 3 polls in
        a row either, so this still defends against the original entry-time false-
        positive bug) without ever depending on the counter having read a clean 0 first,
        which the new evidence shows isn't reliable for at least some boss missions. The
        SIXTH fix's poll-count-since-entry minimum is kept as a second, independent
        defense against near-instant false positives (unaffected by this change, and
        still cheap insurance). The mission-key-based reset (FOURTH bug) is unaffected
        too - it still guards against state leaking across genuinely different mission
        attempts, orthogonal to whichever "is this really a win" heuristic runs within
        one instance. Also added observe-only logging of RACESTATUS_OFFSET_MISSION_
        RESULT (rom_addresses.py's u32 "Mission Mode win/loss result" field, never
        previously read anywhere in this file) alongside the existing fields - not yet
        acted on since its value encoding is still unconfirmed, but logging it now means
        the next debug report (if this fix also turns out imperfect) will finally show
        whether it's a cleaner, non-noisy alternative signal worth switching to.
        """
        race_config_addr = await self._read_race_config_base(ctx)
        if race_config_addr is None:
            return

        if not hasattr(ctx, "mkds_mission_seen_key"):
            ctx.mkds_mission_seen_key = None
            ctx.mkds_mission_won_streak = 0
            ctx.mkds_mission_poll_count = 0

        # EXTRA HARDENING 2026-08-08 (beyond what was asked, while already in this
        # neighborhood for _check_time_trial_result's own RACE_MODE_TIME_TRIAL fix):
        # race_mode is now ALSO checked here, not just level/stage range - see
        # rom_addresses.py's RACE_MODE_MISSION_RUN comment for how that value was
        # corroborated. level/stage validity alone was already a strong signal in
        # practice (this project's own debug output has repeatedly shown 255/255 when
        # genuinely outside Mission Mode), but combining it with the direct, positive
        # race_mode check costs one more read and makes the gate strictly harder to
        # satisfy by accident, not easier - can only make this MORE conservative, never
        # less. level/stage are still read regardless, since they're also needed below
        # to know WHICH mission.
        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_RACE_MODE, 4, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_LEVEL, 1, rom_addresses.DOMAIN),
            (race_config_addr + rom_addresses.RACECONFIG_OFFSET_CUR_MISSION_STAGE, 1, rom_addresses.DOMAIN),
        ])
        race_mode = int.from_bytes(fields[0], "little")
        level, stage = fields[1][0], fields[2][0]
        in_mission = (
            race_mode == rom_addresses.RACE_MODE_MISSION_RUN
            and 1 <= level <= len(MISSION_OBJECTIVES_BY_LEVEL)
            and 1 <= stage <= len(MISSION_OBJECTIVES_BY_LEVEL[level - 1])
        )

        if not in_mission:
            # Not currently in Mission Mode at all - RACESTATUS_OFFSET_MISSION_WIN_DELAY_
            # COUNTER is meaningless here (see docstring). Reset every tick, not just on a
            # key change, so nothing from outside Mission Mode can leak into a later real
            # mission attempt.
            ctx.mkds_mission_seen_key = None
            ctx.mkds_mission_won_streak = 0
            ctx.mkds_mission_poll_count = 0
            return

        mission_key = (race_status_ptr, level, stage)
        if mission_key != ctx.mkds_mission_seen_key:
            ctx.mkds_mission_seen_key = mission_key
            ctx.mkds_mission_won_streak = 0
            ctx.mkds_mission_poll_count = 0

        # SIXTH bug fix: minimum elapsed polls since ENTERING this specific mission
        # instance before ANY won=True reading is trusted - see docstring. game_watcher's
        # default cadence is ctx.watcher_timeout = 0.5s (worlds/_bizhawk/context.py) -
        # chosen to span several real seconds even at that ceiling (polling can only be
        # faster in practice, never slower), comfortably longer than any cutscene but far
        # shorter than any real mission/boss-fight duration, so this costs no
        # responsiveness for a genuine completion.
        MISSION_MIN_POLLS_BEFORE_WIN = 20  # ~10s at the 0.5s default watcher cadence
        ctx.mkds_mission_poll_count += 1

        fields = await bizhawk.read(ctx.bizhawk_ctx, [
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER, 2, rom_addresses.DOMAIN),
            (race_status_ptr + rom_addresses.RACESTATUS_OFFSET_MISSION_RESULT, 4, rom_addresses.DOMAIN),
        ])
        win_delay_value = int.from_bytes(fields[0], "little")
        # Observe-only for now (SEVENTH bug section) - logged so a future report can
        # finally reveal this field's value encoding; not yet used to gate anything.
        mission_result_value = int.from_bytes(fields[1], "little")
        won = win_delay_value > 0

        # SEVENTH bug fix: sustained-won requirement replaces the removed zero-confirm
        # mechanism - see docstring for why (the zero-streak precondition could never be
        # satisfied for at least some boss missions, permanently blocking their real
        # completion send rather than merely firing early). Symmetric idea, opposite
        # transition: a brief false nonzero blip won't sustain this many consecutive
        # polls either, so entry-time false positives are still caught.
        MISSION_WON_CONFIRM_THRESHOLD = 3  # consecutive in-mission won polls required
        if won:
            ctx.mkds_mission_won_streak += 1
        else:
            ctx.mkds_mission_won_streak = 0

        logger.info(
            f"[MKDS debug] mission poll: level={level}, stage={stage}, "
            f"win_delay_value={win_delay_value}, won={won}, "
            f"won_streak={ctx.mkds_mission_won_streak} (need {MISSION_WON_CONFIRM_THRESHOLD}), "
            f"poll_count={ctx.mkds_mission_poll_count} (min={MISSION_MIN_POLLS_BEFORE_WIN}), "
            f"mission_result_value={mission_result_value}"
        )

        if (
            ctx.mkds_mission_won_streak >= MISSION_WON_CONFIRM_THRESHOLD
            and ctx.mkds_mission_poll_count >= MISSION_MIN_POLLS_BEFORE_WIN
        ):
            objective = MISSION_OBJECTIVES_BY_LEVEL[level - 1][stage - 1]
            mission_name = f"Level {level} Mission {stage} - {objective}"
            # REDESIGNED 2026-08-11 (see rules.py's module docstring's active/required
            # split): gated on active_missions_in_order (every mission Randomize Mission
            # Mode makes part of the economy), not a goal-required subset - see
            # _check_cup_result's own note above for the same change.
            active_missions = self._get_active_list(ctx, "active_missions_in_order", "required_missions_in_order")
            if mission_name in active_missions:
                location_name = f"{mission_name} - Clear"
                location_data = location_table[location_name]
                if location_data.code not in ctx.checked_locations:
                    # REAL BUG FIXED, 2026-08-24, per direct user report ("checks
                    # stopped sending mid playthrough") - see _check_race_result's own
                    # matching fix for the full account: this send/record was never
                    # wrapped in a try/except, so any exception from ctx.send_msgs
                    # (other than bizhawk.RequestFailedError, the only thing
                    # game_watcher's own try/except catches) would propagate out of
                    # game_watcher uncaught, capable of halting ALL further polling for
                    # the rest of the session. No dedup state to roll back here (the
                    # `location_data.code not in ctx.checked_locations` guard already
                    # reads live server truth, so simply retrying next poll is safe on
                    # its own) - just needs to not escape and kill the loop.
                    try:
                        await ctx.send_msgs([{"cmd": "LocationChecks", "locations": [location_data.code]}])
                        self._record_own_check(ctx, location_data.code)
                        logger.info(f"[MKDS debug] sent check for {location_name!r}")
                    except Exception:
                        logger.exception(
                            "[MKDS debug] _check_mission_result failed while sending/"
                            "recording the check - will retry next poll"
                        )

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
                location_data = location_table[location_name]
                await ctx.send_msgs([{"cmd": "LocationChecks", "locations": [location_data.code]}])
                self._record_own_check(ctx, location_data.code)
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
        logger.info("[MKDS debug] goal complete - sending CLIENT_GOAL")
        await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
