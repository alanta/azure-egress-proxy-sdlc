"""The outcomes a prepare run gives, the reasons its record states, and the run's limits and
names."""

from sdlc import (
    check,
)

INTEGRATED = "integrated"


APPLY_FAILED = "apply_failed"


CHECK_FAILED = "check_failed"


VERIFY_FAILED = "verify_failed"


VERIFY_UNKNOWN = "verify_unknown"


REFUSALS_UNKNOWN = "refusals_unknown"


ALREADY_ATTEMPTED = "already_attempted"


DEFERRED = "deferred"


HELD = "held"


CI_FAILED = "ci_failed"


CLOSED_BY_MAINTAINER = "closed_by_maintainer"


MAX_AGENT_UNITS = 2


# What a run writes as the prepare record's `schema_version`: a marker of the one schema, which
# changes with the code.
RECORD_VERSION = "3"


# How many of the modules a change adds transitively an escalation's evidence names: each is
# at most ~210 characters, and the evidence at most 1000.
MODULES_SHOWN = 4


# The spending limits (design decision 11; the maintainer's decision 4).
CAP_USD = 5.0


STEP_USD = 1.5


MINIMUM_USD = 0.5


CENTS = 0.005


# The check's failures a repair can address: a target or a derived target not reached, and a
# lock file behind its declarations, which refreshing the lock files mends.
REPAIRABLE = (check.TARGET_NOT_REACHED, check.DERIVED_NOT_REACHED, check.LOCK_DRIFT)


AGENT_NOT_GIVEN = (
    "The deterministic applier didn't make this breaking unit's change, so it needs the agent, "
    "which this run gives only the units it names; it is deferred to a later run."
)


AGENT_UNITS_SPENT = (
    "The deterministic applier didn't make this breaking unit's change, so it needs the agent, "
    "and this run gave the agent as many units as it may ({count}); it is deferred to a later "
    "run."
)


REPAIR_NOT_GIVEN = (
    "A repair goes to the agent, which this run gives only the units it names; the unit is "
    "deferred to a later run."
)


REPAIR_UNITS_SPENT = (
    "A repair goes to the agent, and this run gave the agent as many units as it may "
    "({count}); the unit is deferred to a later run."
)


CAP_SPENT = (
    "The agent's work is deferred to a later run: {left} of the run's agent cap is left, less "
    "than the {minimum} a step needs."
)


COST_UNKNOWN = (
    "The agent's work is deferred to a later run: the cost of an earlier agent step couldn't "
    "be read, so what is left of the run's agent cap isn't known."
)


ATTEMPTED = (
    "An earlier run for the same scanned commit, targets and reasons left the unit out: "
    "{why}. Its marker on the fork remembers it, so it isn't attempted again until the scanned "
    "commit, the targets or the reasons change."
)


HELD_MARKER = (
    "An earlier run held the unit for the maintainer ({category}); its marker on the fork keeps "
    "it held until the scanned commit, the targets or the reasons change."
)


MARKERS_UNREAD = (
    "Whether an earlier run left the unit out can't be read from the fork, so it isn't "
    "attempted this run: {error}"
)


LINE_MOVED = (
    "an earlier unit's change rewrote line {line} of {file}, where the scan found {dependency}, "
    "so the change can't be made on the integration's state; it may be made once that unit "
    "changes, so it isn't remembered"
)


CHECK_UNKNOWN = (
    "the change's check couldn't tell whether it passes ({failures} unknown); that may be "
    "transient, so it isn't remembered and the next run tries again"
)


VERIFY_UNKNOWN_DETAIL = (
    "the change passed its check, but its verification couldn't establish a result; it isn't "
    "remembered, and the next run tries again"
)


VERIFY_FAILED_UNREAD = (
    "the change failed its verification, but what the sandbox's proxy refused couldn't be "
    "read, so a refused host may have caused it; it isn't repaired or remembered, and the next "
    "run tries again"
)


REFUSALS_UNKNOWN_DETAIL = (
    "what the sandbox's proxy refused the agent couldn't be read, so whether the agent stayed "
    "within the allowlist isn't known; the unit stops here, isn't remembered, and the next run "
    "tries again"
)


REFUSED_HOSTS = "the sandbox's proxy refused {hosts} during the unit's {where}"


MARKER_NOT_PUSHED = "the fork's guard isn't met, so nothing is pushed this run"


NOTHING_JOINED = "no unit joined the integration this run, so there is nothing to replace it with"


HELD_BACK = (
    "the fork's branch holds the change of {units}, which this run left out for a reason that "
    "may pass; it is left for the next run to keep or carry"
)


