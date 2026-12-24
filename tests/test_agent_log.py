"""The agent's stream (factory-visibility, design decision 5): its result line, its readable log
and its tool calls, from recorded streams and fake container commands."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_agent import answer
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import digest_pinned as digest_pinned
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_sandbox import TOKEN, started

from sdlc import agent, agent_log, sandbox
from sdlc.agent_log import AgentLog
from sdlc.sandbox import Result

STREAMS = Path(__file__).parent / "fixtures" / "agent-stream"
SESSION = "6c1f3a9e-0000-4000-8000-000000000001"


def recorded(name="apply.jsonl"):
    return (STREAMS / name).read_text().replace("SESSION", SESSION).splitlines()


def fed(lines, path=None, tokens=()):
    log = AgentLog(path, "logs/x-apply.log" if path else None)
    log.tokens = tokens
    with log:
        for line in lines:
            log("stdout", line)
    return log


def parsed(log, returncode=0):
    return agent.parse_result(Result(returncode, log.result, ""), SESSION)


def test_a_normal_stream_gives_the_same_result_as_the_json_output():
    lines = recorded()
    log = fed(lines)
    assert log.result == lines[-1]
    assert parsed(log) == agent.parse_result(Result(0, lines[-1], ""), SESSION)
    assert parsed(log) == ({"turns": 7, "cost_usd": 0.4321, "session_id": SESSION}, False)
    assert log.tool_calls == {"Bash": 1, "Edit": 1, "Read": 1}


def test_a_stream_without_a_result_isnt_a_json_result():
    log = fed(recorded()[:-1])
    assert log.result == ""
    assert parsed(log) == ({"error": agent.NOT_JSON}, False)


def test_a_result_followed_by_more_output_isnt_a_result():
    # The agent's text can imitate a result: only the stream's last line is read.
    log = fed([*recorded(), json.dumps({"type": "assistant", "message": {"content": []}})])
    assert parsed(log) == ({"error": agent.NOT_JSON}, False)
    # Blank lines after it don't count.
    assert fed([*recorded(), "", "  "]).result == recorded()[-1]


def test_a_skipped_line_is_never_the_result(tmp_path):
    log = AgentLog(tmp_path / "x.log")
    with log:
        for line in recorded():
            log("stdout", line)
        log("stdout", None)
    assert log.result == ""
    assert "[a line over 1 MiB was skipped]" in (tmp_path / "x.log").read_text()


@pytest.mark.parametrize("subtype", agent.AGENT_STOPS)
def test_the_agents_own_stops_are_still_read_as_failed_attempts(subtype):
    log = fed([*recorded()[:-1], answer(SESSION, subtype=subtype, is_error=True)])
    assert parsed(log, returncode=1) == ({"error": f"the agent stopped with {subtype}"}, True)


def test_each_event_renders_as_specified(tmp_path):
    fed(recorded(), tmp_path / "x.log")
    assert (tmp_path / "x.log").read_text().splitlines() == [
        "session started: model claude-sonnet-5-5",
        "thinking: 32 characters",
        "agent: I'll read the Dockerfile first.",
        "Then bump it.",
        "tool Read: /workspace/Dockerfile",
        "tool result:",
        "     1\tFROM python:3.12-alpine",
        "     2\tRUN true",
        "tool Edit: /workspace/Dockerfile",
        "tool result:",
        "The file /workspace/Dockerfile has been updated.",
        "tool Bash: docker build .",
        "tool result (error):",
        "docker: command not found",
        "[rate_limit_event]",
        "agent: Done.",
        "result: success, 7 turns, cost 0.4321 USD",
    ]


def test_standard_error_and_lines_that_arent_events_are_shown(tmp_path):
    log = AgentLog(tmp_path / "x.log")
    with log:
        log("stderr", "warning: something")
        log("stdout", "not json {")
        log("stdout", json.dumps({"type": "user", "message": "not a message"}))
    assert (tmp_path / "x.log").read_text().splitlines() == [
        "stderr: warning: something",
        "[not an event] not json {",
        "[user]",
    ]


def tool_use(name, given):
    content = [{"type": "tool_use", "id": "t", "name": name, "input": given}]
    return json.dumps({"type": "assistant", "message": {"content": content}})


def tool_result(content):
    return json.dumps(
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": content}]}}
    )


def test_a_token_in_a_tool_call_is_redacted(tmp_path):
    fed([tool_use("Bash", {"command": f"echo {TOKEN}"})], tmp_path / "x.log", (TOKEN,))
    assert (tmp_path / "x.log").read_text() == "tool Bash: echo [redacted]\n"


def test_an_escape_in_a_tool_result_is_removed(tmp_path):
    fed([tool_result("a\x1b]0;owned\x07b\x1b[2Jc\u202ed")], tmp_path / "x.log")
    assert (tmp_path / "x.log").read_text() == "tool result:\nabcd\n"


def test_a_long_result_shows_its_start_and_the_count_left_out(tmp_path):
    fed([tool_result("x" * (agent_log.RESULT_CHARS + 123))], tmp_path / "x.log")
    lines = (tmp_path / "x.log").read_text().splitlines()
    assert lines[-1] == "[123 more characters left out]"
    assert "".join(lines[1:-1]).replace("[cut]", "").count("x") <= agent_log.RESULT_CHARS


def test_a_long_input_is_cut_and_another_tool_shows_its_json(tmp_path):
    fed(
        [tool_use("Bash", {"command": "y" * 500}), tool_use("Grep", {"pattern": "a"})],
        tmp_path / "x.log",
    )
    lines = (tmp_path / "x.log").read_text().splitlines()
    assert lines[0] == "tool Bash: " + "y" * agent_log.INPUT_CHARS + " [cut]"
    assert lines[1] == 'tool Grep: {"pattern":"a"}'


def test_a_log_over_its_cap_ends_with_its_cut_line_and_the_stream_is_still_read(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_log, "LOG_BYTES", 300)
    log = fed([tool_result("z" * 250)] * 5 + recorded(), tmp_path / "x.log")
    text = (tmp_path / "x.log").read_text()
    assert text.endswith("[cut at 20 MB]\n") and len(text.encode()) <= 300 + 20
    assert parsed(log)[0]["turns"] == 7
    assert log.tool_calls == {"Bash": 1, "Edit": 1, "Read": 1}


@pytest.mark.parametrize("name", ["<b>Bash</b>", "x" * 65, "", None, 3, "a b", "mcp__x__y"])
def test_a_name_that_isnt_one_of_claude_codes_tools_counts_as_other(name):
    log = fed([tool_use(name, {})])
    assert log.tool_calls == {"other": 1}


def test_a_token_behind_a_json_escape_never_reaches_the_record_or_the_log(tmp_path):
    # The sandbox redacts the raw line; a JSON escape gets a token's value past that.
    escaped = "\\u" + format(ord(TOKEN[0]), "04x") + TOKEN[1:]
    line = tool_use("NAME", {"command": "CMD"}).replace("NAME", escaped).replace("CMD", escaped)
    assert TOKEN not in line
    log = fed([line], tmp_path / "x.log", (TOKEN,))
    assert log.recorded() == {"log": "logs/x-apply.log", "tool_calls": {"other": 1}}
    assert (tmp_path / "x.log").read_text() == 'tool other: {"command":"[redacted]"}\n'


def test_a_result_line_ending_in_crlf_is_the_result():
    lines = recorded()
    assert parsed(fed([*lines[:-1], lines[-1] + "\r"]))[0]["turns"] == 7


def test_a_sink_that_fails_doesnt_stop_the_draining_and_gives_no_result(monkeypatch):
    seen = []

    def failing(stream, line):
        seen.append(line)
        raise RuntimeError("a bug")

    script = "for i in $(seq 1 20000); do echo line-$i; done"
    code, out, _ = sandbox._bounded_run(["sh", "-c", script], dict(os.environ), 30, failing)
    assert code == 0 and out.endswith("line-20000\n") and seen == ["line-1"]
    log = AgentLog()
    monkeypatch.setattr(agent_log, "_rendered", lambda *args: 1 / 0)
    with log:
        for line in recorded():
            log("stdout", line)
    assert log.result == ""


def test_a_log_that_cant_be_opened_isnt_named(tmp_path):
    (tmp_path / "logs").write_text("a file where the logs should go")
    log = AgentLog.in_run(tmp_path, "unit", "apply")
    with log:
        for line in recorded():
            log("stdout", line)
    assert log.recorded() == {"tool_calls": {"Bash": 1, "Edit": 1, "Read": 1}}
    assert parsed(log)[0]["turns"] == 7


def test_a_logs_name_comes_from_the_unit_and_role_and_never_leaves_its_directory(tmp_path):
    first = AgentLog.in_run(tmp_path, "lifecycle-go-1.25", "apply")
    assert first.relative == "logs/lifecycle-go-1.25-apply.log"
    with first:
        pass
    again = AgentLog.in_run(tmp_path, "lifecycle-go-1.25", "apply")
    assert again.relative == "logs/lifecycle-go-1.25-apply-2.log"
    for unit in ("../../etc/passwd", ".hidden", "a/b", "a..b"):
        named = AgentLog.in_run(tmp_path, unit, "repair")
        assert named.path is not None and named.relative is not None
        assert named.path.parent == tmp_path / "logs"
        assert named.relative.startswith("logs/") and "/" not in named.relative[5:]
        assert len(named.relative) == len("logs/") + 12 + len("-repair.log")


def test_nothing_outside_the_run_directory_is_written(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    log = AgentLog.in_run(run_dir, "unit", "apply")
    with log:
        for line in recorded():
            log("stdout", line)
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == [
        Path("run"),
        Path("run/logs"),
        Path("run/logs/unit-apply.log"),
    ]
    assert log.recorded() == {
        "log": "logs/unit-apply.log",
        "tool_calls": {"Bash": 1, "Edit": 1, "Read": 1},
    }


def test_the_container_hands_each_line_to_the_sink_and_skips_an_oversized_one():
    seen = []
    script = (
        "echo first; "
        f"head -c {sandbox.LINE_BYTES + 10} /dev/zero | tr '\\0' a; echo; "
        "echo after; echo oops >&2; printf last"
    )
    code, out, _ = sandbox._bounded_run(
        ["sh", "-c", script], dict(os.environ), 30, lambda s, line: seen.append((s, line))
    )
    assert code == 0
    assert [x for x in seen if x[0] == "stdout"] == [
        ("stdout", "first"),
        ("stdout", None),
        ("stdout", "after"),
        ("stdout", "last"),
    ]
    assert ("stderr", "oops") in seen
    assert out.endswith("after\nlast")


def test_the_sandbox_gives_the_sink_redacted_lines(monkeypatch, tmp_path):
    seen = []
    box = started(monkeypatch, [], stdout=f"one {TOKEN}\ntwo", stderr=f"err {TOKEN}")
    box.run(tmp_path, ["claude"], token=TOKEN, sink=lambda s, line: seen.append((s, line)))
    assert seen == [("stdout", "one [redacted]"), ("stdout", "two"), ("stderr", "err [redacted]")]


def test_a_run_out_of_time_still_removes_its_container_with_a_sink(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls)

    def timed_out(argv, env, timeout, sink=None):
        assert sink is not None, "the run gives its sink"
        sink("stdout", "partial")
        return None, "", ""

    monkeypatch.setattr(sandbox, "_bounded_run", timed_out)
    removed = []

    def recorded_run(argv, **kwargs):
        removed.append(argv[1])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sandbox.subprocess, "run", recorded_run)
    log = AgentLog()
    with pytest.raises(sandbox.SandboxError, match="ran out of time"):
        box.run(tmp_path, ["claude"], token=TOKEN, timeout=5, sink=log)
    assert removed == ["rm"]
    assert not [c for c in box._created if c[0] == "container"]


def test_the_runner_reads_the_result_from_the_stream(monkeypatch, tmp_path):
    lines = recorded()

    class Box:
        agent = sandbox.Image("localhost/sdlc-agent:abc", "1" * 64)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def run(self, workspace, command, *, sink, **kwargs):
            for line in lines:
                sink("stdout", line)
            return Result(0, "\n".join(lines), "")

        def refused_when_stopped(self):
            return []

    monkeypatch.setattr(agent.sandbox, "Sandbox", Box)
    log = AgentLog(tmp_path / "x.log")
    with log:
        ran = agent.run_in_sandbox(tmp_path, ["claude"], "t", {}, log)
    assert ran.result == Result(0, lines[-1], "")
    assert (tmp_path / "x.log").read_text().endswith("result: success, 7 turns, cost 0.4321 USD\n")


def test_the_command_asks_for_the_stream():
    command = agent.command("text", SESSION)
    at = command.index("--output-format")
    assert command[at + 1 : at + 3] == ["stream-json", "--verbose"]


@pytest.mark.usefixtures("digest_pinned")
def test_an_agent_step_records_its_log_and_tool_calls_but_its_commit_doesnt(
    repos, checked, verifier, tmp_path
):
    import io

    from test_agent import Fake
    from test_deliver import FakeGitHub, git
    from test_prepare import agent_bump, on_fork, run_whole, scan_of
    from test_progress import at_noon, steps

    from sdlc.progress import Progress

    repo, fork_path = repos
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    stream = io.StringIO()
    fake = Fake(agent_bump, stream=recorded()[:-1])
    record = run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, breaking=True),
        verifier=verifier,
        runner=fake,
        progress=Progress((), None, stream, at_noon),
        directory=run_dir,
    )
    [unit] = record["units"]
    [step] = unit["steps"]
    assert step["log"] == "logs/docker-minor-patch-apply.log"
    assert step["tool_calls"] == {"Bash": 1, "Edit": 1, "Read": 1}
    assert (run_dir / step["log"]).read_text().startswith("session started: model ")
    assert "docker-minor-patch: agent applying python 3.12-alpine to 3.15-alpine; log " + (
        "logs/docker-minor-patch-apply.log"
    ) in steps(stream)
    message = git(fork_path, "log", "-1", "--format=%B", on_fork(fork_path, "sdlc/integration"))
    assert "tool_calls" not in message and '"log"' not in message
