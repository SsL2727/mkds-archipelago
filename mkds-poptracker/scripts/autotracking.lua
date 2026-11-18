-- autotracking.lua
--
-- Archipelago autotracking for the MKDS PopTracker pack.
--
-- REDESIGNED 2026-08-06 (first pass): Cups/Time Trial tracks/Missions moved from
-- items.json progressive items to PopTracker's real locations+sections system.
--
-- REDESIGNED AGAIN 2026-08-06 (second pass): Time Trial and Missions moved BACK to
-- items.json progressive items (map panels weren't visible/discoverable in practice).
--
-- REDESIGNED A THIRD TIME 2026-08-06, per direct user feedback after trying the above
-- live - two real problems found:
--   1. Every Cup (and consequently its Grand Prix placements) showed unlocked
--      regardless of actual state. Root cause: locations/cups.json and
--      grandPrixTracks.json had NO "access_rules" field at all - PopTracker apparently
--      defaults an omitted access_rules to always-accessible, not "unknown"/locked (not
--      explicitly documented, but confirmed live by this exact bug). Fixed with a
--      custom Lua access rule ("$mkds_cup_accessible|<name>"/
--      "$mkds_track_accessible|<name>", PopTracker's documented "$functionName|arg"
--      syntax - see doc/PACKS.md) instead of a static item-code rule, since WHICH cup is
--      this seed's free bootstrap is only known at connect time via slot_data, not at
--      pack-authoring time - a plain rule can't express that.
--   2. Time Trial/Missions showed no distinguishable state at all ("no missions or time
--      trials are showing as unlocked"). Per direct user direction ("revert to the
--      previous functioning code"), these two categories were reverted to a 2-stage
--      format - stage 0 (initial) the real course/mission icon, stage 1 the generic
--      "track.png" silhouette once checked - which turned out to be an OVER-correction:
--      it went back past an earlier, already-working 3-stage (locked/unlocked/completed)
--      design instead of just fixing the two real Cup bugs above, so it reintroduced
--      exactly the "no unlocked state" complaint it was meant to fix. Corrected the
--      following day - see the fourth pass below.
--
-- REDESIGNED A FOURTH TIME 2026-08-07, per the user pointing at that earlier-working
-- version directly ("You had the working before. Go look at the code from around 2 am
-- this morning"): Time Trial/Missions are 3-stage progressive items again - stage 0
-- (locked) is the real course/mission icon with a "grey" img_mods tint (the same "grey"
-- toggle items already use for their own disabled state), stage 1 (unlocked, not yet
-- completed) is the same icon at full color, stage 2 (completed) is the generic
-- "track.png" checked icon (see generate_pack.py's _progressive_item_3stage). Unlike the
-- 2 am version (which used generic placeholder art - "images/cup.png" etc), this reuses
-- the REAL per-track/mission artwork already integrated into the pack since then, so it's
-- additive on top of that art integration work, not a revert of it. This needed a real
-- functional fix too, not just new item stages: Time Trial/Mission unlock items are now
-- ALSO looked up via ITEM_NAME_TO_CODE (previously only Characters/Karts were - a
-- received Time Trial/Mission item was silently dropped, since nothing in this file ever
-- looked it up by name) - see PROGRESSIVE_ITEM_CODES (generated) for how onItemReceived
-- tells a progressive Time Trial/Mission item apart from a toggle Character/Kart one.
--
-- Five tracked signal groups now exist:
--   1. Character/Kart items received (items.json toggles, via AddItemHandler).
--   2. Cup items received (worlds/mkds's own individually-named Cup unlock item - no
--      items.json entry of its own, purely Lua-tracked state - see cup_unlocked below)
--      and the per-seed free bootstrap cup (slot_data's cup_bootstrap, cached on
--      connect) - both feed mkds_cup_accessible/mkds_track_accessible, the custom access
--      rule functions locations/cups.json and grandPrixTracks.json call by name.
--   3. Time Trial/Mission unlock items received, OR the per-seed free bootstrap entry
--      (slot_data's time_trial_bootstrap/mission_bootstrap, a bare name - see
--      activate_bootstrap_progressive) - both advance that item's .CurrentStage from 0
--      (locked) to 1 (unlocked), mirroring Cups' own bootstrap-or-item pattern above but
--      for an items.json progressive item instead of Lua-only state.
--   4. Cup/Grand Prix-placement LOCATIONS checked (via AddLocationHandler) - looked up in
--      LOCATION_NAME_TO_SECTION (generated), sets that section's .AvailableChestCount to
--      0 (documented PopTracker Lua API for marking a section checked).
--   5. Time Trial/Mission COMPLETION locations checked (also via AddLocationHandler, same
--      event) - looked up in LOCATION_NAME_TO_ITEM_STAGE (generated) instead, advances
--      that items.json progressive item's .CurrentStage to 2 (completed) directly.
--
-- A SIXTH signal - how many of each category's top-tier LOCATIONS have actually been
-- CHECKED (cup "- Win", track "- Staff Ghost Beaten", mission "- Clear" - looked up via
-- LOCATION_NAME_TO_PROGRESS_CATEGORY/LOCATION_ID_TO_PROGRESS_CATEGORY, generated) -
-- drives the three small progress counters ("progress_cups"/"progress_time_trial"/
-- "progress_missions", plain toggle items forced always-visible, showing "X/Y" via
-- PopTracker's :SetOverlay(string) Lua method) against each category's required win
-- count (slot_data's required_cup_win_count/required_time_trial_win_count/
-- required_mission_win_count - see worlds/mkds/rules.py's completion_condition, the
-- exact same count this mirrors).
--
-- REDESIGNED 2026-08-06 (this pass, same day as the third pass above): worlds/mkds
-- removed its fungible "Trophy" items entirely (items.py's fifth redesign pass - a real
-- design flaw the user identified: a Trophy copy could be placed by the fill algorithm
-- at ANY reachable location, not necessarily the one it was "for", so counting RECEIVED
-- Trophy items no longer means anything). This pack's progress counters used to count
-- received Trophy items the same (now-removed) way - switched to counting CHECKED
-- top-tier locations directly instead, mirroring exactly what worlds/mkds/rules.py's
-- completion_condition and client.py's _check_goal_complete actually check.
--
-- Written against PopTracker's documented Archipelago autotracking API
-- (github.com/black-sliver/PopTracker/blob/master/doc/AUTOTRACKING.md /
-- doc/PACKS.md, checked 2026-08-06): AddItemHandler's callback is (index, item_id,
-- item_name, player_number); AddLocationHandler's is (location_id, location_name);
-- AddClearHandler's is (slot_data); Archipelago.CheckedLocations is an array of
-- already-checked location ids, nil on PopTracker installs older than 0.25.2 (see
-- manifest.json's min_poptracker_version). "$functionName|arg" custom access rules call
-- a plain GLOBAL Lua function (not registered via any special API - confirmed against
-- PopTracker's own docs: "rules starting with $ will call the Lua function with that
-- name", pipe-delimited arguments). NOT YET TESTED against a real PopTracker install -
-- flagging honestly rather than claiming this works untested, matching this project's
-- established practice (see NOTES.md).
--
-- REDESIGNED 2026-08-11, per direct user direction, two changes:
-- (1) worlds/mkds's active/required split (see rules.py's module docstring):
--     PROGRESS_REQUIRED_LIST_KEY's slot_data keys renamed from required_cups_in_order/
--     required_time_trials_in_order/required_missions_in_order to active_cups_in_order/
--     active_time_trials_in_order/active_missions_in_order - a category can now be
--     active (real, checkable locations/items) without being goal-required, so the old
--     names no longer describe what's actually there. PROGRESS_REQUIRED_COUNT_KEY
--     (required_cup_win_count/etc.) is UNCHANGED - it already meant "the goal's target",
--     still does.
-- (2) New "!" text overlay for anything unlocked-but-not-yet-completed AND whose
--     category is goal-required (required_*_win_count > 0) - see is_category_required/
--     update_needed_overlay/update_cup_needed_overlay below. Uses the SAME :SetOverlay
--     Lua method the progress counters above already rely on (confirmed working for
--     items.json objects) - for Cups specifically (real PopTracker locations, a
--     different object type from items) this is NOT yet confirmed to work the same way,
--     flagged at that function's own definition.
--
-- REDESIGNED 2026-08-11 (second pass, later the same day), per direct user direction:
-- items.json Time Trial/Mission progressive items dropped from 3 stages back to 2 -
-- PopTracker doesn't need an explicit "img_mods": ["grey"] stage 0 to show a locked
-- look, it defaults that on its own (see generate_pack.py's _progressive_item_2stage).
-- Signal group 3 above (item received / bootstrap-free entry) no longer advances
-- .CurrentStage at all - there's nothing to advance to anymore (stage 0 now covers both
-- "locked" and "unlocked, not completed"; stage 1 is reserved for "completed"). Whether
-- the unlock item was received is now tracked separately, in the new progressive_
-- unlocked table (mirrors cup_unlocked) - purely so update_needed_overlay's "!" check
-- (signal group in point (2) above) can still tell "reachable but not done" apart from
-- "not reachable yet", which the visual stage alone no longer distinguishes. Signal
-- group 5's completion stage is now 1 (was 2) - see LOCATION_NAME_TO_ITEM_STAGE's own
-- generation comment in generate_pack.py.
--
-- REVERTED 2026-08-12, per direct user report after live testing: "time trials and
-- missions aren't updating, they only update after clearing a mission so the tracker
-- goes from locked to cleared." The second pass's own premise was wrong - PopTracker
-- does NOT default a progressive item's first stage to a locked look on its own; stage 0
-- rendered IDENTICALLY whether the unlock item had been received or not, so the player
-- saw no feedback at all until actual completion. Back to 3 stages (generate_pack.py's
-- _progressive_item_3stage, restored) with the explicit "grey" img_mods on stage 0 -
-- this exact design was already confirmed working live once before (see the fourth pass
-- above, "You had the working before"). progressive_unlocked/its second-pass call sites
-- are reverted back to the CurrentStage-based checks the fourth pass used - see each
-- one's own comment below for what changed back.
--
-- REDESIGNED BACK TO 2 STAGES, 2026-08-12 (same day, later), per direct and explicit
-- user direction: the player supplied their own edited items.json with the locked
-- (grey img_mods) stage deliberately removed, confirmed this was intentional ("removed
-- the locked state") rather than stale content, and asked to keep exactly that format.
-- This re-applies the second pass's own design (2-stage items, progressive_unlocked
-- table, .CurrentStage no longer distinguishing locked from unlocked) - see each call
-- site's own comment below. The known tradeoff from the second pass (no visual
-- difference between "locked" and "unlocked, not yet completed") is a DELIBERATE choice
-- this time, not an oversight - not reverting again without direct user request.

ScriptHost:LoadScript("scripts/item_name_to_code.lua")
ScriptHost:LoadScript("scripts/progressive_item_codes.lua")
ScriptHost:LoadScript("scripts/cup_accessibility.lua")
ScriptHost:LoadScript("scripts/progress_categories.lua")
ScriptHost:LoadScript("scripts/location_section_mapping.lua")
ScriptHost:LoadScript("scripts/location_item_stage_mapping.lua")

-- Which cups are currently accessible this session (cup name -> true). Rebuilt from
-- scratch on every onClear: the seed's free bootstrap cup (slot_data.cup_bootstrap) is
-- marked true immediately; every other cup is marked true only once its own unlock item
-- is received (see onItemReceived) - mirrors worlds/mkds/rules.py's set_rules exactly
-- (one bootstrap cup free, every other cup gated on its own individually-named item).
local cup_unlocked = {}

-- Whether a Time Trial/Mission's own unlock item has been received (item code -> true).
-- Used to be represented by a dedicated .CurrentStage of its own (stage 1 of 3) - now
-- that items.json progressive items only have 2 stages (see generate_pack.py's
-- _progressive_item_2stage - a deliberate player choice, see module docstring),
-- "received the unlock item" is tracked here in Lua instead, purely so update_needed_
-- overlay can still tell "!" apart from "locked, not yet reachable" - mirrors
-- cup_unlocked above exactly, just for items instead of locations. Rebuilt from scratch
-- on every onClear, same as cup_unlocked.
local progressive_unlocked = {}

-- RESTORED 2026-11-17 (package_version 0.23.0), per direct user report: "0.22.0 doesn't
-- display Time Trials and Missions correctly. Pack 0.13.0 does. Make 0.22.0 have the
-- same locked, unlocked, cleared logic as 0.13.0." Lua CurrentStage values 0/1/2 =
-- locked/unlocked/cleared, exactly as in the user's working "0.13.0" pack.
--
-- IMPORTANT (corrected in 0.24.0, after 0.23.0 got this wrong): items.json defines only
-- TWO stages per Time Trial/Mission item - [course/mission icon, cleared icon] - and
-- that is correct. A progressive item with PopTracker's default "allow_disabled": true
-- gets an extra built-in "off" step, and Lua's CurrentStage counts it:
--   CurrentStage 0 -> off (stage 0's icon drawn greyed)  = locked
--   CurrentStage 1 -> stages[0], full colour              = unlocked
--   CurrentStage 2 -> stages[1], the cleared icon          = cleared
-- (Confirmed from PopTracker's own autosave, which stores [enabled, stage index].)
-- 0.23.0 added a third, explicitly grey image as stages[0], which shifted every state
-- one image: unlocked items showed the grey image and cleared items the plain icon.
-- Receiving the unlock item (or it being the seed's free bootstrap entry) raises
-- CurrentStage to 1; checking the location raises it to 2.
-- progressive_unlocked is still kept alongside, so a full resync can restore stage 1
-- (rather than 0) for everything already unlocked.
local STAGE_LOCKED = 0
local STAGE_UNLOCKED = 1
local STAGE_CLEARED = 2

local function mark_progressive_unlocked(code)
    progressive_unlocked[code] = true
    local obj = Tracker:FindObjectForCode(code)
    if obj ~= nil and obj.CurrentStage < STAGE_UNLOCKED then
        obj.CurrentStage = STAGE_UNLOCKED
    end
end

-- Called from locations/cups.json's "$mkds_cup_accessible|<name>" access rule - must be
-- a GLOBAL function (not local) for PopTracker's $-rule dispatch to find it by name.
function mkds_cup_accessible(cup_name)
    return cup_unlocked[cup_name] == true
end

-- Called from locations/grandPrixTracks.json's "$mkds_track_accessible|<name>" access
-- rule - a track's own accessibility mirrors its PARENT cup's (TRACK_TO_CUP, from
-- cup_accessibility.lua), not a separate concept of its own, matching how
-- worlds/mkds/rules.py's set_rules gates a track's placements on its parent cup's rule.
function mkds_track_accessible(track_name)
    local cup_name = TRACK_TO_CUP[track_name]
    if cup_name == nil then
        return false
    end
    return cup_unlocked[cup_name] == true
end

-- How many of each category's top-tier locations have been CHECKED this session -
-- rebuilt from scratch on every onClear/reconnect (own live checks via
-- onLocationChecked, plus a resync over Archipelago.CheckedLocations for anything
-- already checked in a previous session - see onClear).
local progress_checked_counts = { cups = 0, time_trial = 0, missions = 0 }

local PROGRESS_CODE = {
    cups = "progress_cups",
    time_trial = "progress_time_trial",
    missions = "progress_missions",
}

-- REDESIGNED 2026-08-11 (see worlds/mkds/rules.py's module docstring's active/required
-- split): renamed from required_cups_in_order/required_time_trials_in_order/required_
-- missions_in_order - these slot_data keys now mean "this category is active in the AP
-- economy" (driven by its own Randomize option), NOT "this category is required for the
-- goal" (that's PROGRESS_REQUIRED_COUNT_KEY below, unchanged - still nonzero only when
-- the selected Goal actually uses that category). A category can now be active (non-
-- empty list here) with a 0 win_count (not goal-required) - the "0/0" fallback in
-- set_progress_overlay below still ends up showing "0/0" either way (see that function),
-- so this rename alone is enough to keep the progress counters correct; is_category_
-- required below is what the NEW "!" overlay (update_needed_overlay/
-- update_cup_needed_overlay) uses to tell "active" and "required" apart.
local PROGRESS_REQUIRED_LIST_KEY = {
    cups = "active_cups_in_order",
    time_trial = "active_time_trials_in_order",
    missions = "active_missions_in_order",
}

local PROGRESS_REQUIRED_COUNT_KEY = {
    cups = "required_cup_win_count",
    time_trial = "required_time_trial_win_count",
    missions = "required_mission_win_count",
}

-- Cached from the most recent onClear - progress overlays need slot_data's *_win_count,
-- which onLocationChecked doesn't otherwise have access to.
local cached_slot_data = {}

local function set_progress_overlay(category)
    local code = PROGRESS_CODE[category]
    local obj = Tracker:FindObjectForCode(code)
    if obj == nil then
        return
    end
    obj.Active = true  -- always visible - it's a text carrier, not itself an unlock state

    local required_list = cached_slot_data[PROGRESS_REQUIRED_LIST_KEY[category]]
    if required_list == nil or required_list[1] == nil then
        obj:SetOverlay("0/0")  -- category not part of this seed's goal at all
        return
    end

    local target = cached_slot_data[PROGRESS_REQUIRED_COUNT_KEY[category]] or 0
    local have = progress_checked_counts[category]
    if have > target then
        have = target  -- don't display e.g. "9/3" - extra checks beyond the target don't matter
    end
    obj:SetOverlay(have .. "/" .. target)
end

local function update_all_progress_displays()
    set_progress_overlay("cups")
    set_progress_overlay("time_trial")
    set_progress_overlay("missions")
end

-- ADDED 2026-08-11, per direct user direction ("Add back the ! to poptracker for cups,
-- time trials, and missions that the check was sent but they haven't been complete yet,
-- meaning they are still needed to count towards the goal"): a "!" text overlay for any
-- cup/track/mission that's unlocked-but-not-yet-completed AND whose category actually
-- counts toward this seed's goal (required_*_win_count > 0 - see worlds/mkds/rules.py's
-- module docstring's active/required split). An active-but-not-goal-required category
-- (Randomize on, Goal doesn't use it) never shows "!" - completing it is never necessary,
-- only optional bonus checks.
--
-- is_category_required reuses PROGRESS_REQUIRED_COUNT_KEY (unchanged by the active/
-- required rename above - it already meant "the goal's target count", still does).
local function is_category_required(category)
    local target = cached_slot_data[PROGRESS_REQUIRED_COUNT_KEY[category]]
    return target ~= nil and target > 0
end

-- Time Trial/Mission progressive items (Cups use update_cup_needed_overlay below - real
-- PopTracker locations+sections, a different object type). :SetOverlay on a progressive
-- item's object is the SAME confirmed-working API set_progress_overlay above already
-- uses (just a different object) - PROGRESSIVE_ITEM_CATEGORY (generated) tells this
-- which progress category a given item code belongs to.
--
-- Back to 2 stages (see module docstring) - "unlocked but not complete" is
-- progressive_unlocked[code] == true (the item was received) AND obj.CurrentStage == 0
-- (not completed yet), since the visual stage alone no longer distinguishes locked from
-- unlocked.
local function update_needed_overlay(code)
    local category = PROGRESSIVE_ITEM_CATEGORY[code]
    if category == nil then
        return
    end
    local obj = Tracker:FindObjectForCode(code)
    if obj == nil then
        return
    end
    if progressive_unlocked[code] == true and obj.CurrentStage < STAGE_CLEARED and is_category_required(category) then
        obj:SetOverlay("!")
    else
        obj:SetOverlay("")
    end
end

-- Cups' own "!": unlike Time Trial/Missions, Cups are real PopTracker locations+sections
-- (cup_unlocked table, not an items.json .CurrentStage) - "unlocked but not complete" is
-- "cup_unlocked[cup_name] and its Win section isn't checked yet". NOT YET CONFIRMED that
-- :SetOverlay is available on a location/section object the same way it's confirmed for
-- items above (this pack has no live-tested confirmation either way) - flagged honestly
-- rather than claimed working, matching this file's own established practice (see module
-- docstring).
--
-- REAL BUG FIXED 2026-11-16 (package_version 0.22.0) - THE reason the "X/Y" progress
-- counters never updated: this function called obj:SetOverlay(...) on a location
-- SECTION. SetOverlay only exists on items (LuaItem/JsonItem); a LocationSection has no
-- such method (PopTracker's own api/lua/definition/poptracker.lua lists exactly
-- Owner/ChestCount/AvailableChestCount/AccessibilityLevel/FullID/Highlight), so the call
-- raised "attempt to call a nil value" and aborted whichever handler was running:
--   * onClear calls this for the seed's bootstrap cup BEFORE its sync_all_checked_state()
--     call, so on any seed with Cups randomized the connect-time resync never ran at all;
--   * sync_all_checked_state called this for every already-won cup BEFORE reaching
--     update_all_progress_displays(), so once any cup was won, every later location
--     check aborted before the counters were redrawn.
-- Sections can't carry text, so the cup "needed" marker now uses the section Highlight
-- property instead (PopTracker 0.32.0+), set through pcall so an older PopTracker simply
-- shows no marker rather than failing.
local function set_section_highlight(obj, wanted)
    if Highlight == nil then
        return  -- PopTracker older than 0.32.0
    end
    pcall(function()
        obj.Highlight = wanted and Highlight.Priority or Highlight.None
    end)
end

local function update_cup_needed_overlay(cup_name)
    local obj = Tracker:FindObjectForCode("@" .. cup_name .. "/Win")
    if obj == nil then
        return
    end
    local unlocked = cup_unlocked[cup_name] == true
    local checked = obj.AvailableChestCount == 0
    set_section_highlight(obj, unlocked and not checked and is_category_required("cups"))
end

local function onItemReceived(index, item_id, item_name, player_number)
    if CUP_NAME_SET[item_name] then
        cup_unlocked[item_name] = true
        update_cup_needed_overlay(item_name)
        return
    end

    -- Character/Kart toggles, or a Time Trial/Mission unlock item (both now real,
    -- individually-named AP items - see worlds/mkds/items.py and ITEM_NAME_TO_CODE's own
    -- generation comment). The filler "Green Flag" and anything else unrecognized just
    -- does nothing.
    local code = ITEM_NAME_TO_CODE[item_name]
    if code == nil then
        return
    end
    local obj = Tracker:FindObjectForCode(code)
    if obj == nil then
        return
    end

    if PROGRESSIVE_ITEM_CODES[code] then
        -- 2-stage design (see module docstring): receiving the unlock item no longer
        -- bumps .CurrentStage - there's nothing to bump to (stage 0 covers "not
        -- completed" regardless of locked/unlocked; stage 1 is "completed"). Just
        -- record the item as received for update_needed_overlay's own "!" check.
        mark_progressive_unlocked(code)
        update_needed_overlay(code)
    else
        obj.Active = true
    end
end

local function mark_section_checked(location, section_name)
    local address = "@" .. location .. "/" .. section_name
    local obj = Tracker:FindObjectForCode(address)
    if obj ~= nil then
        obj.AvailableChestCount = 0
    end
end

local function mark_section_unchecked(location, section_name)
    local address = "@" .. location .. "/" .. section_name
    local obj = Tracker:FindObjectForCode(address)
    if obj ~= nil then
        obj.AvailableChestCount = 1  -- every section here has item_count 1 (its default)
    end
end

local function set_item_stage_checked(code, stage)
    local obj = Tracker:FindObjectForCode(code)
    if obj ~= nil and obj.CurrentStage < stage then
        obj.CurrentStage = stage
        update_needed_overlay(code)  -- stage advanced to 1 (completed) - clears any "!"
    end
end

-- REDESIGNED 2026-08-12, per direct user direction ("Update the poptracker to look at
-- the actual completion for the progress tracker instead of if the check is cleared or
-- not"): this pack has no live game-memory access (it's "ap"-flagged, not a memory-
-- reading autotracker - see manifest.json) - Archipelago.CheckedLocations, the server's
-- own authoritative record of which of THIS player's locations have actually been
-- checked, is the closest thing to "actual completion" this pack can read. Previously
-- only the onClear reconnect path resynced against that full set; the far more common
-- case - a location arriving via onLocationChecked during an active session - instead
-- trusted that ONE event's own (location_id, location_name) and applied an incremental
-- delta (progress_checked_counts[category] + 1). That's only correct if every individual
-- event is guaranteed to arrive exactly once, which the ongoing check-sending bugs
-- elsewhere in this project (see worlds/mkds/client.py's _check_cup_result bug history)
-- make a bad assumption to keep leaning on here - a check that never sends, or that
-- lands out of order, would leave the incremental counter (and section/stage state)
-- silently wrong until the next reconnect.
--
-- sync_all_checked_state fully recomputes ALL checked-completion state (section checked-
-- ness, Time Trial/Mission item stages, all three progress counters) directly from
-- Archipelago.CheckedLocations every time it's called - idempotent and self-healing, not
-- an incremental trust. Both onClear and onLocationChecked now call this SAME function;
-- onLocationChecked no longer looks at its own event's payload at all beyond triggering a
-- resync, since the full authoritative set is strictly more trustworthy than any single
-- event.
--
-- 2026-11-16: the progress counters are now computed and drawn FIRST, in their own pass,
-- before any per-object update - so nothing that goes wrong further down can ever leave
-- them stale again (see update_cup_needed_overlay for the bug that used to do exactly
-- that). Location ids delivered by onLocationChecked are also remembered in
-- event_checked_ids and merged in, so a count never depends on whether
-- Archipelago.CheckedLocations already includes the location whose event is being
-- handled.
local event_checked_ids = {}

local function all_checked_ids()
    local ids = {}
    -- nil on PopTracker installs older than 0.25.2 (see manifest.json's min_poptracker_
    -- version) - fails safe to "only what this session's own events reported".
    local checked = Archipelago.CheckedLocations
    if checked ~= nil then
        for _, location_id in ipairs(checked) do
            ids[location_id] = true
        end
    end
    for location_id, _ in pairs(event_checked_ids) do
        ids[location_id] = true
    end
    return ids
end

local function sync_all_checked_state()
    local checked_ids = all_checked_ids()

    progress_checked_counts = { cups = 0, time_trial = 0, missions = 0 }
    for location_id, _ in pairs(checked_ids) do
        -- Only top-tier locations (cup "- Win", track "- Staff Ghost Beaten", mission
        -- "- Clear") appear in this table (see generate_pack.py) - Silver/Bronze/race
        -- placements never bump a progress counter, matching what worlds/mkds/rules.py's
        -- completion_condition and client.py's _check_goal_complete actually count.
        local category = LOCATION_ID_TO_PROGRESS_CATEGORY[location_id]
        if category ~= nil then
            progress_checked_counts[category] = progress_checked_counts[category] + 1
        end
    end
    update_all_progress_displays()

    for _, entry in pairs(LOCATION_NAME_TO_SECTION) do
        mark_section_unchecked(entry.location, entry.section)
    end
    for _, entry in pairs(LOCATION_NAME_TO_ITEM_STAGE) do
        local obj = Tracker:FindObjectForCode(entry.code)
        if obj ~= nil then
            -- Back to locked/unlocked; the checked pass below re-applies "cleared".
            obj.CurrentStage = progressive_unlocked[entry.code] and STAGE_UNLOCKED or STAGE_LOCKED
            obj:SetOverlay("")
        end
    end

    for location_id, _ in pairs(checked_ids) do
        local section_entry = LOCATION_ID_TO_SECTION[location_id]
        if section_entry ~= nil then
            mark_section_checked(section_entry.location, section_entry.section)
        end
        local stage_entry = LOCATION_ID_TO_ITEM_STAGE[location_id]
        if stage_entry ~= nil then
            set_item_stage_checked(stage_entry.code, stage_entry.stage)
        end
    end

    -- Unlocked-but-not-completed markers, rebuilt for everything (the reset above
    -- cleared them): Time Trial/Mission "!" overlays and the cup Win highlights.
    for code, _ in pairs(PROGRESSIVE_ITEM_CATEGORY) do
        update_needed_overlay(code)
    end
    for cup_name, _ in pairs(CUP_NAME_SET) do
        update_cup_needed_overlay(cup_name)
    end
end

local function onLocationChecked(location_id, location_name)
    if location_id ~= nil then
        event_checked_ids[location_id] = true
    end
    sync_all_checked_state()
end

local function activate_free_entry(slot_data, list_name)
    -- Position 0 of character_unlock_order/kart_unlock_order is free per-seed and never
    -- generates its own AP item event (see worlds/mkds/rules.py) - Characters/Karts are
    -- the only remaining category using this specific mechanism (Cups' own free
    -- bootstrap is handled directly in onClear below via cup_unlocked, since it isn't an
    -- items.json-backed object).
    local list = slot_data[list_name]
    if list == nil or list[1] == nil then
        return  -- category not active this seed (empty list), or slot_data not ready yet
    end
    local code = ITEM_NAME_TO_CODE[list[1]]
    if code == nil then
        return
    end
    local obj = Tracker:FindObjectForCode(code)
    if obj ~= nil then
        obj.Active = true
    end
end

local function activate_bootstrap_progressive(slot_data, key_name)
    -- Time Trial/Mission's own single random bootstrap entry (slot_data.time_trial_
    -- bootstrap/mission_bootstrap - a bare item name, NOT a list[0] like
    -- character_unlock_order/kart_unlock_order use just below) never generates its own
    -- AP item event - see worlds/mkds/rules.py's choose_category_bootstrap. Mirrors
    -- cup_bootstrap's own direct handling below, just marking progressive_unlocked
    -- instead of the Lua-only cup_unlocked table (2-stage design - see module docstring
    -- - no .CurrentStage to bump to for "unlocked" anymore).
    local name = slot_data[key_name]
    if name == nil then
        return
    end
    local code = ITEM_NAME_TO_CODE[name]
    if code == nil then
        return
    end
    mark_progressive_unlocked(code)
    update_needed_overlay(code)
end

local function onClear(slot_data)
    -- Called on (re)connect - reset every tracked object back to its locked/unchecked/
    -- inactive state before AP replays items_received (which re-fires onItemReceived for
    -- each), so a reconnect doesn't leave stale state from a previous session/seed on
    -- screen.
    --
    -- REAL BUG FIXED 2026-08-24, per direct user report ("Mission and Time Trials
    -- aren't showing up as unlocked" / "after winning Leaf Cup all the checks reset to
    -- not collected"): this used to unconditionally wipe cup_unlocked/progressive_
    -- unlocked/Character-Kart .Active back to blank on EVERY call, trusting that AP's
    -- item replay-on-connect (see the comment on sync_all_checked_state's call below)
    -- would always immediately re-derive the correct state afterward - PopTracker's own
    -- docs confirm AddClearHandler CAN fire more than once per session (any reconnect,
    -- not just the first) but don't document an equivalent GUARANTEED item replay the
    -- way Archipelago.CheckedLocations is a guaranteed full snapshot (which is exactly
    -- why sync_all_checked_state exists for the location side - nothing analogous
    -- existed for cup_unlocked/progressive_unlocked). A stray mid-session reconnect (a
    -- network blip, or the kind of moment a burst of LocationChecks - like a cup win
    -- sending Bronze+Silver+Win together - could plausibly trigger) could wipe this
    -- Lua-only state and never get it back if the replay didn't re-fire or raced with
    -- this reset.
    --
    -- SECOND BUG this fix also has to avoid (found immediately after fixing the first
    -- one this same way, per user follow-up: "way more missions are showing as
    -- unlocked than are actually unlocked" / "all drivers and karts are showing as
    -- unlocked"): simply never wiping this state is ALSO wrong - Lua script variables
    -- persist for the whole PopTracker process, independent of any one Archipelago
    -- connection, so anything derived from a DIFFERENT seed/room this same process
    -- had connected to before (an earlier test seed, or a stale on-disk saved tracker
    -- state restored on app launch - cached_slot_data itself is a plain Lua local, NOT
    -- part of that on-disk save, so it always starts blank on a fresh launch even when
    -- the tracker OBJECTS it's compared against were just restored non-blank) would
    -- keep incorrectly showing as unlocked regardless of the CURRENT seed's real state.
    --
    -- Fix: only wipe when a same-seed fingerprint (slot_data's three per-seed random
    -- bootstrap picks - cup_bootstrap/time_trial_bootstrap/mission_bootstrap, see
    -- rules.choose_category_bootstrap) DIFFERS from the previous onClear's cached
    -- values - a reconnect to the SAME seed keeps whatever was already correctly
    -- derived; a genuinely different seed (or the very first onClear of a fresh launch,
    -- comparing against nothing) gets the full wipe.
    local same_seed = (
        cached_slot_data.cup_bootstrap ~= nil
        or cached_slot_data.time_trial_bootstrap ~= nil
        or cached_slot_data.mission_bootstrap ~= nil
    ) and cached_slot_data.cup_bootstrap == (slot_data or {}).cup_bootstrap
        and cached_slot_data.time_trial_bootstrap == (slot_data or {}).time_trial_bootstrap
        and cached_slot_data.mission_bootstrap == (slot_data or {}).mission_bootstrap

    if not same_seed then
        cup_unlocked = {}
        progressive_unlocked = {}

        for _, code in pairs(ITEM_NAME_TO_CODE) do
            if not PROGRESSIVE_ITEM_CODES[code] then
                local obj = Tracker:FindObjectForCode(code)
                if obj ~= nil then
                    obj.Active = false
                end
            end
        end
    end

    slot_data = slot_data or {}
    cached_slot_data = slot_data
    -- A (re)connect delivers the full Archipelago.CheckedLocations snapshot, so ids
    -- remembered from the previous connection's events (possibly another seed's) go.
    event_checked_ids = {}
    activate_free_entry(slot_data, "character_unlock_order")
    activate_free_entry(slot_data, "kart_unlock_order")
    activate_bootstrap_progressive(slot_data, "time_trial_bootstrap")
    activate_bootstrap_progressive(slot_data, "mission_bootstrap")

    if slot_data.cup_bootstrap ~= nil then
        cup_unlocked[slot_data.cup_bootstrap] = true
        update_cup_needed_overlay(slot_data.cup_bootstrap)
    end

    -- Full resync of completion state (sections checked, item stages, progress
    -- counters) against Archipelago.CheckedLocations - see sync_all_checked_state's own
    -- docstring. Must run after cached_slot_data is set above (progress overlays need
    -- it) and after cup_bootstrap is marked (an already-checked bootstrap cup's Win
    -- section needs cup_unlocked already reflecting it for its own "!" overlay to clear
    -- correctly). AddItemHandler's own replay-on-connect already covers Character/Kart
    -- items and received Cup unlock items (AP replays items_received automatically) -
    -- this covers the LOCATION side, which nothing else replays. Always runs
    -- unconditionally (same_seed or not) - it's already a full idempotent rebuild from
    -- the guaranteed CheckedLocations snapshot, so it has none of the fragility the
    -- same_seed guard above exists for.
    sync_all_checked_state()
end

Archipelago:AddItemHandler("MKDS Item Tracker", onItemReceived)
Archipelago:AddLocationHandler("MKDS Location Tracker", onLocationChecked)
Archipelago:AddClearHandler("MKDS Item Tracker Reset", onClear)
