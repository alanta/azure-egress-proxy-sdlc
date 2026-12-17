"""Delivery: the push to the fork, its guard, the credential helper, and the draft PR."""

import json
import re
import subprocess
from dataclasses import replace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from sdlc import deliver, subject
from sdlc.branch import commit_step, start
from sdlc.dependabot import Response
from sdlc.report import text
from sdlc.subject import Revision, checkout

SUBJECT = "alanta/demo"
ACCOUNT = "alanta-factory"
FORK = f"{ACCOUNT}/demo"
# The machine account's commit identity, as the fake GitHub's GET /user gives it.
IDENTITY = (ACCOUNT, f"4242+{ACCOUNT}@users.noreply.github.com")
TOKEN = "ghp_machine-token-value-for-tests"  # noqa: S105 - a fake
TARGETS = [{"dependency": "dockerfile:Dockerfile:python", "current": "3.12", "version": "3.15"}]
API = "https://api.github.com"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A local repository standing in for the subject, and a bare clone of it for the fork."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "Dockerfile").write_text("FROM python:3.12\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(repo), str(fork))
    return repo, fork


def fork_of(fork_path, default_branch="main"):
    found = deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda repository: str(fork_path))
    return replace(found, default_branch=default_branch)


def built(path, scanned, version="3.15"):
    start(path, "docker-minor-patch", scanned)
    (path / "Dockerfile").write_text(f"FROM python:{version}\n")
    commit_step(path, "Apply", {"kind": "applier"}, scanned, TARGETS, False, reasons=["batch"])
    return git(path, "rev-parse", "HEAD")


def on_fork(fork_path, branch="sdlc/docker-minor-patch"):
    listing = git(fork_path, "ls-remote", str(fork_path), f"refs/heads/{branch}")
    return listing.split("\t")[0] if listing else None


@pytest.fixture
def calls(monkeypatch):
    """Every subprocess the subject module starts, with its arguments and environment."""
    seen = []
    real = subprocess.run

    def recording(args, **kwargs):
        seen.append((list(args), dict(kwargs.get("env") or {})))
        return real(args, **kwargs)

    monkeypatch.setattr(subject.subprocess, "run", recording)
    return seen


def test_a_push_puts_the_branch_on_the_fork(origin):
    repo, fork_path = origin
    scanned = git(repo, "rev-parse", "HEAD")
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        head = built(path, scanned)
        deliver.push(path, fork_of(fork_path), "docker-minor-patch", head, None, TOKEN)
    assert on_fork(fork_path) == head
    assert on_fork(fork_path, "main") == scanned


def test_a_push_replaces_only_the_head_it_read(origin):
    repo, fork_path = origin
    scanned = git(repo, "rev-parse", "HEAD")
    fork = fork_of(fork_path)
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        first = built(path, scanned)
        deliver.push(path, fork, "docker-minor-patch", first, None, TOKEN)
        second = built(path, scanned, "3.14")
        # The branch is there now, so a push that expects none is refused by the lease.
        with pytest.raises(
            deliver.DeliveryError, match=r"(?s)^git push failed: .*(stale info|rejected)"
        ):
            deliver.push(path, fork, "docker-minor-patch", second, None, TOKEN)
        with pytest.raises(deliver.DeliveryError):
            deliver.push(path, fork, "docker-minor-patch", second, "f" * 40, TOKEN)
        assert on_fork(fork_path) == first
        deliver.push(path, fork, "docker-minor-patch", second, first, TOKEN)
    assert on_fork(fork_path) == second


