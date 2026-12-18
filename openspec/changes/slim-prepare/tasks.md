## 1. Remove the per-unit PR code

- [x] 1.1 Delete `closing.py`, `deliver.push`/`needs_review`/`title`/`body`/`ensure_pr`/`open_pr`/`_open_pr`/`close_pr`, `ci.managed_prs`/`read_ci`, `branch.read`/`decide`/`Decision`/`start`/`commit_marker`, `agent.template_sha256` and `prepare._file_of`, with the tests that only exercised them; keep the tests of live code by calling the live function. New records leave out `closing`, `closed_prs` and `prs_not_closed`, which v2 keeps as optional. Verify: the reachability script finds nothing unreachable from `sdlc.cli:main`, the v2 fixture with `closing` still validates and renders, `uv run pytest` and ruff pass.

## 2. Split prepare.py into a package

- [x] 2.1 Move `prepare.py` into `prepare/` (`__init__` with `prepare_units` and `prepare_unit`, `reasons`, `run`, `relocate`, `unit`, `carry`, `fork`, `integration_repair`, `records`) and the bisection search into `search.py`, keeping `sdlc.prepare`'s public names. Verify: the moves change no logic (`git diff --color-moved` shows only moved blocks and imports; tests change only where they patched a module through `prepare`), `uv run pytest` and ruff pass.

## 3. One reuse decision and one commit helper

- [ ] 3.1 Replace the four inline checks of whether a found group is reused with `integration_branch.reusable`, which returns None or the reason, and route every commit through one helper that takes the identity, naming once which commits use the placeholder. Verify: the keep and carry tests pass unchanged, new tests cover each reason `reusable` gives, `uv run pytest` and ruff pass.

## 4. Orientation and #85

- [ ] 4.1 Add `docs/code-map.md` (modules by pipeline stage, "for X, read Y"), link it from `AGENTS.md`, and name the archived integrated-release design where the code cites "decision N". Verify: every module the map names exists.
- [ ] 4.2 Keep the tail of a failed image build's output in `SandboxError`, and put the tests that build images behind an `image` pytest marker that CI runs in its own step. Verify: a test shows the tail kept, `uv run pytest -m "not image"` skips them, and CI runs them.

## 5. Scratch run

- [ ] 5.1 Run one prepare against the scratch repository with `--date 2027-01-04`. Verify: it behaves as before: groups that still hold are kept, and nothing unexpected is pushed or recorded.
