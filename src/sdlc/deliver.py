"""Deliver to GitHub: push the units' marker branches and the factory's own branches to the
machine account's fork, open, close and read PRs, and dispatch a workflow there. The release
PR is built on these in `release`. The per-unit draft PRs of `end-to-end-update` (`ensure_pr`,
`title`, `body`) are no longer opened by a run (integrated-release).

Only the machine account's token is used, and only at run time. Git gets it from a credential
helper given with `-c` for github.com only, which reads it from the environment of the one git
process that pushes, so it is never in an argument, a file, a remote URL, git's configuration on
disk or a log. No other process gets it, or any other token (`subject.child_env`). Any error has
the token's value taken out before it is recorded.

What may be pushed is checked in code before git runs (`guard`): one commit, to
`refs/heads/sdlc/<unit>` or one of the factory's own branches of the machine account's own fork
of the subject, at the fork's URL; never the subject itself, and never the fork's default
branch. A push replaces the fork's branch only as a lease on the head this run read from it, so
a branch that moved in the meantime is left alone and the push fails.

PRs are opened from a branch of the fork, and only their title and body are ever changed:
delivery never reopens, un-drafts, approves or merges a PR. It closes a PR on the subject only
after GitHub confirms that the machine account opened it, from the expected branch on its fork,
into the base branch, and that it is still open at the head the run read (`close_pr`,
`close_pr_from`). A PR inside the fork is closed only when its head and base are the expected
branches of the fork (`close_fork_pr`).
A body is rendered from the records with the reports' escaping, since names, versions and
advisories come from upstream, and is cut to stay under GitHub's size limit.
"""

import http.client
import json
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sdlc import prepare_report, report
from sdlc.branch import branch_name
from sdlc.dependabot import API, Response
from sdlc.subject import COMMIT, SubjectError, _git, github_url

MACHINE_TOKEN_ENV = "SDLC_MACHINE_TOKEN"  # noqa: S105 - a variable name
NEEDS_REVIEW = "[needs review] "
# GitHub refuses a PR body over 65536 characters; this leaves room for the closing note.
BODY_LIMIT = 60_000
CUT_NOTE = (
    "*This description was cut to stay under GitHub's size limit; the prepare record has "
    "all of it.*"
)
TIMEOUT = 30

# The one credential helper git may use, given with `-c` for github.com only, after empty values
# that drop any other. Git runs it with a shell and appends the action, so it only answers
# `get`. It names the variable, never its value.
CREDENTIAL_HELPER = (
    f'!f() {{ test "$1" = get || return 0; echo username=x-access-token; '
    f'echo "password=${MACHINE_TOKEN_ENV}"; }}; f'
)
# The only host the credential helper answers for.
GITHUB = "https://github.com"
# How git says a push was refused by its lease, or because the branch moved.
_STALE = re.compile(r"\(stale info\)|\[rejected\]|\(fetch first\)|\(non-fast-forward\)")
# The first line of every closing comment, hidden when GitHub renders it, by which a later
# run finds the comment an earlier run posted before its close failed.
CLOSING_MARKER = "<!-- sdlc:closing -->"
# How many pages of a PR's comments are read before the answer counts as incomplete.
COMMENT_PAGES = 20
_REFSPEC = re.compile(r"^([0-9a-f]{40}):refs/heads/(sdlc/[^\s:]+)$")

Send = Callable[[str, str, str, dict[str, Any] | None], Response]


# The factory's own branches on the fork (integrated-release, design decisions 3, 8 and 10):
# the integration, the scanned commit it is built on, the prefix under test and the release.
FACTORY_BRANCHES = ("sdlc/integration", "sdlc/base", "sdlc/trial", "sdlc/release")


