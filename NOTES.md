# Technical notes

Implementation-side findings for the Mario Kart DS Archipelago world - the "why" and "how
we know" behind `rom_addresses.py` and the rest of `worlds/mkds/`. `Instructions.txt` is
the design spec; `rom_addresses.py` is the authoritative source for every confirmed
address/offset (each entry there carries its own confidence level and verification method
in its comment). This file covers what those two don't: architecture context, design
decisions worth remembering, and methodology traps to avoid repeating.

This is a condensed, actively-maintained reference, not a session log - superseded findings
and resolved incidents have been cut.

## Data sources and target ROM

- **Primary source: [github.com/XorTroll/mkds-re](https://github.com/XorTroll/mkds-re)**, a
  reverse-engineered decompile of the EU build - `re-export/include/mkds-eu-types.h` (struct
  layouts, exact field offsets) and `re-export/mkds-eu-symbols.x` (global addresses). Struct
  *layouts* are compiled-logic-derived and trustworthy; global *addresses* for actual
  variables/tables have been 100% reliable live; **function addresses have not** - see the
  ASM investigation section below.
- **Target ROM is EU (gamecode `AMCP`)**, not USA. Early development targeted USA with
  addresses empirically ported from mkds-re's EU values (guessed offsets, then live-tested) -
  that approach worked for some addresses (e.g. a flat `-0x20` shift for `g_GlobalMV`) but
  produced a genuinely unreliable result for `RaceConfigManager` (an empirical byte-offset
  from a different struct, which drifted under real play and once returned a
  wrong-but-plausible value matching an actual different track - confirmed live, not
  theoretical). Switched to EU once an EU ROM was available: every mkds-re address now works
  *directly*, no porting or guessing, and every single one has been immediately reliable in
  exactly the way the ported USA addresses were not. `validate_rom` requires `AMCP` exactly.
- Community cheat-code sources (gamemasterplc/codejunkies/neoseeker) only have broad
  "unlock everything" codes - no granular per-item codes exist anywhere; the full bit map in
  `rom_addresses.py` was derived from scratch (bisection testing on USA, carried over
  unchanged to EU since it's the same compiled logic at the same address).

## BizHawk client integration basics

- Memory domain for NDS/melonDS is **`"ARM9 System Bus"`** (confirmed via
  `pokemon_platinum.apworld`'s real, shipped source - a genuine BizHawk-via-NDS world,
  read directly rather than guessed). The raw cartridge header specifically needs the
  `"ROM"` domain instead - `"ARM9 System Bus"` doesn't reliably show it at a fixed address
  (can be shadowed by Instruction TCM remapping).
- Core calls: `bizhawk.read(ctx, [(address, length, domain)])`, `bizhawk.write`,
  `guarded_read`/`guarded_write` (guards against the target changing between read and write).
  A world's client subclasses `BizHawkClient`, implements `validate_rom`/`game_watcher`.
- A standalone BizHawk Lua investigation tool (not shipped in this repo) was used for live
  RAM investigation during development - watching trigger files and performing reads/
  writes/scans/hardware-watchpoint registration on command, driven externally rather than
  clicked through by hand (`READAT`, `FINDBYTES`, `SCANSTART`/`SCANDIFF`,
  `NARROWSTART`/`NARROWTOGGLE`/`NARROWDUMP`, `WATCHREAD`/`WATCHWRITE`/`WATCHEXEC`/`WATCHDUMP`/
  `WATCHCLEAR`, `PRESS`/`TOUCH`/`WAIT`/`REBOOT`/`SCREENSHOT`).
- A second, BizHawk-independent Python toolkit (also not shipped) handled static analysis
  directly against the ROM file: BLZ/LZ-Overlay decompression (a port of `Barubary/dsdecmp`'s
  reference implementation - the ARM9 binary and every overlay are compressed this way), NDS
  overlay-table/FAT parsing, resilient ARM/THUMB disassembly via `capstone`, and literal-pool
  cross-referencing (finding what code loads a given address as a PC-relative constant).

## Design decisions worth remembering

**Full category accessibility + fungible Trophy items (2026-08-06, replaced per-item
sequential unlock)**: every cup, time-trial track, and mission is a real AP location
whenever its category is part of the goal at all - not just a pre-chosen subset sized to
the configured required count. Per user direction: "even if one time trial is the
designated goal amount, all time trials must be accessible and give a check." The player
picks freely what to complete; only a plain COUNT of category-fungible Trophy items
actually received (`items.CUP_TROPHY_NAME`/`TIME_TRIAL_TROPHY_NAME`/`MISSION_TROPHY_NAME`)
satisfies completion - the standard Archipelago "any N of M" pattern
(`state.has(TROPHY_NAME, player, N)`, see `rules.py`'s `set_rules`). This entirely
replaces the earlier "position 0 free, every other position gated on its own directly-
named item" scheme described below (`_sequence_access_rule`, since removed). Individual
race placements (3rd/2nd/1st) and cup Silver/Bronze tiers remain bonus-only, same as
before: real checks along the way, never part of completion_condition. Cup wins are now
cumulative too (Bronze/Silver/Gold, mirroring race placements exactly) rather than a
single Gold-or-nothing check - see `client.py`'s `_check_cup_result`. Characters/Karts
are unaffected (still Useful, never access-rule-gated - see below).

**Bootstrap + Key gating layered back on top (2026-08-06, same day, second pass)**: per
direct follow-up feedback ("the new apworld starts with everything unlocked. The player
should only start with either 1 cup, time trial, or mission"), the "unlock order" that
was just removed above came back in a different shape. The "any N of M" full-
accessibility goal design is NOT reversed - every cup/track/mission in an active category
is still a real location and the goal is still a plain Trophy count - only the STARTING
reachability changed. Each ACTIVE category independently gets exactly ONE randomly-chosen
bootstrap location reachable with zero items (`rules.choose_category_bootstrap`, mirroring
`choose_character_unlock_order`/`choose_kart_unlock_order`'s own "random position, no item
needed" pattern) - every OTHER location in that category needs that category's own Key
item (`items.CUP_KEY_NAME`/`TIME_TRIAL_KEY_NAME`/`MISSION_KEY_NAME`), which opens the
ENTIRE rest of the category at once (not sequentially, unlike the original pre-"full
accessibility" design). If multiple categories are active, each gets its own independent
bootstrap + Key - three simultaneously-free starting locations if Cups + Time Trial +
Missions are all active, not one globally.

**A real capacity constraint forced an exception, found via a live `Generate.py` sweep
before shipping (not theoretical)**: Time Trial and Missions are THIN categories (exactly
1 location per track/mission, no tier multiplier the way Cups have via Win/Silver/Bronze x
4 tracks x 3 placements each). `__init__.create_items()` sizes each category's Trophy pool
to its own win TARGET now (not the full category list, unlike the first pass above) -
freeing room for the Key - but when target equals the full category size (an "_all" goal,
or a "_count" goal maxed to the category's full length), every one of that thin category's
locations is already claimed by a mandatory Trophy, leaving zero room for a Key at all.
Cups never hit this (120 locations across 8 cups vs. at most 9 mandatory items, always
abundant) - see the third pass below for how Time Trial/Missions resolve it now (this
capacity check was later generalized, not just a boolean anymore).

**Individual per-track/mission unlocking, capacity-solved per seed (2026-08-06, same day,
third pass)**: per a further direct follow-up ("don't unlock everything at once through
one item. Each time trial and mission should be unlocked individually"), the shared Key
from the second pass became a FALLBACK rather than the default for Time Trial/Missions
specifically (at this point Cups still used their own single shared Key - see the fourth
pass below for why that changed too). `rules.decide_unlock_modes` brute-forces, per seed,
whichever combination of three modes - `"individual"` (one directly-named Progression
item per non-bootstrap track/mission, `items.TRACK_UNLOCK_NAMES`/`MISSION_UNLOCK_NAMES` -
just the track/mission's own name, mirroring the OLDEST pre-2026-08-06 design and
Characters/Karts' own "one free by name, the rest individually named" shape),
`"shared_key"` (the second pass's design), `"open"` (the first pass's design, no gating
item at all) - actually fits this seed's real mandatory-item count within its real
location count, preferring individual over shared_key over open. Only 3x3=9 combinations
exist (Time Trial x Missions), so it just checks all of them rather than a hand-tuned
heuristic - guaranteed to find the actual best fit, and always finds SOME feasible
combination (`("open", "open")`'s demand is only each category's own win target, which can
never exceed that category's own location count by construction).
`world.time_trial_unlock_mode`/`mission_unlock_mode` (strings, replacing the second pass's
`time_trial_key_active`/`mission_key_active` booleans) hold the result.

**Cups join individual unlocking too, unconditionally (2026-08-06, same day, fourth
pass)**: per a further direct follow-up ("Cups should also be unlocked individually along
with drivers and karts. Everything should be unlocked individually"), Cups moved off the
shared "Cup Key" entirely - `items.CUP_KEY_NAME` no longer exists. Cups now use the exact
same one-directly-named-item-per-non-bootstrap-entry pattern as Characters/Karts and as
Time Trial/Missions' own default (`items.CUP_UNLOCK_NAMES` - just the cup's own name), but
UNCONDITIONALLY, with no fallback machinery of Cups' own: even the worst case (`cups_all`,
all 8 required) needs only 7 unlock items + 8 Trophy = 15 mandatory items against 120 real
cup-category locations (8 cups x 12 locations each - 3 own tiers + 4 tracks x 3
placements) - always comfortably capacity-safe, proven, not assumed. Cups' own mandatory
demand still feeds into `rules.decide_unlock_modes`' capacity accounting for Time
Trial/Missions (they all draw from the same global `location_count` pool), just as a fixed
input rather than something the solver chooses among modes for. Verified live: a 4-player
`Generate.py` run combining `cups_all` (the worst case for cups' own demand) with
Characters/Karts on, a modest-target combination goal expected to land on individual mode
across all three categories, a fully-maxed "everything at once" combination, and Time
Trial alone at max (the thinnest single-category case) all generated together without
error - `test.TestCupIndividualUnlock` is the direct reachability regression (mirroring
`test.TestIndividualUnlockWhenCapacityAllows`'s pattern for Time Trial/Missions) proving a
sample non-bootstrap cup (and its own tracks) is unreachable with zero items, stays
unreachable after receiving some OTHER cup's own item, and becomes reachable only once its
OWN specific item is received; `test.TestTimeTrialSharedKeyFallback`/
`MissionSharedKeyFallback` and the renamed `TestKartsWithThinCategoryNoLongerDeadlocks`
still cover the shared_key and open fallbacks for Time Trial/Missions specifically (Cups
never need either). **Superseded by the fifth pass immediately below** - once the Trophy
item was removed entirely, the shared_key/open fallback machinery this paragraph
describes turned out to be unnecessary too (see below) and was deleted; kept here only for
the historical record of how the capacity problem was first solved.

**All fungible "Trophy" items removed entirely - completion is now checked against real
location completion, not a received item count (2026-08-06, same day, fifth pass)**: per
direct user direction, correcting a real design flaw: "I do not want any item that counts
towards the goal. The only thing that counts towards the goal is complete the cup, time
trial, or the mission." The flaw: `items.CUP_TROPHY_NAME`/`TIME_TRIAL_TROPHY_NAME`/
`MISSION_TROPHY_NAME` were ordinary shuffled Progression items, so the fill algorithm
could place any given copy at ANY reachable location - not necessarily the specific
cup/track/mission it nominally represented - meaning a player could satisfy the goal by
receiving N Trophy copies from unrelated checks (or another player's world) without
actually completing that many cups/tracks/missions themselves. All three Trophy items and
their build_item_table() entries are gone; `rules.py`'s `completion_condition` now checks
`state.can_reach_location(...)` directly against each active category's required
locations (their own "- Win"/"- Staff Ghost Beaten"/"- Clear" locations), and
`client.py`'s `_check_goal_complete` (the real-time trigger that actually calls
`ClientStatus.CLIENT_GOAL`) was rewritten to read `ctx.checked_locations` directly against
each category's required win count, reviving the pre-"any N of M" design's own mechanism
(see this file's git history) rather than counting received items.

Two consequences worth remembering: (1) since `required_cups_in_order`/etc. are always
the FULL category (never a subset sized to the configured count -
`choose_goal_required_cups`/`_time_trials`/`_missions` haven't changed), generation-time
`completion_condition` ends up requiring the ENTIRE category reachable regardless of the
configured `required_cup_count`/etc - AP's logic-state solver has no way to represent "the
player will choose to stop after N of their own choosing", so this is a deliberate,
documented superset of the real requirement; the actual "any N of M" enforcement is purely
a client.py/real-time concept now. (2) Without a Trophy item competing for room, every
category's individual-unlock demand dropped to a flat `(M - 1)`, which is ALWAYS less than
its own `M` real locations - so the elaborate `rules.decide_unlock_modes` capacity solver
(and `items.TIME_TRIAL_KEY_NAME`/`MISSION_KEY_NAME`, its shared-Key fallback) became
unnecessary and was deleted entirely; Cups, Time Trial, and Missions all now
unconditionally use individual unlocking, no fallback of any kind, exactly like
Characters/Karts always have. Verified live: a 3-player `Generate.py` run (a fully-maxed
"everything at once" combination, `mission_mode_complete` alone with Characters/Karts on,
and a small `cups_count=2` seed) generated together without error, and the spoiler log
confirms zero remaining "Trophy" references anywhere.

**Two more real client.py bugs found and fixed the same day, both from direct live
playtesting**:
- Cup check-sending simplified: a Bronze-or-Silver-only cup finish was reported sending
  ZERO checks (the cumulative Bronze/Silver/Gold design from earlier the same day never
  got root-caused) - per direct user direction ("just make first place get 3 checks"),
  `_check_cup_result` now only sends anything on an actual Gold (1st place overall)
  finish, sending all three cup locations ("- Bronze"/"- Silver"/"- Win") together at that
  point - Bronze/Silver-only finishes send nothing, sidestepping whatever the original bug
  was rather than chasing it.
- Mission win false-positive on start: `_check_mission_result`'s win signal
  (`RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER` being nonzero) fired immediately on
  entering some missions, not on completing them - almost certainly leftover heap content
  at a freshly-allocated RaceStatus's memory (mkds-re's data offsets have otherwise been
  100% reliable, see this file's own methodology section, so this reads as an
  uninitialized-memory issue, not a wrong offset). Fixed by requiring an explicit
  CONFIRMED-ZERO reading for the current race_status_ptr before a nonzero reading is ever
  trusted as a real win (`mkds_mission_zero_confirmed`, reset alongside
  `mkds_mission_win_seen` on every new race instance) - not yet re-confirmed live by the
  user as of this note.

**PopTracker's progress counters, broken by the same-day Trophy removal, fixed and
delivered** (self-identified, not user-reported): the pack's `progress_cups`/
`progress_time_trial`/`progress_missions` "X/Y" overlays used to count RECEIVED Trophy
items (`mkds-poptracker/scripts/autotracking.lua`'s old `trophy_counts` table) - with
Trophy items removed apworld-side, that would have shipped permanently stuck at "0/0".
Fixed by generating a new `scripts/progress_categories.lua` mapping every top-tier
location name/id (cup "- Win", track "- Staff Ghost Beaten", mission "- Clear") to its
progress category, and switching `autotracking.lua` to count CHECKED locations via
`Archipelago:AddLocationHandler`/`Archipelago.CheckedLocations` instead of received
items - mirroring exactly what `worlds/mkds/rules.py`'s `completion_condition` and
`client.py`'s `_check_goal_complete` now check. Verified: pack regenerated
(`generate_pack.py`), all JSON parses and every referenced image exists, all `.lua`
files pass a brace/paren/bracket balance check, and `mkds-poptracker.zip` rebuilt
(package_version stays `0.12.0` - this is the first delivery of that version, bundling
both the cup-accessibility fix and this progress-counter fix together, since 0.12.0 was
never shipped on its own). Not yet live-tested against a real PopTracker install, same
honesty flag as the rest of this pack.

**PopTracker Time Trial/Missions still showed no "unlocked" state after delivery -
user-reported the next day, root-caused as an over-correction, fixed 2026-08-07**: the
0.12.0 delivery above still didn't show missions/time trials as unlocked. The user pointed
at a specific earlier point in the session ("go look at the code from around 2 am this
morning") - `git log`/`git show` on the one commit touching `mkds-poptracker`
(`a5a6767`, "rework PopTracker pack") confirmed that version had a genuine 3-stage
locked/unlocked/completed progressive-item design for Cups/Tracks/Missions. The
session's own third redesign pass (this same file, above) had reverted Time Trial/
Missions to a 2-stage format per a literal reading of "revert to the previous functioning
code" - but that reverted PAST the working 3-stage version to an even older design that
never showed "unlocked" at all, over-correcting rather than just fixing the two real Cup
bugs that prompted it. Fixed by restoring a 3-stage design (locked/unlocked/completed) for
Time Trial/Missions, reusing the pack's real per-track/mission artwork (grey `img_mods`
tint for locked, full color for unlocked, the generic checked icon for completed) rather
than the 2 am version's generic placeholder art. This also fixed a real latent bug: Time
Trial/Mission unlock items were never looked up by `ITEM_NAME_TO_CODE` at all, so
receiving one was silently a no-op regardless of display format - see
`mkds-poptracker/scripts/progressive_item_codes.lua` (new) and `autotracking.lua`'s
`onItemReceived`/`activate_bootstrap_progressive`.

**`mkds-poptracker/generate_pack.py` was found missing from disk while investigating the
above** (never committed - `git log -- mkds-poptracker` shows only one historical commit,
predating most of this session's redesigns; everything since was uncommitted working-tree
state, and the file was apparently lost partway through an earlier edit this session,
root cause not identified). Reconstructed from scratch by reverse-engineering the
still-present, still-correct generated output on disk (`items/items.json`,
`locations/*.json`, `maps/maps.json`, `scripts/*.lua`) cross-referenced against
`worlds/mkds`'s own source tables - real MKDS artwork filenames (`CHAR_ICON`/`KART_ICON`/
`TRACK_ICON`/`MISSION_ICON`/`CUP_ICON`) were extracted directly from the last-known-good
`items.json` rather than re-guessed. Verified before layering the 3-stage fix on top: every
regenerated file except `items.json` itself (which was expected to change) came out
byte-identical (JSON/Lua) or pixel-identical (`cups_grid.png`/`gp_placements_grid.png`,
diffed via `PIL.ImageChops.difference`) against the pre-reconstruction output.
`mkds-poptracker.zip` rebuilt and delivered at `package_version` `0.13.0`. Lesson: this
project's git history discipline (commit real milestones, not just deliver zips) has a
real gap here - `mkds-poptracker/` has had exactly one commit across dozens of redesign
passes this session, which is why nothing could be recovered from git when a file went
missing.

**All 36 real karts are individually unlockable** (`items.KARTS`, wiki-cross-verified
against mkds-re's real `KartId` enum - see `rom_addresses.KART_ID_TO_NAME`), each usable
by any character (mkds-re confirms no engine-level kart/character pairing restriction).
Supersedes an earlier design that collapsed everything to a single shared "Standard
Kart" item - see "All 36 karts individually unlockable" below for the redesign and a
real fill-deadlock bug (pre-existing in that earlier design, not introduced by the
expansion) found along the way.

**Time Trial track access is derived entirely from Grand Prix cup-unlock state** (no
independent per-track flag) - not directly relevant anymore since access itself is no
longer restricted either way (see below); tracks stay individually-named items purely for
the goal-logic layer (`rules.py`), same pattern as cups.

**Missions are unconditionally reachable whenever Mission Mode is part of the goal at
all** (like every category, per the 2026-08-06 redesign above). Randomize Mission Mode
still only controls whether Mission Mode participates in the AP economy at all - slot
shuffling (which mission occupies which level position) was dropped separately and stays
dropped; only *access* changed, not vanilla slot placement.

**`create_regions` only instantiates goal-required locations**, not the full ~198-location
table - matches Instructions.txt's actual design (non-required content isn't a real AP
location at all, not just "doesn't need an item"). If this ever changes, remember
`create_items`'s pool sizing and `rules.py`'s rule-iteration both currently assume it.

**REAL BUG FIXED 2026-08-07: `_is_run_legitimate` was reading the WRONG driver slot's
character/kart for races where the player isn't grid position 0** - user-reported
(`is_run_legitimate=False` despite confirmed-received items, then reproduced across
every cup, not just one). Root cause: `client.py` hardcoded `rom_addresses.
PLAYER_DRIVER_ID=0` everywhere it needed to know "which `drivers[]`/`racer_entries[]`
index is the player" - that constant's own comment already flagged the risk ("only
confirmed live for 2 races, both of which happened to read back 0... if client.py ever
needs this in a context where it could plausibly differ, read
`RACECONFIG_OFFSET_PLAYER_DRIVER_ID` live instead"), and this is exactly that case. Fixed
by adding `_read_player_driver_id` (reads `RaceConfig.player_driver_id` live off the
already-available `race_config_addr`) and threading its result through every callsite
that used to trust the hardcoded constant: `_check_race_result`'s own `place_driver_ids`
lookup (so a wrong slot no longer risks misidentifying which PLACE the player finished
in, not just which character/kart), `_check_cup_result`, and `_check_time_trial_result`.
Verified: unit tests (58/58, both dev copy and repackaged `.apworld`) and a relocate-
and-reload check confirming `world_version` `0.13.0` loads correctly from the zip. NOT
yet re-confirmed live by the user as of this note - the reasoning is solid (the
constant's own doc comment predicted this exact failure mode, and the user's symptom
matches it precisely) but this project's practice is to flag until actually re-tested.

**Mission check-on-start bug: root-caused and fixed 2026-08-07, second attempt** (the
first attempt - a 3-consecutive-zero-polls guard - also did not hold, per user
retest). The user's follow-up debug log was the key: `mission win detected: level=255,
stage=255` (255 is not a valid level/stage - max is 7/9), and the user explicitly
confirmed these debug lines appeared **while not even in a mission**. Root cause:
`_check_mission_result` was being called unconditionally every tick regardless of game
mode (it hangs off the same `race_status_ptr` used for Grand Prix/Time Trial), so
`RACESTATUS_OFFSET_MISSION_WIN_DELAY_COUNTER` was being read and TRUSTED even during
non-Mission race types, where that offset means something else (or nothing). Real fix:
read `cur_mission_level`/`cur_mission_stage` FIRST and only evaluate the win-delay
counter (and its zero-confirmation bookkeeping) while they're in valid range - i.e. only
trust this signal while genuinely inside Mission Mode. Dedup state now resets on EVERY
tick spent outside Mission Mode (not just on a `race_status_ptr` change), so a
false-positive from outside Mission Mode can no longer leak into a later real attempt.
Verified: unit tests (58/58, dev copy and repackaged `.apworld`) and a relocate-and-
reload check. NOT yet re-confirmed live - flagging per this project's established
practice, especially since the FIRST attempted fix for this same bug also failed live
testing.

**Character/kart legitimacy bug: the REAL root cause, found 2026-08-07 (the
`PLAYER_DRIVER_ID` fix above was real but incomplete)** - after that fix shipped, the
user's next debug log showed `player_driver_id=0` (correctly read live) and confirmed
the character/kart shown WAS what they were actually driving and that both items WERE
actually unlocked/received - yet `is_run_legitimate` still returned `False`. Root cause:
`validate_rom` set `ctx.items_handling = 0b001`, which per Archipelago's own network
protocol docs (`docs/network protocol.md`) means **"receive items sent from OTHER
worlds" ONLY** - it does NOT include items placed within the player's OWN MKDS world
(that requires 0b010 as well). An ordinary Fill placement can put any Character/Kart
item in the player's own world just as easily as anyone else's, so `ctx.items_received`
was silently missing every self-found copy - `_is_run_legitimate`'s `received_counts`
lookup would then read 0 for a genuinely-received item and fail legitimacy. In a
single-player game specifically, EVERY item is "from your own world," so `0b001` alone
would receive nothing beyond the free bootstrap entries at all - this is almost
certainly why it "worked two patches ago" (probably a different test context) and then
failed broadly once actually played. Fixed: `items_handling = 0b111` (matches the
"receive everything" pattern already used elsewhere in this codebase, e.g.
`CommonClient.py`'s own `/received` command). This is the higher-confidence fix of the
two found today - it's a documented protocol bitmask, not inferred behavior - but still
flagged unconfirmed pending live retest, same practice as everything else in this file.

**Four more real bugs found and fixed 2026-08-07, same day, from continued live
playtesting against the two fixes above:**

1. **Cup misidentification - winning Lightning Cup (and separately Banana Cup) both
   identified as Mushroom Cup.** `TROPHYRESULT_OFFSET_CUP_IDX` (StructTrophyResult's own
   cup_idx field) had only ever been live-confirmed against Mushroom Cup itself (idx 0) -
   indistinguishable from "always reads 0", which is exactly what it turned out to be.
   This also silently broke the `(cup_idx, player_rank)` dedup key `_check_cup_result`
   uses (two different cups finishing at the same rank looked like the same
   already-processed pair, so a later cup could be silently SKIPPED, not just
   misidentified). Fixed by reading cup_idx from `RaceConfig` instead
   (`RACECONFIG_OFFSET_CUP_IDX`), via the same `race_config_addr` already relied on for
   character/kart legitimacy at that exact moment - the user's own report confirmed "the
   car and driver are correct" at ceremony time, direct live evidence that struct's data
   is still fresh then. `rom_addresses.py`'s `TROPHYRESULT_OFFSET_CUP_IDX` now carries a
   loud "DO NOT USE" comment; nothing in `client.py` reads it anymore.
2. **Missions could still send a check immediately on entry** when going straight from
   one mission into another without leaving Mission Mode, or retrying after a fail.
   `_check_mission_result`'s dedup only reset on a `race_status_ptr` change - if the game
   reuses the same allocation across back-to-back missions, a genuinely new mission
   (different level/stage) wouldn't reset anything. Now keyed on
   `(race_status_ptr, level, stage)` together. Separately, once `zero_confirmed` became
   True it stayed true FOREVER for that key - now consumed/invalidated on every nonzero
   poll, requiring a fresh 3-poll zero streak before trusting the next nonzero again, not
   just once ever. Explicitly NOT claimed to fully resolve retry-after-fail specifically -
   two previous attempts at this exact bug each missed something, and without a live
   probe there's no way to confirm a FAILED attempt doesn't also trip the same counter
   (which would need a way to distinguish win from lose that hasn't been found yet).
3. **Completing a mission set on a real track could send that track's Time Trial check
   too** - confirmed via completing "Level 6 Mission 6" (staged on GCN Yoshi Circuit)
   also sending "GCN Yoshi Circuit - Staff Ghost Beaten". `_check_time_trial_result` had
   no way to tell a Mission Mode race-end from a genuine Time Trial finish when both
   happen to share a real course_id. Fixed with the same in-Mission-Mode gate
   `_check_mission_result` already uses (cur_mission_level/stage in valid range -> bail).
   This also plausibly explains a separately-reported symptom (Mission 4-9 "didn't send a
   check on completion but PopTracker showed it complete") if that mission's own
   win-delay false-positive (bug 2 above) fired early while this un-gated path was ALSO
   incidentally satisfied around the same time - not confirmed, but no longer possible
   either way now that both paths are gated.
4. **Goal fired immediately after another player's own goal completion, without this
   player having played the cup they still needed.** `_check_goal_complete` used to
   trust `ctx.checked_locations` (server-synced, supposed to be scoped to only this
   player's own checked locations per Archipelago's protocol) directly on every poll, and
   had NO debug logging at all - impossible to diagnose further from a single report.
   Added debug logging, and switched to a defense-in-depth design: goal completion now
   counts against `ctx.mkds_goal_confirmed_locations`, a set seeded ONCE per connection
   (reseeded fresh on every `validate_rom`, i.e. every reconnect) from whatever
   `ctx.checked_locations` already contained at that point, then grown ONLY by this
   client's own confirmed sends (`_record_own_check`, called from every location the
   game's own detection logic sends) for the rest of that connection. A location that
   becomes "checked" server-side mid-session through anything OTHER than this client's
   own live detection can no longer count toward the goal until a fresh reconnect
   re-establishes the baseline. The underlying mechanism that let this happen was not
   itself identified (no prior debug log existed for this path) - this satisfies the
   user's literal request as a safety net regardless of the exact original cause.

Verified (all four): unit tests (58/58, dev copy and repackaged `.apworld`), a real
2-player `Generate.py` sweep, and a relocate-and-reload check confirming `world_version`
`0.15.0` loads correctly from the zip. None of these four have been re-confirmed live by
the user as of this note - flagging honestly, especially given bug 2's fix is explicitly
a partial mitigation, not a proven resolution.

**Mission bug 2 (`win_seen` latch) confirmed still broken, root-caused further, and
FIFTH bug fixed 2026-08-08** - the FOURTH fix above (0.15.0) did not resolve it; the
user reported "when clearing mission 7-9 no check sent" (the same Wiggler boss mission
that previously false-fired ON ENTRY, per the THIRD bug's own report). Root cause:
FOURTH only addressed dedup state leaking ACROSS different (ptr, level, stage) keys - it
did nothing for a false positive WITHIN a single fresh instance, which boss missions
still show. The old `mkds_mission_win_seen` latch, once set by that early false
trigger, only ever cleared by observing the counter read 0 again - fine for regular
missions (0 throughout ordinary gameplay), but if a boss mission's counter stays nonzero
for the rest of the encounter after that first false blip (plausible, never confirmed
live), `win_seen` latches True once and never unlatches, permanently blocking the real
completion's send for that instance - explaining exactly "sent on entry, then silent on
the actual clear." Fixed by removing the `win_seen` latch entirely, replaced with a
direct `location_data.code not in ctx.checked_locations` check immediately before
sending - if not already checked, attempt the send regardless of how many times `won`
has already read True for this instance. A location already genuinely checked gets a
harmless redundant `LocationChecks` message at worst (the protocol documents duplicates
as a no-op). This can never again *permanently* block a real completion behind a stuck
local flag, which is the guarantee that actually matters - the zero-streak confirmation
heuristic (still just a guess at what distinguishes a real win from other transient
nonzero states) is unchanged and still governs WHEN a send is attempted, just no longer
whether a LATER attempt remains possible. Verified: unit tests (70/70 - 12 new, see
below), relocate-and-reload check, `world_version` `0.16.0`. Not yet re-confirmed live.

**Goal now forces the matching Randomize option on, instead of erroring, 2026-08-08**
(direct user request: "make it so that if missions or time trials are selected as a
goal, randomization is forced"). `MKDSOptions.validate()` used to `raise OptionError`
when a goal needed Mission Mode/Time Trial but the matching `randomize_*` option was
off - now it sets `.value = 1` on the relevant option(s) instead, using the exact same
"does this goal actually use this category" condition `rules.choose_goal_required_
missions`/`_time_trials` already use (so it can never force a category the goal doesn't
use). This also fixes a real latent bug the old error-based check had: with UNMODIFIED
DEFAULT options (`required_time_trial_count` defaults to 8, `required_mission_count` to
20, both nonzero, while `randomize_time_trial`/`randomize_mission_mode` default to off),
the old blanket "count is set but category is off" checks would raise an `OptionError`
even when the selected goal (`cups_count` is the default) doesn't use those counts at
all - i.e. the world's own untouched defaults could never actually generate. Removed
those two blanket checks entirely; the remaining checks (count-too-low for a goal that
needs it, combination goal with no category selected at all) still hard-error, since
there's no sensible value to auto-pick for those. Added 3 new tests (`TestGoalForcesMission
Randomization`/`TestGoalForcesTimeTrialRandomization`/`TestGoalCombinationForcesBoth
Randomization`) asserting the option ends up forced on and the category is genuinely
active (non-empty required list), not just silently accepted.

**RACE_MODE_TIME_TRIAL resolved via mkds-re headers, 2026-08-08/09, plus a real user-
authored validation layer merged in.** The user independently added a
`RACE_MODE_TIME_TRIAL = None` fail-safe placeholder (deliberately blocking all Time
Trial checks until resolved) to close a real hole in `_check_time_trial_result`'s
by-elimination detection: a solo 0-CPU VS race produces the identical race-end signature
Time Trial does. Resolved by checking `reference/mkds-re/re-export/include/mkds-eu-
types.h` directly (this project's established first move for exactly this situation,
already the source for `CharacterId`/`KartId`/`CupResult`/`DriverStatus_Flags`) - found
`enum RaceMode` immediately: `RaceMode_TimeAttack = 1` ("TimeAttack" is MKDS's internal
name for what the western localization calls "Time Trial"). Corroborated by direct
structural adjacency, not just a header lookup in isolation: `struct RaceConfig` (same
header) lays out `internal_course_id` (0x0), `cup_idx` (0x4), then `race_mode` (0x8) -
the first two are already independently live-confirmed elsewhere in this file, and
`race_mode` sits immediately after them at the exact offset already in use
(`RACECONFIG_OFFSET_RACE_MODE`). `RaceMode_MissionRun = 4` was a bonus find from the
same enum - applied to `_check_mission_result`'s own in-Mission-Mode gate too (now
requires `race_mode == RACE_MODE_MISSION_RUN` in addition to the existing level/stage
range check, strictly more conservative, never less).

Separately, the user built a genuinely new validation layer on top of an earlier
delivery (0.15.0, before this session's mission-latch fix) that hadn't yet been merged
back in: `_check_cup_result` now ALSO cross-checks that the 4 races immediately
preceding a cup ceremony were actually that cup's own 4 tracks, via a new rolling
`ctx.mkds_recent_race_tracks` history (`_check_race_result` appends to it on every
genuine race finish) compared as a multiset against `locations.TRACKS_BY_CUP[cup_name]`.
Directly motivated by the earlier `TROPHYRESULT_OFFSET_CUP_IDX` bug (a field that looked
confirmed but always read 0) - `RACECONFIG_OFFSET_CUP_IDX`, its replacement, has itself
only been confirmed by one similar user report, so this is a second, independently-
detected signal to cross-check against. The user's own implementation used a hand-
maintained local `CUP_TRACKS` dict for this (explicitly flagging it as a temporary
stand-in for `locations.TRACKS_BY_CUP`, which their working context didn't have access
to) - verified byte-for-byte identical to the real `TRACKS_BY_CUP` before merging, then
replaced with a direct import of it, removing the duplicate-copy drift risk entirely
rather than keeping a second hand-maintained table.

Merge required reconciling two independently-evolved branches of the same file (the
user's changes were layered on 0.15.0, this session's own work had continued to 0.16.0's
mission-latch fix and today's RaceMode confirmation) - verified: unit tests (70/70, dev
copy and repackaged `.apworld`), a real 2-player `Generate.py` sweep, and a relocate-and-
reload check confirming `world_version` `0.18.0` loads correctly from the zip. Per
explicit user direction this round, only the apworld was rebuilt/delivered - the
PopTracker pack was untouched (nothing in this batch touches `mkds-poptracker/`).

**2026-08-11: active/required split, two real client.py bugs, PopTracker "!" overlay +
Grand Prix grid rearrange.** A large batch, six real changes:

1. **RandomizeCups added** (`options.py`) - Cups previously had no on/off switch of their
   own (always active whenever the Goal used them); now mirrors RandomizeTimeTrial/
   RandomizeMissionMode exactly, including the same "Goal forces it on when needed"
   auto-correction in `MKDSOptions.validate`.
2. **Active/required split** (`rules.py`'s biggest architectural change since the
   2026-08-06 redesigns): per direct user direction ("if cups, time trials, or missions
   are on but not required for the goal, they are still randomized and send checks...
   modes can be on and randomized without counting towards the goal"). Previously
   `choose_goal_required_cups/_time_trials/_missions` answered "is this category active"
   and "how much does it count for the goal" together - a category could only ever be
   active if the Goal happened to use it. Split into `choose_active_cups/_time_trials/
   _missions` (purely each category's own Randomize option) and `choose_goal_cup_win_
   target/_time_trial_win_target/_mission_win_target` (purely the Goal + required_*_
   count). `world.required_cups_in_order`/etc. renamed to `active_cups_in_order`/etc.
   throughout `rules.py`/`__init__.py`/`client.py`/`test/__init__.py` (and the matching
   slot_data keys) - every ACCESS RULE / item-pool / required_locations consumer reads
   the active list; only `completion_condition` (rules.py) and `_check_goal_complete`
   (client.py) additionally gate on the win-count being > 0. New tests
   (`TestCupsActiveButNotRequiredForGoal`, `TestCupsWithSharedActiveButRequiredMissions`,
   `TestGoalForcesCupRandomization`) exercise the new decoupled configuration directly.
3. **REAL BUG FIXED: "After clearing Mushroom Cup, no checks sent"** - a regression from
   the 2026-08-09 `TRACKS_BY_CUP` cross-validation. `_check_race_result`'s per-race dedup
   (`mkds_race_check_sent`, reset only when `race_status_ptr` itself changed) assumed
   each of a cup's 4 races gets a freshly-reallocated `RaceStatus` - never actually
   confirmed, and evidently false: `g_GlobalMV` plausibly stays the SAME allocation
   across all 4 races of one Grand Prix attempt. Race 1 finishing set the dedup flag,
   silently skipping races 2-4 for the rest of the cup - never recorded into
   `ctx.mkds_recent_race_tracks`, so the new 4-track Counter validation could never
   match, permanently blocking every cup's Win/Silver/Bronze checks. This was also a
   PRE-EXISTING, previously-invisible bug (races 2-4 never sent their own placement
   checks either) that the new validation merely exposed. Fixed by keying "already
   processed this race" on `(race_status_ptr, course_id)` together instead of the
   pointer alone - each of a cup's 4 races necessarily has a distinct `course_id`, so a
   genuinely new race is recognized by its own identity regardless of whether the
   pointer changed. Not yet live-confirmed - flagged for the next playtest.
4. **SIXTH REAL BUG FIXED: all seven boss missions (Level N Mission 9) still send their
   check on entry, not on clear.** User-supplied debug log showed the zero-streak
   confirmation threshold satisfied almost immediately on entering a boss mission (a
   genuine zero reading right at entry), followed almost immediately by a false nonzero
   blip - apparently from the boss encounter's own intro/setup, well before the fight is
   won. This means the existing "confirmed zero, then trust the next nonzero" heuristic
   is fundamentally the wrong signal for boss missions specifically - no amount of
   raising the zero-streak threshold fixes it, since the false blip gets trusted the
   very next poll after however long confirmation took. Fixed with an orthogonal,
   root-cause-agnostic defense: a minimum elapsed-poll count since entering the mission
   instance (`mkds_mission_poll_count`, ~10s at the 0.5s default watcher cadence) is now
   required before ANY `won=True` reading is trusted, independent of the zero-streak
   bookkeeping - costs no responsiveness for a genuine completion (missions take far
   longer than that), but filters out an early false blip regardless of its exact cause.
   Also not yet live-confirmed.
5. **PopTracker "!" indicator restored, in a new form** - not the old retired "out of
   logic" mission overlay (which warned about a since-removed character/kart legitimacy
   gate on missions), but a new concept matching the active/required split: a "!" text
   overlay on any cup/track/mission that's unlocked-but-not-yet-completed AND whose
   category is actually goal-required. Time Trial/Missions (items.json progressive
   items) use the same `:SetOverlay` method the progress counters already rely on
   (confirmed working). Cups (real PopTracker locations+sections, not items.json
   entries) use the same API on a `@cup/Win` section object - NOT yet confirmed that
   `:SetOverlay` is available on that object type, flagged honestly in
   `autotracking.lua` pending a live test, matching this pack's established practice.
6. **PopTracker Grand Prix grid rearranged into 2 cup-columns** - per direct user
   request: left column top-to-bottom Mushroom/Flower/Star/Special, right column
   Shell/Banana/Leaf/Lightning (each cup's own row holding its 4 tracks), same overall
   656x336 canvas/position as before (`generate_pack.py`'s `build_gp_track_locations` -
   `row = cup_idx % 4`, `col = (cup_idx // 4) * 4 + track_idx`, reusing the exact same
   8-col/4-row bounding grid, not a new layout).
7. **SEVENTH REAL BUG FIXED: the `/collect` mechanism behind the earlier cross-player
   goal-completion report, now understood and closed at the root.** Archipelago's
   server-side `/collect` command (and `collect_mode` `auto`/`auto-enabled`, which runs
   it automatically the instant ANY player using it goals) marks EVERY location across
   the WHOLE multiworld holding an item destined for the collecting player as CHECKED -
   including locations that live in another player's own world, with no connection to
   that player ever having played them (`MultiServer.py`'s `collect_player` ->
   `register_location_checks`, confirmed by reading the real source this session). If
   the fill algorithm ever placed another player's item at, say, this player's own
   "Mushroom Cup - Win", that OTHER player collecting their remaining items marks it
   checked in THIS player's `ctx.checked_locations` directly. The existing
   `mkds_goal_confirmed_locations` defense (2026-08-07) already blocked this WHILE
   connected (it never re-syncs from `ctx.checked_locations` mid-session) - the real gap
   was at the SEED itself: `validate_rom` deletes that set on every reconnect, forcing a
   reseed from `ctx.checked_locations` - a persistent, server-side set that already
   reflects any `/collect` event from before this connection (a previous session, or
   even before this player ever connected). Fixed by moving the seed source off
   `ctx.checked_locations` entirely: `_record_own_check`/`_check_goal_complete` now read
   and write a small local JSON file (`Utils.cache_path("mkds_confirmed_locations",
   f"{seed_name}_{slot}.json")`) that ONLY ever gets populated by this exact client's
   own live RAM-based detection actually firing a send - never by anything server-
   reported. A `/collect`-derived `checked_locations` entry is now structurally
   incapable of ever counting toward this player's goal, however it got there.
   Disclosed tradeoff: genuine progress made through some OTHER means (a different
   client, or this cache file lost/moved) also won't be recognized - accepted
   deliberately, since "only count what this client personally detected" is exactly
   what closes the hole. Smoke-tested directly (no live BizHawk needed for this one -
   a fake-context harness confirmed: persists across a simulated restart, isolates
   correctly per seed+slot, and fails safe to an empty set when the handshake hasn't
   completed yet or the cache file is missing/corrupt).

Verified: unit tests (82/82, both dev copy and repackaged `.apworld`), three real
`Generate.py` runs (including a dedicated config exercising Cups+Time Trial active-but-
not-required alongside Mission Mode required), a direct smoke test of the new local
persistence helpers, a relocate-and-reload check confirming `world_version` `0.20.0`
loads correctly from the zip, and a JSON-validity/generate_pack.py self-review for the
PopTracker pack (`package_version` bumped to `0.14.0`) - no live BizHawk or PopTracker
install available in this environment, so items 3-6 (the two client.py detection bugs and
the two PopTracker display changes) are implemented and self-reviewed but NOT
live-confirmed; please report back after testing. Item 7 (the `/collect` defense) is
smoke-tested at the persistence-logic level but its interaction with a real live
BizHawk/server connection is likewise unconfirmed.

**2026-08-11 (same day, follow-up): first live debug report against 0.20.0 - two real
findings, one bug in each direction.** User report: "No checks sent after winning a
race, cup, mission or time trial", with debug output.

1. **NOT a bug - a version mismatch, now fixed with backward compatibility.** The
   race/cup lines showed `active_cups=[]`/`is_active=False` despite the player's own
   YAML (`mkds_0.18.yaml`) explicitly setting `randomize_cups: true` and the player
   having genuinely just won Lightning Cup (confirmed by the cup-result debug line
   itself). The YAML's own filename gave it away: this seed was generated with the
   OLDER 0.18.0 apworld, before today's active/required rename
   (`required_cups_in_order` -> `active_cups_in_order`, etc.) - the seed's slot_data
   still has the OLD key names baked in, and today's client.py was only ever looking
   for the NEW ones, so every `.get("active_cups_in_order", [])` silently fell through
   to its empty-list default. (Time Trial showed the identical symptom, just silently -
   `_check_time_trial_result` returns before logging anything when its active list is
   empty.) Fixed with a `_get_active_list` helper that reads the new key and falls back
   to the old one if absent - semantically exact, not an approximation, since pre-split
   the old key already meant exactly "this category is active" (see rules.py's module
   docstring's very first 2026-08-06 note - active/required didn't exist as separate
   concepts yet at that point in the project's history). Lets a client running today's
   code keep working against an already-generated older seed without forcing a
   regeneration (which would cost the player their in-progress run).
2. **REAL BUG in _check_mission_result, now fixed for real this time.** The mission
   line - `level=2, stage=9, win_delay_value=121, won=True, zero_streak=0,
   zero_confirmed=False, poll_count=67 (min=20)`, a Level 2 Mission 9 (Eyerok)
   completion - directly disproved the SIXTH fix's own working theory. 67 polls
   (~33+s, well past the SIXTH fix's 20-poll minimum) with zero_confirmed never once
   reaching True, on a genuine win: the counter apparently doesn't reliably sustain 3
   CONSECUTIVE zero polls at any point during a boss fight, not just briefly near
   entry as previously assumed - meaning the FIFTH bug's "confirm zero, then trust the
   next nonzero" precondition could permanently block a real completion instead of
   merely firing early, which is worse than the original bug. Replaced the zero-confirm
   mechanism entirely (not layered further, mirroring the FIFTH fix's own "remove, don't
   patch" reasoning) with a sustained-WON-streak requirement instead
   (`mkds_mission_won_streak`, 3 consecutive `won=True` polls) - symmetric idea, the
   opposite transition, still catches a brief entry-time false blip without ever
   depending on the counter reading a clean 0 first. The SIXTH fix's poll-count-since-
   entry minimum is kept as an independent second defense. Also started logging
   `RACESTATUS_OFFSET_MISSION_RESULT` (observe-only, never read anywhere in this file
   before) alongside the existing fields, so a future report can finally reveal whether
   it's a cleaner alternative signal.

Rebuilt and delivered as `world_version` `0.21.0` - verified: unit tests (82/82),
a direct smoke test of `_get_active_list` (5 cases: new-key seed, old-key-only seed,
neither present, new key present-but-legitimately-empty must NOT fall back, and
slot_data itself None), a real `Generate.py` run, and a relocate-and-reload check. Both
fixes are logic-level verified but not yet re-confirmed live against the player's
actual game - please report back, especially whether Mission Mode completions now send
correctly and whether Cups/Time Trial now correctly show as active against the
existing `mkds_0.18.yaml`-generated seed.

**2026-08-12: PopTracker item art pass.** Two direct user requests, both in
`mkds-poptracker/`:
1. Time Trial/Mission items.json entries went from 3 stages back to 2 - removed the
   `"img_mods": ["grey"]` locked-appearance override entirely (per direct user
   direction: PopTracker already defaults a progressive item's first stage to a locked
   look without it). `_progressive_item_3stage` -> `_progressive_item_2stage` in
   generate_pack.py; `autotracking.lua` gained a `progressive_unlocked` Lua table
   (mirrors the existing `cup_unlocked` one) to keep tracking "has the unlock item been
   received" for the "!" overlay's own logic, now that the visual stage alone no longer
   distinguishes it - see that file's own 2026-08-11 second-pass docstring entry for
   the full account.
2. Replaced the three small progress-counter icons ("Cups Progress"/"Time Trial
   Progress"/"Missions Progress" - previously just borrowing TRACKS[0]/MISSIONS[0]'s own
   art as a placeholder) with three user-supplied real MKDS renders/screenshot, dropped
   in `MKDS Images/` (`trophy.jpeg`, `time_trial.png`, `Mission.jpg`). No image-editing
   tool available in this environment, so background removal was done directly with
   PIL/numpy: trophy.jpeg's grey studio backdrop via a gradient-tolerant flood fill
   seeded from the image border (per-step color tolerance, not a single global
   threshold - needed since the backdrop is a smooth vignette, not one flat color, and a
   naive threshold would also cut into the trophy's own black/white checkered body);
   time_trial.png's solid black backdrop via a sharp brightness threshold with a small
   anti-aliasing ramp (an earlier attempt using raw brightness-as-alpha incorrectly made
   the pale wings/watch-face partially transparent too - fixed by thresholding instead
   of a proportional mapping). Mission.jpg was cropped down to just the "M" glyph
   (background kept, not asked to be removed). All three normalized to a shared 128x128
   canvas (aspect-preserved, transparently padded) and saved into `images/items/`
   (overwrote the old placeholder `MKDS_Mushroom_Cup_Gold_Trophy.png`, added
   `MKDS_Time_Trial_Progress_Icon.png`/`MKDS_Mission_Progress_Icon.png`). The cropping/
   background-removal script itself was a one-off, not added to generate_pack.py's own
   regenerable pipeline, since these are hand-placed source images rather than anything
   derived from worlds.mkds's own data.

Rebuilt and delivered as `package_version` `0.16.0` - verified: JSON validity, visual
inspection of each cutout composited against a checker background (confirms transparency
is real, not just an unrendered alpha channel), and items.json correctly pointing at the
three new files. No live PopTracker install available to confirm the 2-stage/
progressive_unlocked rework renders as intended - flagged the same way as every other
unconfirmed-live change in this pack.

**2026-08-12: live-test report on the 2-stage rework, a real cup-check bug, and 2nd/3rd
cup checks restored.** Two direct user findings against `world_version 0.21.0`/
`package_version 0.16.0`:

1. **Confirmed wrong: PopTracker does NOT default a progressive item's first stage to a
   locked look.** "Time trials and missions aren't updating, they only update after
   clearing a mission so the tracker goes from locked to cleared" - stage 0 rendered
   identically whether the unlock item had been received or not, so the previous day's
   2-stage simplification (removing `"img_mods": ["grey"]`) genuinely broke the
   unlocked-state feedback it was meant to keep working via an assumed PopTracker
   default. Reverted to the confirmed-working 3-stage design (`_progressive_item_
   3stage`, `img_mods: ["grey"]` on stage 0) - the SAME design a much earlier live test
   this session had already confirmed correct ("You had the working before"). The "!"
   indicator's `progressive_unlocked` Lua table (added specifically to compensate for
   the 2-stage design's lost distinction) is gone again - `update_needed_overlay` is
   back to checking `CurrentStage == 1` directly, same as before that detour.

   **Recovery note**: `mkds-poptracker/generate_pack.py` had gone missing from disk
   again by the time this revert started (same "accidentally lost" failure mode as the
   2026-08-07 incident this file's own docstring already documents - root cause still
   not identified, not caused by anything run this session). Recovered via `git checkout
   HEAD -- mkds-poptracker/generate_pack.py` (a real committed baseline existed, just
   predating this session's edits) and re-applied the three changes that baseline was
   missing on top of it: the Grand Prix grid cup-column rearrangement, the
   `PROGRESSIVE_ITEM_CATEGORY` table, and the three new progress-icon image paths -
   verified afterward that all three survived by re-running `generate_pack.py` and
   spot-checking its output.

2. **REAL BUG FIXED, "no checks were sent for clearing a cup":** found via code review
   (no debug log was provided this round) - `_check_race_result`'s `(race_status_ptr,
   course_id)` dedup key (2026-08-11's fix for races 2-4 of a cup being skipped) never
   cleared once set, so RETRYING the same track within one cup attempt would silently
   be skipped on the second finish - it would read as the exact same key as the first,
   already-processed attempt. Fixed by clearing the key whenever the game is not
   currently showing a genuinely-finished Grand Prix race (mirrors how every earlier
   per-race/per-mission dedup in this file already resets on a state transition, not
   just on identity).

3. **Cumulative Bronze/Silver/Gold cup checks restored**, per direct user request ("I
   also want to implement the checks for finishing 2nd, and 3rd in a cup"): reverted
   `_check_cup_result`'s Gold-only send condition (added 2026-08-06 as an unverified
   workaround for a "zero checks on a Bronze finish" report that was never actually
   root-caused) back to the original cumulative shape - Bronze-or-better sends
   `"{cup} - Bronze"`, Silver-or-better ALSO sends `"{cup} - Silver"`, Gold ALSO sends
   `"{cup} - Win"`. No new memory research needed - `CUP_RESULT_GOLD/SILVER/BRONZE/LOST`
   (rom_addresses.py) were already defined and already being read; only the send
   condition itself changed. Every other cup-related bug found and fixed since the
   original Gold-only workaround shipped (the cup_idx misread, the ceremony dedup
   keying, the 2026-08-09/2026-08-12 track-history validation and its own dedup fix
   above) makes the original "zero checks" report very plausibly explained by one of
   those, not by cumulative sending itself - offered as the reasoning for restoring it
   now rather than continuing to avoid a likely-already-fixed class of bug.

Rebuilt and delivered as `world_version` `0.22.0` / `package_version` `0.17.0` -
verified: unit tests (82/82), a real `Generate.py` run, a relocate-and-reload check, and
(for the PopTracker side) JSON validity plus confirming the GP grid rearrangement and
progress-icon wiring both survived the generate_pack.py recovery. Not yet re-confirmed
live - please report back on all three.

**2026-08-12 (same day, follow-up): 2-stage design restored, this time deliberately and
permanently.** The player supplied their own edited `items/items.json` (from their live
PopTracker install at `G:\Archipelago\poptracker\packs\mkds-poptracker\`) with the
locked/grey stage removed from every Time Trial/Mission progressive item, described it
as "the correct" file, and - after being asked directly, since this exact design had
just been reverted for reasons that seemed to still apply - confirmed both that this was
intentional ("removed the locked state") and that the exact format should be kept going
forward, not re-reverted. Re-applied the second pass's 2-stage design one more time:
`_progressive_item_2stage` (generate_pack.py), `progressive_unlocked` Lua table
(autotracking.lua) standing in for the lost CurrentStage distinction so the "!" overlay
still works. Verified the regenerated `items/items.json` is structurally identical
(order-sensitive equality check via `json.load`, all 146 entries) to the player's own
supplied file - not just "looks similar", an exact match. This time flagged explicitly
in-code as a deliberate, direct-user-confirmed choice, not to be silently reverted again
without being asked.

**`generate_pack.py` went missing from disk a THIRD time** during this same follow-up,
before any of the above edits could be reapplied - same unexplained failure mode as the
2026-08-07 and earlier-today incidents, still not caused by anything run in this
session (no `rm`/`git rm`/similar was ever issued against it). Recovered the same way as
before (`git checkout HEAD --`) and reapplied all FOUR cumulative changes this file now
carries (GP grid rearrangement, PROGRESSIVE_ITEM_CATEGORY table, the three progress-icon
image paths, and now 2-stage items) - verified each survived via the same techniques as
before (regenerate + inspect output). Given this has now happened three times in one
session with no self-inflicted cause identified, this is worth the user's own attention -
something outside this session (an editor, sync tool, antivirus, or similar watching/
touching this specific file on their machine) may be responsible; recommend committing
the working tree once satisfied with the current state, since a committed version is
what made every recovery possible so far.

Rebuilt and delivered as `package_version` `0.18.0` (apworld unchanged this round, still
`world_version` `0.22.0`) - verified: JSON validity and the structural items.json
equality check above. Not yet re-confirmed live in PopTracker itself (the player's own
edit was presumably tested locally before being shared, but the RE-generated file --
byte-for-byte equivalent in content, though not necessarily identical whitespace -- has
not been separately re-tested by them yet).

**2026-08-12 (later the same day): cup checks STILL not sending after every prior fix -
root cause finally found by checking mkds-re directly, per direct user direction ("look
through the data mine").** `GLOBAL_TROPHY_RESULT_POINTER_ADDRESS` (0x0217B200) - the
address `_check_cup_result` had relied on since 2026-08-04 for the trophy ceremony's
player_global_rank (and, briefly, its cup_idx) - turns out to have **never been a real
mkds-re symbol**. Searching `reference/mkds-re/re-export/include/mkds-eu.h` for that
exact address, or anything near it, finds nothing: it falls in an undocumented gap
between two real confirmed globals, `g_BankEgg1MapObject` (0x0217B164) and
`g_Shine16MapObject` (0x0217B224), surrounded on every side by `StructMapObject*`
pointers for unrelated map decoration props (an egg, a cow, a Basabasa, an iron ball, a
Shine) - nothing resembling cup/trophy data anywhere nearby. The original 2026-08-04
"live confirmation" (a real Mushroom Cup win, 1st place: cup_idx read 0, player_global_
rank read 0, both "matching" the screen) is now understood to have been the exact same
trap that separately and later fooled `TROPHYRESULT_OFFSET_CUP_IDX`'s own confirmation
(the THIRD cup bug, 2026-08-07) - testing only the one case (cup 0, rank 0) where
"reading real data" and "reading zeroed/garbage memory" produce identical results. Given
this, EVERY previous "still no checks" report likely traces back to this one address
being wrong from the very first delivery - the cumulative-vs-Gold-only question, the
tracks-history validation, the race-retry dedup fix, all independently real fixes, were
never going to matter if the underlying pointer itself was never valid to begin with.

Found the real replacement by reading RaceConfig's and RaceStatus's COMPLETE real
layouts in mkds-re first (confirming neither has any field resembling an overall cup
result - both are per-race data, not the higher-level "how did the whole 4-race cup
turn out" concept) before concluding the answer had to live elsewhere. `StructM`
(mkds-re, 0x60 bytes) does: a 2-player-aware results-screen controller with
`some_cup_idx`/`gp_rank`/`player_global_rank` at offsets 0x40/0x44/0x48, immediately
followed by the on-screen message pointers and character/kart unlock-notification state
for that same screen - exactly the right field cluster for "the trophy ceremony", not a
coincidental resemblance. Its global pointer, `g_GlobalM`, IS a real confirmed extern
symbol in mkds-re, at EU `0x02174E20` - and `InstanceStructM`'s own constructor
signature (taking a heap, a `StructN*`, and an `OamBuffer*`) confirms it's freshly
heap-allocated per screen instance, the same pattern as the already-trusted
`RaceConfigManager`/`RaceStatus` pointers.

`_check_cup_result` rewritten to dereference `g_GlobalM` and read cup_idx/player_global_
rank from `StructM` directly (via new `GLOBAL_M_POINTER_ADDRESS`/`STRUCTM_OFFSET_*`
constants in rom_addresses.py), replacing the old trophy-pointer read entirely - RaceConfig
is no longer consulted for cup_idx at all (StructM's own copy is authoritative now,
being the field actually tied to the displayed result). `GLOBAL_TROPHY_RESULT_POINTER_
ADDRESS`/`TROPHYRESULT_OFFSET_*` are kept in rom_addresses.py, unused, for historical
reference - not deleted, matching this project's practice of preserving the record of
what was tried and why it didn't hold up.

Rebuilt and delivered as `world_version` `0.23.0` - verified: unit tests (82/82), a real
`Generate.py` run, a relocate-and-reload check. This is a static-analysis-only fix - no
live BizHawk access in this environment - so unlike most other fixes in this file, there
was no live memory probe to confirm StructM's fields actually hold the expected values
at ceremony time before shipping. The evidence (real confirmed symbol, correct field
names, heap-allocation pattern matching already-trusted pointers, and the OLD address's
complete absence from mkds-re) is about as strong as static analysis alone can produce,
but this is flagged as unconfirmed until the next live playtest either way.

**2026-08-12 (later still): the StructM fix above correctly IDENTIFIES cup results (a
live debug log finally confirmed this - `cup_idx=0, player_rank=2` for a real 3rd-place
Mushroom Cup finish, matching exactly), but a Bronze finish AND a later Gold (cup-win)
finish both still sent no check.** The Bronze report's log showed every gate
(`is_active`/`tracks_match`/`is_run_legitimate`) reading `True` all the way through, then
just... stopped, right where the send should have logged next. The Gold report's log was
more telling still: not a single line from `_check_cup_result` appeared that poll, yet
the very next `_check_goal_complete` call already showed a cup counted done - direct
evidence a PRIOR poll's processing was cut short partway through, silently.

**FIFTH real cup bug found via code review (no live probe needed for this one - the bug
is structural, visible from reading the code):** `ctx.mkds_cup_last_processed_result =
current_result` was committed immediately after reading `cup_result` - BEFORE `cup_name`/
`active_cups` is even looked up, let alone before `race_config_addr`/character/kart are
read or the send is attempted. Several more `bizhawk.read()` calls (any of which can
raise `bizhawk.RequestFailedError` on a transient lag/timeout) happen between that commit
and the actual `ctx.send_msgs`. `game_watcher`'s own try/except only catches
`RequestFailedError`, and catching it there aborts the REST of that `game_watcher` call
too - exactly matching the Gold report's log (no `_check_cup_result` output that poll,
but `_check_goal_complete` ran fine on a later, unaffected poll). Once
`mkds_cup_last_processed_result` is set, every SUBSEQUENT poll re-reads the same
`(cup_idx, player_rank)` pair (the ceremony screen hasn't changed) and immediately
matches it at the top of the method, returning silently forever - the send is never
retried. The same "mark done before actually done" trap already found and removed once
before in this file (`_check_mission_result`'s FIFTH bug, the `win_seen` latch).

Fixed by wrapping everything from just after that commit to the end of the method in a
try/except: on any exception, `mkds_cup_last_processed_result` resets back to `None` (so
the next poll retries the whole thing fresh - `mkds_cup_pending_result` is untouched and
will still match, so the debounce doesn't need to re-confirm) and the exception is logged
explicitly via `logger.exception` instead of ever silently vanishing. Also added an
explicit `locations_to_send` log line right before the send loop, so a future report can
show conclusively whether the list was ever populated, independent of which lines happen
to make it into whatever the user pastes.

**Separately, per direct user request ("Update the poptracker to look at the actual
completion for the progress tracker instead of if the check is cleared or not")**:
`autotracking.lua`'s progress counters (`progress_cups`/`progress_time_trial`/
`progress_missions`) and section/item completion state used to be driven by an
INCREMENTAL delta applied inside `onLocationChecked` - trusting that one event's own
`(location_id, location_name)` payload, correct only if every individual AP event is
guaranteed to arrive exactly once. Given the ongoing check-sending bugs above, that's not
a safe assumption. This pack has no live game-memory access (it's `"ap"`-flagged, not a
memory-reading autotracker), so `Archipelago.CheckedLocations` - the server's own
authoritative record of what this player has actually completed - is the closest thing to
"actual completion" it can read. Extracted a new `sync_all_checked_state()` that fully
recomputes ALL checked-completion state from `Archipelago.CheckedLocations` every time
it's called (idempotent, self-healing) and switched BOTH `onClear` (which already did a
version of this at reconnect) and `onLocationChecked` (which now ignores its own event
payload entirely beyond triggering a resync) to call it. `onItemReceived`/unlock-state
tracking (`cup_unlocked`/`progressive_unlocked`) is untouched - only the completion side
changed.

Rebuilt and delivered as `world_version` `0.24.0` / `package_version` `0.19.0` - verified:
unit tests (82/82) run twice (once from the dev copy, once from a fully-isolated packaged
apworld - see the note below on a real second discovery-order bug), a real `Generate.py`
run confirming `Mario Kart DS : v0.24.0` loads from the packaged zip alone, JSON validity
across the whole poptracker pack, and a manual read-through confirming `autotracking.lua`'s
function ordering is valid (no Lua interpreter available in this environment to run a real
syntax check - flagged honestly, matching this file's own established practice).

**A separate, real packaging bug found and fixed while doing this verification, unrelated
to the game logic above:** `worlds/mkds/archipelago.json` (the manifest `world_version` is
actually read from) turns out to have never been a persistent tracked file in this
project - `git log` shows zero history for it, and it isn't `.gitignore`d either, meaning
every past "relocate-and-reload confirms world_version X" check must have been built by
some ad hoc, undocumented step that generated it in-memory and wrote it straight into the
zip, never leaving a copy on disk. Created it for real this time
(`worlds/mkds/archipelago.json`, with `game`/`world_version`/`authors`/`version`/
`compatible_version` - the last two are APContainer packaging-scheme fields, not world
fields, required for a zip-packaged `.apworld` per `docs/apworld specification.md`) so
future sessions have a single persistent source of truth instead of quietly regenerating
it from nothing each time. While verifying the packaged apworld loaded in isolation, hit
a second real discovery bug in the verification METHOD itself (not the world code):
simply renaming `reference/Archipelago/worlds/mkds` out of the way does NOT stop it from
being auto-discovered - Archipelago's world loader keys registration off the `game` class
attribute inside `__init__.py`, not the folder/module name, so a same-content folder
under any other name still re-registers "Mario Kart DS" and produces a silent "already
loaded, skipping" for the packaged apworld being tested instead. The relocate-and-reload
check must move the reference copy fully OUTSIDE `reference/Archipelago/worlds/` (not
just rename it in place) for the isolation to actually mean anything - corrected and
reflected in the verification steps above.

**2026-08-12 (later still): a real Special Cup win STILL didn't send a check - and this
time the debug log pinpointed exactly why.** `recent_tracks=['Peach Gardens', 'Peach
Gardens', "Bowser's Castle", 'Rainbow Road']` against Special Cup's real roster
`['Wario Stadium', 'Peach Gardens', "Bowser's Castle", 'Rainbow Road']` - Wario Stadium
(the cup's actual FIRST track) had been evicted entirely, replaced by a duplicate Peach
Gardens. **SIXTH real bug, found via code review, no live probe needed - the cause is
structural and visible directly from the log:** `ctx.mkds_recent_race_tracks` was a
fixed-size `deque(maxlen=4)` holding the literal last 4 finishes. An ORDINARY mid-cup
retry (MKDS lets you restart a GP race) produces two real finishes for the same track,
consuming two of the four slots and evicting the genuinely earliest one - even though the
player legitimately completed all 4 real tracks. Any retry of any of the 4 tracks broke
this validation by construction; this was never an edge case, just ordinary play the
fixed window couldn't tolerate.

Replaced the whole mechanism: `ctx.mkds_current_cup_tracks` (a set, not a fixed window)
now tracks the DISTINCT tracks raced during the current cup ATTEMPT - a retry is a no-op
add, never an eviction of something else - reset only when `RACECONFIG_OFFSET_CUP_IDX`
itself changes (a genuinely different cup; read alongside `course_id` in the same batched
call `_check_race_result` already made). `_check_cup_result`'s track validation now
checks `set(expected_tracks) <= ctx.mkds_current_cup_tracks` (plus `ctx.
mkds_current_cup_idx == cup_idx` as an explicit fail-safe) instead of `Counter`-based
multiset equality against a 4-item window - simpler too, since a set has no order or
multiplicity to begin with. `deque` import removed (no longer used anywhere in the file).

Rebuilt and delivered as `world_version` `0.25.0` - verified the same way as `0.24.0`
above (unit tests 82/82, a real `Generate.py` run, a relocate-and-reload check that
learned from the previous round's own discovery: this time BOTH the dev copy AND the
`reference/Archipelago/worlds/mkds` copy were moved fully outside `worlds/` before
loading, not just renamed in place).

**2026-08-12 (later still): three more reports in one message against `world_version`
`0.25.0` - two real client-side bugs found, one likely-downstream PopTracker symptom.**

1. **"Mushroom Cup still doesn't send checks for completion, the individual tracks do."**
   Followed immediately by a direct, unprompted confirmation: **"Mushroom cup in
   particular has been broken for many versions."** That single sentence is the key -
   this hasn't been random or intermittent, it's been Mushroom Cup specifically, every
   time. **EIGHTH real bug (within `_check_cup_result`'s own numbering, SIXTH)**: a
   garbage/uninitialized `StructM` read is indistinguishable from a genuine `(cup_idx=0,
   player_rank=0)` reading - Mushroom Cup, 1st place - the EXACT same "reads as zero"
   trap that has now fooled THREE separate trophy-detection mechanisms in this file
   (`TROPHYRESULT_OFFSET_CUP_IDX`, `GLOBAL_TROPHY_RESULT_POINTER_ADDRESS`, and now
   `StructM` too). If a spurious all-zero reading ever gets "confirmed stable" (the
   2-poll debounce) at ANY point before the player's real first Mushroom Cup Gold finish
   - during boot, menu navigation, anywhere `g_GlobalM` happens to be a stale non-null
   pointer over zeroed content (the pointer check here is deliberately not a HEAP_RANGE
   check, per its own earlier lesson) - it PERMANENTLY consumes the `(0, 0)` slot in
   `mkds_cup_last_processed_result`, so the real completion later producing that exact
   same pair is silently treated as already-handled. Every other cup/placement
   combination isn't all-zero, so this trap is structurally exclusive to Mushroom Cup +
   1st place - matching "broken for many versions, this cup specifically" exactly. Fixed
   by requiring `cup_idx` to match `ctx.mkds_current_cup_idx` (a cup `_check_race_result`
   has actually seen real races for THIS session) BEFORE a StructM reading is even
   allowed to enter the pending/confirmed debounce pipeline - a spurious reading with no
   real races behind it yet can never match, so can never consume the slot a later
   genuine completion needs.

2. **"GMC Luigi's Circuit sent its 3 checks before the race started."** (GCN Luigi
   Circuit, Shell Cup.) **SEVENTH real bug in `_check_race_result`**: `g_GlobalMV`
   plausibly stays the SAME persistent RaceStatus allocation across all 4 races of one GP
   attempt (already established), and its `race_ended`/`place_driver_ids` don't
   necessarily reset at the exact instant RaceConfig's `course_id` updates to the next
   track when the player proceeds. A poll landing in that gap catches a stale
   `race_ended=True` (leftover from the JUST-FINISHED race) together with `course_id`
   ALREADY showing the next track - `(race_status_ptr, course_id)` looks like a brand
   new, never-before-seen key, so the stale placement gets sent as if it were a genuine
   finish on the new track. Fixed with a "seen in progress" gate:
   `ctx.mkds_race_confirmed_in_progress_key` is updated to the current
   `(race_status_ptr, course_id)` pair every poll that does NOT look like a genuine
   finish; a `race_ended=True` reading is now only trusted if its OWN key matches what
   was last seen not-yet-ended - i.e., this exact track's own race was actually watched
   in progress before its finish is trusted. `course_id`/`cup_idx` are now read from
   RaceConfig every poll (not just when `race_ended`) to make this possible.

3. **"Poptracker's completion progress tracker isn't updating. It stayed at 0/8 despite
   2 cups being completed."** Not a new PopTracker-side change this round - the
   `sync_all_checked_state()` resync shipped in `package_version 0.19.0` re-reads
   `Archipelago.CheckedLocations` directly, so it can only ever show what actually landed
   server-side. Given bugs (1) and (2) above, it's very plausible neither of those "2
   completed" cups had actually registered a server-side "- Win" check yet (Mushroom Cup
   specifically never could, per bug 1) - most likely a downstream symptom of the same
   client-side send failures, not an independent PopTracker bug. Flagged to the user as
   the working theory, not a confirmed diagnosis - no live PopTracker access in this
   environment to verify directly; asked them to re-test once a real check is confirmed
   landing server-side, and to report back if the tracker is STILL stuck at that point.

Rebuilt and delivered as `world_version` `0.26.0` - verified: unit tests (82/82) run
twice (dev copy and fully-isolated packaged apworld), a real `Generate.py` run against
the isolated apworld, relocate-and-reload check (both the dev copy AND the
`reference/Archipelago/worlds/mkds` copy moved fully outside `worlds/`, per the lesson
from the `0.25.0` round).

**2026-08-12 (later still): a Silver Mushroom Cup finish sent Bronze/Silver checks after
only 2 of that attempt's 4 races - `world_version 0.26.0`'s own EIGHTH bug fix worked (the
Gold-place attempt, an earlier report against this same build, sent all 3 checks
correctly), but a SECOND Mushroom Cup attempt right after it exposed one more real bug.**
Debug log: `current_cup_tracks=['Cheep Cheep Beach', 'Figure-8 Circuit', "Luigi's
Mansion", 'Yoshi Falls']` - all 4 real tracks present, `tracks_match=True` - yet the user
directly reports only having raced 2 of them for THIS attempt.

**NINTH real bug**: `ctx.mkds_current_cup_tracks` (the SIXTH bug fix's own set-based
track history) only ever resets when `cup_idx` itself CHANGES - but a player re-attempting
the SAME cup (Mushroom Cup again, right after already winning it Gold) never changes
cup_idx at all. The set from the FIRST (successful) attempt was never cleared, so by the
time the SECOND attempt's own 2 real races were added to it, the union already satisfied
"contains all 4" - two attempts, not one, silently spliced together into what looked like
a single complete run. The SIXTH bug section's own docstring explicitly called this
"harmless" ("the set is allowed to also reflect an earlier, already-completed attempt at
this same cup_idx") - correct for VALUES (a retry never corrupts WHICH tracks got
recorded) but wrong for TIMING (a ceremony validating against a DIFFERENT, already-
concluded attempt's tracks is exactly the false positive this whole check exists to
prevent) - this report is the direct disproof.

Fixed by clearing `ctx.mkds_current_cup_tracks` the moment `tracks_match` confirms a
ceremony reading genuinely reflects a complete 4-track attempt (and also on a
`CUP_RESULT_LOST` outcome, which equally concludes an attempt without reaching the
tracks_match check at all) - so any LATER re-attempt of the same cup starts its own fresh
count. A snapshot taken before the try block is restored in the except handler alongside
`mkds_cup_last_processed_result` (the FIFTH bug fix's own rollback), so a transient
failure mid-processing still leaves the correct historical tracks available for a retry.

Rebuilt and delivered as `world_version` `0.27.0` - verified the same way as the last two
rounds (unit tests 82/82 twice, a real `Generate.py` run against the isolated packaged
apworld, full relocate-and-reload check).

**2026-11-16: `world_version` `0.28.0` / `package_version` `0.22.0` - cup and mission
detection rebuilt on the game's own result records, found by disassembling the ROM.**
Reports: "Mushroom Cup and Mission 3-5 don't send checks upon completion, and the
poptracker progress towards goal counters don't work." Method this time: the EU ROM's ARM9
binary was decompressed (BLZ) straight out of the cartridge image and disassembled
(capstone, with `mkds-eu-symbols.x` as the symbol map) to read what the game itself does
when a cup or mission ends, instead of inferring it from polled memory. Everything below is
static analysis plus simulation - **not yet confirmed in a live BizHawk session.**

1. **Mushroom Cup.** `g_GlobalM` (the trophy-ceremony `StructM` pointer every fix since
   2026-08-12 read) has exactly one writer in the whole binary, `InstanceStructM`, and
   nothing ever clears it. After the first ceremony of a session it dangles into freed heap
   memory; whatever lands there is read as `(cup_idx, player_rank)`, and zeroed memory is
   `(0, 0)` = Mushroom Cup, 1st. The earlier "EIGHTH bug" fix only covered a garbage read
   *before* any Mushroom Cup race; the same read arriving *during* the cup (after race 1,
   when `mkds_current_cup_idx` is already 0) still got confirmed, failed track validation,
   and permanently consumed the `(0, 0)` dedup slot. `InstanceStructM` merely copies its
   values out of `StructB488` (`g_GlobalB488`, a persistent struct zeroed once at boot and
   never freed), which the Grand Prix branch of the end-of-race dispatcher (`0x02045BD4`)
   fills in one frame: standing, cup, cc, mirror, the player's character/kart ids, four race
   times, rank points. `_check_cup_result` now reads that, triggered by the result fields
   changing (the cup-select menu also writes the cup/cc fields, so those are excluded from
   the trigger). No pointer lifetime, no value-pair dedup - re-winning a cup with the same
   placement works too, which the old dedup also silently blocked. Track validation is kept.
   `game_watcher` now runs the cup check *before* the race check. Also found:
   `g_GlobalTrophyResult = 0x0217B200` **is** in `mkds-eu-symbols.x` (the 2026-08-12 note
   above says that address isn't a real symbol - it was only searched for in the `.h`).
2. **Mission 3-5.** The save routine that marks a mission beaten (`0x0203B230`) tests
   `race_mode == MissionRun`, player `race_finish_status` in {1, 2, 3}, and
   `RaceStatus.mission_result == 0`. `mission_win_delay_counter`, which the client polled,
   is only the frame counter for the post-clear pause on one of the mission-ending code
   paths, is never reset on a recycled `RaceStatus` (the whole "check sends on mission
   start" saga), and the 20-poll grace period added to cope with that dropped any mission
   cleared and exited within ~15 s of loading. `_check_mission_result` now uses the game's
   test, with a "seen in progress first" arm instead of timing. Which of the two failure
   modes Mission 3-5 specifically hit was not determined - the new test doesn't depend on
   either.
3. **PopTracker counters.** `update_cup_needed_overlay` called `:SetOverlay` on a location
   *section*; only items have that method, so it raised a Lua error that aborted `onClear`
   before its resync (any seed with Cups on) and aborted `sync_all_checked_state` before the
   counters were drawn (once any cup was won). Reproduced and verified fixed by running
   `autotracking.lua` under `lupa` against a mock of PopTracker's API. The cup marker is now
   a section `Highlight`. Same pass: the Time Trial/Mission "!" overlays are rebuilt after a
   resync instead of being wiped by it.
4. **Found along the way.** (a) Every detector treated `ctx.send_msgs` as delivery, but it
   silently does nothing with no open socket, and these events are one-shot - a check
   detected during a connection blip was lost. All sends now go through `_send_checks`
   (records to `ctx.locations_checked` and the on-disk set first) with a periodic re-send of
   anything unacknowledged. (b) `_check_race_result` never looked at `race_mode`, so VS
   races sent Grand Prix placement checks; now Grand Prix only. (c) `CLIENT_GOAL` is now
   also re-sent on reconnect (`ctx.finished_game`).

Verified: 82 existing tests + 16 new `test/test_client.py` simulations (fake memory driving
the real client code through each reported scenario), a real `Generate.py` run, and the
`lupa` harness above. The repo-root `*.py`/`_bizhawk/` copies are stale August uploads,
not what gets packaged - `worlds/mkds/` is the source.

## Check-validity enforcement (replaced the ASM-patch approach)

After the ASM-patch investigation below found no way to suppress vanilla's baseline
content (8 starters, base karts, 4 free cups - nothing gates them at the game level), the
design pivoted: force the game fully unlocked, and gate *checks* instead of *access*. A
check only sends if the character AND kart actually used for the run were legitimately
received as items - not just the cup/track/mission itself. This trades "physically
impossible to cheat" for "no incentive to cheat," which sidesteps the ASM problem
entirely rather than solving it.

**`_apply_received_items`** (`client.py`) no longer does incremental per-item bit-writes -
it just writes `UNLOCK_MASK_EVERYTHING` once, idempotently, completely decoupled from
`ctx.items_received`. The old per-character unlock-bit mapping (`CHARACTER_UNLOCK_BITS`
and its individual `UNLOCK_BIT_DAISY`/etc. constants) was removed from `rom_addresses.py`
entirely once nothing referenced it anymore (see "One free unlock per section" below -
`STARTER_CHARACTERS` went the same way). `CUP_UNLOCK_MASKS` is kept, still unused by any
code path, purely as historical documentation of the empirical bit map (the bits
themselves are still real and still what `UNLOCK_MASK_EVERYTHING` sets) - the individual
constants feeding it aren't reused anywhere else the way the character ones weren't.

**The bootstrap deadlock** (found via real testing, not anticipated in the initial
design): requiring the kart item on *every* location - including position 0, which
already needs no cup/track item as the fill algorithm's bootstrap - makes literally
nothing reachable with zero items, so the fill algorithm has nowhere to even place the
kart item itself. `FillError` on generation, not a subtle bug. Fixed by exempting
whichever location already serves as the zero-item bootstrap (position 0 of cups/tracks,
or the first required mission if neither is active) from the kart requirement too, rather
than introducing competing bootstrap rules. **This exemption has to match, exactly, in
two independent places**: `rules.py`'s access rules (logical reachability, checked at
generation time) and `client.py`'s live validity check (real-time, checked during actual
play) - if they disagree about which location is exempt, either the solver thinks
something is reachable that the client will never actually reward, or vice versa.
Rather than re-derive the same "which location is bootstrap" logic twice, `rules.py`
computes it once (`world.kart_bootstrap_exempt_locations`, populated in the same loop
that sets access rules) and `fill_slot_data()` exposes it directly - `client.py` never
recomputes it, just reads the list. General lesson: when a new cross-cutting requirement
gets layered onto existing per-category rules, check whether it breaks the "something is
always reachable with nothing" invariant before assuming the layering is safe.

### One free unlock per section (superseded 2026-08-06 by full category accessibility)

The sequential per-item unlock scheme described in this section (and
`kart_bootstrap_exempt_locations`/the bootstrap-deadlock exemption right above it) no
longer exists in `rules.py` - see "Full category accessibility + fungible Trophy items"
and "Bootstrap + Key gating layered back on top" above for what replaced it (twice).
Kept below for the historical bug-fix reasoning (the bootstrap deadlock, the kart
fill-deadlock analysis) since both are still instructive, even though the specific
mechanism they were fixing has since been replaced with something that can't hit either
failure mode at all - the CURRENT bootstrap+Key design (see above) gates on a single
category-wide Key rather than a chain of per-item sequential unlocks, so there's no
"two mandatory items competing for the same bootstrap slot" shape to deadlock on, only a
flat capacity check (`*_key_active`) already handled explicitly.

Cups/tracks already had "position 0 is free, every other position needs its own item."
Characters and missions didn't - **all 8 starter characters were simultaneously usable
from the start** (a fixed `STARTER_CHARACTERS` set, unconditional), and **missions had no
item gate at all** (every required mission unconditionally reachable). Both now follow
the same pattern:

- **Characters**: expanded from 4 items (the "lockable" ones) to all 12
  (`items.CHARACTERS` is now `list(rom_addresses.CHARACTER_ID_TO_NAME.values())`, single
  source of truth). One random character is free per seed
  (`rules.choose_character_unlock_order`, exposed via slot_data as
  `character_unlock_order`) - `client.py`'s `_is_run_legitimate` checks against
  `character_unlock_order[0]` instead of the old fixed 8-name set. Characters still don't
  gate any location's reachability (no access rule needed in `rules.py` - unlike
  Standard Kart, "which character" never affects whether a cup/track/mission can be
  logically reached, only whether `client.py` honors the check it produces), so this
  can't be unit-tested via `assertBeatable` the way cups/tracks/missions can - only a
  pool-content assertion (`TestCharacterUnlockOrder`).
- **Missions**: now item-gated exactly like cups/tracks (`rules.py`'s `set_rules` gained
  a `" - Clear"` branch using the same `_sequence_access_rule`). This *simplified*
  `set_rules`, not just extended it: the old single shared "bootstrap location" special
  case (`has_cup_or_track_bootstrap`/`bootstrap_mission` - only exempt the first mission
  from the kart requirement if neither cups nor tracks were active) is gone entirely, since
  every active category now independently exempts its own position 0. Never fewer
  bootstrap points than before, so no risk of reintroducing the original deadlock.
- **Real bug fixed along the way**: the old character-legitimacy check never consulted
  `randomize_characters` at all - turning that option off never actually removed the
  character requirement, contradicting its own docstring ("off = no checks tied to
  them"). Fixed as part of the same rewrite (mirrors the `karts_active` on/off pattern
  the kart check already used correctly).
- **PopTracker pack** got a matching rework: Cups/Tracks/Missions became 3-stage
  `progressive` items (locked / unlocked-green / unlocked-completed-grey) instead of
  plain toggles, driven by two independent Lua signals (`AddItemHandler` for unlock,
  a new `AddLocationHandler` for completion) plus `Archipelago.CheckedLocations` to
  correctly resync completed items after a reconnect (bumped `min_poptracker_version` to
  0.25.2 for that API). **Found and fixed a real drift bug** in the process: the old
  `item_name_to_code.lua` was hand-maintained and kept tracks/missions' LOCATION name
  (e.g. `"... - Clear"`) as the lookup key, when the real AP item-received event fires
  with the bare item name - those two were never equal, so tracks/missions could never
  have shown as unlocked from a real item event. `generate_pack.py` (recreated - wasn't
  persisted on disk before this round) now derives every item/location code mapping
  directly from `worlds/mkds`'s own item/location tables, so this class of drift can't
  recur. Tabs (Characters/Cups/Time Trial/Missions) were also dropped in favor of one
  continuously-scrollable page, per direct request.

### All 36 karts individually unlockable (replaced the single "Standard Kart" item)

Follow-up request: "all karts should be unlockable, not just the standard kart" - only
the standard-tier kart (1 of 36 real karts) had ever been individually legitimizable;
the other 24 (2 per character) had no item at all and could never send a check no matter
what was received.

- **Real kart names, wiki-cross-verified**: `rom_addresses.KART_ID_TO_NAME` (36 entries)
  checked against TWO independent mariowiki.com pages (the "Mario Kart DS karts" category
  listing and a per-character breakdown) - both agree with each other and with mkds-re's
  `KartId` enum grouping/order, name-for-name. Two symbol-name quirks worth remembering:
  `KartId_LightTrippler`'s real name is "Light Tripper" (one fewer 'l'), and
  `KartId_ROBBLS`/`_ROBLGS` render with a hyphen in-game ("ROB-BLS"/"ROB-LGS").
  `is_standard_kart()`'s tier-only formula was removed - superseded by this full table.
- **First attempt (superseded): mandatory `has_any` progression items.** Mirrored cups/
  tracks/missions exactly - all 36 as `state.has_any(KARTS, player)`-gated Progression
  items, sized to fit available pool capacity (trimmed like Characters, but proven to
  always keep >= 1 whenever any goal category is active). This fixed a real capacity-
  overflow risk (36 mandatory items would never fit a goal needing only 1-2 locations)
  but NOT a deeper problem, described next.
- **The real bug: a provable fill deadlock, not just an overflow.** For a THIN category
  (missions/time trials - exactly 1 location per required instance, unlike cups' 4-track
  multiplier), the single always-free bootstrap location can only ever hold ONE of two
  simultaneously-needed items (a kart item and the category's own next item) - whichever
  one doesn't fit ends up needing itself to be reachable. Proven unsatisfiable for ANY
  fill order via a sphere argument: whichever item lands at the one free slot, sphere 1
  is empty regardless of which one it was, so nothing past it is ever reachable. This
  wasn't introduced by the 36-kart expansion - the original single "Standard Kart" item
  had the exact same shape (always exactly 1 mandatory kart item competing for the same
  slot) and would have hit `Fill.FillError` for any real `missions_count`/
  `time_trials_count` goal (count >= 2) combined with Randomize Karts. Nobody had tested
  that exact combination before -
  `test/__init__.py`'s `TestKartsWithThinCategoryNoLongerDeadlocks` is a direct
  regression test for it now.
- **Final design: Karts mirror Characters exactly.** Reclassified `useful`, not
  `progression` (this also un-does an old deliberate deviation from Instructions.txt's
  "Karts: Useful" - no longer needed). One random kart is free per seed by NAME only
  (`rules.choose_kart_unlock_order`, mirrors `choose_character_unlock_order`) - no item,
  no rules.py access-rule presence at all, checked client-side exactly like the free
  character. The other 35 are one-copy Useful items sharing ONE combined bonus-pool
  trim with Characters (`__init__.create_items()`), rather than two separate capacity
  computations. This removes karts from the access-rule graph entirely, which removes
  the deadlock at its root - simpler than the first attempt, not just safer.
  `kart_bootstrap_exempt_locations` (the location-based exemption this superseded) is
  gone; `client.py`'s `_is_run_legitimate` no longer takes a `location_name` parameter at
  all, since kart legitimacy is now purely name-based, same as character legitimacy.
- **PopTracker pack**: `images/kart.png` (already existed for the old single item) is
  reused for all 36 - simple two-state toggles, no location tracking, exactly like
  Characters (no completion concept). Own layout section (`layouts/karts`), 3-per-row
  grid grouped by character (matches `KART_ID_TO_NAME`'s own block-of-3 order). Also
  found and fixed a real bug in `generate_pack.py` itself while writing it: the
  generated Lua comment headers were missing their `--` prefix on continuation lines
  (the header string and the `_comment_header` helper both added it, meaning it appeared
  once from each and then, after the first fix pass, was missing entirely) - would have
  been invalid Lua syntax (a bare, non-commented text line). Caught by re-reading the
  generated files, not by any automated check - no Lua interpreter available in this
  environment (see the apworld-packaging methodology note elsewhere in this file).

**Not yet live-verified** (implemented from research/existing confirmed addresses, not
yet checked against real gameplay - flagged rather than assumed correct, matching this
project's established discipline): the `RaceConfig.racer_entries[player_driver_id].
character_id`/`.kart_id` reads specifically for the cup-win and mission-clear validity
checks (the underlying addresses/offsets are long-confirmed for other purposes, but this
exact read hasn't been cross-checked against what's on screen); Time Trial's finish-time
comparison, which needs `RaceStatus`'s `RaceTime` byte format decoded before it can
safely send a check (`client.py`'s `_decode_finish_time` deliberately returns `None` -
skip, never send - until that's confirmed, rather than guessing a layout that could
silently send a wrong result the way the old RaceConfig-offset saga did); and all 36
karts individually unlocking specifically (the underlying character_id/kart_id read is
long-confirmed, but the kart-name resolution and free-kart-by-name check built on top of
it are new).

## Methodology lessons (things that cost real time once - avoid repeating)

- **`client.reboot_core()` reloads RAM from the last *saved* `.sav` state, not live RAM** -
  it silently discards any not-yet-saved write. Never reboot between a write-test and its
  verification unless the write is also meant to survive a save reload; use a menu
  back-out/back-in to force a screen reread instead. A reboot-based "refutation" of an
  otherwise-sound hypothesis deserves a no-reboot retest before being trusted.
- **A direct memory poke (`memory.write_bytes_as_array` / BizHawk's write API) does not
  trigger CPU-bus hardware watchpoints** - only genuine `STR`/`LDR` instructions executed by
  the emulated CPU do. This isn't a bug, just a real distinction between "poke a value" and
  "the game's own code touches this address."
- **Never register a wildcard `WATCHREAD`/`WATCHWRITE`/`WATCHEXEC` (`ANY`, no address
  filter)** except the briefest deliberate test. It fires on every matching bus operation
  system-wide and the per-call Lua overhead can't keep up - this hard-crashed BizHawk once.
  Prefer a specific address; `probe.lua`'s `WATCHEXEC` deliberately doesn't even accept `ANY`.
- **Two internally-consistent-looking live samples are not sufficient cross-validation** for
  an empirically-derived address/offset (as opposed to a real static pointer). The failure
  mode that bit this project (landing on an inactive-but-structurally-plausible copy of a
  struct, e.g. `RaceConfigManager.next_race` instead of `.cur_race`) produces results that
  look locally consistent on their own. Real cross-validation needs either enough
  independent samples that coincidence becomes implausible, or a field whose correctness
  can't be faked by chance.
- **mkds-re's data symbols (globals, struct field offsets) have been 100% reliable under live
  testing; its function symbols have not been independently verified even once**, and two
  separate ones failed close inspection (see the ASM section below - one disassembles to an
  unrelated function when the real prologue is found a few bytes earlier; another's address
  contains a bare `BX LR` in ARM mode and garbage in THUMB mode despite real call sites
  targeting it). Don't build on a function address without live verification (e.g.
  `WATCHEXEC`) - trust data/struct addresses freely, don't trust function addresses blindly.
- **AP's `WorldTestBase` subclasses need a truthy `options = {...}` (or an overridden
  `setUp`/`world_setup`)** - without one, every inherited test (`test_fill`,
  `test_all_state_can_reach_everything`, etc.) silently no-ops rather than failing. A test
  suite that "passes" may not have exercised real generation at all; verify by checking it
  actually catches a deliberately-introduced break, not just that it's green.
- **Lua's `a and b or c` is not a safe ternary** when `b` can be `nil`/`false` - it silently
  falls through to `c` regardless of `a`. Use an explicit `if/then` assignment instead.
- When testing which BizHawk input (`PRESS` vs `TOUCH`) a given screen needs, don't assume -
  MKDS's title/mode-select screens are touch-only, cup/character/kart select are
  button-driven, and this isn't visually obvious from a screenshot alone.

## ASM patch investigation - superseded, kept for historical/technical reference

**Superseded by the check-validity enforcement design above** - the world no longer needs
or attempts to suppress vanilla's baseline access at all. Kept below because the technical
findings (toolchain locations, the confirmed `g_SaveDataHolder` pointer chain, the overlay
map, everything ruled out) are real, verified work that could still be useful if binary
patching is ever revisited for a different reason - not because this is still an open
problem blocking anything today.

**The original problem**: `UNLOCK_FLAGS_ADDRESS` (RAM-write enforcement) fully and reliably
controls the 9 things vanilla MKDS gates behind its own save flags (Star/Special/Leaf/
Lightning cups, Mirror Mode, Dry Bones, Daisy, Waluigi, R.O.B.). It does **not** control the
8 starter characters, each character's first 2 karts, or the 4 default-unlocked cups -
vanilla treats these as always-available with no flag anywhere gating them, so there was
nothing to write to restrict them. Suppressing this would have needed a binary ASM patch to
the ROM itself; investigated at length, not achieved, then the requirement itself was
designed around instead (see above).

**Toolchain** (if resumed): `devkitARM` (real, complete - `F:\devkitPro\devkitARM\bin\`,
`arm-none-eabi-gcc` 16.1.0 + linker/objcopy/etc.) and `Fireflower` (real, complete -
`F:\fireflower\`, `nds-build.exe`/`nds-extract.exe` for ROM pack/unpack) are both confirmed
present and working. `NCPatcher` (what mkds-re's own `asmhack-examples` use) is **not**
installed and would need bootstrapping `cmake` from source first - decided to skip it
entirely and drive `arm-none-eabi-gcc`/`ld`/`objcopy` + Fireflower directly via custom Python
tooling instead, avoiding the cmake-bootstrap detour and an unfamiliar tool's expected
project layout.

**Confirmed live**: `g_SaveDataHolder` (EU `0x0217AA08`, a static pointer) dereferences to a
heap-allocated struct; `UNLOCK_FLAGS_ADDRESS` sits at exactly that struct's base **+ 0x70**
(read `g_SaveDataHolder`'s value directly and did the arithmetic - not inferred from a side
effect). The struct mkds-re documents at that base (`SaveDataHolder`, 0x48 bytes) doesn't
account for reaching all the way to +0x70 on its own - the flags word is not simply
`SaveDataHolder`'s own field the way its `unk_bits`/`other_secret_bits` fields at +0x30/+0x34
might suggest; not resolved which allocation it actually belongs to.

**Overlay map** (ARM9 overlays 0-3, the dynamically-loaded menu/scene code regions):
- Overlay 0 and overlay 1 share the same RAM address (mutually exclusive, loaded at
  different times). **Overlay 1 is confirmed the real local-menu/select-screen overlay**
  (via embedded asset strings - `select_cup_course_ta_m.bncl`, `select_engine_m.bncl`, etc:
  cup/course select, time trial ghost select, class/battle-stage/option select). **Overlay 0
  is Nintendo WFC/GameSpy connection-flow code** (`gs.nintendowifi.net`, `GPI_NOT_CONNECTED`,
  SSL root CA strings) - unrelated to local menus.
- Overlay 2 is tiny (0x20 bytes) and uncharacterized.
- Overlay 3 is the **Wi-Fi hardware setup wizard** (`DWCi_MOV_WH_SYSSTATE_*`, `ESSID-AOSS`,
  WEP/IP/DNS keyboard-entry screen assets) - also unrelated to local menus.

**Ruled out** (multiple independent techniques, summarized - see git history for the
blow-by-blow if ever needed):
- Static function-call scanning found only 10 real call sites across the whole ROM to one
  named "check flag" function, all passing bit-indices matching the already-known Lightning
  Cup (12) and Mirror Mode (16) bits - nothing for the other 7 lockable bits, and nothing
  resembling a grid-population loop, in any of the 4 overlays or the main ARM9 binary.
- Literal-pool cross-referencing (every place code loads `g_SaveDataHolder`'s address as a
  constant) found ~24 real sites, almost all a "wait for save data ready" busy-check
  (`+0x28`) unrelated to unlocking; a promising-looking bit-manipulation cluster at
  `sv_header+0x31` turned out to be a "needs saving" dirty-flag byte
  (`WriteSaveDataSectionHeaderToSaveData_from_thumb` is called right after every hit).
  **None of these sites touch the `+0x70` unlock-flags offset.**
- Live hardware watchpoints (`WATCHREAD`) on both `g_SaveDataHolder`'s address and
  `UNLOCK_FLAGS_ADDRESS` itself: **zero hits**, even walking through an entire real
  navigation into Character Select while its on-screen content visibly depended on that
  data. Ruled out the mundane explanations first (watchpoint registration genuinely works -
  confirmed via a known-good call site and via `WATCHEXEC` working correctly elsewhere;
  `EnableJIT` confirmed off, since registration would otherwise throw). Leading theory: some
  fast-path (e.g. Data TCM) serves reads to this region in a way the "ARM9 System Bus"
  callback scope can't observe - not proven, but well-supported by elimination.
- `WATCHEXEC` (execution watchpoints, added specifically for this - unlike the read/write
  watches, these work correctly) on 23 real, independently-verified candidate addresses -
  the 2 named "secret flag" functions from mkds-re's symbol table, plus all 21 literal-pool
  cross-reference sites within overlay 1 - through a fresh Character Select load: **zero
  hits on all 23**. This is what surfaced the function-symbol reliability concern above.
- Two data-table leads (a clean sequential bitmask table matching 8 of the known unlock bits
  in overlay 3; a partial match in overlay 0) both refuted once those overlays' actual
  purpose (WFC/GameSpy, not menus) was checked via string search - false positives.
- Re-ran the same "sequential bitmask table" search constrained to overlay 1 specifically
  (the *confirmed* select-screen overlay): **zero matches**. If a simple index->bitmask
  lookup table exists for character/cup unlocking, it isn't sitting in the overlay
  responsible for that UI.

**Where this leaves it**: the elimination has been thorough enough to be confident the logic
is *not* a tidy shared table plus a shared check function reachable by any technique tried -
more likely inline and scattered per-character through a larger population routine, which
none of the tooling built for this investigation (decompression, overlay extraction,
disassembly, literal-pool cross-referencing, table search - not shipped in this repo) was
well-suited to locate it. The concrete next-step idea nobody's tried yet is manually,
systematically disassembling overlay 1 in full rather than continuing to search for known
patterns.
