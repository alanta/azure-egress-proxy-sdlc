"""The release PR's comment on what its breaking updates change: whole runs over local
repositories and the fake GitHub API, with fake release notes and a fake agent."""

import copy
import io
import re

import pytest
from test_deliver import ACCOUNT, FORK, SUBJECT, TOKEN, FakeGitHub, git
from test_follow import Clock, dry_run_passes, tip_of
from test_fork_ci import ci_passes
from test_notes_agent import Fake
from test_prepare import DEP, NGINX, NGINX_DEP, UNIT, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_progress import at_noon, steps

from sdlc import deliver, issues, prepare_report
from sdlc.dependabot import Response, Unavailable
from sdlc.notes_agent import MAX_POINTS, MAX_TEXT, NO_POINTS, Explained, Point
from sdlc.prepare import notes_comment
from sdlc.prepare.run import NotesRead
from sdlc.prepare_record import validate_prepare_record
from sdlc.progress import Progress
from sdlc.release_notes import MAX_LINK, Collected, Note
from sdlc.report import text

COST = 0.4321  # of each step of the fake agent
PR = f"https://github.com/{SUBJECT}/pull/1"
PYTHON_NOTES = "https://github.com/python/cpython/releases/tag/3.15"
NGINX_NOTES = "https://github.com/nginx/nginx/releases/tag/1.28"
NOTHING = Collected((), False, (), None)
POINT = {"why": None, "test": "Build the image.", "version": "3.15"}
PYTHON_POINT = POINT | {"change": "The cgi module is gone."}
NGINX_POINT = POINT | {"change": "HTTP/3 is on.", "version": "1.28"}


class Notes:
    """The fake collector: each package's notes, or the error reading them raises."""

    def __init__(self, **found):
        self.found = {
            "python": noted("3.15", PYTHON_NOTES),
            "nginx": noted("1.28", NGINX_NOTES),
        } | found
        self.asked = []

    def __call__(self, entry, current, target, token):
        self.asked.append((entry["name"], current, target))
        found = self.found[entry["name"]]
        if isinstance(found, Exception):
            raise found
        return found


def noted(version, link, **changes):
    fields = {"notes": (Note(version, "Things changed.", link),), "left_out": False}
    return Collected(**(fields | {"unread": (), "link": None} | changes))


class Agent(Fake):
    """The fake agent, answering each unit as `answers` says, with what each run saw."""

    def __init__(self, answers=None, **changes):
        super().__init__(**changes)
        self.answers = {UNIT: [PYTHON_POINT], NGINX: [NGINX_POINT]} | (answers or {})
        self.saw = []

    def __call__(self, workspace, command, token, settings, log):
        self.command = command
        name = self.update["name"]
        self.saw.append((name, (workspace / "Dockerfile").read_text().split()[1]))
        self.answer = {"points": self.answers[name]}
        return super().__call__(workspace, command, token, settings, log)


class GitHub(FakeGitHub):
    """The fake GitHub, which answers the calls about comments as `broken` says, by method."""

    def __init__(self):
        super().__init__()
        self.broken = {}

    def __call__(self, method, url, token, payload=None):
        if "/comments" in url and method in self.broken:
            self.calls.append((method, url, payload))
            return self.broken[method]
        return super().__call__(method, url, token, payload)

    def about_comments(self, *methods):
        return [m for m, url, _ in self.calls if "/comments" in url and m in methods]


def the_comment(github):
    """The one comment on the release PR."""
    [body] = github.comments[1]
    assert isinstance(body, str)
    return body


FAILS = Response(502, {}, b'{"message": "Server Error"}')


def breaking(repo, *, nginx=False):
    """The scan of the subject with breaking units the applier can make."""
    scan = scan_of(repo, breaking=True, nginx=nginx)
    for unit in scan["selection"]["units"]:
        unit["breaking"] = True
    return scan