class DeliveryError(Exception):
    """The push or the PR failed; the message says why. `pr` is the unit's PR, when one exists."""

    def __init__(self, message: str, pr: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.pr = pr


class PushRefused(DeliveryError):
    """A push that isn't one of the system's own was refused before git ran."""


class NotOurs(DeliveryError):
    """A PR to close isn't, or is no longer, one the system opened and may close."""


class CloseFailed(DeliveryError):
    """Closing a PR failed. `commented` says whether its closing comment is on it."""

    def __init__(self, message: str, commented: bool) -> None:
        super().__init__(message)
        self.commented = commented


class WrongAccount(DeliveryError):
    """The machine token is another account's than the fork's."""


class LeaseRefused(DeliveryError):
    """The fork's branch moved since this run read it, so the push was refused."""


@dataclass(frozen=True)
class Fork:
    subject: str  # owner/name of the subject
    account: str  # the machine account
    repository: str  # account/name of its fork
    url: str  # where git pushes to
    default_branch: str | None = None  # known once the fork is verified


def fork_for(subject: str, account: str, url_for: Callable[[str], str] = github_url) -> Fork:
    repository = f"{account}/{subject.split('/')[1]}"
    return Fork(subject, account, repository, url_for(repository))


def redact(message: str, *tokens: str | None) -> str:
    for token in tokens:
        if token:
            message = message.replace(token, "***")
    return message


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follows no redirect, so a write is never sent anywhere but where it was addressed.

    A refused redirect comes back as its 3xx response, which fails the call."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def send(method: str, url: str, token: str, payload: dict[str, Any] | None = None) -> Response:
    """One call to GitHub's REST API. An HTTP error is a response; a network error raises."""
    if not url.startswith(f"{API}/"):
        raise DeliveryError(f"{url} isn't in GitHub's API.")
    data = None if payload is None else json.dumps(payload).encode()
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(  # noqa: S310 - only API URLs, checked above
        url, data=data, method=method, headers=headers
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            return Response(response.status, _lower(response.headers), response.read())
    except urllib.error.HTTPError as error:
        return Response(error.code, _lower(error.headers or {}), error.read())


def _lower(headers: Any) -> dict[str, str]:
    return {k.lower(): v for k, v in headers.items()}


def _call(
    send: Send,
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    ok: tuple[int, ...] = (200,),
) -> Any:
    """GitHub's decoded answer to a call, or DeliveryError saying why there is none."""
    where = f"{method} {url.removeprefix(API).split('?')[0]}"
    try:
        response = send(method, url, token, payload)
    except OSError as error:
        reason = getattr(error, "reason", None) or error
        raise DeliveryError(f"GitHub's API couldn't be reached for {where}: {reason}.") from error
    except http.client.HTTPException as error:
        raise DeliveryError(f"GitHub's answer to {where} broke off: {error!r}.") from error
    if response.status not in ok:
        raise DeliveryError(f"GitHub answered {response.status} to {where}{_said(response)}.")
    try:
        return json.loads(response.body)
    except ValueError as error:
        raise DeliveryError(f"GitHub's answer to {where} isn't JSON.") from error


def _said(response: Response) -> str:
    """GitHub's message and the messages of its errors, as far as its answer has them."""
    try:
        answer = json.loads(response.body)
    except ValueError:
        return ""
    if not isinstance(answer, dict):
        return ""
    said = [answer.get("message")]
    errors = answer.get("errors")
    for error in errors if isinstance(errors, list) else []:
        said.append(error.get("message") if isinstance(error, dict) else error)
    said = [s.strip()[:200] for s in said if isinstance(s, str) and s.strip()]
    return f": {'; '.join(said)}" if said else ""


def verify(fork: Fork, token: str, *, send: Send = send) -> Fork:
    """The fork, once GitHub confirms it is the machine account's fork of the subject, with
    its default branch. Raises DeliveryError otherwise."""
    answer = _call(send, "GET", f"{API}/repos/{fork.repository}", token)
    if not isinstance(answer, dict):
        raise DeliveryError(f"GitHub's answer for {fork.repository} isn't an object.")
    owner = (answer.get("owner") or {}).get("login")
    name = answer.get("full_name")
    parent = (answer.get("parent") or {}).get("full_name")
    default = answer.get("default_branch")
    if not (isinstance(owner, str) and owner.casefold() == fork.account.casefold()):
        raise DeliveryError(f"{fork.repository} isn't owned by {fork.account}.")
    # GitHub answers for a renamed repository under its new name.
    if not (isinstance(name, str) and name.casefold() == fork.repository.casefold()):
        raise DeliveryError(f"GitHub's answer for {fork.repository} is another repository.")
    if answer.get("fork") is not True or not (
        isinstance(parent, str) and parent.casefold() == fork.subject.casefold()
    ):
        raise DeliveryError(f"{fork.repository} isn't a fork of {fork.subject}.")
    if not isinstance(default, str) or not default:
        raise DeliveryError(f"GitHub's answer for {fork.repository} has no default branch.")
    return replace(fork, default_branch=default)


def identity(fork: Fork, token: str, *, send: Send = send) -> tuple[str, str]:
    """The name and email the factory's commits are made with: the machine account's login and
    its GitHub noreply address, `<id>+<login>@users.noreply.github.com`, as GitHub gives them
    for the machine token (GET /user). GitHub links a commit with that address to the account,
    so a commit the factory pushes counts as the account's, never as an unknown author's.
    Raises WrongAccount when the token is another account's, and DeliveryError when the answer
    can't be read."""
    answer = _call(send, "GET", f"{API}/user", token)
    if not isinstance(answer, dict):
        raise DeliveryError("GitHub's answer for the machine token's user isn't an object.")
    login, number = answer.get("login"), answer.get("id")
    if not isinstance(login, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        raise DeliveryError("GitHub's answer doesn't give the machine token's login.")
    if login.casefold() != fork.account.casefold():
        raise WrongAccount(f"The machine token is {login}'s, not {fork.account}'s.")
    if type(number) is not int or number < 1:
        raise DeliveryError("GitHub's answer doesn't give the machine account's id.")
    return login, f"{number}+{login}@users.noreply.github.com"


def guard(fork: Fork, url: str, refspec: str, lease: str | None) -> None:
    """Refuse any push but one commit to sdlc/<unit> or one of the factory's own branches
    (`FACTORY_BRANCHES`) of the verified fork, never its default branch. Raises PushRefused."""
    owner, _, _ = fork.repository.partition("/")
    if fork.default_branch is None:
        raise PushRefused("the fork hasn't been verified as the machine account's fork")
    if owner.casefold() != fork.account.casefold():
        raise PushRefused(f"{fork.repository} isn't the machine account's")
    if fork.repository.casefold() == fork.subject.casefold() or url in (
        github_url(fork.subject),
        github_url(fork.subject).removesuffix(".git"),
    ):
        raise PushRefused("a push to the subject itself")
    if url != fork.url:
        raise PushRefused(f"a push to {url}, which isn't the fork")
    match = _REFSPEC.fullmatch(refspec)
    if not match:
        raise PushRefused(f"the refspec {refspec!r} isn't a commit to refs/heads/sdlc/<unit>")
    branch = match.group(2)
    if branch not in FACTORY_BRANCHES:
        try:
            if branch_name(branch.removeprefix("sdlc/")) != branch:
                raise ValueError(branch)
        except ValueError as error:
            raise PushRefused(f"{branch!r} isn't a unit's branch or the factory's") from error
    if branch == fork.default_branch:
        raise PushRefused(f"{branch} is the fork's default branch")
    if lease is not None and not COMMIT.match(lease):
        raise PushRefused(f"the lease {lease!r} isn't a commit")


def push(
    checkout: Path, fork: Fork, unit_name: str, head: str, expected: str | None, token: str
) -> None:
    """Push `head` to sdlc/<unit> on the fork, as `push_branch` does."""
    push_branch(checkout, fork, branch_name(unit_name), head, expected, token)


def push_branch(
    checkout: Path, fork: Fork, branch: str, head: str, expected: str | None, token: str
) -> None:
    """Push `head` to a branch of the fork, sdlc/<unit> or one of the factory's own
    (`FACTORY_BRANCHES`), replacing only `expected`, the fork's head as this run read it
    (None: the fork must not have the branch). Raises DeliveryError, PushRefused when the
    guard refuses it, and LeaseRefused when the fork's branch isn't at `expected` any more.

    The push doesn't run in the checkout, whose git config a tool run on it could have
    written. It runs in a bare repository made for it, with only the commit fetched into it,
    no configuration but its own, and the credential helper scoped to github.com. The guard
    then checks the URL git itself says it will use."""
    ref = f"refs/heads/{branch}"
    refspec = f"{head}:{ref}"
    guard(fork, fork.url, refspec, expected)
    with tempfile.TemporaryDirectory(prefix="sdlc-push-") as tmp:
        bare = Path(tmp) / "push.git"
        try:
            _git("init", "--quiet", "--bare", str(bare))
            # A local path, not a URL: there is no config here that could rewrite it.
            _git(
                "-c",
                "protocol.file.allow=always",
                "fetch",
                "--quiet",
                "--no-tags",
                "--no-write-fetch-head",
                str(checkout.resolve() / ".git"),
                f"{head}:refs/sdlc/push",
                cwd=bare,
            )
            if _git("rev-parse", "refs/sdlc/push^{commit}", cwd=bare).strip() != head:
                raise DeliveryError(f"the commit fetched to push isn't {head}")
            used = _git("ls-remote", "--get-url", fork.url, cwd=bare).strip()
        except SubjectError as error:
            raise DeliveryError(redact(f"the push couldn't be prepared: {error}", token)) from error
        guard(fork, used, refspec, expected)
        try:
            _git(
                "-c",
                "credential.helper=",
                "-c",
                f"credential.{GITHUB}.helper=",
                "-c",
                f"credential.{GITHUB}.helper={CREDENTIAL_HELPER}",
                "-c",
                "http.followRedirects=false",
                "-c",
                "push.gpgSign=false",
                "push",
                "--quiet",
                "--no-verify",
                f"--force-with-lease={ref}:{expected or ''}",
                used,
                refspec,
                cwd=bare,
                env={MACHINE_TOKEN_ENV: token},
            )
        except SubjectError as error:
            message = redact(str(error), token)
            if _STALE.search(message):
                raise LeaseRefused(message) from error
            raise DeliveryError(message) from error


def needs_review(unit: dict[str, Any]) -> bool:
    """The check marked the change, or the agent made part of it (until issue #50)."""
    return bool(unit.get("check", {}).get("needs_review")) or any(
        s["kind"] == "agent" for s in unit["steps"]
    )


def title(unit: dict[str, Any]) -> str:
    """The PR's title: the unit's name, which the record restricts to a safe set of characters,
    after the review mark where it applies."""
    return f"{NEEDS_REVIEW if needs_review(unit) else ''}Update {unit['name']}"


def body(unit: dict[str, Any], selected: dict[str, Any], scan: dict[str, Any]) -> str:
    """The PR's body, from the prepare record's unit and the scan record it came from: the
    unit's reason, evidence and targets, the steps that made the change, its check and the
    review mark. It holds nothing that changes from run to run for the same change, such as
    CI, a time or a release's age, so an unchanged change leaves its PR unchanged."""
    lines = []
    if needs_review(unit):
        why = []
        paths = unit.get("check", {}).get("review_paths", [])
        if paths:
            why.append("it changes " + ", ".join(report.text(p) for p in paths))
        raises = unit.get("check", {}).get("directive_raises", [])
        if raises:
            why.append(
                "Go's tooling raised "
                + ", ".join(prepare_report.raise_text(r, raises) for r in raises)
                + ", so CI, the Dockerfiles' Go images and developers' machines need that Go"
            )
        if any(s["kind"] == "agent" for s in unit["steps"]):
            why.append("the agent made part of it")
        lines += [f"**Needs review:** {'; '.join(why)}.", ""]
    subject = scan["subject"]
    lines += [
        f"Prepared by the SDLC system from a scan of {report.text(subject['repository'])} at "
        f"{report.text(subject['commit'])}. It stays a draft until a maintainer decides.",
        "",
    ]
    lines += report._unit(report._View(scan), selected, ages=False)
    agent = any(s["kind"] == "agent" for s in unit["steps"])
    lines += [
        "### Change",
        "",
        f"- The agent made changes: {'yes' if agent else 'no'}",
        f"- Steps: {len(unit['steps'])}",
    ]
    for step in unit["steps"]:
        lines += prepare_report._step(step, run=False)
    lines += prepare_report._check(unit["check"])
    return cut("\n".join(lines) + "\n")


def cut(text: str, limit: int = BODY_LIMIT) -> str:
    """The text, or as many whole lines of it as fit under the limit with the closing note."""
    if len(text) <= limit:
        return text
    room = limit - len(CUT_NOTE) - 2
    kept = text[:room]
    kept = kept[: kept.rfind("\n") + 1] if "\n" in kept else kept
    return f"{kept}\n{CUT_NOTE}\n"


def _same(found: Any, wanted: str) -> bool:
    """GitHub may hand back a body with CRLF line ends or without its last newline."""
    if not isinstance(found, str):
        return False
    return found.replace("\r\n", "\n").rstrip("\n") == wanted.rstrip("\n")


def pr_link(subject: str, number: int) -> dict[str, Any]:
    return {"number": number, "url": f"https://github.com/{subject}/pull/{number}"}


def ensure_pr(
    fork: Fork,
    base: str,
    unit_name: str,
    pr_title: str,
    pr_body: str,
    token: str,
    *,
    send: Send = send,
) -> tuple[dict[str, Any], str]:
    """The unit's open PR, opened as a draft if there is none, else with its title and body
    updated where they differ; and what was done: opened, updated or unchanged.
    Raises DeliveryError, with the PR when there is one."""
    head = f"{fork.account}:{branch_name(unit_name)}"
    found = _open_pr(fork, base, unit_name, token, send)
    if found is not None:
        link = pr_link(fork.subject, _number(found))
        if _same(found.get("title"), pr_title) and _same(found.get("body"), pr_body):
            return link, "unchanged"
        url = f"{API}/repos/{fork.subject}/pulls/{link['number']}"
        try:
            _call(send, "PATCH", url, token, {"title": pr_title, "body": pr_body})
        except DeliveryError as error:
            raise DeliveryError(str(error), link) from error
        return link, "updated"

    payload = {"title": pr_title, "body": pr_body, "head": head, "base": base, "draft": True}
    created = _call(send, "POST", f"{API}/repos/{fork.subject}/pulls", token, payload, ok=(201,))
    if not isinstance(created, dict):
        raise DeliveryError(f"GitHub's answer to opening the PR from {head} isn't an object.")
    link = pr_link(fork.subject, _number(created))
    if created.get("draft") is not True:
        raise DeliveryError(f"GitHub opened PR #{link['number']}, but not as a draft.", link)
    return link, "opened"


def open_pr(
    fork: Fork, base: str, unit_name: str, token: str, *, send: Send = send
) -> dict[str, Any] | None:
    """The unit's open PR, as a link, or None when it has none. Raises DeliveryError when
    GitHub's answer doesn't say."""
    found = _open_pr(fork, base, unit_name, token, send)
    return None if found is None else pr_link(fork.subject, _number(found))


def _open_pr(
    fork: Fork, base: str, unit_name: str, token: str, send: Send
) -> dict[str, Any] | None:
    return open_pr_from(fork, base, branch_name(unit_name), token, send=send)


def open_pr_from(
    fork: Fork, base: str, branch: str, token: str, *, send: Send = send
) -> dict[str, Any] | None:
    """GitHub's answer for the one open PR from the fork's `branch` into `base`, or None when
    there is none. Raises DeliveryError when the answer doesn't say, or names more than one."""
    head = f"{fork.account}:{branch}"
    query = urllib.parse.urlencode({"head": head, "base": base, "state": "open", "per_page": 100})
    found = _call(send, "GET", f"{API}/repos/{fork.subject}/pulls?{query}", token)
    if not isinstance(found, list):
        raise DeliveryError(f"GitHub's answer for the PRs from {head} isn't a list.")
    ours = [pr for pr in found if _from(pr, fork, branch, base)]
    if len(ours) > 1:
        numbers = ", ".join(f"#{_number(pr)}" for pr in ours)
        raise DeliveryError(f"{fork.subject} has more than one open PR from {head}: {numbers}.")
    return ours[0] if ours else None


def _from(pr: Any, fork: Fork, branch: str, base_branch: str) -> bool:
    """Whether an answer's PR is from the fork's branch into the subject's base branch."""
    if not isinstance(pr, dict):
        return False
    owner = _at(pr, "head", "repo", "owner", "login")
    into = _at(pr, "base", "repo", "full_name")
    return (
        _at(pr, "head", "ref") == branch
        and _at(pr, "base", "ref") == base_branch
        and isinstance(owner, str)
        and owner.casefold() == fork.account.casefold()
        and isinstance(into, str)
        and into.casefold() == fork.subject.casefold()
    )


def _at(value: Any, *keys: str) -> Any:
    """The value at a path of keys in an answer, or None where the path isn't objects."""
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _number(pr: Any) -> int:
    number = pr.get("number") if isinstance(pr, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise DeliveryError("GitHub's answer has a PR without a number.")
    return number


def close_pr(
    fork: Fork,
    base: str,
    number: int,
    unit_name: str,
    head: str,
    comment: str,
    token: str,
    *,
    send: Send = send,
) -> None:
    """Comment on the unit's PR, then close it. Before either, GitHub must confirm that the PR
    is still open at `head`, from the unit's branch on the fork into `base`, and was opened by
    the machine account. The comment isn't posted again when the machine account's closing
    comment is already on the PR. Raises NotOurs when the PR isn't ours, CloseFailed when the
    PR isn't closed, saying whether the closing comment is on it."""
    close_pr_from(fork, base, number, branch_name(unit_name), head, comment, token, send=send)


def close_pr_from(
    fork: Fork,
    base: str,
    number: int,
    branch: str,
    head: str,
    comment: str,
    token: str,
    *,
    send: Send = send,
) -> None:
    """Close PR `number` from the fork's `branch` into `base`, as `close_pr` does."""
    url = f"{API}/repos/{fork.subject}/pulls/{number}"
    pr = _call(send, "GET", url, token)
    why = _not_ours(pr, fork, branch, base, head)
    if why:
        raise NotOurs(f"PR #{number} isn't closed: {why}.")
    comments = f"{API}/repos/{fork.subject}/issues/{number}/comments"
    try:
        commented = _commented(send, comments, token, fork.account)
    except DeliveryError as error:
        raise CloseFailed(str(error), commented=False) from error
    if not commented:
        body = f"{CLOSING_MARKER}\n{comment}"
        try:
            _call(send, "POST", comments, token, {"body": cut(body)}, ok=(201,))
        except DeliveryError as error:
            raise CloseFailed(str(error), commented=False) from error
    try:
        closed = _call(send, "PATCH", url, token, {"state": "closed"})
    except DeliveryError as error:
        raise CloseFailed(str(error), commented=True) from error
    if not isinstance(closed, dict) or closed.get("state") != "closed":
        raise CloseFailed(f"GitHub didn't close PR #{number}.", commented=True)


def _commented(send: Send, comments: str, token: str, account: str) -> bool:
    """Whether the machine account's closing comment is already on the PR. Raises
    DeliveryError when the comments can't all be read."""
    for page in range(1, COMMENT_PAGES + 1):
        found = _call(send, "GET", f"{comments}?per_page=100&page={page}", token)
        if not isinstance(found, list):
            raise DeliveryError("GitHub's answer for the PR's comments isn't a list.")
        for each in found:
            user = each.get("user") if isinstance(each, dict) else None
            login = user.get("login") if isinstance(user, dict) else None
            body = each.get("body") if isinstance(each, dict) else None
            if (
                isinstance(login, str)
                and login.casefold() == account.casefold()
                and isinstance(body, str)
                and body.startswith(CLOSING_MARKER)
            ):
                return True
        if len(found) < 100:
            return False
    raise DeliveryError(f"The PR has more than {COMMENT_PAGES * 100} comments to read.")


def _not_ours(pr: Any, fork: Fork, branch: str, base: str, head: str) -> str | None:
    """Why a PR isn't one the system may close, or None when it is."""
    if not _from(pr, fork, branch, base):
        return f"it isn't from {fork.account}:{branch} into {base}"
    opened_by = _at(pr, "user", "login")
    if not (isinstance(opened_by, str) and opened_by.casefold() == fork.account.casefold()):
        return f"{fork.account} didn't open it"
    repo = _at(pr, "head", "repo", "full_name")
    if not (isinstance(repo, str) and repo.casefold() == fork.repository.casefold()):
        return f"its head isn't on {fork.repository}"
    if pr.get("state") != "open":
        return "it isn't open"
    if _at(pr, "head", "sha") != head:
        return "its head moved since this run read it"
    return None


# The PRs inside the fork, from sdlc/integration or sdlc/trial into sdlc/base, through which
# the subject's own CI runs on a commit with its paths compared against the scanned commit
# (integrated-release, design decision 8). They never leave the fork.
FORK_BASE = "sdlc/base"
FORK_PR_HEADS = ("sdlc/integration", "sdlc/trial")
FORK_PR_TITLE = "sdlc: CI of {branch}"
FORK_PR_BODY = (
    "The factory's PR inside its fork, so that the subject's CI runs on `{branch}`, compared "
    "with the scanned commit on `sdlc/base`. It is never merged; nothing here reaches the "
    "subject."
)


def fork_pr_link(fork: Fork, number: int) -> dict[str, Any]:
    return {"number": number, "url": f"https://github.com/{fork.repository}/pull/{number}"}


def ensure_fork_pr(
    fork: Fork, head_branch: str, token: str, *, send: Send = send
) -> tuple[dict[str, Any], str]:
    """The open PR inside the fork from `head_branch` into `sdlc/base`, opened if there is
    none, and what was done: opened or unchanged. Only the factory's branches take part, and
    the PR is opened on the fork, never on the subject. Raises DeliveryError."""
    if head_branch not in FORK_PR_HEADS:
        raise DeliveryError(f"{head_branch!r} has no PR inside the fork")
    if fork.repository.casefold() == fork.subject.casefold():
        raise DeliveryError("a PR inside the fork asked for on the subject itself")
    query = urllib.parse.urlencode(
        {
            "head": f"{fork.account}:{head_branch}",
            "base": FORK_BASE,
            "state": "open",
            "per_page": 100,
        }
    )
    found = _call(send, "GET", f"{API}/repos/{fork.repository}/pulls?{query}", token)
    if not isinstance(found, list):
        raise DeliveryError(f"GitHub's answer for the PRs from {head_branch} isn't a list.")
    ours = [pr for pr in found if _inside(pr, fork, head_branch)]
    if len(ours) > 1:
        numbers = ", ".join(f"#{_number(pr)}" for pr in ours)
        raise DeliveryError(
            f"{fork.repository} has more than one open PR from {head_branch}: {numbers}."
        )
    if ours:
        return fork_pr_link(fork, _number(ours[0])), "unchanged"
    payload = {
        "title": FORK_PR_TITLE.format(branch=head_branch),
        "body": FORK_PR_BODY.format(branch=head_branch),
        "head": head_branch,
        "base": FORK_BASE,
    }
    url = f"{API}/repos/{fork.repository}/pulls"
    created = _call(send, "POST", url, token, payload, ok=(201,))
    if not isinstance(created, dict) or not _inside(created, fork, head_branch):
        raise DeliveryError(f"GitHub's answer to opening the PR from {head_branch} isn't it.")
    return fork_pr_link(fork, _number(created)), "opened"


def _inside(pr: Any, fork: Fork, head_branch: str) -> bool:
    """Whether an answer's PR is from the fork's `head_branch` into the fork's `sdlc/base`."""
    head_repo = _at(pr, "head", "repo", "full_name")
    base_repo = _at(pr, "base", "repo", "full_name")
    return (
        isinstance(pr, dict)
        and _at(pr, "head", "ref") == head_branch
        and _at(pr, "base", "ref") == FORK_BASE
        and isinstance(head_repo, str)
        and head_repo.casefold() == fork.repository.casefold()
        and isinstance(base_repo, str)
        and base_repo.casefold() == fork.repository.casefold()
    )


def dispatch(
    fork: Fork, workflow: str, ref: str, inputs: dict[str, str], token: str, *, send: Send = send
) -> None:
    """Dispatch a workflow of the fork on one of the factory's branches. GitHub answers 204,
    or 200 where it gives the run's details. Raises DeliveryError."""
    if ref not in FACTORY_BRANCHES or ref == fork.default_branch:
        raise DeliveryError(f"a dispatch on {ref!r}, which isn't one of the factory's branches")
    if fork.repository.casefold() == fork.subject.casefold():
        raise DeliveryError("a dispatch asked for on the subject itself")
    name = urllib.parse.quote(workflow, safe="")
    url = f"{API}/repos/{fork.repository}/actions/workflows/{name}/dispatches"
    where = f"POST /repos/{fork.repository}/actions/workflows/{name}/dispatches"
    try:
        response = send("POST", url, token, {"ref": ref, "inputs": inputs})
    except OSError as error:
        reason = getattr(error, "reason", None) or error
        raise DeliveryError(f"GitHub's API couldn't be reached for {where}: {reason}.") from error
    except http.client.HTTPException as error:
        raise DeliveryError(f"GitHub's answer to {where} broke off: {error!r}.") from error
    if response.status not in (200, 204):
        raise DeliveryError(f"GitHub answered {response.status} to {where}{_said(response)}.")


def close_fork_pr(fork: Fork, head_branch: str, token: str, *, send: Send = send) -> None:
    """Close the open PR inside the fork from `head_branch` into `sdlc/base`, if there is one,
    so that a new one starts the subject's CI again. Raises DeliveryError."""
    if head_branch not in FORK_PR_HEADS:
        raise DeliveryError(f"{head_branch!r} has no PR inside the fork")
    query = urllib.parse.urlencode(
        {"head": f"{fork.account}:{head_branch}", "base": FORK_BASE, "state": "open"}
    )
    found = _call(send, "GET", f"{API}/repos/{fork.repository}/pulls?{query}", token)
    if not isinstance(found, list):
        raise DeliveryError(f"GitHub's answer for the PRs from {head_branch} isn't a list.")
    for pr in found:
        if not _inside(pr, fork, head_branch):
            continue
        url = f"{API}/repos/{fork.repository}/pulls/{_number(pr)}"
        closed = _call(send, "PATCH", url, token, {"state": "closed"})
        if not isinstance(closed, dict) or closed.get("state") != "closed":
            raise DeliveryError(f"GitHub didn't close PR #{_number(pr)} inside the fork.")
