# options.py
#
# Player-facing options, translated directly from Instructions.txt. See that file for
# the authoritative spec and rationale behind each rule.

from dataclasses import dataclass
from Options import Choice, Toggle, Range, PerGameCommonOptions, OptionError


class RandomizeCups(Toggle):
    """Whether Cups (Grand Prix) are part of the randomizer.

    Off: Cups are entirely vanilla - no items, no checks tied to them.
    On: every cup and its 4 tracks unlock progressively via received items, and winning
    Gold in a cup sends its checks.

    REDESIGNED 2026-08-11: this option now controls ONLY whether Cups are active in the
    AP economy (items/locations/checks exist at all) - it no longer also implies Cups
    count toward the goal. A cup can be randomized and giving checks even when the
    selected Goal doesn't use Cups at all (e.g. Goal is missions_count but Randomize
    Cups is separately turned on) - see rules.py's choose_active_cups vs.
    choose_goal_cup_win_target for the split, and Goal's own docstring.

    Forced on automatically if the selected Goal needs Cups (cups_all/cups_count, or
    combination with required_cup_count set) - see MKDSOptions.validate. Leaving this
    off while picking such a goal used to be a generation-time error; it's silently
    corrected instead now, since there's only one sensible value it could ever have in
    that case.
    """
    display_name = "Randomize Cups"


class RandomizeTimeTrial(Toggle):
    """Whether Time Trial course access and staff-ghost checks are part of the randomizer.

    Off: Time Trial is entirely vanilla - no items, no checks tied to it.
    On: Time Trial courses unlock progressively via received items, and beating a
    course's staff ghost sends a check.

    REDESIGNED 2026-08-11: this option now controls ONLY whether Time Trial is active in
    the AP economy - it no longer also implies Time Trial counts toward the goal. A
    track can be randomized and giving checks even when the selected Goal doesn't use
    Time Trial at all - see rules.py's choose_active_time_trials vs.
    choose_goal_time_trial_win_target for the split.

    Forced on automatically if the selected Goal needs Time Trial (time_trials_all/
    time_trials_count, or combination with required_time_trial_count set) - see
    MKDSOptions.validate. Leaving this off while picking such a goal used to be a
    generation-time error; it's silently corrected instead now, since there's only one
    sensible value it could ever have in that case.
    """
    display_name = "Randomize Time Trial"


class RandomizeMissionMode(Toggle):
    """Whether Mission Mode is part of the randomizer.

    Off: Mission Mode is entirely vanilla - no items, no checks tied to it.
    On: missions send "- Clear" checks and can be used for missions_count/combination
    goals. Missions always occupy their vanilla level slot - this option doesn't shuffle
    which mission is where, only whether Mission Mode participates in the AP economy at
    all.

    REDESIGNED 2026-08-11: this option now controls ONLY whether Mission Mode is active
    in the AP economy - it no longer also implies missions count toward the goal. A
    mission can be randomized and giving checks even when the selected Goal doesn't use
    Mission Mode at all - see rules.py's choose_active_missions vs.
    choose_goal_mission_win_target for the split.

    Forced on automatically if the selected Goal needs Mission Mode
    (mission_mode_complete/missions_count, or combination with required_mission_count
    set) - see MKDSOptions.validate. Leaving this off while picking such a goal used to
    be a generation-time error; it's silently corrected instead now, since there's only
    one sensible value it could ever have in that case.
    """
    display_name = "Randomize Mission Mode"


class RandomizeCharacters(Toggle):
    """Whether characters are part of the randomizer.

    Off: all characters are available as in the base game - no character items in the
    pool, no checks tied to them.
    On: characters unlock one at a time as Useful items received from the multiworld.

    Either way, Mission Mode checks always send regardless of character - each mission
    uses a game-determined character, not one you choose, so this option doesn't gate
    them (see client.py's _check_mission_result).
    """
    display_name = "Randomize Characters"


class RandomizeKarts(Toggle):
    """Whether karts are part of the randomizer. All 36 real karts (see items.py) work
    for any character (matches the base game: nothing ties a kart to one character).

    Off: all karts are available as in the base game - no kart items in the pool, no
    checks tied to them.
    On: one random kart is free per seed; every other kart unlocks individually as a
    Useful item received from the multiworld, and the SPECIFIC kart you actually drive
    for a run must have been legitimately received (your free one, or one you found) for
    that run's check to send - see rules.py/client.py.

    Either way, Mission Mode checks always send regardless of kart, for the same reason
    as RandomizeCharacters above - see client.py's _check_mission_result.
    """
    display_name = "Randomize Karts"