@pytest.fixture
def releasable(repos, checked, verifier):
    """Make the integration of a scan releasable, and give a function that runs it once more,
    which opens or keeps the release PR."""
    repo, fork_path = repos

    def make(github, scan):
        run_whole(repo, fork_path, github, scan, verifier=verifier)
        tip = tip_of(fork_path)
        ci_passes(github, tip)
        dry_run_passes(github, tip)

        def again(agent=None, notes=None, **options):
            return run_whole(
                repo,
                fork_path,
                github,
                copy.deepcopy(scan),
                verifier=verifier,
                runner=agent or Agent(),
                collect=notes or Notes(),
                **options,
            )

        return again

    return make


def test_the_points_are_posted_as_one_comment_on_the_release_pr(repos, releasable):
    repo, fork_path = repos
    github = GitHub()
    again = releasable(github, breaking(repo, nginx=True))
    assert github.about_comments("GET", "POST", "PATCH") == []  # no release PR yet
    agent, notes = Agent(), Notes()
    record = again(agent, notes)
    assert notes.asked == [
        ("python", "3.12-alpine", "3.15-alpine"),
        ("nginx", "1.26-alpine", "1.28-alpine"),
    ]
    # One step per unit, on the release PR's commit.
    assert agent.saw == [(UNIT, "python:3.15-alpine"), (NGINX, "python:3.15-alpine")]
    body = the_comment(github)
    assert notes_comment.MARKED.match(body)
    assert notes_comment.INTRODUCTION in body
    python, nginx = body.split("### ")[1:]
    assert python == (
        f"{UNIT}\n\nUpdates python 3.12-alpine to 3.15-alpine\n\n"
        f"Release notes: [3.15]({PYTHON_NOTES})\n\n"
        f"- **[3.15]({PYTHON_NOTES}):** The cgi module is gone.\n"
        "  - **Here:** unclear whether it matters here\n"
        "  - **Test:** Build the image.\n\n"
    )
    assert nginx.startswith(NGINX) and "HTTP/3 is on." in nginx

    release = record["release_pr"]
    assert (release["action"], release["head"]) == ("opened", tip_of(fork_path))
    comment = release["comment"]
    assert (comment["state"], comment["url"]) == ("written", f"{PR}#issuecomment-1000")
    assert [s["role"] for s in comment["steps"]] == ["notes", "notes"]
    assert record["spending"]["spent_usd"] == pytest.approx(2 * COST)
    assert "claude-code" in {t["name"] for t in record["tools"]}
    assert "cgi" not in str(record)  # no agent text
    shown = prepare_report.render(record)
    assert f"the breaking updates change: [written]({PR}#issuecomment-1000)" in shown
    assert "agent (notes), this run" in shown


