"""What a repair gives the agent: the failed checks' output, read with the scan's token and
bounded, and the delivered change's diff."""

import subprocess
from pathlib import Path
from typing import ClassVar

import pytest

from sdlc import repair
from sdlc.dependabot import Response

REPO = "alanta/azure-egress-proxy-scratch"
READ = "github_pat_read-only-token-for-tests"
MACHINE = "ghp_machine-token-for-tests"
SIGNED = "https://pipelines.actions.githubusercontent.com/job"


def runs(*pairs):
    return [
        {"name": name, "status": "completed", "conclusion": conclusion, "id": i + 1}
        for i, (name, conclusion) in enumerate(pairs)
    ]


class Logs:
    """GitHub's logs endpoint and the signed download it redirects to, per job id."""

    def __init__(self, logs):
        self.logs = logs
        self.reads = []
        self.downloads = []

    def get(self, url, token, max_bytes=None):
        assert token == READ
        self.reads.append(url)
        job = int(url.split("/actions/jobs/")[1].split("/")[0])
        if job not in self.logs:
            return Response(404, {}, b'{"message": "Not Found"}')
        return Response(302, {"location": f"{SIGNED}/{job}"}, b"")

    def fetch(self, url):
        self.downloads.append(url)
        return self.logs[int(url.rsplit("/", 1)[1])]


def output(found, logs, token=READ, **kwargs):
    return repair.failed_output(
        REPO, found, token, get=logs.get, fetch=logs.fetch, tokens=[READ, MACHINE], **kwargs
    )


def test_only_failed_checks_are_kept_with_their_output():
    logs = Logs({2: b"build output\n##[error]exit 1\n", 3: b"timed out\n"})
    found = runs(("lint", "success"), ("build", "failure"), ("e2e", "timed_out"), ("x", None))
    checks, state = output(found, logs)
    assert checks == [
        {"name": "build", "conclusion": "failure", "output": "build output\n##[error]exit 1"},
        {"name": "e2e", "conclusion": "timed_out", "output": "timed out\n"},
    ]
    assert state == repair.READ
    assert logs.reads == [
        f"https://api.github.com/repos/{REPO}/actions/jobs/{job}/logs" for job in (2, 3)
    ]


def test_logs_that_cant_be_read_are_unavailable_and_some_are_partial():
    found = runs(("build", "failure"), ("test", "failure"))
    checks, state = output(found, Logs({}))
    assert [c["output"] for c in checks] == [None, None] and state == repair.UNAVAILABLE
    checks, state = output(found, Logs({2: b"fail\n"}))
    assert [c["output"] for c in checks] == [None, "fail\n"] and state == repair.PARTIAL


def test_without_a_read_token_nothing_is_read():
    logs = Logs({1: b"x"})
    checks, state = output(runs(("build", "failure")), logs, token=None)
    assert state == repair.UNAVAILABLE and logs.reads == [] and checks[0]["output"] is None


def test_a_run_without_an_id_has_no_output():
    found = [{"name": "ext", "status": "completed", "conclusion": "failure", "id": None}]
    logs = Logs({})
    checks, state = output(found, logs)
    assert checks[0]["output"] is None and state == repair.UNAVAILABLE and logs.reads == []


@pytest.mark.parametrize(
    "answer",
    [
        Response(403, {}, b'{"message": "Must have admin rights to Repository."}'),
        Response(302, {"location": "http://pipelines.actions.githubusercontent.com/job"}, b""),
        Response(302, {"location": "https://results.example.invalid/job"}, b""),
        Response(302, {"location": "https://evilactions.githubusercontent.com/job"}, b""),
        Response(302, {"location": "https://x.blob.core.windows.net.evil.test/job"}, b""),
        Response(302, {}, b""),
    ],
    ids=["refused", "not-https", "other-host", "lookalike", "suffix-host", "no-location"],
)
def test_a_refused_or_odd_answer_is_unavailable(answer):
    logs = Logs({})
    logs.get = lambda url, token, **kwargs: answer
    checks, state = output(runs(("build", "failure")), logs)
    assert checks[0]["output"] is None and state == repair.UNAVAILABLE and logs.downloads == []


