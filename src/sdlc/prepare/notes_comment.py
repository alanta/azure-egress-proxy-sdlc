"""The one comment on the release PR that says what its breaking updates change
(explain-major-updates, design decision 1).

A hidden marker in the comment names the breaking units and their targets, so the comment is its
own memory: while the release PR holds the same ones it is left as it is, and nothing is fetched
or paid for; when they change it is replaced; and once it is deleted, the next run writes it
again. It counts only when the machine account wrote it, and nothing is written unless every
comment was read.

A unit's notes are read once per run (`Run.notes`), whatever comes of the comment: a later pass
of a followed run posts what an earlier one paid for.

Nothing here decides anything: what goes wrong with a unit's notes is said in its section, whatever
else goes wrong is recorded as the comment's failure, and the release PR stays as it is. The
agent's points and all that upstream wrote are untrusted, and are shown through `_plain`. Only the
notes' own pages, whose addresses `release_notes` builds, are links.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sdlc import deliver, issues, release
from sdlc.dependabot import Unavailable
from sdlc.notes_agent import NO_POINTS, NOTES, Explained, Point, explain
from sdlc.prepare.reasons import MINIMUM_USD
from sdlc.prepare.run import NotesRead, Run, _detail, _start
from sdlc.prepare_record import canonical_targets
from sdlc.progress import cleaned
from sdlc.release_notes import MAX_LINK, Collected
from sdlc.report import package, text

MARKER = "<!-- sdlc-notes: {key} -->"
MARKED = re.compile(r"<!-- sdlc-notes: ([0-9a-f]{64}) -->")
HEADING = "## What the breaking updates change"
INTRODUCTION = (
    "An agent wrote these points from the updates' release notes. They may be incomplete or "
    "wrong, so check the notes they link. Delete this comment to get a new one from the next run."
)
NO_UNITS = "This release PR no longer holds a breaking update."
NOTHING_FOUND = "That doesn't mean that nothing changed."
TOO_LONG = (
    "**Incomplete:** the notes are too long to read whole, so the oldest were left out or cut."
)

BUDGET_SPENT = "less than the ${minimum:.2f} a step needs is left of the run's agent budget"
COST_UNKNOWN = (
    "the cost of an earlier agent step couldn't be read, so what is left of the run's agent "
    "budget isn't known"
)
NOT_GIVEN = "this run gives nothing to the agent"
UNEXPECTED = "an unexpected error stopped the reading"

# How much of one value is shown, and how many names or links of one kind.
VALUE_LENGTH = 500
NAME_LENGTH = 100
SHOWN = 5
SECTION_CUT = "*The rest of this section was left out to stay under GitHub's size limit.*"
# GitHub links a commit's SHA of seven digits or more, also after `owner/repo@`.
_SHA = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])", re.IGNORECASE)


def keep(
    checkout: Path, run: Run, entries: list[dict[str, Any]], pr: dict[str, Any], tip: str
) -> dict[str, Any]:
    """The record's `release_pr.comment`, after writing, replacing or keeping the comment on the
    release PR `pr`, which holds the integration's tip. Never raises an error."""
    steps: list[dict[str, Any]] = []
    try:
        found = _kept(checkout, run, entries, pr, tip, steps)
    except Exception as error:
        known = isinstance(error, deliver.DeliveryError | Unavailable)
        # Of an unexpected error only its type: its text may quote anything.
        why = cleaned(str(error)) if known else f"an unexpected error: {type(error).__name__}"
        found = {"state": "failed", "reason": _detail(why, run)}
        run.progress(f"the comment on the breaking updates failed: {found['reason']}")
    return found | ({"steps": steps} if steps else {})


def _kept(
    checkout: Path,
    run: Run,
    entries: list[dict[str, Any]],
    pr: dict[str, Any],
    tip: str,
    steps: list[dict[str, Any]],
) -> dict[str, Any]:
    """What `keep` records, without the agent's steps, which are added to `steps` as they are
    made. Raises Unavailable and DeliveryError."""
    selected = {u["name"]: u for u in run.scan["selection"]["units"]}
    units = [selected[u["name"]] for u in release.released({"units": entries}) if u["breaking"]]
    key = _key(units)
    repository, number = run.fork.subject, pr["number"]
    comments = issues.comments(repository, number, run.fork.account, run.machine_token, run.send)
    ours = {m[1]: comment.id for comment in comments if (m := MARKED.match(comment.body))}
    if not units and not ours:
        return {"state": "none"}
    if key in ours:
        return {"state": "kept", "url": _url(pr, ours[key])}
    if run.this_pass.identity is None:
        # Written as another account, it wouldn't be found again.
        raise Unavailable(f"The machine token wasn't confirmed to be {run.fork.account}'s.")

    for unit in units:
        if unit["name"] not in run.notes:
            run.notes[unit["name"]] = _read(checkout, run, unit, tip, steps)
    body = render(units, run.notes, {e["id"]: e for e in run.scan["inventory"]}, key)
    run.progress("writing the comment on the breaking updates")
    if ours:
        written = next(iter(ours.values()))
        issues.edit_comment(repository, written, body, run.machine_token, run.send)
        return {"state": "updated", "url": _url(pr, written)}
    written = issues.add_comment(repository, number, body, run.machine_token, run.send)
    return {"state": "written", "url": _url(pr, written)}