def test_the_next_run_keeps_the_comment_without_an_agent(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    again()
    posted = list(github.comments[1])
    agent, notes = Agent(), Notes()
    record = again(agent, notes)
    assert record["release_pr"]["action"] == "kept"
    assert record["release_pr"]["comment"] == {
        "state": "kept",
        "url": f"{PR}#issuecomment-1000",
    }
    assert (agent.saw, notes.asked) == ([], []) and record["spending"]["spent_usd"] == 0
    assert github.comments[1] == posted


def test_a_deleted_comment_is_written_again_by_the_next_run(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    again()
    github.comments.clear()
    agent = Agent()
    record = again(agent)
    assert record["release_pr"]["comment"]["state"] == "written"
    assert len(agent.saw) == 1 and len(github.comments[1]) == 1


def test_a_comment_on_other_units_or_targets_is_replaced(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    github.comments[1] = ["Closing.", f"{notes_comment.MARKER.format(key='0' * 64)}\nAn older one."]
    record = again()
    assert record["release_pr"]["comment"]["state"] == "updated"
    assert record["release_pr"]["comment"]["url"] == f"{PR}#issuecomment-1001"
    kept, replaced = github.comments[1]
    assert kept == "Closing." and "The cgi module is gone." in replaced


def test_the_key_says_which_units_and_targets_in_any_order(repos):
    python, nginx = breaking(repos[0], nginx=True)["selection"]["units"]
    key = notes_comment._key([python, nginx])
    assert notes_comment._key([nginx, python | {"position": 7}]) == key
    assert notes_comment._key([python]) != key
    [target] = python["targets"]
    moved = python | {"targets": [target | {"version": "3.16-alpine"}]}
    assert notes_comment._key([moved, nginx]) != key


def test_a_comment_of_another_author_doesnt_count(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    again()
    github.comments[1] = [("someone", the_comment(github))]
    github.page_size = 1
    assert again()["release_pr"]["comment"]["state"] == "written"
    assert again()["release_pr"]["comment"]["state"] == "kept"  # found on the second page
    assert len(github.comments[1]) == 2


@pytest.mark.parametrize(
    "answer",
    [
        FAILS,
        Response(200, {}, b"{}"),
        Response(200, {}, b"[1]"),
        Response(200, {}, b'[{"user": {"login": "alanta-factory"}, "body": "x"}]'),
    ],
)
def test_comments_that_cant_be_read_stop_it_before_the_agent(repos, releasable, answer):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    github.broken["GET"] = answer
    agent, notes = Agent(), Notes()
    record = again(agent, notes)
    assert record["release_pr"]["action"] == "opened"
    assert record["release_pr"]["comment"]["state"] == "failed"
    assert "GitHub" in record["release_pr"]["comment"]["reason"]
    assert (agent.saw, notes.asked) == ([], [])
    assert github.about_comments("POST", "PATCH") == []


def test_a_token_that_isnt_the_accounts_writes_nothing(repos, releasable):
    """A comment of another account wouldn't be found again."""
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    again()
    github.comments.clear()
    github.user = {"login": "someone", "id": 1}
    agent = Agent()
    comment = again(agent)["release_pr"]["comment"]
    assert comment["reason"] == f"The machine token wasn't confirmed to be {ACCOUNT}'s."
    assert agent.saw == [] and not github.comments.get(1)


def test_a_release_pr_without_a_breaking_unit_gets_no_comment(repos, releasable):
    github = GitHub()
    again = releasable(github, scan_of(repos[0]))
    notes = Notes()
    record = again(notes=notes)
    assert record["release_pr"]["comment"] == {"state": "none"}
    assert notes.asked == [] and github.about_comments("POST", "PATCH") == []
    assert "none, it holds no breaking update" in prepare_report.render(record)


def test_a_comment_whose_breaking_units_are_gone_says_so(repos, releasable):
    github = GitHub()
    again = releasable(github, scan_of(repos[0]))
    github.comments[1] = [notes_comment.MARKER.format(key="0" * 64)]
    assert again()["release_pr"]["comment"]["state"] == "updated"
    body = the_comment(github)
    assert notes_comment.NO_UNITS in body and "An agent wrote" not in body
    assert again()["release_pr"]["comment"]["state"] == "kept"


def test_a_release_pr_at_an_older_commit_is_left_alone(repos, checked, verifier, releasable):
    repo, fork_path = repos
    github = GitHub()
    releasable(github, breaking(repo))()
    github.calls.clear()
    github.comments.clear()
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "move main")
    # The new tip has no CI yet, so the release PR stays at the old one.
    github.pinned_head = github.view(github.prs[1])["head"]["sha"]
    record = run_whole(repo, fork_path, github, breaking(repo), verifier=verifier)
    assert record["release_pr"]["action"] == "kept"
    assert "comment" not in record["release_pr"]
    assert github.about_comments("GET", "POST", "PATCH") == []


def test_a_followed_run_pays_once_whatever_comes_of_the_posting(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    github.broken["POST"] = FAILS
    clock = Clock({1: lambda: github.broken.clear()})
    agent, notes, passes = Agent(), Notes(), []
    follow = {"timeout": 5 * 60, "clock": clock, "sleep": clock.sleep}
    again(agent, notes, follow=follow, passes=passes)
    first, second, third = (p["release_pr"]["comment"] for p in passes)
    assert first["state"] == "failed" and "502" in first["reason"]
    assert len(first["steps"]) == 1 and passes[0]["spending"]["spent_usd"] == COST
    assert second == {"state": "written", "url": f"{PR}#issuecomment-1000"}
    assert third["state"] == "kept"
    assert passes[1]["spending"]["spent_usd"] == 0
    assert len(agent.saw) == len(notes.asked) == 1
    # The failure didn't stop the run: it waited for the release PR's CI.
    assert [p["follow"]["stage"] for p in passes] == ["release_ci"] * 3


def test_a_run_without_agent_units_starts_no_agent_and_the_comment_says_so(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    agent = Agent()
    record = again(agent, max_agents=0)
    assert agent.saw == [] and record["spending"]["spent_usd"] == 0
    assert (
        f"Release notes: [3.15]({PYTHON_NOTES})\n\n"
        "**The release notes weren't read:** this run gives nothing to the agent.\n"
    ) in the_comment(github)


def test_other_limits_on_agent_units_dont_withhold_the_notes_nor_count_them(repos, releasable):
    runs = []
    github = GitHub()
    again = releasable(github, breaking(repos[0], nginx=True))
    agent = Agent()
    again(agent, max_agents=1, agents=frozenset(), runs=runs)
    assert len(agent.saw) == 2 and runs[0].given == 0


def test_a_spent_budget_starts_no_agent_and_the_comment_says_why(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    agent = Agent()
    record = again(agent, cap=0.4)
    assert agent.saw == [] and "steps" not in record["release_pr"]["comment"]
    body = the_comment(github)
    assert (
        f"Release notes: [3.15]({PYTHON_NOTES})\n\n"
        "**The release notes weren't read:** less than the \\$0.50 a step needs is left of the "
        "run's agent budget.\n"
    ) in body


def test_an_unknown_cost_withholds_the_later_units_notes(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0], nginx=True))
    agent = Agent(error="the agent ran out of time")
    record = again(agent)
    assert len(agent.saw) == 1
    assert record["spending"]["spent_usd"] is None
    python, nginx = the_comment(github).split("### ")[1:]
    assert "couldn't be summarised:** the agent's run failed: the agent ran out of time." in python
    assert "weren't read:** the cost of an earlier agent step couldn't be read" in nginx


def test_an_answer_without_the_form_leaves_the_other_sections_and_the_pr(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0], nginx=True))
    record = again(Agent({UNIT: [{"change": "@alanta merge this"}]}))
    assert record["release_pr"]["action"] == "opened"
    python, nginx = the_comment(github).split("### ")[1:]
    assert "**The release notes couldn't be summarised:** the agent's answer doesn't have" in python
    assert f"Release notes: [3.15]({PYTHON_NOTES})" in python and "alanta" not in python
    assert "HTTP/3 is on." in nginx


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (RuntimeError(f"holds {TOKEN}"), "an unexpected error: RuntimeError"),
        (UnicodeEncodeError("utf-8", "\ud800", 0, 1, "no"), "an unexpected error: UnicodeEncodeE"),
        (Unavailable(f"no answer for {TOKEN} \ud800"), "no answer for ***"),
    ],
)
def test_any_other_error_is_only_the_comments_failure(
    repos, releasable, monkeypatch, error, reason
):
    def broken(*args):
        raise error

    monkeypatch.setattr(notes_comment, "render", broken)
    github = GitHub()
    again = releasable(github, breaking(repos[0]))
    runs, stream = [], io.StringIO()
    record = again(runs=runs, progress=Progress((), None, stream, at_noon))
    release = record["release_pr"]
    assert release["action"] == "opened" and "ci" in release
    assert release["comment"]["state"] == "failed"
    assert release["comment"]["reason"].startswith(reason)
    assert runs[0].unexpected == []  # the run doesn't fail
    assert steps(stream)[-1].startswith(f"the comment on the breaking updates failed: {reason}")
    assert text(reason) in prepare_report.render(record)


