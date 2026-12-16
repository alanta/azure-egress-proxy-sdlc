"""The agent's step (design decision 5): Claude Code applies a breaking unit, or repairs a
delivered change whose CI failed, in the sandbox, and the host takes back only what it can
vouch for, then commits it as the agent's step. An apply and a repair differ only in their
prompt, their role and the `Sdlc-Repair` trailer of their commit; everything below holds for
both, through the same code (`_attempt`).

The prompt is rendered from a template in `prompts/` (`apply` or `repair`), with the unit, and
for a repair the diff and the failed checks' output (`sdlc.repair`), as JSON data between
markers; its hash is recorded with the step. The model is pinned (`MODEL`), and so are the
Claude Code version and the image, which the record names by digest.

Everything the agent leaves behind is untrusted:
- Its stdout and stderr are never recorded. Only its JSON result is read, against a strict
  schema, and only the turns, the cost and the session id are taken from it, each checked for
  type and bounds; the session id must be the one the host gave the run. Anything else is an
  agent step whose result is an error, in the system's own words. The agent can still write
  a result of its own, so its turns, cost and error flag are only what it says: they count
  for accounting and for whether the attempt failed, and never pass a gate.
- The workspace is the agent's too. After the run, once its container is gone, the host never
  runs git in it. It takes back only the files `sandbox.regular_files` accepts, into its own
  checkout, whose working tree it empties first, so a file the agent removed is removed there
  too and shows as a deletion. Every file taken back, and every name, is searched for the
  value of each token the run knows, the Claude token given to the sandbox among them, and
  one that holds a token refuses the unit before anything is committed.
- What `regular_files` rejects is refused, unless it is exactly as the base has it: a symlink
  with the same target, or one of the files that steer git (`.gitattributes`, `.gitmodules`,
  `.lfsconfig`) with the same content. So the subject's own root `.gitattributes` passes, and
  any change to it, its removal included, refuses the unit.
- A file the base's ignore rules ignore is build output that would never be committed: it isn't
  taken back, and doesn't count toward the limits below (`_ignored`). Host git judges it in the
  host's checkout before that is emptied, so the rules are the `.gitignore` files of the commit
  the workspace was made from, never one the agent wrote in this attempt, with no user's exclude
  file (`subject.SAFE`). For a repair that commit is the delivered change. A `.gitignore` the
  agent writes is taken back like any file, and staging then follows it: it can only keep more
  out of the commit, never bring in what the base ignores. A tracked file is never ignored, a
  path beyond a symlink of the base is taken as not ignored, and what `regular_files` rejects is
  refused as below, ignored or not. Every name, an ignored one's included, is still checked for
  UTF-8 and for tokens.
- A name that isn't valid UTF-8, more than MAX_FILES files (those not taken back for being
  rejected included), a file over MAX_FILE_BYTES or more than MAX_TOTAL_BYTES in all refuses
  the unit. A file the agent added is committed non-executable, unless the base has that path
  executable.
- A path the agent added, changed or removed must be in the unit's footprint and not protected
  (`footprint`, design decision 15): the files of its targets and derived targets, its scopes'
  lock files and source, and, with a Go scope, the Go toolchain's declarations; never the
  verification policy, a file a declared check runs, or a test file. Anything else refuses the
  unit, as a failure no repair may address. A declaring file in a test directory, a
  repository-wide MSBuild file and a Dockerfile may change only on the recorded lines of the
  unit's targets and derived targets, by their versions (`footprint.held`).
- A file under `.github/workflows/` may only change as the check lets a Dockerfile change: on
  the lines the scan recorded for the unit's targets in it, each changed line equal to its base
  line with the old version replaced by the new (`check.beyond_targets`). A comment line, in
  any workflow, may also change by whole versions replaced: a current version of any of the
  unit's targets, derived targets included, by that target's version
  (`check.comment_replaced`, decision 12). Any other change to a workflow, an added or removed
  line or file included, refuses the unit.

Nothing git or the agent wrote reaches the record: what stops a unit is said in the system's own
words, naming at most a count, a path that is plainly a path, or the plain leading directories
of one (`_name`), with every token's value redacted. A refusal for a file names it that way, so
it can be diagnosed.

What is taken back is committed by the host, with the agent's step in its trailer; the check
then gates it like any other change. An attempt that fails comes back with its step's `failed`
set (`prepare_record.FAILED_ATTEMPTS`), so a marker commit can remember it. A run that ends
in an error is a failed attempt only when the agent itself stopped: at its turns or its budget
(`AGENT_STOPS`), or at the run's timeout. Any other error, such as a container that couldn't
run, an API or proxy error, or a result that can't be read, may be transient: its step comes
back without `failed`, so nothing remembers it and the next run tries again. The agent could
fake such an error to avoid a marker; that only buys a retry, which the cap on agent units and
the budget bound, and it relaxes no gate. The proxy's refusals are read once the proxy has
stopped, and are kept in the record only, as host names, never in a commit or a PR.
"""

import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

from sdlc import check, goimport, gotoolchain, gover, msbuild, sandbox, verify
from sdlc import footprint as footprints
from sdlc.apply import APPLY_FAILED, VERSION, Stopped, directive_on
from sdlc.branch import BranchError, commit_step, commit_unstamped
from sdlc.footprint import Footprint
from sdlc.prepare_record import AGENT_ERROR, DETAIL_LENGTH, REFUSED
from sdlc.sandbox import GIT_STEERING, Result, SandboxError
from sdlc.subject import SAFE, SubjectError, _git, git_env
from sdlc.verify_policy import NO_POLICY, VerifyPolicy

MODEL = "claude-sonnet-5-5"
APPLY = "apply"
REPAIR = "repair"
# The name of the integration's repair on the integration branch (`integration_branch.NAME`).
INTEGRATION = "integration"
# How long one run may take, and what it may spend, before Claude Code or the host stops it.
TIMEOUT = 45 * 60
# A step's budget when the caller gives none: the step budget the maintainer set (decision 11).
STEP_BUDGET_USD = 1.5
WORKFLOWS = ".github/workflows/"
# How many refusals the record lists, and how long a host name may be there.
REFUSALS_LISTED = 200
HOST_LENGTH = 300
# Bounds on what is read from the agent's output.
OUTPUT_LIMIT = 1_000_000
CHUNK = 1 << 20
# Git's modes of what the base tree may hold besides directories.
SYMLINK_MODE = "120000"
GITLINK_MODE = "160000"
# A name that may be shown in the record as it is; any other is described, not shown.
SHOWN_LENGTH = 200
SHOWN_NAME = re.compile(rf"^[A-Za-z0-9._/-]{{1,{SHOWN_LENGTH}}}$")
SHOWN_PART = re.compile(r"^[A-Za-z0-9._-]+$")
# How many paths a refusal names.
NAMES_SHOWN = 3
# What may be taken back from the workspace: more refuses the unit.
MAX_FILES = 20_000
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024
# How long a string from upstream may be in the prompt's data, and how many items a list.
# A longer target value refuses the unit; longer evidence is cut, saying so.
PROMPT_TEXT = 200
PROMPT_ITEMS = 50

