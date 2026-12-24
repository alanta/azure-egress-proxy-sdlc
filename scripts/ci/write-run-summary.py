#!/usr/bin/env python3
"""Show a run's prepare reports and agent logs on the page GitHub has for the run.

Usage: write-run-summary.py <dir>

Run only after check-no-secrets.py passed on <dir>: the page is as public as the artifact.
Finds the run directory under <dir> and appends to the file GITHUB_STEP_SUMMARY names: the
last prepare report, then, folded, the report of each earlier pass and each agent log. A
<dir> that is missing, or has none of these, writes nothing and passes.

The reports are the factory's own Markdown, which escapes what comes from elsewhere, so they
are rendered. The logs are untrusted: each is literal text in a code fence longer than any
run of backticks in it. Nothing that was read is printed, since the job's log is where GitHub
reads workflow commands.

GitHub refuses a page over 1 MiB. The reports get at most half and the logs the rest, in
equal shares, of which a short one leaves what it doesn't need to the others. A report that
doesn't fit loses its end and a log its start, and the page says so.
"""

from __future__ import annotations

import html
import os
import re
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

# Below GitHub's 1,048,576, which leaves room for what `_open_blocks` adds to a cut report.
PAGE_BYTES = 1_000_000
PASS_REPORT = re.compile(r"prepare\.pass-(\d+)\.md")
# Control characters but tab and newline, and the surrogates of a file name that isn't UTF-8.
UNPRINTABLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
# cmark, GitHub's Markdown parser, counts a fence's length up to 255 only: a line of 255
# backticks ends any longer fence. A longer run in a log is continued on a new line.
LONGEST_RUN = 200
REPORT_CUT = (
    "> **Cut here:** the rest of this report didn't fit. The run's artifact has all of it.\n\n"
)
LOG_CUT = "**The start of this log was cut** to fit. The run's artifact has all of it.\n\n"

# A report or log, rendered in at most the given number of bytes.
Part = Callable[[int], str]


def main(root: Path) -> int:
    run = _run_directory(root)
    if run is None:
        return 0
    passes = {
        int(match[1]): path
        for path in run.glob("prepare.pass-*.md")
        if (match := PASS_REPORT.fullmatch(path.name))
    }
    # The last pass's report is also prepare.md, unless an error stopped a later pass.
    last = passes.pop(max(passes)) if passes else None
    if (run / "prepare.md").is_file():
        last = run / "prepare.md"

    reports: list[Part] = [partial(_report, None, _read(last))] if last else []
    reports += [partial(_report, f"Report of pass {n}", _read(passes[n])) for n in sorted(passes)]
    # By stem, so that `x-apply.log` comes before `x-apply-2.log`.
    paths = sorted((run / "logs").glob("*.log"), key=lambda path: path.stem)
    logs: list[Part] = [partial(_log, path.name, _read(path)) for path in paths]

    page = "".join(_share(reports, PAGE_BYTES // 2))
    page += "".join(_share(logs, PAGE_BYTES - _size(page)))
    if page:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "ab") as summary:
            summary.write(page.encode())
    return 0


def _run_directory(root: Path) -> Path | None:
    """The directory of the run: the latest, by the start time that names it."""
    found = {path.parent for path in root.rglob("prepare*.md")}
    found |= {path.parent for path in root.rglob("logs") if path.is_dir()}
    return max(found, key=lambda path: path.name, default=None)


def _read(path: Path) -> str:
    text = path.read_bytes().decode("utf-8", "replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return UNPRINTABLE.sub("\ufffd", text).rstrip("\n")


def _size(text: str) -> int:
    return len(text.encode())


def _share(parts: list[Part], room: int) -> list[str]:
    """The parts, each in an equal share of `room`. The smallest goes first, so that what it
    leaves is shared by the ones after it."""
    sizes = [_size(part(sys.maxsize)) for part in parts]
    shown = [""] * len(parts)
    waiting = len(parts)
    for i in sorted(range(len(parts)), key=sizes.__getitem__):
        shown[i] = parts[i](room // waiting)
        room -= _size(shown[i])
        waiting -= 1
    return shown


def _report(title: str | None, text: str, room: int) -> str:
    """A report as Markdown, folded under its title when it has one."""
    before, after = ("", "\n\n")
    if title is not None:
        before, after = (_fold(title), "\n\n</details>\n\n")
    if _size(before + text + after) <= room:
        return before + text + after
    after = f"\n\n{REPORT_CUT}{after.lstrip()}"
    keep = max(room - _size(before + after), 0)
    kept = text.encode()[:keep].decode("utf-8", "ignore")
    # Whole lines only: half a table row or code span would render as something else.
    kept = kept.rpartition("\n")[0] or kept
    return before + kept + _open_blocks(kept) + after


def _open_blocks(report: str) -> str:
    """What closes the code fence and the folds that a cut left open in a report."""
    fence, folds = "", 0
    for line in report.split("\n"):
        mark = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif mark:
            fence = mark[1]
        elif line.startswith("<details"):
            folds += 1
        elif line.startswith("</details>"):
            folds -= 1
    return (f"\n{fence}" if fence else "") + "\n\n</details>" * folds


def _log(name: str, text: str, room: int) -> str:
    """An agent log, folded, as text that nothing in it can end."""
    text = re.sub(f"`{{{LONGEST_RUN}}}(?=`)", r"\g<0>\n", text)
    longest = max(map(len, re.findall("`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    shown_name = html.escape(UNPRINTABLE.sub("\ufffd", name.replace("\n", "\ufffd")))
    before = _fold(f"Agent log <code>{shown_name}</code>")
    opening, after = f"{fence}text\n", f"\n{fence}\n\n</details>\n\n"
    if _size(before + opening + text + after) <= room:
        return before + opening + text + after
    before += LOG_CUT
    keep = max(room - _size(before + opening + after), 0)
    data = text.encode()
    kept = data[len(data) - keep :].decode("utf-8", "ignore")
    return before + opening + kept + after


def _fold(title: str) -> str:
    return f"<details>\n<summary>{title}</summary>\n\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: write-run-summary.py <dir>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1])))
