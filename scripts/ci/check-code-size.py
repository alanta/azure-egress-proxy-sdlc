#!/usr/bin/env python3
"""Fail when a module or function in src/sdlc grows past the size budget.

Budget: a module is at most 600 lines, a function or method at most 60 lines. A
function's size is its whole span, from `def` (or its first decorator) to its last
line; a nested def counts toward the outer function and is also checked on its own.

scripts/ci/code-size-baseline.json lists what is over budget today, with its size.
Every entry has a non-empty `why`. Sizes are indicators, not targets: an exceeder passes
once it is listed with a `why`, which makes the exception visible in a reviewed diff. A
listed item may shrink but not grow past its recorded size (to grow, update the size and
the why). An exceeder that is not listed fails. A listed item that now fits fails too:
remove it, so the baseline only tightens. Edit the baseline by hand.
"""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path

MAX_MODULE = 600
MAX_FUNCTION = 60
ROOT = Path(__file__).resolve().parents[2]
SOURCE = "src/sdlc"
BASELINE = "scripts/ci/code-size-baseline.json"


def measure(root: Path) -> dict[str, tuple[int, int]]:
    """Return key -> (size, limit) for every module and function over its limit.

    A module's key is its path; a function's is `path::Qualified.name`.
    """
    over: dict[str, tuple[int, int]] = {}
    for path in sorted((root / SOURCE).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        if lines > MAX_MODULE:
            over[rel] = (lines, MAX_MODULE)
        _walk(ast.parse(text), rel, "", over)
    return over


def _walk(node: ast.AST, rel: str, prefix: str, over: dict[str, tuple[int, int]]) -> None:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            _walk(child, rel, f"{prefix}{child.name}.", over)
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
            size = (child.end_lineno or child.lineno) - first + 1
            key = f"{rel}::{prefix}{child.name}"
            if size > MAX_FUNCTION:
                # Same name twice (overloads, branches): the larger one counts.
                over[key] = (max(size, over.get(key, (0, 0))[0]), MAX_FUNCTION)
            _walk(child, rel, f"{prefix}{child.name}.", over)
        else:
            _walk(child, rel, prefix, over)


def check(over: dict[str, tuple[int, int]], baseline: dict[str, dict]) -> list[str]:
    problems = []
    for key, entry in sorted(baseline.items()):
        why = entry.get("why") if isinstance(entry, dict) else None
        if not isinstance(why, str) or not why.strip():
            problems.append(f"{key}: baseline entry needs a non-empty why")
    for key, (size, limit) in sorted(over.items()):
        entry = baseline.get(key)
        if not isinstance(entry, dict) or not isinstance(entry.get("size"), int):
            problems.append(
                f"{key}: {size} lines, over the budget of {limit}; "
                f"split it by meaning, or add it to {BASELINE} with a why"
            )
        elif size > entry["size"]:
            problems.append(
                f"{key}: grew from {entry['size']} to {size} lines (limit {limit}); "
                f"split it by meaning, or update its size and why in {BASELINE}"
            )
    for key in sorted(baseline):
        if key not in over:
            problems.append(f"{key}: gone or within budget; remove it from {BASELINE}")
    return problems


def main(root: Path = ROOT) -> int:
    baseline = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    problems = check(measure(root), baseline)
    for problem in problems:
        print(f"::error::{problem}" if _in_ci() else problem)
    if problems:
        return 1
    print("Code size within budget (and baseline).")
    return 0


def _in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


if __name__ == "__main__":
    sys.exit(main())
