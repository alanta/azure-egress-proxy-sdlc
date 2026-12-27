"""The machine account's own issues on a repository, as the status issue and the need issues
find and open them (factory-visibility, design decisions 7 and 8), and its own comments on a PR,
which GitHub keeps as an issue's.

An issue or a comment counts only when the machine account wrote it: anyone can copy a marker or
a title, and labels need triage rights the account hasn't got. Every page of the account's is
read before the caller writes anything, since "none found" might not be true and would make a
duplicate. Only GitHub's API gets the machine token; any error is redacted before it is kept.
"""

import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from sdlc import ci, deliver
from sdlc.dependabot import API, Unavailable, decode, fetch
from sdlc.prepare_record import DETAIL_LENGTH

PAGE = 100
PERMISSION = "Issues: read"
COMMENTS_PERMISSION = "Pull requests: read"

Send = deliver.Send


@dataclass(frozen=True)
class Issue:
    """An issue the machine account opened, as far as finding its own needs it."""

    number: int
    open: bool
    body: str


@dataclass(frozen=True)
class Comment:
    """A comment the machine account wrote on a PR."""

    id: int
    body: str


def confirm(record: dict[str, Any]) -> None:
    """Raises Unavailable unless the run confirmed that the machine token is the fork account's:
    an issue opened as another account wouldn't be found again, and each run would open one
    more. The record names the commit identity only once `GET /user` gave the fork's account."""
    account = record["fork"]["account"]
    name = deliver.at(record, "fork", "commit_identity", "name")
    if not isinstance(name, str) or name.casefold() != account.casefold():
        raise Unavailable(f"The machine token wasn't confirmed to be {account}'s this run.")


def listed(repository: str, account: str, token: str, send: Send) -> list[Issue]:
    """Every issue `account` opened on `repository`, open or closed, read from every page;
    pull requests and issues of another author are left out. Raises Unavailable when a page
    can't be read or doesn't hold what an issue listing holds."""
    query = urllib.parse.urlencode({"creator": account, "state": "all", "per_page": PAGE})
    url = f"{API}/repos/{repository}/issues?{query}"
    found = []
    for number, body, item in _written_by(
        account, url, "issues", PERMISSION, "number", token, send
    ):
        if "pull_request" in item:
            continue
        state = item.get("state")
        if state not in ("open", "closed"):
            raise Unavailable(f"GitHub's answer gives issue {number} no state it knows.")
        found.append(Issue(number, state == "open", body))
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
    number = _number(deliver.call(send, "POST", url, token, issue, ok=(201,)))
    if number is None:
        raise deliver.DeliveryError("GitHub's answer to opening an issue has no number.")
    return number


def edit(repository: str, number: int, change: dict[str, Any], token: str, send: Send) -> None:
    """Change an issue's body or state. Raises DeliveryError."""
    deliver.call(send, "PATCH", f"{API}/repos/{repository}/issues/{number}", token, change)


def comments(repository: str, pr: int, account: str, token: str, send: Send) -> list[Comment]:
    """Every comment `account` wrote on a PR, oldest first, read from every page. Raises
    Unavailable when a page can't be read or doesn't hold what a comment listing holds."""
    url = f"{API}/repos/{repository}/issues/{pr}/comments?per_page={PAGE}"
    own = _written_by(account, url, "comments", COMMENTS_PERMISSION, "id", token, send)
    return [Comment(number, body) for number, body, _ in own]


def add_comment(repository: str, pr: int, body: str, token: str, send: Send) -> int:
    """Comment on a PR, and the comment's id. Raises DeliveryError."""
    url = f"{API}/repos/{repository}/issues/{pr}/comments"
    number = _number(deliver.call(send, "POST", url, token, {"body": body}, ok=(201,)), "id")
    if number is None:
        raise deliver.DeliveryError("GitHub's answer to posting a comment has no id.")
    return number


def edit_comment(repository: str, comment: int, body: str, token: str, send: Send) -> None:
    """Replace a comment's body. Raises DeliveryError."""
    url = f"{API}/repos/{repository}/issues/comments/{comment}"
    deliver.call(send, "PATCH", url, token, {"body": body})


def not_kept(error: Exception, tokens: tuple[str, ...]) -> dict[str, Any]:
    """The result of a part that couldn't be kept: not done when nothing was written, as
    GitHub's issues couldn't all be read or the token's account wasn't confirmed; failed when a
    write or anything else failed. The reason has `tokens` redacted."""
    state = "not_done" if isinstance(error, Unavailable) else "failed"
    known = isinstance(error, Unavailable | deliver.DeliveryError)
    reason = str(error) if known else f"unexpected: {error!r}"
    return {"state": state, "reason": deliver.redact(reason, *tokens)[:DETAIL_LENGTH]}


def _written_by(
    account: str, url: str, what: str, permission: str, field: str, token: str, send: Send
) -> Iterator[tuple[int, str, dict[str, Any]]]:
    """The number (in `field`), the body and the whole of each item `account` wrote in a listing
    of `what`, from every page. Raises Unavailable."""
    for item in ci.pages(_getter(send), url, token, what, permission, None):
        if not isinstance(item, dict):
            raise Unavailable(f"GitHub's answer for the {what} has one that isn't an object.")
        if not _by(item, "user", account):
            continue
        number, body = _number(item, field), item.get("body")
        if number is None:
            raise Unavailable(f"GitHub's answer for the {what} has one without its {field}.")
        yield number, body if isinstance(body, str) else "", item


def _by(item: dict[str, Any], field: str, account: str) -> bool:
    login = deliver.at(item, field, "login")
    return isinstance(login, str) and login.casefold() == account.casefold()


def _number(answer: Any, field: str = "number") -> int | None:
    """An issue's number, or a comment's `id`, in GitHub's answer, or None when it has none."""
    number = answer.get(field) if isinstance(answer, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        return None
    return number


def _getter(send: Send) -> Callable[[str, str], Any]:
    """A GET through `send`, as the readers of GitHub's pages take it."""
    return lambda url, token: send("GET", url, token, None)