def test_the_token_is_in_no_argument_and_reaches_git_only_through_the_environment(
    origin, calls, tmp_path
):
    repo, fork_path = origin
    scanned = git(repo, "rev-parse", "HEAD")
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        head = built(path, scanned)
        deliver.push(path, fork_of(fork_path), "docker-minor-patch", head, None, TOKEN)
        written = [p for p in path.rglob("*") if p.is_file()]
        assert all(TOKEN.encode() not in p.read_bytes() for p in written)
    pushes = [(args, env) for args, env in calls if "push" in args]
    assert len(pushes) == 1
    for args, _ in calls:
        assert all(TOKEN not in arg for arg in args)
    args, env = pushes[0]
    assert env[deliver.MACHINE_TOKEN_ENV] == TOKEN
    at = args.index("credential.helper=")
    assert args[at + 1 : at + 5] == [
        "-c",
        "credential.https://github.com.helper=",
        "-c",
        f"credential.https://github.com.helper={deliver.CREDENTIAL_HELPER}",
    ]
    assert "http.followRedirects=false" in args
    assert "$SDLC_MACHINE_TOKEN" in deliver.CREDENTIAL_HELPER
    assert all(TOKEN.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_the_credential_helper_answers_with_the_token_from_the_environment(tmp_path):
    env = subject.git_env(SDLC_MACHINE_TOKEN=TOKEN)
    args = [
        "git",
        "-c",
        "credential.helper=",
        "-c",
        "credential.https://github.com.helper=",
        "-c",
        f"credential.https://github.com.helper={deliver.CREDENTIAL_HELPER}",
    ]
    filled = subprocess.run(
        [*args, "credential", "fill"],
        input="protocol=https\nhost=github.com\npath=alanta-factory/demo.git\n\n",
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert f"password={TOKEN}" in filled.splitlines()
    assert "username=x-access-token" in filled.splitlines()
    # Asked to store or forget it, the helper says and writes nothing.
    for action in ("approve", "reject"):
        done = subprocess.run(
            [*args, "credential", action],
            input=f"protocol=https\nhost=github.com\nusername=x\npassword={TOKEN}\n\n",
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )
        assert done.stdout == ""
    # Any other host, such as one a redirect or a rewritten URL would lead to, gets nothing.
    for elsewhere in ("protocol=https\nhost=example.com\n", "protocol=http\nhost=github.com\n"):
        other = subprocess.run(
            [*args, "credential", "fill"],
            input=f"{elsewhere}path=x.git\n\n",
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert TOKEN not in other.stdout + other.stderr
    assert all(TOKEN.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_the_push_ignores_the_checkouts_and_the_users_git_config(origin, monkeypatch, tmp_path):
    # The checkout's git config could have been written by a tool run on it, and the user's
    # may rewrite URLs: neither may send the push elsewhere or run anything.
    repo, fork_path = origin
    scanned = git(repo, "rev-parse", "HEAD")
    elsewhere = tmp_path / "elsewhere.git"
    git(tmp_path, "init", "--quiet", "--bare", str(elsewhere))
    ran = tmp_path / "ran"
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for hook in ("pre-push", "reference-transaction", "post-checkout"):
        (hooks / hook).write_text(f"#!/bin/sh\necho {hook} >> {ran}\n")
        (hooks / hook).chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        f'[url "{elsewhere}"]\n\tinsteadOf = {fork_path}\n\tpushInsteadOf = {fork_path}\n'
    )
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        head = built(path, scanned)
        for key, value in (
            (f"url.{elsewhere}.insteadOf", str(fork_path)),
            (f"url.{elsewhere}.pushInsteadOf", str(fork_path)),
            ("core.hooksPath", str(hooks)),
            ("credential.helper", f"!echo leaked >> {ran}; true"),
        ):
            git(path, "config", key, value)
        with monkeypatch.context() as patched:
            patched.setenv("HOME", str(home))
            patched.setenv("XDG_CONFIG_HOME", str(home))
            deliver.push(path, fork_of(fork_path), "docker-minor-patch", head, None, TOKEN)
    assert on_fork(fork_path) == head
    assert git(elsewhere, "for-each-ref") == ""
    assert not ran.exists()


def test_the_guard_checks_the_url_git_says_it_will_use(origin, monkeypatch):
    repo, fork_path = origin
    real = deliver._git
    ran = []

    def rewriting(*args, **kwargs):
        ran.append(args)
        if "--get-url" in args:
            return "https://github.com/alanta/demo.git\n"
        return real(*args, **kwargs)

    monkeypatch.setattr(deliver, "_git", rewriting)
    scanned = git(repo, "rev-parse", "HEAD")
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        head = built(path, scanned)
        with pytest.raises(deliver.PushRefused, match="subject"):
            deliver.push(path, fork_of(fork_path), "docker-minor-patch", head, None, TOKEN)
    assert not any("push" in args for args in ran)
    assert on_fork(fork_path) is None


def test_a_moved_branch_refuses_the_push_as_a_lease(origin):
    repo, fork_path = origin
    scanned = git(repo, "rev-parse", "HEAD")
    fork = fork_of(fork_path)
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        first = built(path, scanned)
        deliver.push(path, fork, "docker-minor-patch", first, None, TOKEN)
        second = built(path, scanned, "3.14")
        with pytest.raises(deliver.LeaseRefused):
            deliver.push(path, fork, "docker-minor-patch", second, None, TOKEN)


HEAD = "a" * 40
GUARDED = "refs/heads/sdlc/docker-minor-patch"


@pytest.mark.parametrize(
    ("change", "refspec", "lease", "why"),
    [
        ({}, f"{HEAD}:refs/heads/main", None, "isn't a commit to refs/heads/sdlc/"),
        ({}, f"+{HEAD}:{GUARDED}", None, "isn't a commit to refs/heads/sdlc/"),
        ({}, f"HEAD:{GUARDED}", None, "isn't a commit to refs/heads/sdlc/"),
        ({}, f"{HEAD}:refs/tags/sdlc/x", None, "isn't a commit to refs/heads/sdlc/"),
        ({}, f"{HEAD}:refs/heads/sdlc/a..b", None, "isn't a unit's branch"),
        ({}, f"{HEAD}:refs/heads/sdlc/a/b", None, "isn't a unit's branch"),
        ({}, f"{HEAD}:refs/heads/sdlc/Upper", None, "isn't a unit's branch"),
        ({}, f"{HEAD}:{GUARDED} {HEAD}:refs/heads/main", None, "isn't a commit to"),
        ({}, f"{HEAD}:{GUARDED}", "main", "the lease 'main' isn't a commit"),
        ({"default_branch": None}, f"{HEAD}:{GUARDED}", None, "hasn't been verified"),
        (
            {"default_branch": "sdlc/docker-minor-patch"},
            f"{HEAD}:{GUARDED}",
            None,
            "is the fork's default branch",
        ),
        ({"repository": SUBJECT, "account": "alanta"}, f"{HEAD}:{GUARDED}", None, "subject"),
        ({"repository": "someone/demo"}, f"{HEAD}:{GUARDED}", None, "isn't the machine account"),
        ({"url": "https://github.com/alanta/demo.git"}, f"{HEAD}:{GUARDED}", None, "subject"),
    ],
)
def test_the_guard_refuses_any_other_push(origin, change, refspec, lease, why):
    fork = replace(fork_of(origin[1]), **change)
    with pytest.raises(deliver.PushRefused, match=why):
        deliver.guard(fork, fork.url, refspec, lease)


def test_the_guard_refuses_a_url_that_isnt_the_forks(origin):
    fork = fork_of(origin[1])
    with pytest.raises(deliver.PushRefused, match="isn't the fork"):
        deliver.guard(fork, str(origin[0]), f"{HEAD}:{GUARDED}", None)


def test_the_guard_accepts_the_systems_own_push(origin):
    fork = fork_of(origin[1])
    deliver.guard(fork, fork.url, f"{HEAD}:{GUARDED}", None)
    deliver.guard(fork, fork.url, f"{HEAD}:{GUARDED}", "b" * 40)
    for branch in ("integration", "base", "trial", "release"):
        deliver.guard(fork, fork.url, f"{HEAD}:refs/heads/sdlc/{branch}", None)


@pytest.mark.parametrize("branch", ["sdlc/main", "sdlc/Integration", "sdlc/integration/x"])
def test_the_guard_refuses_a_branch_neither_a_units_nor_the_factorys(origin, branch):
    fork = replace(fork_of(origin[1]), default_branch="sdlc/main")
    with pytest.raises(deliver.PushRefused):
        deliver.guard(fork, fork.url, f"{HEAD}:refs/heads/{branch}", None)


def test_the_integration_branch_is_pushed_to_the_fork(origin):
    repo, fork_path = origin
    fork = fork_of(fork_path)
    head = git(repo, "rev-parse", "HEAD")
    deliver.push_branch(repo, fork, "sdlc/integration", head, None, TOKEN)
    assert git(fork_path, "rev-parse", "refs/heads/sdlc/integration") == head


def test_a_refused_push_never_runs_git(origin, calls):
    fork = replace(fork_of(origin[1]), default_branch=None)
    with pytest.raises(deliver.PushRefused):
        deliver.push(origin[0], fork, "docker-minor-patch", HEAD, None, TOKEN)
    assert calls == []


def test_a_failed_push_says_why_without_the_token(origin, monkeypatch):
    def failing(*args, **kwargs):
        raise subject.SubjectError(f"git push failed: fatal: Authentication failed for {TOKEN}")

    monkeypatch.setattr(deliver, "_git", failing)
    with pytest.raises(deliver.DeliveryError) as raised:
        deliver.push(origin[0], fork_of(origin[1]), "docker-minor-patch", HEAD, None, TOKEN)
    assert TOKEN not in str(raised.value)
    assert "Authentication failed for ***" in str(raised.value)


def test_the_fork_for_a_subject_is_the_accounts_namesake():
    fork = deliver.fork_for(SUBJECT, ACCOUNT)
    assert fork.repository == FORK
    assert fork.url == f"https://github.com/{FORK}.git"
    assert fork.default_branch is None


class FakeGitHub:
    """GitHub's REST API for one subject and its fork, as far as delivery uses it."""

    def __init__(self, *, draft=True, fork=None):
        self.prs: dict[int, dict] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.draft = draft
        self.fork = fork or {
            "full_name": FORK,
            "owner": {"login": ACCOUNT, "type": "User"},
            "fork": True,
            "parent": {"full_name": SUBJECT},
            "default_branch": "main",
        }
        self.fail: dict[str, Response] = {}
        # The fork's guarded settings, as GitHub answers for them: by default, the guard's.
        self.actions = {"enabled": True, "sha_pinning_required": True}
        self.workflow_token = {
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
        }
        self.workflows = [
            {"path": ".github/workflows/ci.yml", "state": "active"},
            {"path": ".github/workflows/release.yml", "state": "active"},
            {"path": ".github/workflows/deploy.yml", "state": "disabled_manually"},
        ]
        self.counts = {
            "actions/secrets": 0,
            "dependabot/secrets": 0,
            "actions/variables": 0,
            "environments": 0,
        }
        self.scopes: str | None = "repo, workflow"  # the machine token's, as GitHub says
        # A comment is its body, written by the machine account, or (author, body).
        self.comments: dict[int, list[str | tuple[str, str]]] = {}
        # How many items the scan's listings give a page; None gives them all at once.
        self.page_size: int | None = None
        # The head commit of a branch on the fork, where a test has a fork.
        self.head_of = lambda branch: "0" * 40
        self.pinned_head = None  # a head GitHub reports whatever the fork has
        # Each PR's events, as GitHub lists them; a close adds one.
        self.events: dict[int, list[dict]] = {}
        # Answers the scan's token gets instead, by a part of the URL's path.
        self.read_fail: dict[str, Response] = {}
        # The PRs inside the fork, by number, as GitHub shows them.
        self.fork_prs: dict[int, dict] = {}
        # Check runs by repository and commit, as GitHub lists them; workflow runs on the fork
        # (each with head_sha, event, path, status, conclusion and id), and each run's jobs.
        self.check_runs: dict[tuple[str, str], list[dict]] = {}
        self.workflow_runs: list[dict] = []
        # The subject's workflow runs, as for the fork, and check suites by repository and
        # commit.
        self.subject_workflow_runs: list[dict] = []
        self.check_suites: dict[tuple[str, str], list[dict]] = {}
        self.jobs: dict[int, list[dict]] = {}
        # A job's log by its id, as the read token gets it: GitHub answers 404 for any other.
        self.job_logs: dict[int, str] = {}
        # The dispatches the machine account made: (workflow, ref, inputs).
        self.dispatches: list[tuple[str, str, dict]] = []
        # The machine token's user, as GitHub answers for it.
        self.user: dict = {"login": ACCOUNT, "id": 4242}

    def add(
        self,
        number,
        branch,
        owner=ACCOUNT,
        title="t",
        body="b",
        state="open",
        base="main",
        user=None,
    ):
        self.prs[number] = {
            "number": number,
            "html_url": f"https://github.com/{SUBJECT}/pull/{number}",
            "title": title,
            "body": body,
            "state": state,
            "draft": True,
            "user": {"login": user or owner},
            "head": {
                "ref": branch,
                "repo": {"owner": {"login": owner}, "full_name": f"{owner}/demo"},
            },
            "base": {"ref": base, "repo": {"full_name": SUBJECT}},
        }

    def view(self, pr):
        """A PR as GitHub shows it, with its head commit: a closed PR's stays where it was."""
        sha = pr.get("closed_sha") or self.pinned_head or self.head_of(pr["head"]["ref"])
        return {k: v for k, v in pr.items() if k != "closed_sha"} | {
            "head": pr["head"] | {"sha": sha},
            "merged_at": pr.get("merged_at"),
        }

    def close(self, number, by, *, merged=False):
        """Close a PR as `by` does, merging it or not."""
        pr = self.prs[number]
        pr["closed_sha"] = self.view(pr)["head"]["sha"]
        pr["state"] = "closed"
        pr["merged_at"] = "2026-12-12T10:00:00Z" if merged else None
        self.events.setdefault(number, []).append({"event": "closed", "actor": {"login": by}})

    def comment_list(self, number):
        return [
            {"user": {"login": ACCOUNT}, "body": each}
            if isinstance(each, str)
            else {"user": {"login": each[0]}, "body": each[1]}
            for each in self.comments.get(number, [])
        ]

    def paged(self, parts, items):
        """One page of the items, with GitHub's Link header to the next, once page_size is set."""
        if self.page_size is None:
            return ok(items)
        page = int(parse_qs(parts.query).get("page", ["1"])[0])
        size = self.page_size
        headers = {}
        if page * size < len(items):
            query = {k: v[0] for k, v in parse_qs(parts.query).items()} | {"page": str(page + 1)}
            url = f"https://api.github.com{parts.path}?{urlencode(query)}"
            headers["link"] = f'<{url}>; rel="next"'
        return Response(200, headers, json.dumps(items[(page - 1) * size :][:size]).encode())

    def listing(self, read_token):
        """GitHub's lists of PRs, and of a PR's events and comments, read with the scan's
        token. Without a head, only open PRs are asked for."""

        def get(url, token, **limits):
            assert token == read_token
            parts = urlsplit(url)
            path = parts.path
            for part, answer in self.read_fail.items():
                if part in path:
                    return answer
            number = path.split("/")[-2] if "/issues/" in path else None
            found = re.fullmatch(
                r"/repos/([^/]+/[^/]+)/commits/([0-9a-f]{40})/check-(runs|suites)", path
            )
            if found:
                repository, sha, kind = found.groups()
                if kind == "suites":
                    suites = self.check_suites.get((repository, sha), [])
                    return ok({"total_count": len(suites), "check_suites": suites})
                runs = self.check_runs.get((repository, sha), [])
                return ok({"total_count": len(runs), "check_runs": runs})
            if path in (f"/repos/{FORK}/actions/runs", f"/repos/{SUBJECT}/actions/runs"):
                query = parse_qs(parts.query)
                assert "event" not in query
                on_fork = path == f"/repos/{FORK}/actions/runs"
                runs = [
                    self.workflow_run(r, FORK if on_fork else SUBJECT)
                    for r in (self.workflow_runs if on_fork else self.subject_workflow_runs)
                    if r["head_sha"] == query["head_sha"][0]
                ]
                return ok({"total_count": len(runs), "workflow_runs": runs})
            found = re.fullmatch(f"/repos/{FORK}/actions/jobs/([0-9]+)/logs", path)
            if found:
                log = self.job_logs.get(int(found.group(1)))
                if log is None:
                    return Response(404, {}, b'{"message": "Not Found"}')
                return Response(200, {}, log.encode())
            found = re.fullmatch(f"/repos/{FORK}/actions/runs/([0-9]+)/jobs", path)
            if found:
                jobs = self.jobs.get(int(found.group(1)), [])
                return ok({"total_count": len(jobs), "jobs": jobs})
            if path == f"/repos/{SUBJECT}/issues/{number}/events":
                return self.paged(parts, self.events.get(int(number), []))
            if path == f"/repos/{SUBJECT}/issues/{number}/comments":
                return self.paged(parts, self.comment_list(int(number)))
            assert path == f"/repos/{SUBJECT}/pulls"
            query = parse_qs(parts.query)
            if "head" not in query:
                assert query["state"] == ["open"]
                return ok([self.view(pr) for pr in self.prs.values() if pr["state"] == "open"])
            assert query["state"] == ["all"]
            # GitHub filters by the head's owner too, but a test may leave it to the code.
            _, branch = query["head"][0].split(":")
            found = [
                self.view(pr)
                for pr in sorted(self.prs.values(), key=lambda pr: -pr["number"])
                if pr["head"]["ref"] == branch and pr["base"]["ref"] == query["base"][0]
            ]
            return self.paged(parts, found)

        return get

    def workflow_run(self, run, repository=FORK):
        """A workflow run as GitHub lists it."""
        number = run["id"]
        return {
            "check_suite_id": 9000 + number,
            "html_url": f"https://github.com/{repository}/actions/runs/{number}",
            "conclusion": None,
            "head_branch": "sdlc/integration",
        } | run

    def fork_pr_view(self, pr):
        return pr | {
            "head": {"ref": pr["head"], "repo": {"full_name": FORK}},
            "base": {"ref": pr["base"], "repo": {"full_name": FORK}},
        }

    def __call__(self, method, url, token, payload=None):
        assert token == TOKEN
        self.calls.append((method, url, payload))
        if method in self.fail:
            return self.fail[method]
        parts = urlsplit(url)
        path = parts.path
        if path == f"/repos/{FORK}/pulls" and method == "GET":
            query = parse_qs(parts.query)
            owner, head = query["head"][0].split(":")
            assert owner == ACCOUNT
            return ok(
                [
                    self.fork_pr_view(pr)
                    for pr in self.fork_prs.values()
                    if pr["state"] == query["state"][0]
                    and pr["head"] == head
                    and pr["base"] == query["base"][0]
                ]
            )
        if path == f"/repos/{FORK}/pulls" and method == "POST":
            number = max(self.fork_prs, default=0) + 1
            self.fork_prs[number] = {
                "number": number,
                "state": "open",
                "title": payload["title"],
                "body": payload["body"],
                "head": payload["head"],
                "base": payload["base"],
            }
            return Response(201, {}, json.dumps(self.fork_pr_view(self.fork_prs[number])).encode())
        found = re.fullmatch(f"/repos/{FORK}/pulls/([0-9]+)", path)
        if found and method == "PATCH":
            pr = self.fork_prs[int(found.group(1))]
            pr.update(payload)
            return ok(self.fork_pr_view(pr))
        found = re.fullmatch(f"/repos/{FORK}/actions/workflows/([^/]+)/dispatches", path)
        if found and method == "POST":
            self.dispatches.append((found.group(1), payload["ref"], payload["inputs"]))
            return Response(204, {}, b"")
        if method == "GET" and path == f"/repos/{FORK}":
            return ok(self.fork)
        if method == "GET" and path == "/user":
            return ok(self.user)
        if method == "GET" and path == f"/repos/{FORK}/actions/permissions":
            headers = {} if self.scopes is None else {"x-oauth-scopes": self.scopes}
            return Response(200, headers, json.dumps(self.actions).encode())
        if method == "GET" and path == f"/repos/{FORK}/actions/permissions/workflow":
            return ok(self.workflow_token)
        if method == "GET" and path == f"/repos/{FORK}/actions/workflows":
            page = int(parse_qs(parts.query).get("page", ["1"])[0])
            size = int(parse_qs(parts.query).get("per_page", ["30"])[0])
            listed = self.workflows[(page - 1) * size :][:size]
            return ok({"total_count": len(self.workflows), "workflows": listed})
        for what, count in self.counts.items():
            if method == "GET" and path == f"/repos/{FORK}/{what}":
                key = what.rpartition("/")[2]
                size = int(parse_qs(parts.query).get("per_page", ["30"])[0])
                return ok({"total_count": count, key: [{"name": "X"}] * min(count, size)})
        if method == "GET" and path == f"/repos/{SUBJECT}/pulls":
            query = parse_qs(parts.query)
            owner, branch = query["head"][0].split(":")
            found = [
                pr
                for pr in self.prs.values()
                if pr["state"] == query["state"][0]
                and pr["head"]["ref"] == branch
                # GitHub filters on the base too, but a test may leave it out.
                and ("base" not in query or pr["base"]["ref"] == query["base"][0])
                # GitHub filters on the head's owner too, but a test may add others.
                and (owner == ACCOUNT or pr["head"]["repo"]["owner"]["login"] == owner)
            ]
            # A PR a test gave no head commit has the fork branch's, as GitHub gives it.
            return ok([pr if "sha" in pr["head"] else self.view(pr) for pr in found])
        if method == "POST" and path == f"/repos/{SUBJECT}/pulls":
            number = max(self.prs, default=0) + 1
            owner, branch = payload["head"].split(":")
            self.add(number, branch, owner, payload["title"], payload["body"], base=payload["base"])
            self.prs[number]["draft"] = payload.get("draft") is True and self.draft
            return Response(201, {}, json.dumps(self.prs[number]).encode())
        if method == "GET" and path.startswith(f"/repos/{SUBJECT}/pulls/"):
            number = int(path.rsplit("/", 1)[1])
            if number in self.prs:
                return ok(self.view(self.prs[number]))
        if method == "GET" and re.fullmatch(f"/repos/{SUBJECT}/issues/[0-9]+/comments", path):
            number = int(path.split("/")[-2])
            page = int(parse_qs(parts.query).get("page", ["1"])[0])
            return ok(self.comment_list(number) if page == 1 else [])
        if method == "POST" and re.fullmatch(f"/repos/{SUBJECT}/issues/[0-9]+/comments", path):
            number = int(path.split("/")[-2])
            self.comments.setdefault(number, []).append(payload["body"])
            return Response(201, {}, b"{}")
        if method == "PATCH" and path.startswith(f"/repos/{SUBJECT}/pulls/"):
            number = int(path.rsplit("/", 1)[1])
            if payload.get("state") == "closed":
                self.close(number, ACCOUNT)
            pr = self.prs[number]
            pr.update(payload)
            return ok(self.view(pr))
        return Response(404, {}, b'{"message": "Not Found"}')

    def writes(self):
        return [(m, u, p) for m, u, p in self.calls if m != "GET"]


def ok(value):
    return Response(200, {}, json.dumps(value).encode())


def verified(github):
    return deliver.verify(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)


def test_verify_takes_the_forks_default_branch():
    assert verified(FakeGitHub()).default_branch == "main"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"fork": False}, "isn't a fork of alanta/demo"),
        ({"parent": {"full_name": "someone/demo"}}, "isn't a fork of alanta/demo"),
        ({"parent": None}, "isn't a fork of alanta/demo"),
        ({"owner": {"login": "someone"}}, "isn't owned by alanta-factory"),
        ({"default_branch": ""}, "has no default branch"),
        ({"full_name": f"{ACCOUNT}/renamed"}, "is another repository"),
        ({"full_name": None}, "is another repository"),
    ],
)
def test_verify_refuses_what_isnt_the_accounts_fork_of_the_subject(change, why):
    github = FakeGitHub()
    github.fork = github.fork | change
    with pytest.raises(deliver.DeliveryError, match=why):
        verified(github)


