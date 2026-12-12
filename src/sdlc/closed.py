"""Respect a PR the maintainer closed (the update-delivery spec, "Respect a PR the maintainer
closed").

When the maintainer closes, without merging, a PR the system opened for a unit that is still
selected, the system doesn't reopen it, open a new one, or push to the unit's branch, as long
as the unit's targets are the ones recorded on the closed PR's head commit (its
`Sdlc-Targets` trailer). Once the targets change, the unit is handled as usual again.

For each selected unit, its PRs are listed with the scan's read-only token, by their exact
head, `<account>:sdlc/<unit>`, into the run's base: GitHub filters a PR list by a head's
owner and branch together, never by its owner alone. Then:
- an open PR, or none the machine account opened, leaves the unit to the usual handling;
- otherwise the most recent PR decides: merged, it leaves the unit to the usual handling;
- its targets are read from its head commit, fetched as `refs/pull/<n>/head` from the subject
  (which keeps a closed PR's head when the fork's branch moved or is gone) and parsed strictly
  as a branch (`branch.read_pr_head`). Other targets than the unit's leave the unit to the
  usual handling;
- who closed it comes from the PR's last `closed` event. The system's own close is one by the
  machine account whose closing comment, with its hidden marker, is on the PR, and leaves the
  unit to the usual handling, so a unit that is selected again gets a new PR.

Unknown is respected: the PRs that can't all be listed, a closer that can't be told, and
targets that can't be read each keep the unit from being pushed or getting a PR, and the record
says why. Only GET requests are made, and nothing is posted.
"""

import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdlc import branch, ci, deliver
from sdlc.dependabot import API, Unavailable
from sdlc.prepare_record import canonical_targets

MAINTAINER = "maintainer"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Respected:
    """Why a unit is left alone: the closed PR (None when the unit's PRs couldn't all be
    listed), who closed it, the targets on its head (None when they couldn't be read), and the
    reason in the system's own words."""

    pr: dict[str, Any] | None
    closed_by: str
    targets: list[dict[str, Any]] | None
    detail: str

    def record(self) -> dict[str, Any]:
        found: dict[str, Any] = {"closed_by": self.closed_by, "targets": self.targets}
        return found | ({"pr": self.pr} if self.pr is not None else {})


@dataclass(frozen=True)
class Reader:
    """What reading a unit's PRs needs: the subject, where git fetches it from, the machine
    account, the run's base branch, the scan's read-only token and how it GETs."""

    subject: str
    subject_url: str
    account: str
    base: str
    token: str | None
    get: ci.Get
    tokens: tuple[str, ...] = ()


def respected(checkout: Path, reader: Reader, unit_name: str, targets: list) -> Respected | None:
    """Why the unit is left alone for a PR the maintainer closed, or None when it is handled as
    usual."""
    try:
        prs = _prs(reader, unit_name)
    except Unavailable as error:
        return _unknown_listing(reader, f"its PRs couldn't all be listed: {error}")
    if any(pr["state"] == "open" for pr in prs) or not prs:
        return None
    last = max(prs, key=lambda pr: pr["number"])
    if last["merged"]:
        return None
    link = deliver.pr_link(reader.subject, last["number"])

    found = _targets(checkout, reader, last)
    if isinstance(found, list) and canonical_targets(found) != canonical_targets(targets):
        return None  # the targets changed since the maintainer closed it
    closer = _closer(reader, last["number"])
    if closer is None:
        return None  # the system closed it itself
    closed_by, why_closer = closer
    whys = [why_closer]
    if isinstance(found, str):
        whys.append(
            f"the targets on its head couldn't be read, so they count as unchanged: {found}"
        )
    else:
        whys.append("the unit's targets are the ones on its head")
    respect = "Unknown is respected: it" if closed_by == UNKNOWN or isinstance(found, str) else "It"
    detail = (
        f"PR #{last['number']} for this unit was closed without being merged: "
        f"{'; '.join(whys)}. {respect} isn't reopened, no new PR is opened and nothing is "
        "pushed until the unit's targets change."
    )
    return Respected(
        link,
        closed_by,
        found if isinstance(found, list) else None,
        deliver.redact(detail, *reader.tokens),
    )


def _unknown_listing(reader: Reader, why: str) -> Respected:
    detail = (
        f"Whether the maintainer closed a PR for this unit isn't known, as {why}. Unknown is "
        "respected: nothing is pushed and no PR is opened."
    )
    return Respected(None, UNKNOWN, None, deliver.redact(detail, *reader.tokens))