# What is read from Claude Code's JSON result. Everything else in it, such as the answer's
# text, is ignored.
RESULT_SCHEMA = {
    "type": "object",
    "required": ["type", "subtype", "is_error", "num_turns", "total_cost_usd", "session_id"],
    "properties": {
        "type": {"const": "result"},
        "subtype": {"type": "string", "maxLength": 64},
        "is_error": {"type": "boolean"},
        "num_turns": {"type": "integer", "minimum": 0, "maximum": 10000},
        "total_cost_usd": {"type": "number", "minimum": 0, "maximum": 10000},
        "session_id": {"type": "string", "maxLength": 64},
        "modelUsage": {"type": "object", "maxProperties": 16},
    },
}
# What a unit stopped by an error that may be transient says: no marker remembers it.
NOT_REMEMBERED = "it may be transient, so it isn't remembered and the next run tries again"
# What parse_result says of a result it can't read.
OUTPUT_TOO_LONG = "the agent's output is too long to be its JSON result"
NOT_JSON = "the agent's output isn't a JSON result"
NOT_THE_FORM = "the agent's JSON result doesn't have the expected form"
OTHER_SESSION = "the agent's JSON result is of another session"
# Subtypes Claude Code reports for a run that didn't succeed, which the record may name.
STOPPED_SUBTYPES = ("error_max_turns", "error_during_execution", "error_max_budget_usd")
# The subtypes of the agent's own stops, at its turns or its budget: a failed attempt, never a
# transient error. Claude Code exits 1 for them, with its JSON result.
AGENT_STOPS = ("error_max_turns", "error_max_budget_usd")


@dataclass(frozen=True)
class Ran:
    """What a run of the agent left, apart from its workspace.

    `result` is None when the run itself failed, and `error` then says how, in the system's
    words; `timed_out` says that the run's timeout stopped it, which is the agent's own stop.
    `refused` is None when the proxy's refusals couldn't be read: unknown, not none.
    """

    image: str  # the agent image, pinned by digest
    claude_code_version: str
    result: Result | None
    error: str | None
    refused: list[str] | None
    timed_out: bool = False


# Runs a command in the agent's sandbox on a workspace, with the Claude token and the settings
# the code chose, such as GOTOOLCHAIN.
Runner = Callable[[Path, list[str], str, dict[str, str]], Ran]


def run_in_sandbox(
    workspace: Path, command: list[str], token: str, settings: dict[str, str] | None = None
) -> Ran:
    """Run the command in a sandbox of its own, so the proxy's log is this run's alone, and
    read the refusals once the proxy has stopped. `settings` are plain values the code chose
    (`sandbox.SETTINGS`). Raises SandboxError when the sandbox can't be started or taken
    down."""
    with sandbox.Sandbox() as box:
        if box.agent is None:
            raise SandboxError("the sandbox has no agent image")
        result: Result | None = None
        error: str | None = None
        timed_out = False
        try:
            result = box.run(
                workspace, command, token=token, timeout=TIMEOUT, settings=settings or {}
            )
        except SandboxError as failure:
            # Its text may quote the container's output: it isn't recorded.
            timed_out = "ran out of time" in str(failure)
            error = (
                f"the agent ran out of time after {TIMEOUT} seconds"
                if timed_out
                else "the agent's container couldn't run"
            )
        try:
            refused: list[str] | None = box.refused_when_stopped()
        except SandboxError:
            refused = None
        return Ran(box.agent.pinned, sandbox.CLAUDE_CODE_VERSION, result, error, refused, timed_out)


@cache
def template(name: str) -> str:
    return files("sdlc").joinpath(f"prompts/{name}.md").read_text()


def template_sha256(name: str) -> str:
    return hashlib.sha256(template(name).encode()).hexdigest()


class PromptError(ValueError):
    """The unit can't be given to the agent as it is."""


def prompt(
    name: str,
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    failure: dict[str, Any] | None = None,
    guidance: dict[str, Any] | None = None,
) -> str:
    """The prompt for a unit: the template, with the unit as JSON data between its markers,
    and for a repair the failure (`failure`: the diff and the failed checks' output, bounded
    by `sdlc.repair`) between its own. The data is the unit's name, reasons, targets with the
    declarations the scan recorded for them, and evidence; never upstream text such as release
    notes. `guidance`, which the code works out (`_guidance`), joins it: the verification
    commands, where the agent may write, the protected paths and the Go toolchain set for it.
    `<`, `>` and `&` are escaped in the JSON, so no value can close the markers, and
    the placeholders are filled in one pass, so no value can fill another.

    Strings from upstream are bounded: a target's dependency or version longer than
    PROMPT_TEXT raises PromptError, since a cut version would be wrong; in the evidence, a
    longer string, such as an alias or a version, is cut, and a list longer than PROMPT_ITEMS
    is cut, each saying so."""
    by_id = {entry["id"]: entry for entry in inventory}
    targets = []
    for target in unit["targets"]:
        location = by_id.get(target["dependency"], {}).get("location") or {}
        declared = {k: location[k] for k in ("file", "line") if k in location}
        for field in ("dependency", "current", "version", "update_type"):
            value = target.get(field)
            if isinstance(value, str) and len(value) > PROMPT_TEXT:
                raise PromptError(f"a target's {field} is longer than {PROMPT_TEXT} characters")
        targets.append(
            {
                "dependency": target["dependency"],
                "current": target["current"],
                "version": target["version"],
                "update_type": target.get("update_type"),
                "declared_at": _bounded(declared) or None,
            }
        )
    data = {
        "name": unit["name"],
        "reasons": unit["reasons"],
        "targets": targets,
        "evidence": _bounded(unit.get("evidence", {})),
    }
    if guidance is not None:
        data |= _bounded(guidance)
    values = {"unit": _data(data)}
    if failure is not None:
        values["failure"] = _data(failure)
    return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template(name))


PLACEHOLDER = re.compile(r"\{(unit|failure)\}")


def _data(value: Any) -> str:
    """The value as JSON that no string in it can end: ASCII, with `<`, `>` and `&` escaped."""
    text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True)
    for raw, escaped in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e")):
        text = text.replace(raw, escaped)
    return text


def _bounded(value: Any) -> Any:
    """The value with every string cut to PROMPT_TEXT characters and every list to
    PROMPT_ITEMS items, each cut saying so."""
    if isinstance(value, str):
        return value if len(value) <= PROMPT_TEXT else value[:PROMPT_TEXT] + "[cut]"
    if isinstance(value, dict):
        return {_bounded(str(k)): _bounded(v) for k, v in value.items()}
    if isinstance(value, list):
        kept = [_bounded(v) for v in value[:PROMPT_ITEMS]]
        more = len(value) - PROMPT_ITEMS
        return kept + ([f"[{more} more cut]"] if more > 0 else [])
    return value


def command(text: str, session: str, budget_usd: float = STEP_BUDGET_USD) -> list[str]:
    """Claude Code's command line: headless, with the pinned model, a budget, no project
    customizations (hooks, MCP servers, CLAUDE.md, skills), and the session id the host
    chose. It holds no secret; the token goes by name in the environment."""
    return [
        "claude",
        "-p",
        text,
        "--model",
        MODEL,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--safe-mode",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--max-budget-usd",
        f"{budget_usd:.2f}",
        "--session-id",
        session,
    ]