def test_the_commit_identity_is_the_machine_accounts_noreply_address():
    """The id comes from GitHub, so that GitHub links the address to the account."""
    github = FakeGitHub()
    github.user = {"login": "Alanta-Factory", "id": 98765, "email": "private@example.com"}
    identity = deliver.identity(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)
    assert identity == ("Alanta-Factory", "98765+Alanta-Factory@users.noreply.github.com")
    assert [(m, u) for m, u, _ in github.calls] == [("GET", f"{API}/user")]


@pytest.mark.parametrize(
    ("user", "error", "why"),
    [
        ({"login": "someone", "id": 1}, deliver.WrongAccount, "is someone's, not alanta-factory"),
        ({"login": ACCOUNT}, deliver.DeliveryError, "doesn't give the machine account's id"),
        ({"login": ACCOUNT, "id": "1"}, deliver.DeliveryError, "doesn't give the machine acc"),
        ({"login": ACCOUNT, "id": True}, deliver.DeliveryError, "doesn't give the machine acc"),
        ({"login": ACCOUNT, "id": 0}, deliver.DeliveryError, "doesn't give the machine acc"),
        ({"id": 1}, deliver.DeliveryError, "doesn't give the machine token's login"),
        ({"login": "a b", "id": 1}, deliver.DeliveryError, "doesn't give the machine token's"),
        ([], deliver.DeliveryError, "isn't an object"),
    ],
)
def test_a_commit_identity_github_doesnt_give_is_refused(user, error, why):
    github = FakeGitHub()
    github.user = user
    with pytest.raises(error, match=why):
        deliver.identity(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)