def _prs(reader: Reader, unit_name: str) -> list[dict[str, Any]]:
    """The unit's PRs into the base, opened by the machine account from its branch, each with
    its number, state, whether it was merged and its head commit. Raises Unavailable."""
    if not reader.token:
        raise Unavailable("No token in SDLC_GITHUB_TOKEN; reading PRs needs one.")
    name = branch.branch_name(unit_name)
    head = f"{reader.account}:{name}"
    query = urllib.parse.urlencode(
        {"state": "all", "head": head, "base": reader.base, "per_page": 100}
    )
    url = f"{API}/repos/{reader.subject}/pulls?{query}"
    found: dict[int, dict[str, Any]] = {}
    for pr in ci._pages(reader.get, url, reader.token, "pull requests", ci.PULLS_PERMISSION, None):
        if not isinstance(pr, dict):
            raise Unavailable(
                f"GitHub's answer for the PRs from {head} has one that isn't an object."
            )
        if not _from(pr, reader, name):
            continue  # GitHub's filter is the same; a PR from another head isn't the unit's
        number, state = pr.get("number"), pr.get("state")
        sha, merged = deliver._at(pr, "head", "sha"), pr.get("merged_at")
        if not (
            isinstance(number, int)
            and not isinstance(number, bool)
            and number >= 1
            and state in ("open", "closed")
            and isinstance(sha, str)
            and ci._COMMIT.match(sha)
            and (merged is None or isinstance(merged, str))
        ):
            raise Unavailable(f"GitHub's answer for a PR from {head} is malformed.")
        opened_by = deliver._at(pr, "user", "login")
        if state == "closed" and not (
            isinstance(opened_by, str) and opened_by.casefold() == reader.account.casefold()
        ):
            continue  # someone else's PR from the branch: not one the system opened
        found[number] = {
            "number": number,
            "state": state,
            "merged": merged is not None,
            "head": sha,
        }
    return list(found.values())


def _from(pr: dict[str, Any], reader: Reader, name: str) -> bool:
    """Whether a PR is from the machine account's branch into the subject's base. A closed PR
    whose fork is gone has no head repository, so its head's user names the owner then."""
    repo = deliver._at(pr, "head", "repo")
    owner = (
        deliver._at(repo, "owner", "login")
        if repo is not None
        else deliver._at(pr, "head", "user", "login")
    )
    into = deliver._at(pr, "base", "repo", "full_name")
    return (
        deliver._at(pr, "head", "ref") == name
        and deliver._at(pr, "base", "ref") == reader.base
        and isinstance(owner, str)
        and owner.casefold() == reader.account.casefold()
        and isinstance(into, str)
        and into.casefold() == reader.subject.casefold()
    )


def _targets(checkout: Path, reader: Reader, pr: dict[str, Any]) -> list[dict[str, Any]] | str:
    """The targets on the PR's head commit, or why they couldn't be read."""
    try:
        found = branch.read_pr_head(checkout, reader.subject_url, pr["number"], pr["head"])
    except branch.BranchError as error:
        return deliver.redact(str(error), *reader.tokens)
    if isinstance(found, branch.Unreadable):
        return f"its head doesn't say what its unit was: {found.why}"
    return found.targets


def _closer(reader: Reader, number: int) -> tuple[str, str] | None:
    """Who closed the PR, and how that is known; None when the system closed it itself."""
    issue = f"{API}/repos/{reader.subject}/issues/{number}"
    try:
        events = list(
            ci._pages(
                reader.get,
                f"{issue}/events?per_page=100",
                reader.token or "",
                "issue events",
                ci.PULLS_PERMISSION,
                None,
            )
        )
    except Unavailable as error:
        return UNKNOWN, f"who closed it isn't known, as its events couldn't be read: {error}"
    closes = [e for e in events if isinstance(e, dict) and e.get("event") == "closed"]
    actor = deliver._at(closes[-1], "actor", "login") if closes else None
    if not isinstance(actor, str) or not actor:
        return UNKNOWN, "who closed it isn't known, as its events name no one who closed it"
    if actor.casefold() != reader.account.casefold():
        return MAINTAINER, "closed by the maintainer"
    try:
        commented = _closing_comment(reader, f"{issue}/comments")
    except Unavailable as error:
        return UNKNOWN, (
            "the machine account closed it, but whether the system did isn't known, as its "
            f"comments couldn't be read: {error}"
        )
    if commented:
        return None
    return UNKNOWN, (
        "the machine account closed it, but without the system's closing comment, so who "
        "closed it isn't known"
    )


def _closing_comment(reader: Reader, url: str) -> bool:
    """Whether the machine account's closing comment, with its hidden marker, is on the PR.
    Raises Unavailable."""
    for each in ci._pages(
        reader.get,
        f"{url}?per_page=100",
        reader.token or "",
        "PR comments",
        ci.PULLS_PERMISSION,
        None,
    ):
        login = deliver._at(each, "user", "login")
        body = each.get("body") if isinstance(each, dict) else None
        if (
            isinstance(login, str)
            and login.casefold() == reader.account.casefold()
            and isinstance(body, str)
            and body.startswith(deliver.CLOSING_MARKER)
        ):
            return True
    return False