def parse_result(result: Result, session: str) -> tuple[dict[str, Any], bool]:
    """The step's result from the agent's output: its turns, cost and session id, or an error
    in the system's words, and whether that error is the agent's own stop (`AGENT_STOPS`).
    Nothing the agent wrote is quoted.

    Claude Code exits 1 with its JSON result when the run ends in an error, its own stops
    included, so a non-zero exit is read too: a valid result of this session with one of
    `AGENT_STOPS` is that stop; anything else is the exit code, which may be transient."""
    exited = {"error": f"the agent exited with code {result.returncode}"}
    if len(result.stdout) > OUTPUT_LIMIT:
        return exited if result.returncode else {"error": OUTPUT_TOO_LONG}, False
    try:
        data = json.loads(result.stdout, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return exited if result.returncode else {"error": NOT_JSON}, False
    if not _result_validator().is_valid(data):
        return exited if result.returncode else {"error": NOT_THE_FORM}, False
    subtype = data["subtype"]
    if data["session_id"] != session:
        return exited if result.returncode else {"error": OTHER_SESSION}, False
    if subtype in AGENT_STOPS:
        return {"error": f"the agent stopped with {subtype}"}, True
    if result.returncode:
        return exited, False
    if subtype != "success" or data["is_error"]:
        said = subtype if subtype in STOPPED_SUBTYPES else "an error"
        return {"error": f"the agent stopped with {said}"}, False
    if MODEL not in data.get("modelUsage", {}):
        return {"error": f"the agent's JSON result doesn't show the pinned model {MODEL}"}, False
    cost = data["total_cost_usd"]
    if isinstance(cost, bool) or not math.isfinite(cost):
        return {"error": NOT_THE_FORM}, False
    return {"turns": data["num_turns"], "cost_usd": round(cost, 6), "session_id": session}, False


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} isn't JSON")


@cache
def _result_validator() -> Draft202012Validator:
    return Draft202012Validator(RESULT_SCHEMA)


@dataclass(frozen=True)
class Applied:
    """The agent's change is committed; `step` is its step as the prepare record lists it."""

    step: dict[str, Any]


@dataclass(frozen=True)
class Refused:
    """Nothing is committed and the checkout is as it was. `step` is the agent's step, when
    the agent ran, with no changed files: what it left wasn't taken. It has `failed` when the
    attempt failed, and none when its run ended in an error that may be transient."""

    stopped: Stopped
    step: dict[str, Any] | None


class _Refusal(Exception):
    """What the agent left can't be taken back."""


def apply_unit(
    checkout: Path,
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    base: str,
    *,
    token: str,
    footprint: Footprint,
    known_tokens: Iterable[str] = (),
    derived: Iterable[dict[str, Any]] = (),
    raises: Iterable[dict[str, Any]] = (),
    policy: VerifyPolicy = NO_POLICY,
    runner: Runner = run_in_sandbox,
    budget_usd: float = STEP_BUDGET_USD,
) -> Applied | Refused:
    """Give a breaking unit to the agent with the `apply` prompt, in a workspace copied from
    the checkout, which is on the unit's branch at the scanned commit `base`. Take back what
    it left, and commit it as the agent's step.

    Any error but the agent's own resets the checkout and is raised again, except a sandbox
    that couldn't be started, which refuses the unit without a step. A run that ended in an
    error other than the agent's own stop refuses it with a step without `failed`."""
    return _attempt(
        checkout,
        unit,
        inventory,
        base,
        APPLY,
        None,
        token,
        tuple(known_tokens),
        runner,
        footprint,
        tuple(derived),
        policy,
        tuple(raises),
        budget_usd,
    )


def repair_unit(
    checkout: Path,
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    base: str,
    failure: dict[str, Any],
    *,
    token: str,
    footprint: Footprint,
    known_tokens: Iterable[str] = (),
    derived: Iterable[dict[str, Any]] = (),
    raises: Iterable[dict[str, Any]] = (),
    policy: VerifyPolicy = NO_POLICY,
    runner: Runner = run_in_sandbox,
    budget_usd: float = STEP_BUDGET_USD,
) -> Applied | Refused:
    """Give a delivered change whose CI failed to the agent with the `repair` prompt, which
    holds `failure` (the diff and the failed checks' output). The checkout is on the unit's
    branch at the delivered change, built on the scanned commit `base`. What the agent left is
    taken back against the delivered change, exactly as for an apply, and committed as the
    agent's repair step, with `Sdlc-Repair: true`. `derived` are the derived targets of the
    delivered change, as its check worked them out: a comment may follow them too. `raises`
    are the `go` and `toolchain` raises its check accepted: the agent's Go may follow them."""
    return _attempt(
        checkout,
        unit,
        inventory,
        base,
        REPAIR,
        failure,
        token,
        tuple(known_tokens),
        runner,
        footprint,
        tuple(derived),
        policy,
        tuple(raises),
        budget_usd,
    )


def repair_integration(
    checkout: Path,
    units: list[str],
    inventory: list[dict[str, Any]],
    base: str,
    failure: dict[str, Any],
    *,
    token: str,
    footprint: Footprint,
    known_tokens: Iterable[str] = (),
    policy: VerifyPolicy = NO_POLICY,
    runner: Runner = run_in_sandbox,
    budget_usd: float = STEP_BUDGET_USD,
) -> Applied | Refused:
    """Give the integration, whose CI failed on the fork, to the agent with the `repair`
    prompt (integrated-release, design decision 9). The checkout is at the integration's tip
    `base`, the scanned commit with the `units` on it; `failure` holds the failed checks the
    repair may read, with their output, the others by name and group, and the diff against the
    scanned commit. The integration's repair has no targets: it may change no dependency, and
    writes only within `footprint`, the units' together. What the agent left is taken back
    against `base` as for a unit, and committed without trailers, which the host stamps after
    its own check."""
    unit = {
        "name": INTEGRATION,
        "reasons": [],
        "targets": [],
        "evidence": {"integration_of": list(units)},
    }
    return _attempt(
        checkout,
        unit,
        inventory,
        base,
        REPAIR,
        failure,
        token,
        tuple(known_tokens),
        runner,
        footprint,
        (),
        policy,
        (),
        budget_usd,
    )


