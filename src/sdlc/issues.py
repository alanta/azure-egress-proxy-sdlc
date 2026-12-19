"""The machine account's own issues on a repository, as the status issue and the need issues
find and open them (factory-visibility, design decisions 7 and 8).

An issue counts only when the machine account opened it: anyone can copy a marker or a title,
and labels need triage rights the account hasn't got. Every page of the account's issues is
read before the caller writes anything, since "none found" might not be true and would make a
duplicate. Only GitHub's API gets the machine token; any error is redacted before it is kept.
"""

import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sdlc import ci, deliver
from sdlc.dependabot import API, Unavailable, decode, fetch
from sdlc.prepare_record import DETAIL_LENGTH

PAGE = 100
PERMISSION = "Issues: read"

Send = deliver.Send


@dataclass(frozen=True)
class Issue:
    """An issue the machine account opened, as far as finding its own needs it."""

    number: int
    open: bool
    body: str


def confirm(record: dict[str, Any]) -> None:
    """Raises Unavailable unless the run confirmed that the machine token is the fork account's:
    an issue opened as another account wouldn't be found again, and each run would open one
    more. The record names the commit identity only once `GET /user` gave the fork's account."""
    account = record["fork"]["account"]
    name = deliver._at(record, "fork", "commit_identity", "name")
    if not isinstance(name, str) or name.casefold() != account.casefold():
        raise Unavailable(f"The machine token wasn't confirmed to be {account}'s this run.")


def listed(repository: str, account: str, token: str, send: Send) -> list[Issue]:
    """Every issue `account` opened on `repository`, open or closed, read from every page;
    pull requests and issues of another author are left out. Raises Unavailable when a page
    can't be read or doesn't hold what an issue listing holds."""
    query = urllib.parse.urlencode({"creator": account, "state": "all", "per_page": PAGE})
    url = f"{API}/repos/{repository}/issues?{query}"
    found = []
    for item in ci._pages(_getter(send), url, token, "issues", PERMISSION, None):
        if not isinstance(item, dict):
            raise Unavailable("GitHub's answer for the issues has one that isn't an object.")
        if "pull_request" in item or not _by(item, "user", account):
            continue
        number, state, body = _number(item), item.get("state"), item.get("body")
        if number is None:
            raise Unavailable("GitHub's answer for the issues has one without its number.")
        if state not in ("open", "closed"):
            raise Unavailable(f"GitHub's answer gives issue {number} no state it knows.")
        found.append(Issue(number, state == "open", body if isinstance(body, str) else ""))
    return found


def closed_by(repository: str, number: int, account: str, token: str, send: Send) -> bool:
    """Whether `account` closed the issue itself, as GitHub names who closed it; a closer GitHub
    doesn't name isn't the account. Raises Unavailable when that can't be read."""
    url = f"{API}/repos/{repository}/issues/{number}"
    answer = decode(fetch(_getter(send), url, token, what="issues", permission=PERMISSION))
    if not isinstance(answer, dict) or answer.get("state") != "closed":
        raise Unavailable(f"GitHub's answer for issue {number} doesn't say it is closed.")
    return _by(answer, "closed_by", account)


def open_issue(repository: str, title: str, body: str, token: str, send: Send) -> int:
    """Open an issue, and its number. Raises DeliveryError."""
    url, issue = f"{API}/repos/{repository}/issues", {"title": title, "body": body}
    number = _number(deliver._call(send, "POST", url, token, issue, ok=(201,)))
    if number is None:
        raise deliver.DeliveryError("GitHub's answer to opening an issue has no number.")
    return number


def edit(repository: str, number: int, change: dict[str, Any], token: str, send: Send) -> None:
    """Change an issue's body or state. Raises DeliveryError."""
    deliver._call(send, "PATCH", f"{API}/repos/{repository}/issues/{number}", token, change)


def not_kept(error: Exception, tokens: tuple[str, ...]) -> dict[str, Any]:
    """The result of a part that couldn't be kept: not done when nothing was written, as
    GitHub's issues couldn't all be read or the token's account wasn't confirmed; failed when a
    write or anything else failed. The reason has `tokens` redacted."""
    state = "not_done" if isinstance(error, Unavailable) else "failed"
    known = isinstance(error, Unavailable | deliver.DeliveryError)
    reason = str(error) if known else f"unexpected: {error!r}"
    return {"state": state, "reason": deliver.redact(reason, *tokens)[:DETAIL_LENGTH]}


def _by(item: dict[str, Any], field: str, account: str) -> bool:
    login = deliver._at(item, field, "login")
    return isinstance(login, str) and login.casefold() == account.casefold()


def _number(answer: Any) -> int | None:
    """An issue's number in GitHub's answer, or None when it has none."""
    number = answer.get("number") if isinstance(answer, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        return None
    return number


def _getter(send: Send) -> Callable[[str, str], Any]:
    """A GET through `send`, as the readers of GitHub's pages take it."""
    return lambda url, token: send("GET", url, token, None)