def test_an_unreadable_user_gives_no_commit_identity():
    github = FakeGitHub()
    github.fail["GET"] = Response(401, {}, b'{"message": "Bad credentials"}')
    with pytest.raises(deliver.DeliveryError, match="answered 401 to GET /user"):
        deliver.identity(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)


def ensure(github, title="Update docker-minor-patch", body="body\n"):
    fork = verified(github)
    return deliver.ensure_pr(fork, "main", "docker-minor-patch", title, body, TOKEN, send=github)


def test_a_unit_without_a_pr_gets_a_draft():
    github = FakeGitHub()
    pr, action = ensure(github)
    assert action == "opened"
    assert pr == {"number": 1, "url": "https://github.com/alanta/demo/pull/1"}
    [(method, url, payload)] = github.writes()
    assert (method, url) == ("POST", f"{API}/repos/{SUBJECT}/pulls")
    assert payload == {
        "title": "Update docker-minor-patch",
        "body": "body\n",
        "head": "alanta-factory:sdlc/docker-minor-patch",
        "base": "main",
        "draft": True,
    }


def test_an_unchanged_pr_is_left_alone_and_never_duplicated():
    github = FakeGitHub()
    ensure(github)
    pr, action = ensure(github)
    assert (pr["number"], action) == (1, "unchanged")
    assert len(github.writes()) == 1
    assert list(github.prs) == [1]


