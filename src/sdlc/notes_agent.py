"""The agent that reads a breaking unit's release notes and says what they change for the
subject (explain-major-updates, design decisions 3 and 4).

It runs as the agent of `sdlc.agent` does, in the same sandbox, with the same pinned model and
strict reading of its result, but it can only read and search files (`READ_ONLY`), and nothing
is taken back from its workspace: its answer is all it leaves. It sees the notes of one unit, as
JSON data between markers.

The answer is untrusted. It is taken only when it has the form of `_answer_schema`, which bounds
it and names the versions whose notes were given, and when no token's value is in it. Its text is
made plain (`progress.cleaned`), but it may still hold an address or a mention: whoever shows it
escapes it. An answer that isn't taken is never quoted. Nothing here decides anything about the
update (ADR-0002).
"""

import json
import uuid
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sdlc import agent, sandbox
from sdlc.agent_log import AgentLog
from sdlc.prepare_record import DETAIL_LENGTH
from sdlc.progress import cleaned
from sdlc.release_notes import Collected, Note

NOTES = "notes"
# Claude Code's flags for an agent that only reads (https://code.claude.com/docs/en/cli-reference
# and /permission-modes; each is in the `--help` of `sandbox.CLAUDE_CODE_VERSION`):
# - `--tools` leaves only these of the built-in tools, and no MCP server's tool is left either;
# - `dontAsk` refuses what would need approval, such as a read outside the working directory,
#   where /proc/self/environ holds the Claude token;
# - `--restricted` refuses those reads whatever a rule allows, and ignores the settings files in
#   the subject, whose rules could allow them.
READ_ONLY = (
    "--tools",
    "Read,Grep,Glob",
    "--disallowedTools",
    "mcp__*",
    "--permission-mode",
    "dontAsk",
    "--restricted",
)
# Linux takes at most 128 KiB for one argument, its closing NUL included, and the prompt is one.
PROMPT_BYTES = 128 * 1024 - 1
# What a note takes in the prompt beyond its own JSON: its indentation, commas and brackets.
NOTE_LAYOUT = 64
# The bounds of an answer, which the prompt names too.
MAX_POINTS = 10
MAX_TEXT = 500

NOT_THE_FORM = (
    "the agent's answer doesn't have the expected form, or names a version whose notes it "
    "wasn't given"
)
HOLDS_A_TOKEN = "the agent's answer holds the value of a token"  # noqa: S105 - a message
NO_POINTS = "the agent found nothing in the notes to point out"


@dataclass(frozen=True)
class Point:
    """One thing the notes say has changed. Its text is the agent's: untrusted."""

    version: str  # of the note that says so, as `Note.version`
    change: str
    why: str | None  # why it matters to the subject; None when that is unclear
    test: str | None  # what to test; None when there is nothing to


@dataclass(frozen=True)
class Explained:
    """What the agent made of a unit's notes: its points, or why there are none."""

    points: tuple[Point, ...]
    none: str | None  # in the system's own words
    cut: bool  # whether notes were cut or left out to fit the prompt
    step: dict[str, Any] | None  # None when no agent ran


@dataclass(frozen=True)
class _Prompt:
    text: str
    versions: tuple[str, ...]  # whose notes it holds
    cut: bool


class _Unusable(ValueError):
    """The agent's answer can't be used, for a reason in the system's own words."""


def explain(
    checkout: Path,
    unit: dict[str, Any],
    collected: Mapping[str, Collected],
    *,
    token: str,
    known_tokens: Iterable[str] = (),
    runner: agent.Runner = agent.run_in_sandbox,
    budget_usd: float = agent.STEP_BUDGET_USD,
    log: AgentLog | None = None,
) -> Explained:
    """Give the notes `collected` for the unit's targets, by the target's dependency, to the
    agent, with a copy of the checkout's working tree. The checkout is left as it is."""
    if not token.strip():
        return Explained((), "there is no Claude token for the agent", False, None)
    try:
        prompt = _prompt(unit, collected)
    except agent.PromptError as error:
        return Explained((), f"the notes can't be given to the agent: {error}", False, None)
    session = str(uuid.uuid4())
    tokens = tuple(sorted({t.strip() for t in (token, *known_tokens) if t.strip()}))
    schema = _answer_schema(prompt.versions)
    command = agent.command(prompt.text, session, budget_usd, READ_ONLY)
    command += ["--json-schema", json.dumps(schema)]
    log = log or AgentLog()
    log.tokens = tokens
    try:
        with sandbox.workspace(checkout) as work, log:
            ran = runner(work, command, token, {}, log)
    except sandbox.SandboxError as error:
        why = sandbox.redact(f"the agent's sandbox failed: {error}", tokens)[:DETAIL_LENGTH]
        return Explained((), why, prompt.cut, None)
    step, _ = agent.step_of(ran, NOTES, prompt.text, session, budget_usd, log)
    step["refused_hosts"] = agent.listed(ran.refused)
    if ran.result is None or "error" in step["result"]:
        why = f"the agent's run failed: {step['result']['error']}"
        return Explained((), why, prompt.cut, step)
    try:
        # `step_of` found the output to be this session's result, as valid JSON.
        points = _points(json.loads(ran.result.stdout).get("structured_output"), schema, tokens)
    except _Unusable as error:
        return Explained((), str(error), prompt.cut, step)
    return Explained(points, None if points else NO_POINTS, prompt.cut, step)


