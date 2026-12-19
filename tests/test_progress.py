"""A prepare run's progress (factory-visibility, design decision 4): a line per step on standard
error and in `progress.log`, every line made safe to show."""

import io
from datetime import UTC, datetime

from test_deliver import FakeGitHub
from test_prepare import CLAUDE_TOKEN, TOKEN, agent_bump, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier

from sdlc.progress import LINE_LENGTH, PROGRESS_LOG, Progress, goal, safe

SECRET = "ghp_a-token-value-for-tests"  # noqa: S105 - a fake


def at_noon():
    return datetime(2026, 12, 19, 12, 0, 5, tzinfo=UTC)


def test_a_tokens_value_is_redacted():
    assert safe(f"cloning https://x:{SECRET}@github.com", [SECRET, ""]) == (
        "cloning https://x:[redacted]@github.com"
    )


def test_an_escape_inside_a_token_doesnt_let_it_through():
    split = SECRET[:5] + "\x1b[0m" + SECRET[5:]
    assert safe(split, [SECRET]) == "[redacted]"
    # An escape right before a token doesn't take its first character with it.
    assert SECRET[1:] not in safe("\x1b[" + SECRET, [SECRET])


def test_escapes_and_control_and_format_characters_are_removed():
    text = (
        "a\x1b[2J\x1b[1;1Hb"  # clear the screen, move the cursor
        "\x1b]0;owned\x07c"  # retitle the terminal
        "\x9b31md"  # a C1 control (CSI)
        "\u202ee"  # a bidi override
        "\u200bf"  # a zero-width space
        "\r\ng\x00h\x7f\u2028i\ud800"  # line breaks, NUL, DEL, a line separator, a surrogate
    )
    assert safe(text, []) == "abc31mdefghi"
    assert safe("a\tb", []) == "a\tb"


def test_a_line_is_cut_at_its_length():
    cut = safe("x" * 1000, [])
    assert len(cut) == LINE_LENGTH and cut.endswith("[cut]")
    assert safe("x" * LINE_LENGTH, []) == "x" * LINE_LENGTH


def test_the_goal_names_the_move_or_counts_the_targets():
    go = {"dependency": "lifecycle:Go", "current": "1.25", "version": "1.27.5"}
    assert f"agent applying {goal([go])}" == "agent applying Go 1.25 to 1.27.5"
    targets = [
        go,
        {"dependency": "gomod:proxy/go.mod:golang.org/x/net", "current": "v1", "version": "v2"},
        {"dependency": "dockerfile:Dockerfile:alpine", "current": "3.20", "version": "3.22"},
    ]
    assert goal(targets) == ("3 targets: Go 1.25 to 1.27.5, golang.org/x/net v1 to v2 and 1 more")
    assert goal(targets[:2]) == "2 targets: Go 1.25 to 1.27.5, golang.org/x/net v1 to v2"


def test_the_file_gets_the_same_lines_as_standard_error(tmp_path):
    stream = io.StringIO()
    progress = Progress((SECRET,), tmp_path / PROGRESS_LOG, stream, at_noon)
    progress("pass 1")
    progress(f"applying x\x1b[31m{SECRET}", "unit\u202e")
    lines = ["12:00:05Z pass 1", "12:00:05Z unit: applying x[redacted]"]
    assert stream.getvalue() == (tmp_path / PROGRESS_LOG).read_text() == "\n".join(lines) + "\n"


def test_a_log_that_cant_be_written_leaves_the_terminal_its_progress(tmp_path):
    stream = io.StringIO()
    progress = Progress((), tmp_path / "missing" / PROGRESS_LOG, stream, at_noon)
    progress("one")
    progress("two")
    lines = stream.getvalue().splitlines()
    assert lines[0] == "12:00:05Z one" and lines[-1] == "12:00:05Z two"
    assert f"{PROGRESS_LOG} can't be written" in lines[1]


def test_the_default_reports_nothing(capsys):
    Progress()("pass 1")
    assert capsys.readouterr() == ("", "")


def steps(stream):
    return [line.split(" ", 1)[1] for line in stream.getvalue().splitlines()]


def test_a_routine_unit_gives_its_steps_in_order(repos, checked, verifier):
    repo, fork_path = repos
    stream = io.StringIO()
    progress = Progress((TOKEN, CLAUDE_TOKEN), None, stream, at_noon)
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, progress=progress)
    unit = "docker-minor-patch"
    assert steps(stream)[:9] == [
        "confirming the fork and its guard",
        f"{unit}: deciding from the branch",
        f"{unit}: applying python 3.12-alpine to 3.15-alpine",
        f"{unit}: checking",
        f"{unit}: verifying",
        f"{unit}: integrated",
        "pushing sdlc/base",
        "pushing sdlc/integration",
        "reading CI on the fork",
    ]
    assert steps(stream)[-1] == "reading the release PR and its CI on the subject"


def test_an_agent_unit_names_the_agents_goal(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    stream = io.StringIO()
    progress = Progress((TOKEN, CLAUDE_TOKEN), None, stream, at_noon)
    scan = scan_of(repo, breaking=True)
    run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan,
        verifier=verifier,
        runner=Fake(agent_bump),
        progress=progress,
    )
    unit = "docker-minor-patch"
    assert steps(stream)[1:6] == [
        f"{unit}: deciding from the branch",
        f"{unit}: agent applying python 3.12-alpine to 3.15-alpine",
        f"{unit}: checking",
        f"{unit}: verifying",
        f"{unit}: integrated",
    ]