class Goal(Choice):
    """What must be completed to finish the seed.

    REDESIGNED 2026-08-11: Goal only decides what's REQUIRED to finish - it no longer
    also decides what's ACTIVE in the AP item/check economy (that's each category's own
    Randomize option now - RandomizeCups/RandomizeTimeTrial/RandomizeMissionMode). A
    category the Goal doesn't use can still be turned on and randomized, giving checks
    along the way, without those checks counting toward completion. MKDSOptions.validate
    still force-enables whichever Randomize option(s) the selected Goal actually needs,
    so the goal itself is always satisfiable regardless of how the Randomize options were
    left.

    combination uses whichever of required_cup_count / required_time_trial_count /
    required_mission_count are set above 0, all required together.
    """
    display_name = "Goal"
    option_mission_mode_complete = 0
    option_missions_count = 1
    option_cups_all = 2
    option_cups_count = 3
    option_time_trials_all = 4
    option_time_trials_count = 5
    option_combination = 6
    default = 2


class RequiredCupCount(Range):
    """How many cups must be won for goal cups_count, or as part of goal combination.
    0 means cups aren't part of a combination goal (ignored for non-cup goals)."""
    display_name = "Required Cup Count"
    range_start = 0
    range_end = 8
    default = 4


class RequiredTimeTrialCount(Range):
    """How many Time Trial staff ghosts must be beaten for goal time_trials_count, or as
    part of goal combination. 0 means time trials aren't part of a combination goal
    (ignored for non-time-trial goals).

    TODO: range_end should be the real total number of courses with staff ghosts (32
    if every Nitro+Retro track counts) - confirm during RAM/content mapping.
    """
    display_name = "Required Time Trial Count"
    range_start = 0
    range_end = 32
    default = 8


class RequiredMissionCount(Range):
    """How many missions must be cleared for goal missions_count, or as part of goal
    combination. 0 means missions aren't part of a combination goal (ignored for
    non-mission goals).
    """
    display_name = "Required Mission Count"
    range_start = 0
    range_end = 63  # confirmed via mkds-re: 7 levels x 9 missions each - see locations.py
    default = 20


@dataclass
class MKDSOptions(PerGameCommonOptions):
    randomize_cups: RandomizeCups
    randomize_time_trial: RandomizeTimeTrial
    randomize_mission_mode: RandomizeMissionMode
    randomize_characters: RandomizeCharacters
    randomize_karts: RandomizeKarts
    goal: Goal
    required_cup_count: RequiredCupCount
    required_time_trial_count: RequiredTimeTrialCount
    required_mission_count: RequiredMissionCount

    def validate(self) -> None:
        # Force Randomize Cups / Randomize Mission Mode / Randomize Time Trial on
        # whenever the selected Goal actually depends on that category, rather than
        # erroring and making the player fix their own YAML - there's only one sensible
        # value either option could have once the goal needs it, so just set it. Mirrors
        # exactly what rules.choose_goal_cup_win_target/_time_trial_win_target/
        # _mission_win_target treat as "this category is part of the goal" (combination
        # only pulls a category in if its own required_*_count is set above 0 - see
        # those functions' own docstrings) so this can never leave a category the goal
        # doesn't actually use forced on by mistake. This is now entirely orthogonal to
        # whether a category the goal DOESN'T use gets left on by the player - that's a
        # legitimate "randomized but not required" configuration since the 2026-08-11
        # active/required split (see rules.py's module docstring), not something this
        # method needs to touch.
        needs_cups = self.goal in (Goal.option_cups_all, Goal.option_cups_count) or (
            self.goal == Goal.option_combination and self.required_cup_count.value > 0
        )
        needs_missions = self.goal in (Goal.option_mission_mode_complete, Goal.option_missions_count) or (
            self.goal == Goal.option_combination and self.required_mission_count.value > 0
        )
        needs_time_trials = self.goal in (Goal.option_time_trials_all, Goal.option_time_trials_count) or (
            self.goal == Goal.option_combination and self.required_time_trial_count.value > 0
        )
        if needs_cups and not self.randomize_cups:
            self.randomize_cups.value = RandomizeCups.option_true
        if needs_missions and not self.randomize_mission_mode:
            self.randomize_mission_mode.value = RandomizeMissionMode.option_true
        if needs_time_trials and not self.randomize_time_trial:
            self.randomize_time_trial.value = RandomizeTimeTrial.option_true

        # Remaining checks are genuine misconfigurations with no sensible auto-fix (an
        # arbitrary nonzero default would be presumptuous, not helpful) - these still
        # hard-error.
        if self.goal == Goal.option_missions_count and self.required_mission_count.value < 1:
            raise OptionError("Goal 'missions_count' requires required_mission_count of at least 1.")

        if self.goal == Goal.option_cups_count and self.required_cup_count.value < 1:
            raise OptionError("Goal 'cups_count' requires required_cup_count of at least 1.")

        if self.goal == Goal.option_time_trials_count and self.required_time_trial_count.value < 1:
            raise OptionError("Goal 'time_trials_count' requires required_time_trial_count of at least 1.")

        if self.goal == Goal.option_combination and not (
            self.required_cup_count.value or self.required_time_trial_count.value or self.required_mission_count.value
        ):
            raise OptionError("Goal 'combination' needs at least one required_*_count option set above 0.")