def test_github_line_endings_dont_count_as_a_change():
    github = FakeGitHub()
    github.add(4, "sdlc/docker-minor-patch", title="Update docker-minor-patch", body="a\r\nb")
    assert ensure(github, body="a\nb\n") == (
        {"number": 4, "url": "https://github.com/alanta/demo/pull/4"},
        "unchanged",
    )


def test_a_changed_pr_gets_only_its_title_and_body_updated():
    github = FakeGitHub()
    ensure(github)
    pr, action = ensure(github, title="[needs review] Update docker-minor-patch", body="new\n")
    assert (pr["number"], action) == (1, "updated")
    method, url, payload = github.writes()[-1]
    assert (method, url) == ("PATCH", f"{API}/repos/{SUBJECT}/pulls/1")
    # Never its state or draft mark: delivery doesn't reopen or un-draft a PR.
    assert payload == {"title": "[needs review] Update docker-minor-patch", "body": "new\n"}
    assert list(github.prs) == [1]


def test_a_closed_pr_is_never_reopened():
    github = FakeGitHub()
    github.add(3, "sdlc/docker-minor-patch", state="closed")
    pr, action = ensure(github)
    assert (pr["number"], action) == (4, "opened")
    assert github.prs[3]["state"] == "closed"
    assert all(method == "POST" for method, _, _ in github.writes())