def _attempt(
    checkout: Path,
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    base: str,
    role: str,
    failure: dict[str, Any] | None,
    token: str,
    known_tokens: tuple[str, ...],
    runner: Runner,
    footprint: Footprint,
    derived: tuple[dict[str, Any], ...] = (),
    policy: VerifyPolicy = NO_POLICY,
    raises: tuple[dict[str, Any], ...] = (),
    budget_usd: float = STEP_BUDGET_USD,
) -> Applied | Refused:
    """One run of the agent in its role, with everything decision 5 enforces: the prompt as
    data, the sandbox, the strict result, the copy-back with its token scan, limits, workflow
    and git-steering rules, and the host's commit."""
    # The integration's repair has no targets: its stops name no dependency of its own.
    first = unit["targets"][0]["dependency"] if unit["targets"] else unit["name"]
    if not token.strip():
        return Refused(_stopped("there is no Claude token for the agent", first), None)
    # A derived target's declaration is the unit's to change too, even in a test directory.
    by_id = {entry["id"]: entry for entry in inventory}
    footprint = footprint.widened(
        file
        for d in derived
        if isinstance(
            file := (by_id.get(d.get("dependency")) or {}).get("location", {}).get("file"), str
        )
    )
    guidance, settings = _guidance(
        checkout, base, [*unit["targets"], *derived], inventory, footprint, policy, raises
    )
    try:
        text = prompt(role, unit, inventory, failure, guidance)
    except PromptError as error:
        return Refused(_stopped(f"the unit can't be given to the agent: {error}", first), None)
    session = str(uuid.uuid4())
    tokens = sorted({t for t in (token, token.strip(), *known_tokens) if t and t.strip()})
    workflow_lines = target_lines(unit["targets"], inventory, WORKFLOWS)
    # Every target's and derived target's line, for the files held to them (`footprint.held`).
    held_lines = target_lines([*unit["targets"], *derived], inventory, "")
    comments = versions([*unit["targets"], *derived])
    try:
        with sandbox.workspace(checkout) as work:
            ran = runner(work, command(text, session, budget_usd), token, settings)
            if ran.result is not None:
                result, own_stop = parse_result(ran.result, session)
            else:
                result, own_stop = {"error": ran.error or "the agent didn't run"}, ran.timed_out
            step = {
                "kind": "agent",
                "role": role,
                "model": MODEL,
                "image": ran.image,
                "claude_code_version": ran.claude_code_version,
                "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "result": result,
                "budget_usd": budget_usd,
            }
            refused = _listed(ran.refused)
            seen = {"refused_hosts": refused, "changed_files": []}
            if "error" in result:
                detail = f"the agent's run failed: {result['error']}"
                if own_stop:
                    return Refused(_stopped(detail, first), _failed(step | seen, AGENT_ERROR))
                detail += f"; {NOT_REMEMBERED}"
                return Refused(_stopped(detail, first), step | seen | {"this_run": True})
            try:
                changed = take_back(
                    work, checkout, tokens, footprint, workflow_lines, comments, held_lines
                )
            except (SandboxError, OSError) as error:
                _reset(checkout)
                said = _os_error(error, work, None)
                detail = f"refused: what the agent left can't be read: {said}"
                detail = sandbox.redact(detail, tokens)
                return Refused(_stopped(detail, first), _failed(step | seen, REFUSED))
            except SubjectError:
                _reset(checkout)
                detail = "refused: git couldn't take back what the agent left"
                return Refused(_stopped(detail, first), _failed(step | seen, REFUSED))
            except _Refusal as refusal:
                _reset(checkout)
                detail = sandbox.redact(f"refused: {refusal}", tokens)
                return Refused(_stopped(detail, first), _failed(step | seen, REFUSED))
            except BaseException:
                _reset(checkout)
                raise
    except SandboxError as error:
        detail = sandbox.redact(f"the agent's sandbox failed: {error}", tokens)
        return Refused(_stopped(detail[:DETAIL_LENGTH], first), None)

    if not changed:
        _reset(checkout)
        return Refused(_stopped("the agent changed nothing", first), _failed(step | seen, REFUSED))
    try:
        subject = f"{'Repair' if role == REPAIR else 'Apply'} {unit['name']} (agent)"
        if unit["name"] == INTEGRATION and role == REPAIR:
            committed = commit_unstamped(checkout, subject, step)
        else:
            committed = commit_step(
                checkout,
                subject,
                step,
                base,
                unit["targets"],
                role == REPAIR,
                reasons=unit["reasons"],
            )
    except BranchError:
        _reset(checkout)
        detail = "the agent's change couldn't be committed"
        return Refused(_stopped(detail, first), _failed(step | seen, REFUSED))
    except BaseException:
        _reset(checkout)
        raise
    return Applied(committed | {"refused_hosts": refused, "budget_usd": budget_usd})


def _failed(step: dict[str, Any], why: str) -> dict[str, Any]:
    """The step of an attempt that failed, as this run records it and its marker holds it."""
    return step | {"this_run": True, "failed": why}


def target_lines(
    targets: list[dict[str, Any]], inventory: list[dict[str, Any]], prefix: str
) -> dict[str, check.Replacements]:
    """The lines the scan recorded for the targets declared in files under `prefix`, by file,
    each with its targets' old and new version."""
    by_id = {entry["id"]: entry for entry in inventory}
    found: dict[str, check.Replacements] = {}
    for target in targets:
        location = by_id.get(target["dependency"], {}).get("location") or {}
        file, line = location.get("file"), location.get("line")
        old, new = target.get("current"), target.get("version")
        if not isinstance(file, str) or not file.startswith(prefix):
            continue
        if not isinstance(line, int) or isinstance(line, bool) or not (_plain(old) and _plain(new)):
            continue
        found.setdefault(file, {}).setdefault(line, []).append((old, new))
    return found


