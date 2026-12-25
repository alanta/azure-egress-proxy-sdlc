"""The agent's stream, read as it comes (factory-visibility, design decision 5).

Claude Code, run with `--output-format stream-json --verbose`, writes one JSON event per line
on standard output, and ends with a `result` event that holds what `--output-format json` gave
before. The sandbox hands each line, redacted, to an `AgentLog`, which:

- keeps the result line, only when it is the stream's last non-empty line: a line the agent's
  text imitates mid-stream is not a result. `agent.parse_result` reads it against the same
  strict schema and session check as before; a stream without one is "isn't a JSON result";
- renders each event as readable lines in `logs/<unit>-<role>.log` in the run directory, every
  line through `progress.safe`, flushed as it is written, so that `tail -f` shows the agent's
  turns while it works. The file stops at LOG_BYTES; the stream is still read to its end;
- counts the tool calls by tool name, a name that isn't one of Claude Code's tools counting
  as `other`.

The log holds the agent's untrusted text and the subject's files and CI output. Nothing reads it
back: the record, the report, commits, PRs and the status issue take nothing from it, and the
counts decide nothing (ADR-0002). The hosted run publishes the log in its artifact and on its
page (ADR-0005), after a search for the tokens' literal values. Redaction and that search can't
recognise a disguised value, such as an encoded or split one, so don't publish the log of a
local run.
"""

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import IO, Any

from sdlc.progress import safe

LOGS = "logs"
# The log file stops at this size, with a line that says so.
LOG_BYTES = 20 * 1000 * 1000
# How much of one tool result, of a tool call's input, and of one text of the agent, the log
# shows; every line is also cut at `progress.LINE_LENGTH`.
RESULT_CHARS = 2000
INPUT_CHARS = 200
TEXT_CHARS = 20_000
# Claude Code's own tools, the only names counted: any other name is the agent's text, which
# could carry a token's value past redaction as a JSON escape, so it counts as OTHER.
TOOLS = frozenset(
    {
        "Agent", "Bash", "BashOutput", "Edit", "ExitPlanMode", "Glob", "Grep", "KillShell",
        "LS", "MultiEdit", "NotebookEdit", "NotebookRead", "Read", "Skill", "SlashCommand",
        "Task", "TodoWrite", "WebFetch", "WebSearch", "Write",
    }
)  # fmt: skip
OTHER = "other"
# A unit's name the log's file name may hold; any other is named by a short hash.
FILE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,150}")
# The tools whose input the log shows by one field.
SHOWN_INPUT = {"Bash": "command", "Read": "file_path", "Edit": "file_path", "Write": "file_path"}


class AgentLog:
    """The sink of one agent run: its result line, its tool calls, and, given a path, its
    readable log. `relative` is the path as the record names it. Lines may come from two
    threads, the container's standard output and its standard error."""

    def __init__(self, path: Path | None = None, relative: str | None = None) -> None:
        self.path = path
        self.relative = relative
        # The values redacted from every line it writes; the agent's step sets them.
        self.tokens: tuple[str, ...] = ()
        # Set when a line couldn't be taken: the stream has no result then.
        self._broken = False
        self.tool_calls: dict[str, int] = {}
        self._result = ""
        self._file: IO[str] | None = None
        self._written = 0
        self._cut = False
        self._lock = threading.Lock()

    @classmethod
    def in_run(cls, directory: Path, unit: str, role: str) -> "AgentLog":
        """The log of a unit's agent run in `role` in the run directory: `logs/<unit>-<role>.log`,
        with a numeric suffix when that exists, the unit named by a short hash when its name
        isn't plainly a file name."""
        plain = FILE_NAME.fullmatch(unit) and ".." not in unit
        base = f"{unit if plain else hashlib.sha256(unit.encode()).hexdigest()[:12]}-{role}"
        name, n = f"{base}.log", 1
        while (directory / LOGS / name).exists():
            n += 1
            name = f"{base}-{n}.log"
        return cls(directory / LOGS / name, f"{LOGS}/{name}")

    @property
    def result(self) -> str:
        """The stream's result line, or empty when its last non-empty line isn't one, or a
        line couldn't be taken."""
        return "" if self._broken else self._result

    def recorded(self) -> dict[str, Any]:
        """What the agent's step records of the stream: the log's path, when it has one, and
        the tool calls."""
        found: dict[str, Any] = {"tool_calls": dict(sorted(self.tool_calls.items()))}
        return found | ({"log": self.relative} if self.relative is not None else {})

    def __enter__(self) -> "AgentLog":
        """Open the log file, before the container starts. One that can't be opened leaves the
        run without a readable log, never without its result."""
        if self.path is not None:
            try:
                self.path.parent.mkdir(exist_ok=True)
                self._file = self.path.open("x", encoding="utf-8")
            except OSError:  # the record names no log that doesn't exist
                self._file = self.relative = None
        return self

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None

    def __call__(self, stream: str, line: str | None) -> None:
        """Take one line of the container's `stream`, `stdout` or `stderr`; None is a line
        too long to read, which was skipped."""
        with self._lock:
            try:
                self._take(stream, line)
            except Exception:  # nothing expected it; the result isn't taken from the stream
                self._broken = True

    def _take(self, stream: str, line: str | None) -> None:
        if stream == "stderr":
            if line is not None and line.strip():
                self._write(f"stderr: {line}")
            return
        if line is None:
            self._result = ""
            self._write("[a line over 1 MiB was skipped]")
            return
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            event = None
        is_result = isinstance(event, dict) and event.get("type") == "result"
        self._result = line if is_result else ""
        for shown in _rendered(event, line, self.tool_calls):
            self._write(shown)

    def _write(self, text: str) -> None:
        if self._file is None or self._cut:
            return
        for part in text.splitlines() or [""]:
            line = safe(part, self.tokens) + "\n"
            size = len(line.encode("utf-8"))
            if self._written + size > LOG_BYTES:
                self._cut = True
                line = "[cut at 20 MB]\n"
            try:
                self._file.write(line)
                self._file.flush()
            except OSError:
                self._cut = True
            self._written += size
            if self._cut:
                return