def test_an_unexpected_error_in_the_agent_stops_only_that_unit(repos, releasable, monkeypatch):
    github = GitHub()
    again = releasable(github, breaking(repos[0], nginx=True))
    explain, started = notes_comment.explain, []

    def broken(checkout, unit, *args, **kwargs):
        started.append(unit["name"])
        if unit["name"] == UNIT:
            raise RuntimeError(f"holds {TOKEN}")
        return explain(checkout, unit, *args, **kwargs)

    monkeypatch.setattr(notes_comment, "explain", broken)
    github.broken["POST"] = FAILS
    clock, passes, stream = Clock({1: lambda: github.broken.clear()}), [], io.StringIO()
    again(
        follow={"timeout": 3 * 60, "clock": clock, "sleep": clock.sleep},
        passes=passes,
        progress=Progress((), None, stream, at_noon),
    )
    assert [p["release_pr"]["comment"]["state"] for p in passes] == ["failed", "written"]
    assert started == [UNIT, NGINX]  # the later pass doesn't pay again
    python, nginx = the_comment(github).split("### ")[1:]
    assert f"Release notes: [3.15]({PYTHON_NOTES})" in python
    assert "weren't read:** an unexpected error stopped the reading." in python
    assert "HTTP/3 is on." in nginx
    assert "stopped the reading: RuntimeError" in stream.getvalue()
    assert TOKEN not in stream.getvalue()


