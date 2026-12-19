# Proposal

## Why

Modules and functions in `src/sdlc` have grown large (`check.py`, `agent.py` and `report.py` are over 1000 lines each, and `cli.run_scan` is 157 lines), and agent-written code tends to copy a decision into a second place instead of extending its home. Review alone didn't stop that. Guidance for agents and reviews, plus a deterministic check in CI, keeps it from growing further without forcing a rewrite today.

## What Changes

- AGENTS.md gets a "Code quality" section, and the per-task review covers structure as well as bugs.
- `scripts/ci/check-code-size.py` fails CI when a module exceeds 600 lines or a function 60 lines, against a hand-edited baseline of today's exceeders that may only shrink.
- The check runs as a step of the existing lint job.

## Capabilities

### New Capabilities

None. This changes how the system is developed, not what it does.

### Modified Capabilities

None. No spec delta applies; the system's behaviour is unchanged.

## Impact

AGENTS.md, `.github/workflows/ci.yml`, `scripts/ci/`, `tests/test_code_size.py`. No change to `src/`.