def _url(pr: dict[str, Any], comment: int) -> str:
    return f"{pr['url']}#issuecomment-{comment}"


def _key(units: list[dict[str, Any]]) -> str:
    """What the comment is about: the units and their targets, in any order."""
    about = sorted([unit["name"], canonical_targets(unit["targets"])] for unit in units)
    return hashlib.sha256(json.dumps(about).encode()).hexdigest()


def _read(
    checkout: Path, run: Run, unit: dict[str, Any], tip: str, steps: list[dict[str, Any]]
) -> NotesRead:
    """A unit's release notes, and what the agent made of them. An unexpected error stops only
    this unit's reading, and its section says so."""
    name = unit["name"]
    run.progress("collecting its release notes", name)
    stopped = Collected((), False, (UNEXPECTED,), None)
    collected = {t["dependency"]: stopped for t in unit["targets"]}
    explained = None
    try:
        inventory = {entry["id"]: entry for entry in run.scan["inventory"]}
        collected = {
            t["dependency"]: run.collect_notes(
                inventory[t["dependency"]], t["current"] or "unknown", t["version"], run.read_token
            )
            for t in unit["targets"]
        }
        if any(found.notes for found in collected.values()):
            explained = Explained((), UNEXPECTED, False, None)
            explained = _explained(checkout, run, unit, collected, tip, steps)
    except Exception as error:
        # Only its type: its text may quote anything.
        run.progress(f"{UNEXPECTED}: {type(error).__name__}", name)
    return NotesRead(collected, explained)


def _explained(
    checkout: Path,
    run: Run,
    unit: dict[str, Any],
    collected: dict[str, Collected],
    tip: str,
    steps: list[dict[str, Any]],
) -> Explained:
    """Let the agent read a unit's notes within what is left of the run's budget, on a copy of
    the release PR's commit. A run that may give the agent no units doesn't start it here either;
    otherwise the limits on agent units don't count: they are for the units it has to change."""
    if run.max_agent_units == 0:
        return Explained((), NOT_GIVEN, False, None)
    budget = run.budget()
    if budget is None:
        why = COST_UNKNOWN if run.spent is None else BUDGET_SPENT.format(minimum=MINIMUM_USD)
        return Explained((), why, False, None)
    _start(checkout, tip)
    explained = explain(
        checkout,
        unit,
        collected,
        token=run.claude_token,
        known_tokens=run.tokens(),
        runner=run.agent_runner,
        budget_usd=budget,
        log=run.start_agent(unit["name"], NOTES, "agent reading its release notes"),
    )
    if explained.step is not None:
        steps.append(explained.step | {"this_run": True, "changed_files": []})
        run.spend(explained.step)
    return explained


# The comment's text.