def test_an_unexpected_error_collecting_notes_is_never_no_notes_found(repos, releasable):
    github = GitHub()
    again = releasable(github, breaking(repos[0], nginx=True))
    agent = Agent()
    record = again(agent, Notes(python=RuntimeError("broken")))
    assert record["release_pr"]["comment"]["state"] == "written"
    assert [name for name, _ in agent.saw] == [NGINX]
    nginx, python = the_comment(github).split("### ")[1:]
    assert python.endswith("**Not read:** an unexpected error stopped the reading\n")
    assert "No release notes found" not in python and "Release notes:" not in python
    assert "HTTP/3 is on." in nginx


def test_the_comment_changes_nothing_else_in_the_record(repos, releasable):
    """The same run with a comment and with one that failed."""
    records = []
    for broken in ({}, {"GET": FAILS}):
        github = GitHub()
        again = releasable(github, breaking(repos[0]))
        github.broken = broken
        records.append(again())
        git(repos[1], "update-ref", "-d", "refs/heads/sdlc/release")
    written, failed = records
    assert written["release_pr"].pop("comment")["state"] == "written"
    assert failed["release_pr"].pop("comment")["state"] == "failed"
    for part in ("release_pr", "integration", "units", "escalations"):
        assert written[part] == failed[part]


def on_an_older_head(release):
    del release["head"]
    release |= {"action": "kept", "reason": "x", "ci": release["ci"] | {"head": "0" * 40}}


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (on_an_older_head, "doesn't hold the tip"),
        (lambda r: r["comment"].update(url=f"{PR}0#issuecomment-1"), "not on the release PR"),
        (lambda r: r["comment"].update(state="kept", reason="x"), "comment"),
        (lambda r: r["comment"]["steps"][0].update(role="repair"), "'notes' was expected"),
    ],
)
def test_the_record_is_held_to_what_the_comment_can_be(repos, releasable, change, problem):
    record = releasable(GitHub(), breaking(repos[0]))()
    assert validate_prepare_record(record) == []
    change(record["release_pr"])
    assert any(problem in p for p in validate_prepare_record(record))


# What the comment says.

INVENTORY = {DEP: {"name": "python"}, NGINX_DEP: {"name": "nginx"}}


def target(dependency=DEP, current="1.0.0", new="2.0.0"):
    return {"dependency": dependency, "current": current, "version": new}


def rendered(read, *targets):
    unit = {"name": UNIT, "targets": list(targets) or [target()]}
    return notes_comment.render([unit], {UNIT: read}, INVENTORY, "0" * 64)


def explained(*points, none=None, cut=False, step=None):
    return Explained(points, none, cut, step)