def versions(targets: Iterable[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each target's current version and its version, as a comment may replace them. Both are
    upstream's: a pair either of which isn't a plain version, as the applier takes one, such as
    one holding `${{`, a quote or a space, allows nothing."""
    return [
        (t["current"], t["version"])
        for t in targets
        if _plain(t.get("current")) and _plain(t.get("version"))
    ]


def _plain(version: Any) -> bool:
    return isinstance(version, str) and VERSION.fullmatch(version) is not None


def _listed(refused: list[str] | None) -> list[str] | None:
    """The refusals as the record holds them: at most REFUSALS_LISTED, each at most
    HOST_LENGTH long, with a last entry saying how many more there were."""
    if refused is None:
        return None
    listed = [h if len(h) <= HOST_LENGTH else sandbox.NOT_A_HOST for h in refused]
    if len(listed) > REFUSALS_LISTED:
        more = len(listed) - REFUSALS_LISTED + 1
        listed = [*listed[: REFUSALS_LISTED - 1], f"[{more} more refusals]"]
    return listed


def _stopped(detail: str, dependency: str) -> Stopped:
    return Stopped(APPLY_FAILED, {"detail": detail, "dependency": dependency})


def take_back(
    work: Path,
    checkout: Path,
    tokens: list[str],
    footprint: Footprint,
    workflow_lines: dict[str, check.Replacements] | None = None,
    comments: Iterable[tuple[str, str]] = (),
    held_lines: dict[str, check.Replacements] | None = None,
) -> list[str]:
    """Make the checkout's working tree what the agent left in the workspace, as far as it can
    be vouched for, and stage it; return the paths that changed. A file the base's ignore rules
    ignore isn't taken back and counts toward no limit. Raises _Refusal, leaving the checkout to
    be reset, when it can't: a token in a file or a name, a name that isn't valid UTF-8, too
    many files or bytes, a file that isn't regular and isn't as the base has it, a protected
    path or one outside the `footprint` added, changed or removed, a file held to its targets'
    `held_lines` changed beyond them, an ordinary project file changed beyond its references and
    plain properties (`msbuild`), a Go file that isn't a test made to import `testing`, a file
    that steers git changed, added or removed, a change under .github/workflows/ beyond the
    targets' versions on `workflow_lines` and the versions `comments` lets a comment line
    change, or a submodule in the base, which the copy-back doesn't handle; also when what the
    agent left can't be read. Each refusal for a file names it as `_name` does: a path the base
    has as it is, one the agent added only by the base's directory it is in. Raises
    SubjectError when git fails on the host's checkout."""
    base = _base_tree(checkout)
    known = Known.of(base)
    try:
        return _take_back(
            work, checkout, tokens, footprint, workflow_lines, comments, held_lines, base, known
        )
    except (SandboxError, OSError) as error:
        said = _os_error(error, work, known)
        raise _Refusal(f"what the agent left can't be read: {said}") from error


def _take_back(
    work: Path,
    checkout: Path,
    tokens: list[str],
    footprint: Footprint,
    workflow_lines: dict[str, check.Replacements] | None,
    comments: Iterable[tuple[str, str]],
    held_lines: dict[str, check.Replacements] | None,
    base: dict[str, tuple[str, str]],
    known: "Known",
) -> list[str]:
    allowed, rejected = sandbox.regular_files(work)
    for path in (*allowed, *rejected):
        name = path.as_posix()
        if not _utf8(name):
            raise _Refusal(f"a file's name isn't valid UTF-8: {_name(name, known)}")
        if any(t in name for t in tokens):
            shown = _name(sandbox.redact(name, tokens), known)
            raise _Refusal(
                f"a file's name holds the value of a token given to the sandbox: {shown}"
            )
    if any(mode == GITLINK_MODE for mode, _ in base.values()):
        raise _Refusal("the subject has a submodule, which the copy-back doesn't handle")
    # Judged before the checkout is emptied, while its working tree is the base's.
    ignored = _ignored(checkout, [p.as_posix() for p in allowed], base)
    taken = [p for p in allowed if p.as_posix() not in ignored]
    # What isn't taken for being rejected counts too: each is compared with the base.
    if len(taken) + len(rejected) > MAX_FILES:
        raise _Refusal(
            f"the agent left more than {MAX_FILES} files, counting the non-regular ones not taken"
        )
    needles = [t.encode() for t in tokens]

    kept = _unchanged_rejected(work, checkout, rejected, base, known)
    for path in base:
        if _steers(path) and path not in kept:
            raise _Refusal(f"{_name(path, known)} steers git, and the agent changed or removed it")

    _empty(checkout)
    holding: list[str] = []
    total = 0
    for relative in taken:
        name = relative.as_posix()
        executable = base.get(name, ("",))[0] == "100755"
        found, size = _copy(work / relative, checkout / relative, needles, executable, name, known)
        if found:
            holding.append(name)
        total += size
        if total > MAX_TOTAL_BYTES:
            raise _Refusal(
                f"the agent left more than {MAX_TOTAL_BYTES} bytes, the limit passed at "
                f"{_name(name, known)}"
            )
    if holding:
        files_hold = (
            "1 file taken back holds"
            if len(holding) == 1
            else f"{len(holding)} files taken back hold"
        )
        raise _Refusal(
            f"{files_hold} the value of a token given to the sandbox: "
            f"{_names(holding, tokens, known)}"
        )
    for path in sorted(kept):
        mode, content = kept[path]
        target = checkout / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == SYMLINK_MODE:
            os.symlink(content, target)
        else:
            target.write_bytes(content)
            target.chmod(0o755 if mode == "100755" else 0o644)

    try:
        _git("add", "--all", cwd=checkout)
    except SubjectError as error:
        # Git refuses some names, such as `.git.` or `GIT~1`, and says which: not recorded.
        raise _Refusal("git refused to stage what the agent left") from error
    return _judge(
        checkout,
        _Sides("HEAD", None),
        base,
        known,
        tokens,
        footprint,
        workflow_lines or {},
        list(comments),
        held_lines or {},
    )


@dataclass(frozen=True)
class _Sides:
    """What a change is judged between: a commit, and a commit or, for `None`, the index."""

    old: str
    new: str | None

    def diff(self, *options: str) -> list[str]:
        cached = ["--cached"] if self.new is None else []
        return ["diff", *cached, *options, self.old, *([self.new] if self.new else [])]

    def blob(self, path: str) -> str:
        return f":0:{path}" if self.new is None else f"{self.new}:{path}"


def judge_commit(
    checkout: Path,
    parent: str,
    commit: str,
    targets: list[dict[str, Any]],
    derived: list[dict[str, Any]],
    inventory: list[dict[str, Any]],
    footprint: Footprint,
) -> str | None:
    """Judge a commit of an agent step, carried onto another commit (`parent`), by every rule
    the copy-back judges what the agent leaves by (decision 15): the footprint and the
    protected paths, the files held to their targets' lines, ordinary project files, an import
    of `testing`, the workflow rule, the files that steer git, and the file modes it commits.
    `targets` and `derived` are the unit's, with `inventory`'s lines where they are in
    `parent`. Returns why it is refused, in the system's words, or None. Raises SubjectError
    when git fails."""
    base = _base_tree(checkout, parent)
    every = [*targets, *derived]
    try:
        _judge(
            checkout,
            _Sides(parent, commit),
            base,
            Known.of(base),
            [],
            footprint.widened(
                file
                for d in derived
                if isinstance(file := _file_of(inventory, d.get("dependency")), str)
            ),
            target_lines(targets, inventory, WORKFLOWS),
            versions(every),
            target_lines(every, inventory, ""),
        )
    except _Refusal as refusal:
        return str(refusal)
    return None


def _file_of(inventory: list[dict[str, Any]], dependency: Any) -> Any:
    return next(
        (e.get("location", {}).get("file") for e in inventory if e.get("id") == dependency), None
    )


def _judge(
    checkout: Path,
    sides: _Sides,
    base: dict[str, tuple[str, str]],
    known: "Known",
    tokens: list[str],
    footprint: Footprint,
    workflow_lines: dict[str, check.Replacements],
    comments: list[tuple[str, str]],
    held_lines: dict[str, check.Replacements],
) -> list[str]:
    """Judge a change by the rules on where and how the agent may write, and return the paths
    it changes. Raises _Refusal, naming the files as `_name` does."""
    out = _git_out(checkout, *sides.diff("--raw", "--no-renames", "-z", "--no-abbrev"))
    changed, modes = _raw(out)
    # Where it may write first: a protected path, then one outside the unit's footprint.
    refused = footprint.refused(changed)
    protected = [path for path, why in refused if why == "protected"]
    if protected:
        what = "a protected path" if len(protected) == 1 else f"{len(protected)} protected paths"
        raise _Refusal(f"the agent changed {what}: {_names(protected, tokens, known)}")
    if refused:
        outside = [path for path, _ in refused]
        what = "a path" if len(outside) == 1 else f"{len(outside)} paths"
        raise _Refusal(
            f"the agent changed {what} outside the unit's footprint: "
            f"{_names(outside, tokens, known)}"
        )
    # As the copy-back commits a file: regular, executable only where the base has it so.
    odd = [
        p
        for p in changed
        if modes[p] not in ("000000", "100644", "100755")
        or (modes[p] == "100755" and base.get(p, ("",))[0] != "100755")
    ]
    if odd:
        what = "a file" if len(odd) == 1 else f"{len(odd)} files"
        raise _Refusal(
            f"the agent changed {what} to a mode the copy-back doesn't commit: "
            f"{_names(odd, tokens, known)}"
        )
    held = [p for p in changed if _held(checkout, p, base)]
    beyond_lines = [p for p in held if _beyond_lines(checkout, sides, p, held_lines)]
    if beyond_lines:
        what = "a file" if len(beyond_lines) == 1 else f"{len(beyond_lines)} files"
        raise _Refusal(
            f"the agent changed {what} held to its targets' recorded lines beyond them: "
            f"{_names(beyond_lines, tokens, known)}"
        )
    projects = [
        p
        for p in changed
        if msbuild.is_project(p)
        and p not in held
        and _project_beyond(checkout, sides, p, base, held_lines)
    ]
    if projects:
        what = "a project file" if len(projects) == 1 else f"{len(projects)} project files"
        raise _Refusal(
            f"the agent changed {what} beyond its references, its plain properties and its "
            f"targets' versions: {_names(projects, tokens, known)}"
        )
    testing = [p for p in changed if _adds_testing(checkout, sides, p, base)]
    if testing:
        what = "a Go file" if len(testing) == 1 else f"{len(testing)} Go files"
        raise _Refusal(
            f"the agent made {what} that isn't a test import testing: "
            f"{_names(testing, tokens, known)}"
        )
    workflows = [p for p in changed if p.lower().startswith(WORKFLOWS)]
    beyond = [
        p for p in workflows if _workflow_beyond(checkout, sides, p, workflow_lines, comments)
    ]
    if beyond:
        changes = "a workflow" if len(beyond) == 1 else f"{len(beyond)} workflows"
        raise _Refusal(
            f"the agent changed {changes} under {WORKFLOWS} beyond the targets' versions on "
            f"their recorded lines and in comments: {_names(beyond, tokens, known)}"
        )
    steering = [p for p in changed if _steers(p)]
    if steering:
        raise _Refusal(f"{_name(steering[0], known)} steers git, and the agent changed it")
    return changed


def _raw(out: str) -> tuple[list[str], dict[str, str]]:
    """The paths of `git diff --raw -z` and the mode each has after the change, `000000` for
    one removed."""
    fields = out.split("\0")
    changed: list[str] = []
    modes: dict[str, str] = {}
    at = 0
    while at + 1 < len(fields):
        meta, path = fields[at], fields[at + 1]
        at += 2
        if not meta.startswith(":"):
            raise _Refusal("git shows the change in a form the copy-back doesn't read")
        modes[path] = meta[1:].split(" ")[1]
        changed.append(path)
    return changed, modes


def _project_beyond(
    checkout: Path,
    sides: _Sides,
    path: str,
    base: dict[str, tuple[str, str]],
    lines: dict[str, check.Replacements],
) -> bool:
    """Whether an ordinary project file changed beyond what `msbuild` allows. One added or
    removed has."""
    if path not in base:
        return True
    try:
        new = _blob(checkout, sides.blob(path))
    except SubjectError:
        return True  # removed
    pairs = [pair for found in (lines.get(path) or {}).values() for pair in found]
    return msbuild.changed_beyond(_blob(checkout, base[path][1]), new, pairs)


def _adds_testing(
    checkout: Path, sides: _Sides, path: str, base: dict[str, tuple[str, str]]
) -> bool:
    """Whether a Go file that isn't a test, as the change leaves it, imports `testing` where
    the base's doesn't."""
    if not path.endswith(".go") or path.lower().endswith("_test.go"):
        return False
    try:
        new = _blob(checkout, sides.blob(path))
    except SubjectError:
        return False  # removed
    if not goimport.imports_testing(new):
        return False
    return path not in base or not goimport.imports_testing(_blob(checkout, base[path][1]))


def _ignored(checkout: Path, paths: list[str], base: dict[str, tuple[str, str]]) -> set[str]:
    """The paths the base's ignore rules ignore, as host git judges them in the checkout, whose
    working tree must still be the base's: its `.gitignore` files are the rules. The workspace
    is never read: an ignore file the agent wrote in this attempt doesn't count. A tracked path
    is never ignored, as git's index says, and a path beyond a symlink of the base isn't asked,
    so it is taken as not ignored. Git reads each path as a pathspec, so each is given after
    `./`, where a leading `:` is no pathspec magic. Raises SubjectError when git can't tell."""
    links = {path for path, (mode, _) in base.items() if mode == SYMLINK_MODE}
    asked = [p for p in paths if not any(p.startswith(f"{link}/") for link in links)]
    if not asked:
        return set()
    result = subprocess.run(  # noqa: S603 - fixed git command, the paths are data on stdin
        ["git", *SAFE, "check-ignore", "--stdin", "-z"],  # noqa: S607 - git from PATH
        cwd=checkout,
        env=git_env(),
        input=b"".join(b"./" + os.fsencode(p) + b"\0" for p in asked),
        capture_output=True,
        check=False,
    )
    # 0: some are ignored; 1: none is.
    if result.returncode not in (0, 1):
        raise SubjectError("git check-ignore failed")
    try:
        said = {p.removeprefix("./") for p in result.stdout.decode("utf-8").split("\0") if p}
    except UnicodeDecodeError as error:
        raise SubjectError("git check-ignore answered with text that isn't UTF-8") from error
    return said & set(asked)


def _held(checkout: Path, path: str, base: dict[str, tuple[str, str]]) -> bool:
    """Whether a changed path is held to its targets' lines: by its name and place
    (`footprint.held`), or, for a project file of the base, as a test project by its content."""
    if footprints.held(path):
        return True
    if path not in base or base[path][0] not in ("100644", "100755"):
        return False
    content = _git_out(checkout, "cat-file", "blob", base[path][1]).encode()
    return footprints.is_test_project(path, content)


def _guidance(
    checkout: Path,
    base: str,
    targets: list[dict[str, Any]],
    inventory: list[dict[str, Any]],
    footprint: Footprint,
    policy: VerifyPolicy,
    raises: tuple[dict[str, Any], ...] = (),
) -> tuple[dict[str, Any], dict[str, str]]:
    """What the prompt tells the agent beyond the unit, worked out by the code, and the
    settings of its sandbox: the verification commands that would run for the unit's files
    (`verify.plan`), where it may write and what is protected (`footprint`), and the Go
    toolchain. None of it decides anything: the system verifies and checks again after."""
    planned, _ = verify.plan(sorted(footprint.files), checkout, policy)
    commands = []
    for step in planned:
        shown = {"command": list(step.command), "directory": step.directory}
        if shown not in commands:
            commands.append(shown)
    setting = _agent_toolchain(checkout, base, targets, inventory, footprint, raises)
    guidance = {
        "verification_commands": commands,
        "may_change": {
            "files": sorted(footprint.files),
            "below": [
                {"directory": where, "name_ends_with": ending, "except_below": list(apart)}
                for where, ending, apart in footprint.under
            ],
            "lock_files_below": [
                {"directory": where, "name": name, "except_below": list(apart)}
                for where, name, apart in footprint.locks
            ],
        },
        "protected": {
            "files": sorted({footprints.POLICY_PATH, *footprint.checks}),
            "and_everything_below": sorted(footprint.checks),
        },
        "go_toolchain": setting,
    }
    return guidance, {"GOTOOLCHAIN": setting}


def _agent_toolchain(
    checkout: Path,
    base: str,
    targets: Iterable[dict[str, Any]],
    inventory: list[dict[str, Any]],
    footprint: Footprint,
    raises: Iterable[dict[str, Any]] = (),
) -> str:
    """The GOTOOLCHAIN of the agent's sandbox: the highest release any of the unit's Go
    modules would get with the targets applied, else `local`. Never `auto`.

    Each module asks for what its go.mod at HEAD has (the scanned commit for an apply, the
    delivered change for a repair), with the `go` or `toolchain` line a target declares on set
    to the target's version. A release is accepted as verification accepts one
    (`verify.toolchains`): a `go` or `toolchain` value of the commit the change was built on,
    a raise the check accepted for the delivered change (`raises`), or a target's version on
    its line. A module asking for any other release counts as `local`, and its commands fail
    rather than fetch it."""
    targets = list(targets)
    raises = list(raises)
    files = sorted(f for f in footprint.files if PurePosixPath(f).name == "go.mod")
    files += sorted(
        f"{where}/go.mod" if where != "." else "go.mod"
        for where, ending, _ in footprint.under
        if ending == ".go"
    )
    highest = gotoolchain.LOCAL
    for file in dict.fromkeys(files):
        now = _directives_at(checkout, "HEAD", file)
        if now is None or any(len(values) > 1 for values in now.values()):
            continue  # verification names such a module; the agent gets nothing for it
        before_text = _text_at(checkout, base, file)
        before = _directives_in(before_text, file) if before_text is not None else None
        accepted = {(d, v) for d, values in (before or {}).items() for v in values}
        accepted |= {
            (r["directive"], r["to"])
            for r in raises
            if r.get("file") == file and isinstance(r.get("to"), str)
        }
        asked = {d: values[0] for d, values in now.items()}
        for moved in directive_targets(checkout, base, targets, inventory):
            if moved["file"] == file:
                asked[moved["directive"]] = moved["to"]
                accepted.add((moved["directive"], moved["to"]))
        found = gotoolchain.toolchain(asked.get("go"), asked.get("toolchain"), accepted)
        if (
            found.setting is not None
            and found.setting != gotoolchain.LOCAL
            and (
                highest == gotoolchain.LOCAL
                or (gover.toolchain_key(found.setting) or ()) > (gover.toolchain_key(highest) or ())
            )
        ):
            highest = found.setting
    return highest


def directive_targets(
    checkout: Path, base: str, targets: Iterable[dict[str, Any]], inventory: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """The go.mod `go` and `toolchain` lines the unit's targets move, each as the value the
    directive takes: `{"file", "directive", "to"}`. A target's line is read from `base`, the
    commit the change is built on, at the line `inventory` gives for it; Renovate names both
    lines `go`, so the line's first word tells them apart, and a `toolchain` line's value
    carries the `go` the version doesn't. Verification accepts these values as it accepts the
    raises the check accepted; so does the agent's sandbox."""
    by_id = {entry["id"]: entry for entry in inventory}
    found = []
    texts: dict[str, str | None] = {}
    for target in targets:
        location = by_id.get(target.get("dependency"), {}).get("location") or {}
        file, line, version = location.get("file"), location.get("line"), target.get("version")
        if not isinstance(file, str) or PurePosixPath(file).name != "go.mod":
            continue
        if not isinstance(line, int) or isinstance(line, bool) or not _plain(version):
            continue
        if file not in texts:
            texts[file] = _text_at(checkout, base, file)
        text = texts[file]
        directive = directive_on(text, line) if text is not None else None
        if directive in ("go", "toolchain"):
            value = version if directive == "go" else f"go{version}"
            found.append({"file": file, "directive": directive, "to": value})
    return found


def _text_at(checkout: Path, commit: str, file: str) -> str | None:
    """A file's text at a commit, or None when it can't be read."""
    try:
        return _git_out(checkout, "cat-file", "blob", f"{commit}:{file}")
    except (SubjectError, _Refusal):
        return None


def _directives_in(text: str, file: str) -> dict[str, list[str]] | None:
    """A go.mod's `go` and `toolchain` values, each as often as it gives them, or None when it
    can't be parsed."""
    try:
        parsed = check.parse_go_mod_text(text, file)
    except check.Unavailable:
        return None
    found: dict[str, list[str]] = {}
    for keyword, value in parsed.directives:
        if keyword in ("go", "toolchain"):
            found.setdefault(keyword, []).append(value)
    return found


def _directives_at(checkout: Path, commit: str, file: str) -> dict[str, list[str]] | None:
    """A go.mod's `go` and `toolchain` values at a commit, or None when it can't be read."""
    text = _text_at(checkout, commit, file)
    return _directives_in(text, file) if text is not None else None


def _beyond_lines(
    checkout: Path, sides: _Sides, path: str, lines: dict[str, check.Replacements]
) -> bool:
    """Whether a changed file changed beyond its targets' versions on their recorded lines."""
    allowed = lines.get(path)
    if not allowed:
        return True
    diff = _git_out(checkout, "--literal-pathspecs", *sides.diff(*check.DIFF_OPTIONS), "--", path)
    return check.beyond_targets(diff, allowed)


def _workflow_beyond(
    checkout: Path,
    sides: _Sides,
    path: str,
    lines: dict[str, check.Replacements],
    comments: list[tuple[str, str]],
) -> bool:
    """Whether a changed workflow changed beyond its targets' versions on their lines and the
    versions replaced in its comment lines."""
    allowed = lines.get(path)
    if not allowed and not comments:
        return True
    diff = _git_out(checkout, "--literal-pathspecs", *sides.diff(*check.DIFF_OPTIONS), "--", path)
    blocks = None  # without the base's text, no line counts as a comment
    if comments:
        try:
            blocks = check.block_lines(
                _git_out(checkout, "cat-file", "blob", f"{sides.old}:{path}")
            )
        except SubjectError:
            pass  # a workflow the base hasn't: its diff shows it added, beyond in any case
    return check.beyond_targets(diff, allowed, comments, blocks)


def _utf8(name: str) -> bool:
    """Whether a name the walk gave, with undecodable bytes as surrogates, is valid UTF-8."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _git_out(checkout: Path, *args: str) -> str:
    """Git's output on the host's checkout, read as UTF-8. Raises _Refusal when it isn't, and
    SubjectError, with no output of git's in it, when git fails."""
    result = subprocess.run(  # noqa: S603 - fixed git command, arguments are data
        ["git", *SAFE, *args],  # noqa: S607 - git from PATH
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError(f"git {args[0]} failed")
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise _Refusal("git shows what the agent left with text that isn't valid UTF-8") from error


def _base_tree(checkout: Path, commit: str = "HEAD") -> dict[str, tuple[str, str]]:
    """Every path of the checkout's `commit`, with its git mode and object id. A name that
    isn't UTF-8 is decoded as the workspace's walk decodes it, so the two compare."""
    result = subprocess.run(  # noqa: S603 - fixed git command, the commit is the host's
        ["git", *SAFE, "ls-tree", "-r", "-z", "--full-tree", commit],  # noqa: S607
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError("git ls-tree failed")
    tree = {}
    for item in result.stdout.split(b"\0"):
        if item:
            meta, _, path = item.partition(b"\t")
            mode, _, oid = meta.decode("ascii").split(" ")
            tree[os.fsdecode(path)] = (mode, oid)
    return tree


def _unchanged_rejected(
    work: Path,
    checkout: Path,
    rejected: list[Path],
    base: dict[str, tuple[str, str]],
    known: "Known",
) -> dict[str, tuple[str, bytes]]:
    """Each rejected path that is exactly as the base has it, with its mode and content: a
    symlink with the same target, or a regular file that steers git with the same content.
    Raises _Refusal for any other."""
    kept = {}
    for relative in rejected:
        path = relative.as_posix()
        mode = os.lstat(work / relative).st_mode
        had = base.get(path)
        if had is None:
            raise _Refusal(
                f"the agent left {_kind(mode, path)}, {_name(path, known)}, which isn't taken"
            )
        base_mode, oid = had
        content = _blob(checkout, oid)
        if base_mode == SYMLINK_MODE and stat.S_ISLNK(mode):
            same = os.fsencode(os.readlink(work / relative)) == content
        elif base_mode in ("100644", "100755") and stat.S_ISREG(mode):
            same = _read(work / relative, path, known) == content
        else:
            same = False
        if not same:
            raise _Refusal(
                f"the agent changed {_kind(mode, path)}, {_name(path, known)}, which isn't taken"
            )
        kept[path] = (base_mode, content)
    return kept


def _blob(checkout: Path, oid: str) -> bytes:
    """A blob of the base, as bytes, read from the host's checkout: never from the workspace's
    own .git, which is the agent's."""
    result = subprocess.run(  # noqa: S603 - fixed git command, the object id is data
        ["git", *SAFE, "cat-file", "blob", oid],  # noqa: S607 - git from PATH
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError(f"git cat-file failed for {oid}")
    return result.stdout


def _read(path: Path, name: str, known: "Known") -> bytes:
    """A regular file's content, opened without following a link, up to MAX_FILE_BYTES.
    `name` is its path in the workspace, which a refusal names."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _Refusal(
                f"a file changed into something that isn't a regular file: {_name(name, known)}"
            )
        chunks = []
        size = 0
        while chunk := os.read(fd, CHUNK):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise _Refusal(_too_big(name, known))
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _copy(
    source: Path, target: Path, needles: list[bytes], executable: bool, name: str, known: "Known"
) -> tuple[bool, int]:
    """Copy a regular file, opened without following a link, and say whether it holds any of
    the needles, and how many bytes it has. It is executable only when it is and `executable`
    says the base has it so. The search overlaps chunks, so a value split across two of them
    is found. Raises _Refusal, naming `name`, its path, for a file over MAX_FILE_BYTES."""
    overlap = max((len(n) for n in needles), default=1) - 1
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise _Refusal(
                f"a file changed into something that isn't a regular file: {_name(name, known)}"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o755 if executable and info.st_mode & stat.S_IXUSR else 0o644
        found = False
        tail = b""
        size = 0
        out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        try:
            while chunk := os.read(fd, CHUNK):
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise _Refusal(_too_big(name, known))
                window = tail + chunk
                found = found or any(n in window for n in needles)
                tail = window[-overlap:] if overlap else b""
                os.write(out, chunk)
        finally:
            os.close(out)
        os.chmod(target, mode)
        return found, size
    finally:
        os.close(fd)


def _empty(checkout: Path) -> None:
    """Remove everything from the checkout's working tree but its .git."""
    for entry in checkout.iterdir():
        if entry.name == ".git":
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _reset(checkout: Path) -> None:
    """Put the checkout back at its commit. Raises BranchError when git can't."""
    try:
        _git("reset", "--quiet", "--hard", cwd=checkout)
        _git("clean", "--quiet", "-ffdx", cwd=checkout)
    except SubjectError as error:
        raise BranchError(f"can't reset the checkout: {error}") from error


def _too_big(name: str, known: "Known") -> str:
    return f"the agent left a file of more than {MAX_FILE_BYTES} bytes: {_name(name, known)}"


def _os_error(error: BaseException, work: Path, known: "Known | None") -> str:
    """An error reading the workspace, in the system's words, naming the path as `_name` does:
    the path is the agent's text."""
    path: Path | None = None
    if isinstance(error, sandbox.UnreadableWorkspace):
        said, path = str(error), error.path
    elif isinstance(error, OSError):
        said = error.strerror or type(error).__name__
        path = sandbox.relative_path(error.filename, work)
    else:
        said = str(error)
    return f"{said}: {_name(path.as_posix(), known)}" if path is not None else said


def _kind(mode: int, path: str) -> str:
    if stat.S_ISLNK(mode):
        return "a symlink"
    if stat.S_ISFIFO(mode):
        return "a FIFO"
    if stat.S_ISSOCK(mode):
        return "a socket"
    if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        return "a device"
    if stat.S_ISDIR(mode):
        return "a directory that steers git" if _steers(path) else "a directory"
    return "a file that steers git" if _steers(path) else "a file"


def _steers(path: str) -> bool:
    return PurePosixPath(path).name.lower() in GIT_STEERING


@dataclass(frozen=True)
class Known:
    """The paths of the commit a change was built on, and their directories: what a refusal
    may name as it is. A name the agent chose, of a file it added, is the agent's text."""

    files: frozenset[str]
    directories: frozenset[str]

    @classmethod
    def of(cls, base: dict[str, tuple[str, str]]) -> "Known":
        directories = {
            "/".join(parts[:i])
            for path in base
            for parts in [path.split("/")]
            for i in range(1, len(parts))
        }
        return cls(frozenset(base), frozenset(directories))


def _name(path: str, known: Known | None) -> str:
    """A path as the record may show it. One the base has, as it is when it is plainly a path,
    else described, with as many of its leading directories as are plainly names. One the
    agent added, or any when the base isn't `known`, described by the base's directory it is
    in, as far as that is plainly named: the name is the agent's text."""
    if known is not None and path in known.files:
        if SHOWN_NAME.match(path):
            return path
        shown = _plain_directories(path, lambda _: True)
        if not shown:
            return "a file whose name isn't shown"
        return f"a file under {shown}/ whose name isn't shown"
    if known is None:
        return "a file whose name isn't shown"
    shown = _plain_directories(path, lambda d: d in known.directories)
    return f"a file the agent added under {shown}/" if shown else "a file the agent added"


def _plain_directories(path: str, allowed: Callable[[str], bool]) -> str:
    """The longest run of the path's leading directories that are plainly names and allowed."""
    shown: list[str] = []
    for part in path.split("/")[:-1]:
        joined = "/".join([*shown, part])
        if not SHOWN_PART.match(part) or len(joined) > SHOWN_LENGTH or not allowed(joined):
            break
        shown.append(part)
    return "/".join(shown)


def _names(paths: list[str], tokens: list[str], known: Known | None) -> str:
    """The first few paths as `_name` shows them, with tokens redacted, and how many more."""
    shown = ", ".join(_name(sandbox.redact(p, tokens), known) for p in paths[:NAMES_SHOWN])
    more = len(paths) - NAMES_SHOWN
    return f"{shown} and {more} more" if more > 0 else shown