def test_the_redirect_may_go_to_githubs_log_hosts_only():
    for host in ("a.actions.githubusercontent.com", "x.blob.core.windows.net"):
        logs = Logs({1: b"x"})
        logs.get = lambda url, token, host=host, **kw: Response(
            302, {"location": f"https://{host}/1"}, b""
        )
        checks, _ = output(runs(("build", "failure")), logs)
        assert checks[0]["output"] == "x"


def test_a_log_answered_inline_is_bounded_in_bytes(monkeypatch):
    from sdlc import dependabot

    seen = []

    def long(url, token, max_bytes=None):
        seen.append(max_bytes)
        raise dependabot.TooLong("too long")

    logs = Logs({})
    logs.get = long
    checks, state = output(runs(("build", "failure")), logs)
    assert seen == [repair.LOG_DOWNLOAD]
    assert checks[0]["output"] is None and state == repair.UNAVAILABLE


def test_get_reads_at_most_max_bytes(monkeypatch):
    from sdlc import dependabot

    class Answer:
        status = 200
        headers: ClassVar[dict] = {}

        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=None):
            return self.body if n is None else self.body[:n]

    monkeypatch.setattr(dependabot._OPENER, "open", lambda request, timeout: Answer(b"x" * 10))
    assert dependabot.get("https://api.github.com/x", "t").body == b"x" * 10
    assert dependabot.get("https://api.github.com/x", "t", max_bytes=10).body == b"x" * 10
    with pytest.raises(dependabot.TooLong):
        dependabot.get("https://api.github.com/x", "t", max_bytes=9)


def test_a_download_that_fails_is_unavailable():
    logs = Logs({1: b"x"})

    def broken(url):
        raise repair.Unavailable("the log is longer than allowed")

    logs.fetch = broken
    checks, state = output(runs(("build", "failure")), logs)
    assert checks[0]["output"] is None and state == repair.UNAVAILABLE


def test_output_is_cleaned_of_escapes_controls_timestamps_and_tokens():
    raw = (
        "﻿2026-12-05T16:39:19.3437420Z \x1b[31mFAIL\x1b[0m\r\n"
        "2026-12-05T16:39:19.3437420Z \x1b]8;;https://x.invalid\x07link\x1b]8;;\x07 \x07bell\r"
        f"token {MACHINE} and {READ} ‮right-to-left​\n"
        "\tindented\x00\x7f\x9b\n"
    ).encode()
    checks, _ = output(runs(("build", "failure")), Logs({1: raw}))
    assert checks[0]["output"] == (
        "FAIL\nlink bell\ntoken [redacted] and [redacted] right-to-left\n\tindented\n"
    )


def test_a_log_ends_at_its_last_error_line():
    text = "a\n##[error]first\nb\n##[error]second\nPost job cleanup.\nmore\n"
    assert repair.excerpt(text, 1000) == "a\n##[error]first\nb\n##[error]second"


def test_a_long_log_keeps_its_end_and_says_what_was_cut():
    text = "".join(f"line {i}\n" for i in range(2000)) + "##[error]exit 1"
    kept = repair.excerpt(text, 500)
    assert len(kept) <= 500
    assert kept.startswith(f"[{len(text)} characters, the first ones cut]\nline ")
    assert kept.endswith("##[error]exit 1")
    # What is kept starts at a line's start.
    assert kept.splitlines()[1].startswith("line ")


def test_each_log_and_all_of_them_are_bounded(monkeypatch):
    monkeypatch.setattr(repair, "LOG_CHARS", 100)
    monkeypatch.setattr(repair, "LOGS_CHARS", 250)
    monkeypatch.setattr(repair, "MIN_OUTPUT", 40)
    found = runs(*[(f"check {i}", "failure") for i in range(5)])
    logs = Logs({i + 1: ("x\n" * 1000).encode() for i in range(5)})
    checks, state = output(found, logs)
    sizes = [len(c["output"]) if c["output"] is not None else None for c in checks]
    assert all(s is None or s <= 100 for s in sizes)
    assert sum(s or 0 for s in sizes) <= 250
    assert sizes[-1] is None and state == repair.PARTIAL
    assert len(logs.reads) == 3  # nothing is read once the room is spent
    for limit in (5, 38, 39, 100):
        assert len(repair.excerpt("x\n" * 1000, limit)) <= limit