NO_UNIT = "no unit is on the integration, so there is nothing for CI or a dry run to judge"


TIP_NOT_ON_FORK = (
    "the integration's tip isn't on the fork ({push}), so the subject's CI doesn't run on it"
)


CI_NOT_PASSED = "the subject's CI on the integration's tip hasn't passed: it is {state}"


DEFAULT_BRANCH = (
    "the fork's default branch is {default!r}, not {base!r}, so release.yml isn't dispatched "
    "from it"
)


RELEASE_INACTIVE = "release.yml isn't active on the fork ({state}), so it isn't dispatched"


DRY_RUN_UNREAD = "the dry run on the tip couldn't be read: {error}"


DRY_RUN_UNDISPATCHED = "release.yml couldn't be dispatched on the tip: {error}"


DRY_RUN_CONCLUDED = "the dry run concluded {conclusion!r}, which says neither passed nor failed"


OUTPUTS_UNREAD = "the dry run passed, but what it built couldn't be read: {error}"


BASE_NOT_KEPT = "sdlc/base couldn't be kept at the scanned commit, so the integration isn't pushed"


BASE_NOT_AT_SCAN = (
    "sdlc/base couldn't be kept at the scanned commit, so the tip's CI isn't judged this run"
)


BASE_MOVED = (
    "sdlc/base had to be moved to the scanned commit under a tip the fork already had; the PR "
    "inside the fork is opened again so that CI runs against it, and the next run judges it"
)


INTEGRATION_MOVED = (
    "sdlc/integration on the fork isn't at the tip any more, so a dispatch would build another "
    "commit; it isn't dispatched"
)


BASE_UNREAD = "the scanned commit's CI on the subject couldn't be read: {error}"


INTEGRATION_NOT_GIVEN = (
    "The integration's repair goes to the agent, which this run gives only the units it names; "
    "it is deferred to a later run."
)


INTEGRATION_UNITS_SPENT = (
    "The integration's repair goes to the agent, and this run gave the agent as many units as "
    "it may ({count}); it is deferred to a later run."
)


REPAIRED = (
    "the integration was repaired this run, so CI runs again on the repaired tip, and the next "
    "run judges it"
)


REPAIR_HOSTS = "the sandbox's proxy refused {hosts} during the integration repair's {where}"


REPAIR_CHECK_FAILED = "the repaired integration failed its check: {kinds}"


REPAIR_VERIFY_FAILED = "the repaired integration failed its verification: {commands}"


REPAIR_UNKNOWN = (
    "the repaired integration's {what} couldn't establish a result; that may be transient, so "
    "it isn't remembered, and the next run tries again"
)


REPAIR_UNREAD_FAILURE = (
    "the repaired integration failed its verification, but what the sandbox's proxy refused "
    "couldn't be read; it isn't remembered, and the next run tries again"
)


CI_BLAMED = (
    "the search found that its change breaks CI: {checks} failed on the prefix it tops and "
    "passed below it"
)


TRIAL = "sdlc/trial"


TRIAL_UNREAD = "sdlc/trial couldn't be read, so whether a search is under way isn't known: {error}"


PREFIX_UNREAD = "a prefix's CI between the passing and the failing one couldn't be read"


SCAN_UNREAD = (
    "the scanned commit's CI on the subject couldn't be read, so whether it passes the failing "
    "checks isn't known"
)


TRIAL_NOT_MOVED = "sdlc/trial couldn't be moved to the prefix to test: {error}"


REPAIR_SEARCH = "{detail}; the search for the unit that breaks CI starts with the next run"


WAITS_UNIT = "A unit on the integration: none joined it this run."


WAITS_PUSH = "The integration's tip on the fork: its push was {push}."


WAITS_CI = "The subject's CI on the integration's tip to pass: it is {state}"


WAITS_FAILED = "The subject's CI on the integration's tip failed: {checks}"


WAITS_DRY_RUN = "The release dry run on the integration's tip to pass: it is {state}"


WAITS_RELEASE_CI = "The release PR's CI on the subject failed on the integration's tip: {checks}"


UNEXPECTED_REPAIR = (
    "an error nothing expected stopped the integration's repair ({error}); nothing of it is on "
    "the branch"
)


REPAIR_NOT_CARRIED = "the integration's repair couldn't be carried onto the scanned commit: {why}"


RELEASE_WORKFLOW = "release.yml"


# The guard's setting for the machine account's commit identity (`Run.identity`).
IDENTITY_SETTING = "commit identity"


UNIT_KEYS = ("name", "position", "reasons", "breaking", "targets", "scopes")