def _rendered(event: Any, line: str, counts: dict[str, int]) -> list[str]:
    """An event as the log shows it, counting its tool calls."""
    if not isinstance(event, dict):
        return [f"[not an event] {line[:INPUT_CHARS]}"]
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        return [f"session started: model {event.get('model')}"]
    if kind == "result":
        cost = event.get("total_cost_usd")
        return [f"result: {event.get('subtype')}, {event.get('num_turns')} turns, cost {cost} USD"]
    message = event.get("message") if kind in ("assistant", "user") else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return [f"[{str(kind)[:INPUT_CHARS]}]"]
    shown: list[str] = []
    for block in content:
        if isinstance(block, dict):
            shown += _block(block, counts)
    return shown


def _block(block: dict[str, Any], counts: dict[str, int]) -> list[str]:
    kind = block.get("type")
    if kind == "text":
        text = str(block.get("text"))
        left = len(text) - TEXT_CHARS
        return [f"agent: {text[:TEXT_CHARS]}"] + (
            [f"[{left} more characters left out]"] if left > 0 else []
        )
    if kind == "thinking":
        return [f"thinking: {len(str(block.get('thinking', '')))} characters"]
    if kind == "tool_use":
        name = _count(block.get("name"), counts)
        return [f"tool {name}: {_input(block.get('name'), block.get('input'))}"]
    if kind == "tool_result":
        text = _result_text(block.get("content"))
        left = len(text) - RESULT_CHARS
        error = " (error)" if block.get("is_error") is True else ""
        lines = [f"tool result{error}:", *text[:RESULT_CHARS].splitlines()]
        return lines + ([f"[{left} more characters left out]"] if left > 0 else [])
    return [f"[{str(kind)[:INPUT_CHARS]}]"]


def _count(name: Any, counts: dict[str, int]) -> str:
    """Count a tool call by its name, `other` when it isn't one of Claude Code's tools; the
    name as counted."""
    counted = name if name in TOOLS else OTHER
    counts[counted] = counts.get(counted, 0) + 1
    return counted


def _input(name: Any, given: Any) -> str:
    field = SHOWN_INPUT.get(name) if isinstance(name, str) else None
    if field is not None and isinstance(given, dict) and isinstance(given.get(field), str):
        text = given[field]
    else:
        text = json.dumps(given, separators=(",", ":"), ensure_ascii=False, default=str)
    return text if len(text) <= INPUT_CHARS else text[:INPUT_CHARS] + " [cut]"


def _result_text(content: Any) -> str:
    """A tool result's text: a string, or its text blocks joined, or its JSON otherwise."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks = [b for b in content if isinstance(b, dict)]
        texts = [b["text"] for b in blocks if isinstance(b.get("text"), str)]
        if len(texts) == len(blocks):
            return "\n".join(texts)
    return json.dumps(content, ensure_ascii=False, default=str)