def test_someone_elses_pr_from_a_branch_of_the_same_name_isnt_the_units():
    github = FakeGitHub()
    github.add(2, "sdlc/docker-minor-patch", owner="someone")
    pr, action = ensure(github)
    assert action == "opened" and pr["number"] == 3
    assert github.prs[2]["title"] == "t"


def test_a_pr_into_another_base_branch_isnt_the_units():
    github = FakeGitHub()
    github.add(2, "sdlc/docker-minor-patch", base="release")
    github.prs[2]["base"]["ref"] = "release"
    # Even if GitHub's answer held it, it isn't taken for the unit's PR.
    pr = github.prs[2]
    assert not deliver._from(pr, verified(github), "sdlc/docker-minor-patch", "main")
    assert deliver._from(pr, verified(github), "sdlc/docker-minor-patch", "release")
    found, action = ensure(github)
    assert action == "opened" and found["number"] == 3
    assert github.prs[2]["title"] == "t"


def test_two_open_prs_from_the_units_branch_fail_rather_than_pick_one():
    github = FakeGitHub()
    github.add(5, "sdlc/docker-minor-patch")
    github.add(6, "sdlc/docker-minor-patch")
    with pytest.raises(deliver.DeliveryError, match=r"more than one open PR .*#5, #6"):
        ensure(github)
    assert github.writes() == []


