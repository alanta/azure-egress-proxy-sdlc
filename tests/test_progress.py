"""A prepare run's progress (factory-visibility, design decision 4): a line per step on standard
error and in `progress.log`, every line made safe to show."""

import io
from datetime import UTC, datetime

import pytest
from test_deliver import FakeGitHub
from test_prepare import CLAUDE_TOKEN, TOKEN, agent_bump, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import digest_pinned as digest_pinned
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


@pytest.mark.parametrize(
    "hidden",
    ["\x1b[0m", "\x1b]0;title\x07", "\x1bPdata\x1b\\", "\x1b(", "\u200b", "\u202e", "\n", "\x00"],
)
def test_a_token_with_escapes_or_invisible_characters_inside_is_redacted(hidden):
    assert safe(SECRET[:5] + hidden + SECRET[5:], [SECRET]) == "[redacted]"
    # The last character too, after an escape that would take it as its own.
    assert safe(SECRET[:-1] + hidden + SECRET[-1], [SECRET]) == "[redacted]"


def test_an_escape_next_to_a_token_leaves_the_marker_whole():
    assert safe("a\x1b[" + SECRET + "b", [SECRET]) == "a[redacted]b"
    assert safe("a\x1b" + SECRET, [SECRET]) == "a[redacted]"


def test_escapes_and_control_and_format_characters_are_removed():
    text = (
        "a\x1b[2J\x1b[1;1Hb"  # clear the screen, move the cursor
        "\x1b]0;owned\x07c"  # retitle the terminal
        "\x9b31md"  # a C1 control (CSI)
        "\u202ee"  # a bidi override
        "\u200bf"  # a zero-width space
        "\x1bPq#0;2;0;0;0\x1b\\g"  # a device control string
        "\r\nh\x00i\x7fj\u2028k\ud800\ue000l"  # line breaks, NUL, DEL, a line separator,
        # a lone surrogate, a private use character
    )
    # Control characters and line breaks become a space; the rest is removed.
    assert safe(text, []) == "abc 31mdefg  h i j kl"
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
    assert lines[1:] == ["12:00:05Z one", "12:00:05Z two"]
    assert lines[0].startswith(f"{PROGRESS_LOG} can't be written")


def test_a_name_with_a_control_character_is_shown_without_it():
    stream = io.StringIO()
    target = {"dependency": "npm:package.json:left\x1b[2Kpad\u202e", "current": "1", "version": "2"}
    Progress((), None, stream, at_noon)(f"applying {goal([target])}", "unit")
    assert stream.getvalue() == "12:00:05Z unit: applying leftpad 1 to 2\n"


def test_a_stream_that_cant_be_written_doesnt_stop_the_run(tmp_path):
    stream = io.StringIO()
    stream.close()
    progress = Progress((), tmp_path / PROGRESS_LOG, stream, at_noon)
    progress("one")
    progress("two")
    assert (tmp_path / PROGRESS_LOG).read_text() == "12:00:05Z one\n12:00:05Z two\n"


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


@pytest.mark.usefixtures("digest_pinned")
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
    dep = "dockerfile:Dockerfile:python"
    assert steps(stream)[1:8] == [
        f"{unit}: deciding from the branch",
        f"{unit}: applying python 3.12-alpine to 3.15-alpine",
        f"{unit}: the applier didn't make the change: no_applier_yet: {dep} is pinned by digest "
        "on its line",
        f"{unit}: agent applying python 3.12-alpine to 3.15-alpine",
        f"{unit}: checking",
        f"{unit}: verifying",
        f"{unit}: integrated",
    ]
