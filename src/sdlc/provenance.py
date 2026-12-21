"""Who made a move in a change: read from the trailers of the step commits between the commit the
change was built on and the change, never from what a commit says in its message.

Some values only the applier's tooling may move, such as a go.mod's `go` directive, which
`go mod tidy` raises, or a central version that restore's NU1109 makes the applier raise. Every
commit that moves such a value must be the applier's step, and the change's first: were it not
the first, another step could have changed what the tooling followed. The step rules allow no
other branch, and the check doesn't rely on them. The agent's step is refused; a commit that
isn't a step says nothing about who made it, so it is unknown, and so is a change with a merge
commit.
"""

from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from sdlc import branch, integration_branch
from sdlc.subject import _git


class Move(NamedTuple):
    """A value of a file that only the applier's tooling may move: the id a refusal names, how
    it names the value, the tooling, and the value at a commit."""

    dependency: str
    where: str
    tooling: str
    at: Callable[[str], object]


class Refusal(NamedTuple):
    """Why a move isn't accepted, as the id it names, and whether that is unknown."""

    dependency: str
    detail: str
    unknown: bool = False


def moved_by_tooling(checkout: Path, base: str, head: str, moves: list[Move]) -> list[Refusal]:
    """Each move between `base` and `head` the applier's tooling didn't make, as a refusal. A
    merge commit refuses every move as unknown, with one refusal naming the first. Raises
    SubjectError when git can't read the commits."""
    if not moves:
        return []
    if _git("rev-list", "--merges", f"{base}..{head}", cwd=checkout).strip():
        where = ", ".join(move.where for move in moves)
        detail = f"the change has a merge commit, so who moved {where} is unknown"
        return [Refusal(moves[0].dependency, detail, unknown=True)]
    commits = _git("rev-list", "--reverse", f"{base}..{head}", cwd=checkout).split()
    refusals = []
    for move in moves:
        before = move.at(base)
        for commit in commits:
            now = move.at(commit)
            if now == before:
                continue
            before = now
            kind = _step_kind(_git("log", "-1", "--format=%B", commit, cwd=checkout))
            if kind == "applier" and commit == commits[0]:
                continue
            by = f"{move.where} is moved by the {kind} step of commit {commit[:12]}"
            if kind == "applier":
                # One after another step would attribute to the applier's tooling a move that
                # follows another step's.
                detail = f"{by}, which isn't the change's first step"
                refusals.append(Refusal(move.dependency, detail))
            elif kind == "agent":
                detail = f"{by}, not by the applier's {move.tooling}"
                refusals.append(Refusal(move.dependency, detail))
            else:
                detail = f"commit {commit[:12]} moves {move.where} and isn't a step of the change"
                refusals.append(Refusal(move.dependency, detail, unknown=True))
            break
    return refusals


def _step_kind(message: str) -> str | None:
    """Who made a commit's step, as its trailers say: the integration branch's, or a unit
    branch's before the host stamps it. None when the commit isn't a step."""
    for parse in (integration_branch.parse, branch.parse):
        try:
            return parse(message)["step"].get("kind")
        except ValueError:
            continue
    return None