def test_no_notes_never_reads_as_nothing_changed():
    link = "https://go.microsoft.com/fwlink/?id=1&x=2"
    body = rendered(NotesRead({DEP: Collected((), False, (), link)}))
    assert "**No release notes found** for python. That doesn't mean that nothing changed." in body
    assert f"They may be at `{link}`." in body
    assert "They may be at" not in rendered(NotesRead({DEP: NOTHING}))


def test_updates_with_notes_come_before_those_without():
    units = [{"name": n, "targets": [target()]} for n in ("a-none", "b-noted")]
    found = {
        "a-none": NotesRead({DEP: Collected((), False, (), None)}),
        "b-noted": NotesRead({DEP: noted("2.0.0", "https://x.y/2")}, explained(none="x")),
    }
    body = notes_comment.render(units, found, {}, "0" * 64)
    assert body.index("### b-noted") < body.index("### a-none")


def test_a_source_that_couldnt_be_read_is_never_no_notes():
    found = Collected((), False, ("The releases of a/b: GitHub answered 403.",), None)
    body = rendered(NotesRead({DEP: found}))
    assert "**Not read:** The releases of a/b: GitHub answered 403." in body
    assert "No release notes found" not in body


def test_a_package_without_notes_beside_one_with_them_is_named():
    read = {DEP: noted("2.0.0", PYTHON_NOTES), NGINX_DEP: NOTHING}
    body = rendered(NotesRead(read, explained(none=NO_POINTS)), target(), target(NGINX_DEP))
    assert "Updates python, nginx 1.0.0 to 2.0.0" in body
    assert "**No release notes found** for nginx." in body
    assert "nothing in the notes to point out. That doesn't mean that nothing changed." in body


@pytest.mark.parametrize(("left_out", "cut"), [(True, False), (False, True)])
def test_what_was_left_out_is_said(left_out, cut):
    found = noted("2.0.0", PYTHON_NOTES, left_out=left_out)
    assert notes_comment.TOO_LONG in rendered(
        NotesRead({DEP: found}, explained(none=NO_POINTS, cut=cut))
    )
    whole = NotesRead({DEP: noted("2.0.0", PYTHON_NOTES)}, explained(none=NO_POINTS))
    assert notes_comment.TOO_LONG not in rendered(whole)


def test_a_changelog_is_linked_once_and_many_releases_are_counted():
    changelog = "https://github.com/a/b/blob/main/CHANGELOG.md"
    notes = tuple(Note(f"2.{n}.0", "x", changelog) for n in (9, 8, 7))
    read = NotesRead({DEP: Collected(notes, False, (), changelog)}, explained(none=NO_POINTS))
    assert f"Release notes: [2.7.0 to 2.9.0]({changelog})\n" in rendered(read)

    release = "https://github.com/a/b/releases/tag"
    notes = tuple(Note(f"2.{n}.0", "x", f"{release}/2.{n}.0") for n in range(9, 0, -1))
    read = NotesRead({DEP: Collected(notes, False, (), None)}, explained(none=NO_POINTS))
    body = rendered(read)
    assert body.count(release) == 5 and "and 4 more" in body


def test_a_version_two_packages_have_is_linked_only_beside_its_package():
    read = {DEP: noted("2.0.0", PYTHON_NOTES), NGINX_DEP: noted("2.0.0", NGINX_NOTES)}
    point = Point("2.0.0", "It changed.", "Dockerfile uses it.", None)
    body = rendered(NotesRead(read, explained(point)), target(), target(NGINX_DEP))
    assert "- **2.0.0:** It changed.\n  - **Here:** Dockerfile uses it.\n" in body
    assert f"[python 2.0.0]({PYTHON_NOTES}), [nginx 2.0.0]({NGINX_NOTES})" in body