def test_at_most_max_checks_and_long_names_are_cut(monkeypatch):
    monkeypatch.setattr(repair, "MAX_CHECKS", 2)
    found = runs(("n" * 300, "failure"), ("b", "failure"), ("c", "failure"))
    checks, _ = output(found, Logs({}))
    assert [c["name"] for c in checks] == ["n" * repair.NAME_CHARS + "[cut]", "b"]


def test_download_refuses_what_isnt_https():
    with pytest.raises(repair.Unavailable):
        repair.download("http://results.example.invalid/job")
    with pytest.raises(repair.Unavailable):
        repair.download("file:///etc/passwd")


def test_download_keeps_the_tail_and_refuses_a_log_too_long(monkeypatch):
    class Answer:
        status = 200

        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n):
            chunk, self.body = self.body[:n], self.body[n:]
            return chunk

    monkeypatch.setattr(repair, "LOG_WINDOW", 10)
    monkeypatch.setattr(repair, "CHUNK", 4)
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return Answer(b"0123456789abcdefghij")

    monkeypatch.setattr(repair._OPENER, "open", opener)
    assert repair.download(SIGNED) == b"abcdefghij"
    assert not seen[0].has_header("Authorization")
    monkeypatch.setattr(repair, "LOG_DOWNLOAD", 15)
    with pytest.raises(repair.Unavailable, match="longer than 15 bytes"):
        repair.download(SIGNED)


def test_download_is_bounded_in_total_time(monkeypatch):
    class Slow:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n):
            return b"x"  # a trickle that never ends

    now = [0.0]

    def clock():
        now[0] += 10
        return now[0]

    monkeypatch.setattr(repair.time, "monotonic", clock)
    monkeypatch.setattr(repair._OPENER, "open", lambda request, timeout: Slow())
    with pytest.raises(repair.Unavailable, match="took longer than 30 seconds"):
        repair.download(SIGNED)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def change(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "--quiet", "--initial-branch=main")
    (path / "Dockerfile").write_text("FROM python:3.12-alpine\n")
    git(path, "add", ".")
    git(path, "commit", "--quiet", "-m", "base")
    base = git(path, "rev-parse", "HEAD")
    (path / "Dockerfile").write_text("FROM python:3.15-alpine\n")
    (path / "big.txt").write_text("".join(f"line {i}\n" for i in range(5000)))
    (path / "bin.dat").write_bytes(b"\xff\x00\x1b[31m")
    git(path, "add", ".")
    git(path, "commit", "--quiet", "-m", "change")
    return path, base, git(path, "rev-parse", "HEAD")


def test_the_diff_is_the_delivered_change_against_the_base(change):
    path, base, head = change
    text = repair.diff(Path(path), base, head)
    assert "-FROM python:3.12-alpine\n+FROM python:3.15-alpine" in text
    assert "Binary files" in text and "\x1b" not in text


def test_the_diff_is_bounded_and_says_so(change, monkeypatch):
    path, base, head = change
    monkeypatch.setattr(repair, "DIFF_CHARS", 1000)
    text = repair.diff(Path(path), base, head)
    body, note = text.rsplit("[the diff has ", 1)
    assert len(body) <= 1000 and body.endswith("\n")
    assert note.endswith("characters; the rest is cut]\n")


def test_a_diff_git_cant_show_is_an_error(change):
    path, base, _ = change
    with pytest.raises(repair.SubjectError):
        repair.diff(Path(path), base, "0" * 40)


def test_a_broken_answer_is_unavailable():
    import http.client

    logs = Logs({})

    def cut(url, token, **kwargs):
        raise http.client.IncompleteRead(b"")

    logs.get = cut
    checks, state = output(runs(("build", "failure")), logs)
    assert checks[0]["output"] is None and state == repair.UNAVAILABLE