def _prompt(unit: dict[str, Any], collected: Mapping[str, Collected]) -> _Prompt:
    """The prompt for a unit: the template, with the unit's targets and their notes as data.
    Targets of one repository have the same notes, which are given once. When the notes don't
    fit PROMPT_BYTES, each set of notes gets an equal share, and what a smaller one leaves goes to
    the larger ones. Raises PromptError when a target can't be given, or no note fits."""
    sections: dict[tuple[Note, ...], dict[str, Any]] = {}
    for target in unit["targets"]:
        found = collected.get(target["dependency"])
        if found is None or not found.notes:
            continue
        section = sections.setdefault(found.notes, {"of": [], "incomplete": False, "notes": []})
        section["of"].append(target["dependency"])
        section["incomplete"] |= found.left_out or bool(found.unread)
    update = {
        "name": unit["name"],
        "targets": [agent.target_data(target) for target in unit["targets"]],
        "release_notes": list(sections.values()),
    }

    def rendered() -> str:
        return agent.template(NOTES).replace("{update}", agent.as_data(update))

    room = PROMPT_BYTES - len(rendered().encode())
    cut = False
    smallest_first = sorted(sections, key=lambda notes: sum(_size(_given(n)) for n in notes))
    for done, notes in enumerate(smallest_first):
        kept = _newest(notes, room // (len(sections) - done))
        room -= sum(_size(note) for note in kept)
        sections[notes]["notes"] = kept
        if kept != [_given(note) for note in notes]:
            sections[notes]["incomplete"] = cut = True
    versions = {note["version"] for section in sections.values() for note in section["notes"]}
    if not versions:
        raise agent.PromptError("no release notes fit in its prompt")
    return _Prompt(rendered(), tuple(sorted(versions)), cut)


def _newest(notes: tuple[Note, ...], room: int) -> list[dict[str, str]]:
    """The notes, newest first, as far as they fit in `room` bytes of the prompt. The one that
    passes it is cut."""
    kept = []
    for note in notes:
        given = _given(note)
        if _size(given) > room:
            fits = range(1, len(note.text) + 1)
            length = bisect_right(fits, room, key=lambda n: _size(_given(note, n)))
            return [*kept, _given(note, length)] if length else kept
        kept.append(given)
        room -= _size(given)
    return kept


def _given(note: Note, length: int | None = None) -> dict[str, str]:
    return {"version": note.version, "text": note.text[:length]}


def _size(note: dict[str, str]) -> int:
    return len(agent.as_data(note)) + NOTE_LAYOUT


def _answer_schema(versions: tuple[str, ...]) -> dict[str, Any]:
    """The form of an answer. Claude Code holds the agent to it, so that it can correct itself,
    and `_points` checks it again."""
    text = {"type": "string", "pattern": r"\S", "maxLength": MAX_TEXT}
    point = {
        "change": text,
        "why": text | {"type": ["string", "null"]},
        "test": text | {"type": ["string", "null"]},
        "version": {"enum": list(versions)},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["points"],
        "properties": {
            "points": {
                "type": "array",
                "maxItems": MAX_POINTS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": list(point),
                    "properties": point,
                },
            }
        },
    }


def _points(answer: Any, schema: dict[str, Any], tokens: tuple[str, ...]) -> tuple[Point, ...]:
    """The answer's points, each text on one line. Raises _Unusable for an answer without the
    expected form, and for one that holds a token: also one the sandbox already redacted, or
    with white space or invisible characters in it."""
    if not Draft202012Validator(schema).is_valid(answer):
        raise _Unusable(NOT_THE_FORM)
    points = []
    for given in answer["points"]:
        texts = {k: given[k] for k in ("change", "why", "test")}
        for field, text in texts.items():
            if text is None:
                continue
            texts[field] = " ".join(cleaned(text).split())
            bare = "".join(texts[field].split())
            if not bare:  # it was only invisible characters
                raise _Unusable(NOT_THE_FORM)
            if any(held in bare for held in (*tokens, sandbox.REDACTED)):
                raise _Unusable(HOLDS_A_TOKEN)
        points.append(Point(given["version"], **texts))
    return tuple(points)