def test_a_pr_github_didnt_open_as_a_draft_is_a_failure_that_names_it():
    github = FakeGitHub(draft=False)
    with pytest.raises(deliver.DeliveryError, match="not as a draft") as raised:
        ensure(github)
    assert raised.value.pr == {"number": 1, "url": "https://github.com/alanta/demo/pull/1"}


def test_a_refused_pr_says_what_github_said():
    github = FakeGitHub()
    github.fail["POST"] = Response(
        422,
        {},
        json.dumps(
            {"message": "Validation Failed", "errors": [{"message": "No commits between"}]}
        ).encode(),
    )
    with pytest.raises(deliver.DeliveryError) as raised:
        ensure(github)
    assert str(raised.value) == (
        "GitHub answered 422 to POST /repos/alanta/demo/pulls: Validation Failed; No commits "
        "between."
    )
    assert raised.value.pr is None


def test_a_failed_update_still_names_the_pr():
    github = FakeGitHub()
    ensure(github)
    github.fail["PATCH"] = Response(403, {}, b'{"message": "Forbidden"}')
    with pytest.raises(deliver.DeliveryError, match="403") as raised:
        ensure(github, body="other\n")
    assert raised.value.pr["number"] == 1


def test_an_unreachable_api_is_a_failure():
    def unreachable(method, url, token, payload=None):
        raise OSError("connection refused")

    with pytest.raises(deliver.DeliveryError, match="couldn't be reached"):
        deliver.ensure_pr(
            deliver.fork_for(SUBJECT, ACCOUNT), "main", "x", "t", "b", TOKEN, send=unreachable
        )


def test_send_only_calls_githubs_api():
    with pytest.raises(deliver.DeliveryError, match="isn't in GitHub's API"):
        deliver.send("POST", "https://example.com/repos/x/y/pulls", TOKEN, {})


# The PR's title and body, from a prepare record's unit and the scan record.

DEP = "dockerfile:Dockerfile:python"
EVIL = "<img src=x onerror=alert(1)> [x](http://evil.example) @someone **bold**"


def scan_record(advisory=EVIL):
    selected = {
        "name": "security-docker-python",
        "reasons": ["security"],
        "subject": {"ecosystem": "docker", "name": "python"},
        "breaking": False,
        "targets": [
            {
                "dependency": DEP,
                "current": "3.12",
                "version": "3.15",
                "update_type": "minor",
                "age_days": "unknown",
            }
        ],
        "evidence": {
            "advisories": [
                {
                    "advisory": advisory,
                    "dependency": DEP,
                    "fixed_version": "3.15",
                    "reachability": "unknown",
                    "source": "osv-scanner",
                }
            ]
        },
    }
    record = {
        "subject": {"repository": SUBJECT, "ref": "main", "commit": "c" * 40},
        "inventory": [
            {
                "id": DEP,
                "ecosystem": "docker",
                "name": "python",
                "current": "3.12",
                "location": {"file": "Dockerfile", "line": 1},
            }
        ],
        "candidates": [],
        "gaps": [],
    }
    return record, selected


def prepared(needs_review=False, agent=False):
    steps = [{"kind": "applier", "this_run": True, "changed_files": ["Dockerfile"]}]
    if agent:
        steps.append(
            {
                "kind": "agent",
                "this_run": True,
                "role": "repair",
                "model": "claude-sonnet-5-5",
                "image": "sdlc-agent@sha256:" + "0" * 64,
                "claude_code_version": "2.0.0",
                "prompt_sha256": "1" * 64,
                "result": {"turns": 3, "cost_usd": 0.1, "session_id": "s"},
                "changed_files": ["Dockerfile"],
            }
        )
    return {
        "name": "security-docker-python",
        "breaking": False,
        "targets": [{"dependency": DEP, "current": "3.12", "version": "3.15"}],
        "outcome": "",
        "steps": steps,
        "check": {
            "result": "passed",
            "compared": [DEP],
            "failures": [],
            "changed_paths": ["Dockerfile"],
            "transitive_changes": [],
            "needs_review": needs_review,
            "review_paths": ["Dockerfile"] if needs_review else [],
            "directive_raises": [],
        },
    }