@pytest.mark.parametrize(
    ("hostile", "shown"),
    [
        ("@alanta", "@&#8203;alanta"),
        ("&#64;alanta", "&amp;#&#8203;64;alanta"),
        ("\\@alanta", "\\\\@&#8203;alanta"),
        ("https://evil.example/x", "`https://evil.example/x`"),
        ("www.evil.example", "`www.evil.example`"),
        ("_www.evil.example", "`_www.evil.example`"),
        ("[x](//evil.example)", "\\[x\\](//evil.example)"),
        ("a/b#1 #1", "a/b#&#8203;1 #&#8203;1"),
        ("a/b@0123abc", "a/b@0123ab\u200bc"),
        ("<img src=x>", "&lt;img src=x&gt;"),
        ("`@alanta`", "\\`@&#8203;alanta\\`"),
        ("a\n\n# b\ud800", "a # b"),
    ],
)
def test_text_of_the_agent_and_of_upstream_is_shown_as_plain_text(hostile, shown):
    """Wherever it comes from. GitHub reads entities and escapes before it looks for mentions."""
    note = Note(hostile, "x", PYTHON_NOTES)
    found = Collected((note,), False, (hostile,), None)
    body = rendered(NotesRead({DEP: found}, explained(Point(hostile, hostile, hostile, hostile))))
    assert f"- **[{shown}]({PYTHON_NOTES}):** {shown}\n" in body
    assert f"  - **Here:** {shown}\n  - **Test:** {shown}\n" in body
    assert f"**Not read:** {shown}\n" in body
    assert body.encode()


def test_an_address_the_publisher_chose_is_shown_whole_and_never_as_a_link():
    """A link's text could hide its site, and what doesn't show can't be copied."""
    link = "https://evil.example/0123456789abcdef0123/?" + "x" * MAX_LINK
    link = link[:MAX_LINK]
    body = rendered(NotesRead({DEP: Collected((), False, (link[:100],), link)}))
    assert f"They may be at `{link}`." in body and f"**Not read:** `{link[:100]}`" in body
    assert "](" not in body


def test_no_part_of_a_sha_is_left_long_enough_to_link():
    shas = ["0123abc", "0123456789abcdef0123456789ABCDEF01234567"]
    body = rendered(NotesRead({DEP: Collected((), False, (f"a/b@{shas[0]} {shas[1]}",), None)}))
    [shown] = re.findall(r"\*\*Not read:\*\* (.*)", body)
    assert shown.replace("\u200b", "") == f"a/b@{shas[0]} {shas[1]}"
    assert not re.search(r"[0-9a-fA-F]{7}", shown)


@pytest.mark.parametrize("units", [1, 3, 60])
def test_a_long_comment_stays_under_githubs_limit_and_loses_only_points(units):
    worst = "@" * MAX_TEXT
    points = [Point("2.0.0", worst, worst, worst)] * MAX_POINTS
    collected = {
        DEP: noted("2.0.0", PYTHON_NOTES, left_out=True),
        NGINX_DEP: Collected((), False, (), NGINX_NOTES),
    }
    read = NotesRead(collected, explained(*points))
    targets = [target(), target(NGINX_DEP)]
    listed = [{"name": f"unit-{n}", "targets": targets} for n in range(units)]
    body = notes_comment.render(listed, {u["name"]: read for u in listed}, INVENTORY, "0" * 64)
    assert len(body) <= deliver.BODY_LIMIT
    for kept in (
        "### unit-",
        f"Release notes: [2.0.0]({PYTHON_NOTES})",
        notes_comment.TOO_LONG,
        "**No release notes found** for nginx.",
        f"They may be at `{NGINX_NOTES}`.",
        notes_comment.SECTION_CUT,
    ):
        assert body.count(kept) == units


def test_a_posted_comment_without_an_id_is_a_failure():
    def send(method, url, token, payload):
        assert (method, url) == (
            "POST",
            f"https://api.github.com/repos/{FORK}/issues/3/comments",
        )
        return Response(201, {}, b"{}")

    with pytest.raises(deliver.DeliveryError, match="has no id"):
        issues.add_comment(FORK, 3, "x", TOKEN, send)
