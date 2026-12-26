"""What a prepare run is doing, as it does it (factory-visibility, design decision 4): a line per
step on standard error, and the same line appended to `progress.log` in the run directory, so
that a run can be followed from another terminal with `tail -f`.

Every line that reaches a terminal or a log file passes `safe`: a name, a version or an agent's
tool output is untrusted text, and must not carry a token or steer the terminal that shows it.
Standard output isn't written here: it keeps the run's result lines.
"""

import re
import sys
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, TextIO

from sdlc.sandbox import REDACTED, redact

# The run directory's file that gets every progress line.
PROGRESS_LOG = "progress.log"
# How long a line may be, in characters; a longer one is cut.
LINE_LENGTH = 300
# How many of a unit's targets its goal names; the rest are counted.
GOAL_SHOWN = 2

# An escape sequence: a CSI (cursor moves, colours), an OSC (a terminal's title, links) or a
# string command up to its terminator, or a two-character escape. Its ESC alone would be
# removed with the other control characters, but what follows it would still be read by some
# terminals.
_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]?|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[PX^_][^\x1b]*(?:\x1b\\)?"
    r"|[ -/]*[0-~]?)"
)
# Unicode categories that are never shown: format characters (bidi controls, zero-width
# characters), private use and unassigned characters, and lone surrogates, which can't even be
# written as UTF-8. Control characters, line and paragraph separators become a space, so that
# lines joined into one stay readable.
_REMOVED = frozenset({"Cf", "Co", "Cn", "Cs"})
_SPACED = frozenset({"Cc", "Zl", "Zp"})
# What may stand between a token's characters in text that still shows it whole once escapes
# and the characters above are taken out.
_INVISIBLE = r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
_HIDDEN = rf"(?:{_ESCAPE.pattern}|{_INVISIBLE})*"


def safe(text: str, tokens: Iterable[str]) -> str:
    """The text as one line that can be shown and kept: every token's value replaced by
    `[redacted]`, escape sequences and format, private and unassigned characters removed,
    control characters other than tab and line separators made a space, and cut at
    LINE_LENGTH characters. A token is found with escapes or invisible characters between its
    characters too, and the text around it is cleaned on its own, so that an escape next to a
    token can't take the marker with it."""
    values = sorted({t for t in tokens if t}, key=len, reverse=True)
    parts = _token_pattern(tuple(values)).split(text) if values else [text]
    text = redact(REDACTED.join(cleaned(p) for p in parts), values)
    return text if len(text) <= LINE_LENGTH else text[: LINE_LENGTH - 5] + "[cut]"


@cache
def _token_pattern(values: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile("|".join(_HIDDEN.join(re.escape(c) for c in v) for v in values))


def cleaned(text: str) -> str:
    """The text without escape sequences and what is never shown, and with a space for each
    control character and line separator (`_REMOVED`, `_SPACED`)."""
    text = _ESCAPE.sub("", text)
    return "".join(
        " " if c != "\t" and unicodedata.category(c) in _SPACED else c
        for c in text
        if unicodedata.category(c) not in _REMOVED
    )


def goal(targets: list[dict[str, Any]]) -> str:
    """What a unit's change does, from its targets: `Go 1.25 to 1.27.5`, or for several their
    count and the first ones. A dependency is named by the last part of its id."""
    moves = [
        f"{t['dependency'].rsplit(':', 1)[-1]} {t['current']} to {t['version']}" for t in targets
    ]
    if len(moves) == 1:
        return moves[0]
    shown = ", ".join(moves[:GOAL_SHOWN])
    more = len(moves) - GOAL_SHOWN
    return f"{len(moves)} targets: {shown}" + (f" and {more} more" if more > 0 else "")


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Progress:
    """Reports each step as it starts, as `HH:MM:SSZ <unit>: <what>`, or `HH:MM:SSZ <what>` for
    a step of the whole run, on `stream` and appended to `log`. With neither, as a run has by
    default, it reports nothing."""

    tokens: tuple[str, ...] = ()
    log: Path | None = None
    stream: TextIO | None = None
    clock: Callable[[], datetime] = _now

    @classmethod
    def of_run(cls, directory: Path, tokens: tuple[str, ...]) -> "Progress":
        """The reporter of a run whose files are in `directory`: standard error and its
        `progress.log`."""
        return cls(tokens, directory / PROGRESS_LOG, sys.stderr)

    def __call__(self, what: str, unit: str | None = None) -> None:
        if self.log is None and self.stream is None:
            return
        line = f"{self.clock():%H:%M:%S}Z " + safe(
            what if unit is None else f"{unit}: {what}", self.tokens
        )
        if self.log is not None:
            try:
                with self.log.open("a", encoding="utf-8") as file:
                    file.write(line + "\n")
            except OSError as error:
                # The run goes on; the terminal still shows its progress.
                self.log = None
                self._show(safe(f"{PROGRESS_LOG} can't be written: {error}", self.tokens))
        self._show(line)

    def _show(self, line: str) -> None:
        """Print the line on the stream; a stream that can't be written is left, and the run
        goes on."""
        if self.stream is None:
            return
        try:
            print(line, file=self.stream, flush=True)
        except (OSError, ValueError):  # a closed or broken stream
            self.stream = None