@pytest.mark.parametrize(
    ("needs_review", "agent", "marked"),
    [(False, False, False), (True, False, True), (False, True, True), (True, True, True)],
)
def test_the_title_carries_the_review_mark_where_it_applies(needs_review, agent, marked):
    unit = prepared(needs_review, agent)
    title = deliver.title(unit)
    assert title.startswith("[needs review] ") == marked
    assert title.endswith("Update security-docker-python")
    record, selected = scan_record()
    body = deliver.body(unit, selected, record)
    assert ("**Needs review:**" in body) == marked
    if needs_review:
        assert "it changes Dockerfile" in body
    if agent:
        assert "the agent made part of it" in body
        assert "The agent made changes: yes" in body
    else:
        assert "The agent made changes: no" in body


def test_a_go_directive_raise_marks_the_title_and_says_why_in_the_body():
    unit = prepared()
    unit["check"].update(
        needs_review=True,
        directive_raises=[
            {"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.26.0"}
        ],
    )
    assert deliver.title(unit).startswith("[needs review] ")
    record, selected = scan_record()
    body = deliver.body(unit, selected, record)
    assert (
        "**Needs review:** Go's tooling raised go in proxy/go.mod from 1.25.14 to 1.26.0, so CI, "
        "the Dockerfiles' Go images and developers' machines need that Go." in body
    )
    assert "Go directive raised: go in proxy/go.mod from 1.25.14 to 1.26.0" in body
    assert body == deliver.body(unit, selected, record)


def test_a_redundant_toolchain_removal_is_said_in_the_body():
    unit = prepared()
    unit["check"].update(
        needs_review=True,
        directive_raises=[
            {"file": "go.mod", "directive": "go", "from": "1.21.0", "to": "1.24.0"},
            {"file": "go.mod", "directive": "toolchain", "from": "go1.22.3", "to": None},
        ],
    )
    record, selected = scan_record()
    body = deliver.body(unit, selected, record)
    assert (
        "Go's tooling raised go in go.mod from 1.21.0 to 1.24.0, removed `toolchain go1.22.3` "
        "from go.mod (redundant after raising go to 1.24.0), so CI" in body
    )
    assert "None" not in body


def test_the_body_holds_the_reason_evidence_targets_and_check():
    record, selected = scan_record("GHSA-xxxx-yyyy-zzzz")
    body = deliver.body(prepared(), selected, record)
    for part in (
        "**Reason:** security",
        "GHSA-xxxx-yyyy-zzzz",
        "3.15",
        "Check: passed; compared dockerfile:Dockerfile:python",
        "changed paths: Dockerfile",
        f"scan of alanta/demo at {'c' * 40}",
    ):
        assert part in body, part


def test_upstream_text_in_the_body_is_escaped():
    record, selected = scan_record()
    body = deliver.body(prepared(), selected, record)
    assert text(EVIL) in body
    for raw in ("<img", " @someone", "**bold**"):
        assert raw not in body
    # A link is shown as code, so it doesn't link.
    assert body.count("](http") == body.count("`[x](http://evil.example)`") == 1


def test_a_body_over_githubs_limit_is_cut_at_a_line_with_a_note():
    record, selected = scan_record()
    selected["evidence"]["advisories"] *= 2000
    body = deliver.body(prepared(), selected, record)
    assert len(body) <= deliver.BODY_LIMIT
    assert body.endswith(deliver.CUT_NOTE + "\n")
    assert body.removesuffix(deliver.CUT_NOTE + "\n").endswith("\n\n")


def test_a_body_under_the_limit_is_left_whole():
    assert deliver.cut("a\nb\n") == "a\nb\n"
    assert deliver.cut("x" * 10 + "\n", limit=200) == "x" * 10 + "\n"


def test_the_body_reads_the_same_on_every_scan_date():
    bodies = []
    for scanned_at, age in (("2026-12-04T09:00:00+00:00", 3), ("2026-12-05T09:00:00+00:00", 4)):
        record, selected = scan_record()
        record |= {"scanned_at": scanned_at, "selection": {"date": scanned_at[:10]}}
        selected["targets"][0] |= {"released_at": "2026-12-01T08:00:00Z", "age_days": age}
        bodies.append(deliver.body(prepared(), selected, record).encode())
    assert bodies[0] == bodies[1]
    assert b"| Released |" in bodies[0] and b"2026-12-01" in bodies[0]
    assert b"days old" not in bodies[0] and b"Release age" not in bodies[0]


def test_the_body_mentions_no_one_and_links_no_issue():
    record, selected = scan_record("(@octocat) x,@y a/b#1 GHSA-1")
    body = deliver.body(prepared(), selected, record)
    assert "@&#8203;octocat" in body and "@&#8203;y" in body and "a/b#&#8203;1" in body
    assert not re.search(r"(?<![A-Za-z0-9_])@(?!&#8203;)", body)