def render(
    units: list[dict[str, Any]],
    notes: Mapping[str, NotesRead],
    inventory: dict[str, dict[str, Any]],
    key: str,
) -> str:
    """The comment: its marker, what it is, and a section per unit. It stays under GitHub's size
    limit whatever the notes and the points hold, and says what that leaves out."""
    head = f"{MARKER.format(key=key)}\n{HEADING}\n\n{INTRODUCTION if units else NO_UNITS}\n"
    # What the agent got notes of comes first: the rest only say that there is nothing to read.
    ordered = sorted(units, key=lambda unit: notes[unit["name"]].explained is None)
    sections = [_section(unit, notes[unit["name"]], inventory) for unit in ordered]
    room = deliver.BODY_LIMIT - len(head)
    if sum(map(len, sections)) > room:
        sections = [_cut(section, room // len(sections)) for section in sections]
    return head + "".join(sections)


def _cut(section: str, room: int) -> str:
    """The section, or as many whole lines of it as fit with a line that says so."""
    if len(section) <= room:
        return section
    whole = section[: room - len(SECTION_CUT) - 3].rpartition("\n")[0]
    return f"{whole}\n\n{SECTION_CUT}\n"


def _section(unit: dict[str, Any], read: NotesRead, inventory: dict[str, dict[str, Any]]) -> str:
    """A unit's part: what moves, the notes, what is incomplete, and the points or why there are
    none. The points are last, as `_cut` takes from the end."""
    names = {t["dependency"]: package(t["dependency"], inventory) for t in unit["targets"]}
    moves: dict[str, list[str]] = {}
    for t in unit["targets"]:
        move = " to ".join(_plain(t[v] or "unknown", NAME_LENGTH) for v in ("current", "version"))
        moves.setdefault(move, []).append(names[t["dependency"]])
    paragraphs = [
        f"### {text(unit['name'])}",
        "Updates " + _some([f"{_names(moved)} {move}" for move, moved in moves.items()], "; "),
    ]
    explained = read.explained
    if explained is not None:
        paragraphs.append(f"Release notes: {_sources(read.collected, names)}")
    if any(found.left_out for found in read.collected.values()) or (explained and explained.cut):
        paragraphs.append(TOO_LONG)
    paragraphs += _without_notes(read.collected, names)
    if explained is not None:
        paragraphs.append(_points(explained, read.collected))
    return "\n" + "\n\n".join(paragraphs) + "\n"


def _points(explained: Explained, collected: Mapping[str, Collected]) -> str:
    """The agent's points, or why there are none."""
    if explained.none == NO_POINTS:
        return f"The agent found nothing in the notes to point out. {NOTHING_FOUND}"
    if explained.none is not None:
        # Without a step no agent got the notes.
        what = "weren't read" if explained.step is None else "couldn't be summarised"
        return f"**The release notes {what}:** {_plain(explained.none.rstrip('.'))}."
    return "\n".join(line for point in explained.points for line in _point(point, collected))


def _point(point: Point, collected: Mapping[str, Collected]) -> list[str]:
    """A point's lines. Its version is a link when only one note can be meant: two packages may
    have a version of the same name."""
    said_in = {n.link for c in collected.values() for n in c.notes if n.version == point.version}
    shown = _plain(point.version, NAME_LENGTH)
    source = f"[{shown}]({said_in.pop()})" if len(said_in) == 1 else shown
    why = "unclear whether it matters here" if point.why is None else _plain(point.why)
    lines = [f"- **{source}:** {_plain(point.change)}", f"  - **Here:** {why}"]
    return lines + ([f"  - **Test:** {_plain(point.test)}"] if point.test is not None else [])


def _without_notes(collected: Mapping[str, Collected], names: dict[str, str]) -> list[str]:
    """Which packages have no notes, each source that couldn't be read, and where to look."""
    paragraphs = []
    nothing = {d: found for d, found in collected.items() if not found.notes}
    silent = [names[d] for d, found in nothing.items() if not found.unread]
    if silent:
        paragraphs.append(f"**No release notes found** for {_names(silent)}. {NOTHING_FOUND}")
    unread = dict.fromkeys(why for found in collected.values() for why in found.unread)
    if unread:
        paragraphs.append(f"**Not read:** {_some([_plain(why) for why in unread], ' ')}")
    links = dict.fromkeys(found.link for found in nothing.values() if found.link)
    if links:
        # The publisher may have chosen it, so it is whole and no link: its site can be seen.
        shown = _some([_plain(link, MAX_LINK) for link in links])
        paragraphs.append(f"They may be at {shown}.")
    return paragraphs


def _sources(collected: Mapping[str, Collected], names: dict[str, str]) -> str:
    """The notes, one link per page: a changelog holds those of many versions. A page of some of
    the packages only names them."""
    pages: dict[str, tuple[dict[str, None], dict[str, None]]] = {}
    for dependency, found in collected.items():
        for note in found.notes:
            versions, packages = pages.setdefault(note.link, ({}, {}))
            versions[note.version] = packages[names[dependency]] = None
    everyone = {names[d] for d, found in collected.items() if found.notes}
    shown = []
    for link, (versions, packages) in pages.items():
        newest_first = [_plain(v, NAME_LENGTH) for v in versions]
        said = newest_first[0] if len(versions) == 1 else f"{newest_first[-1]} to {newest_first[0]}"
        whose = "" if set(packages) == everyone else f"{_names(packages)} "
        shown.append(f"[{whose}{said}]({link})")
    return _some(shown)


def _names(names: Iterable[str]) -> str:
    return _some([_plain(name, NAME_LENGTH) for name in dict.fromkeys(names)])


def _some(items: list[str], between: str = ", ") -> str:
    """The first of the items, and how many more there are."""
    more = len(items) - SHOWN
    return between.join(items[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def _plain(value: str, limit: int = VALUE_LENGTH) -> str:
    """Untrusted text as plain Markdown on one line, without a working link, mention or
    reference, and cut. `text` puts an address in a code span, where GitHub links nothing; a SHA
    elsewhere gets a zero-width space after every six digits."""
    value = " ".join(cleaned(value).split())
    if len(value) > limit:
        value = value[:limit] + "\u2026"
    words = [text(word) for word in value.split()]
    return " ".join(word if word.startswith("`") else _SHA.sub(_broken, word) for word in words)


def _broken(sha: re.Match[str]) -> str:
    return "\u200b".join(re.findall(".{1,6}", sha[0]))
