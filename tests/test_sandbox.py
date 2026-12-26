import json
import os
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest

from sdlc import native, sandbox
from sdlc.sandbox import (
    TOKEN_ENV,
    Image,
    Result,
    Sandbox,
    SandboxError,
    build_dir,
    build_hash,
    redact,
    refused_hosts,
    regular_files,
    run_args,
    runtime_env,
    workspace,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "azure-egress-proxy" / "checkout" / "064aa09"
TOKEN = "sk-ant-oat01-not-a-real-token"  # noqa: S105 - a stand-in
MODEL = "claude-haiku-4-5-20251001"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def repository(tmp_path):
    """A git repository of the fixture copy of the subject, with a remote."""
    path = tmp_path / "subject"
    shutil.copytree(FIXTURE, path)
    git(path, "init", "-q", "-b", "main")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "fixture")
    git(path, "remote", "add", "origin", "https://github.com/alanta/azure-egress-proxy.git")
    return path


def args(podman=True, **overrides):
    values = {
        "image": "0" * 64,
        "name": "sdlc-agent-test-1",
        "network": "sdlc-sandbox-test",
        "proxy_url": "http://10.0.0.2:8888",
        "workspace": Path("/work-on-host/ws"),
        "hosts": Path("/sandbox-hosts/hosts"),
        "command": ["claude", "-p", "say ok"],
        "uid": 1000,
        "gid": 1000,
    }
    values.update(overrides)
    return run_args("podman" if podman else "docker", podman, **values)


def options(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


# The command line and the environment


@pytest.mark.parametrize("podman", [True, False])
def test_the_token_goes_by_name_only(podman):
    argv = args(podman)
    assert TOKEN not in " ".join(argv)
    assert TOKEN_ENV in options(argv, "--env")
    assert not [e for e in options(argv, "--env") if e.startswith(f"{TOKEN_ENV}=")]
    assert not [e for e in options(argv, "--env") if "ANTHROPIC" in e or "GITHUB" in e]


@pytest.mark.parametrize("podman", [True, False])
def test_a_verification_gets_no_credential_and_the_settings_by_value(podman):
    argv = args(podman, token=False, settings={"GOTOOLCHAIN": "go1.27.5"})
    envs = options(argv, "--env")
    assert TOKEN_ENV not in envs
    assert not [e for e in envs if e.startswith(TOKEN_ENV)]
    assert "GOTOOLCHAIN=go1.27.5" in envs
    # The settings come before the image and the command.
    assert argv.index("GOTOOLCHAIN=go1.27.5") < argv.index("0" * 64)


@pytest.mark.parametrize(
    "settings",
    [
        {TOKEN_ENV: "x"},
        {"HTTPS_PROXY": "http://elsewhere"},
        {"NO_PROXY": "*"},
        {"GOTOOLCHAIN": "go1.27.5 --privileged"},
        {"GOTOOLCHAIN": "auto"},
        {"GOTOOLCHAIN": "path"},
        {"GOTOOLCHAIN": "go1.27.5+auto"},
        {"GOTOOLCHAIN": "local+path"},
        {"GOTOOLCHAIN": "go1.27.5-custom"},
        {"GITHUB_TOKEN": "ghp_abc"},
        {"GOPROXY": "direct"},
        {"GOFLAGS": "-insecure"},
        {"PATH": "x"},
        {"GOTOOLCHAIN": "$(id)"},
        {"GOTOOLCHAIN": ""},
        {"gotoolchain": "local"},
        {"GO TOOLCHAIN": "local"},
    ],
)
def test_a_setting_that_isnt_plain_is_refused(settings):
    with pytest.raises(SandboxError, match="not a setting"):
        args(settings=settings)


def test_a_runtime_without_a_token_has_none(monkeypatch):
    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "ghp_secret")
    env = runtime_env(dict(os.environ), None)
    assert TOKEN_ENV not in env
    assert "SDLC_GITHUB_TOKEN" not in env


@pytest.mark.parametrize("podman", [True, False])
def test_the_container_is_locked_down(podman):
    argv = args(podman)
    assert options(argv, "--network") == ["sdlc-sandbox-test"]
    assert options(argv, "--dns") == ["127.0.0.1"]
    assert options(argv, "--cap-drop") == ["ALL"]
    assert options(argv, "--security-opt") == ["no-new-privileges"]
    assert "--read-only" in argv
    assert options(argv, "--user") == ["1000:1000"]
    # The workspace and the fixed hosts file are the only host paths mounted; the home
    # directory is a fresh volume.
    assert options(argv, "--volume") == [
        "/work-on-host/ws:/work:Z",
        "/sandbox-hosts/hosts:/etc/hosts:ro,Z",
    ]
    assert options(argv, "--mount") == ["type=volume,destination=/home/agent"]
    assert not [a for a in argv if "docker.sock" in a or a.startswith("--privileged")]
    # The image and the command come last.
    assert argv[-4:] == ["0" * 64, "claude", "-p", "say ok"]


def test_podman_passes_nothing_of_the_host_on():
    argv = args(podman=True)
    assert {"--userns=keep-id", "--env-host=false", "--http-proxy=false"} <= set(argv)
    assert "--no-hosts" in argv
    # Docker has neither option; the mounted hosts file replaces its own /etc/hosts.
    assert not {"--userns=keep-id", "--no-hosts"} & set(args(podman=False))


def test_the_proxy_is_set_for_every_tool():
    env = dict(e.split("=", 1) for e in options(args(), "--env") if "=" in e)
    for scheme in ("HTTPS", "HTTP", "ALL", "FTP"):
        assert env[f"{scheme}_PROXY"] == env[f"{scheme.lower()}_proxy"] == "http://10.0.0.2:8888"
    assert env["NO_PROXY"] == env["no_proxy"] == "localhost,127.0.0.1,::1"


def test_the_runtime_gets_no_credential_but_the_token():
    environ = {
        "PATH": "/usr/bin",
        "HOME": "/home/me",
        "XDG_RUNTIME_DIR": "/run/user/1000",
        "SDLC_CONTAINER_RUNTIME": "podman",
        "SDLC_GITHUB_TOKEN": "a",
        "SDLC_MACHINE_TOKEN": "b",
        "SDLC_CLAUDE_TOKEN": "c",
        "GITHUB_TOKEN": "d",
        "GH_TOKEN": "e",
        "ANTHROPIC_API_KEY": "f",
        "ANTHROPIC_BASE_URL": "g",
        "CLAUDE_CODE_USE_BEDROCK": "h",
        "AWS_SECRET_ACCESS_KEY": "i",
        "CLAUDE_CODE_OAUTH_TOKEN": "stale",
    }
    env = runtime_env(environ, TOKEN)
    assert env == {
        "PATH": "/usr/bin",
        "HOME": "/home/me",
        "XDG_RUNTIME_DIR": "/run/user/1000",
        "SDLC_CONTAINER_RUNTIME": "podman",
        TOKEN_ENV: TOKEN,
    }


def logs_through_run(runtime, container, limit):
    """The proxy's log read through subprocess.run, as a test replaces it: read whole."""
    result = sandbox.subprocess.run([runtime, "logs", container])
    return result.returncode, result.stdout, result.stderr, True


def started(monkeypatch, calls, stdout="out", stderr="", state=None, returncode=0):
    """A Sandbox that believes it is started, with the runtime's commands recorded: a run's,
    and every other but the inspection and removal of a run's container."""
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))

    if state is None:
        state = f"2026-12-14T10:00:00Z|{returncode}|"

    def fake_run(argv, **kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(argv, 0, state, "")
        if argv[1] != "rm":
            calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout, stderr)

    def fake_bounded(argv, env, timeout, sink=None):
        calls.append((argv, {"env": env, "timeout": timeout}))
        if sink is not None:
            for stream, text in (("stdout", stdout), ("stderr", stderr)):
                for line in text.splitlines():
                    sink(stream, line)
        return returncode, stdout, stderr

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    monkeypatch.setattr(sandbox, "_bounded_run", fake_bounded)
    monkeypatch.setattr(sandbox, "_read_logs", logs_through_run)
    box = Sandbox()
    box.agent = Image("localhost/sdlc-agent:abc", "1" * 64)
    box.proxy_url = "http://10.0.0.2:8888"
    box._hosts_dir = Path("/sandbox-hosts")
    return box


def test_a_run_puts_the_token_in_the_environment_only(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls)
    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api-secret")
    result = box.run(tmp_path, ["claude", "--version"], token=TOKEN)
    assert result == Result(0, "out", "")
    [(argv, kwargs)] = calls
    assert TOKEN not in " ".join(argv)
    assert kwargs["env"][TOKEN_ENV] == TOKEN
    assert "SDLC_GITHUB_TOKEN" not in kwargs["env"]
    assert "ANTHROPIC_API_KEY" not in kwargs["env"]
    assert argv[argv.index("--network") + 1] == box.internal
    assert "1" * 64 in argv


def test_the_tools_name_python3_in_the_agent_image(monkeypatch):
    box = started(monkeypatch, [])
    box.proxy = Image("localhost/sdlc-proxy:abc", "2" * 64)
    tools = {t["name"]: t for t in box.tools()}
    assert tools["python3"] == {
        "name": "python3",
        "version": sandbox.PYTHON3_VERSION,
        "image": f"localhost/sdlc-agent:abc@sha256:{'1' * 64}",
    }
    assert tools["go"]["image"] == tools["python3"]["image"]


@pytest.mark.parametrize("value", ["local", "go1.27.5", "go1.28rc1", "go1.28.0"])
def test_gotoolchain_takes_local_or_one_release(value):
    assert f"GOTOOLCHAIN={value}" in options(args(settings={"GOTOOLCHAIN": value}), "--env")


def test_withheld_values_are_redacted_without_reaching_a_container(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls, stdout=f"build: {TOKEN}", stderr=TOKEN)
    box.withhold([TOKEN, " "])
    result = box.run(tmp_path, ["go", "build"], token=None)
    assert result == Result(0, "build: [redacted]", "[redacted]")
    [(argv, kwargs)] = calls
    assert TOKEN not in " ".join(argv)
    assert TOKEN not in kwargs["env"].values()


def test_a_verification_run_holds_no_token(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls)
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    result = box.run(tmp_path, ["go", "version"], token=None, settings={"GOTOOLCHAIN": "local"})
    assert result == Result(0, "out", "")
    [(argv, kwargs)] = calls
    assert TOKEN_ENV not in kwargs["env"]
    assert TOKEN_ENV not in argv
    assert "GOTOOLCHAIN=local" in argv


def test_a_run_needs_a_token_and_a_started_sandbox(monkeypatch, tmp_path):
    box = started(monkeypatch, [])
    with pytest.raises(SandboxError, match="no Claude token"):
        box.run(tmp_path, ["true"], token=" ")  # noqa: S106 - an empty token
    box.proxy_url = ""
    with pytest.raises(SandboxError, match="isn't started"):
        box.run(tmp_path, ["true"], token=TOKEN)


def test_a_run_out_of_time_removes_its_container(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls)
    monkeypatch.setattr(
        sandbox, "_bounded_run", lambda argv, env, timeout, sink=None: (None, TOKEN, TOKEN)
    )

    def recorded(argv, **kwargs):
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sandbox.subprocess, "run", recorded)
    with pytest.raises(SandboxError, match="ran out of time") as raised:
        box.run(tmp_path, ["sleep", "60"], token=TOKEN, timeout=5)
    assert not isinstance(raised.value, sandbox.Lingering)
    # The timeout's output isn't kept, so the error doesn't lead to it.
    assert TOKEN not in str(raised.value)
    [removal] = calls
    assert removal[:3] == ["rm", "--force", "--volumes"]
    assert not [c for c in box._created if c[0] == "container"]


def test_a_container_that_outlives_its_time_is_lingering(monkeypatch, tmp_path):
    box = started(monkeypatch, [])
    monkeypatch.setattr(
        sandbox, "_bounded_run", lambda argv, env, timeout, sink=None: (None, "", "")
    )
    monkeypatch.setattr(
        sandbox.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, "", "device busy"),
    )
    with pytest.raises(sandbox.Lingering, match="couldn't be removed"):
        box.run(tmp_path, ["sleep", "60"], token=None, timeout=5)
    # Leaving the sandbox tries again.
    assert [c for c in box._created if c[0] == "container"]


def test_a_container_that_never_started_couldnt_run(monkeypatch, tmp_path):
    box = started(
        monkeypatch,
        [],
        stderr="Error: no such image",
        returncode=125,
        state="0001-01-01T00:00:00Z|0|",
    )
    with pytest.raises(SandboxError, match="couldn't run: Error: no such image"):
        box.run(tmp_path, ["true"], token=None)


def test_a_runtime_error_state_couldnt_run(monkeypatch, tmp_path):
    box = started(monkeypatch, [], state="2026-12-14T10:00:00Z|0|OCI runtime error")
    with pytest.raises(SandboxError, match="couldn't run"):
        box.run(tmp_path, ["true"], token=None)


def test_a_runtime_that_failed_after_the_start_is_no_result(monkeypatch, tmp_path):
    """Docker exits 125 when waiting for a container that started fails: not the command's."""
    box = started(monkeypatch, [], returncode=125, state="2026-12-14T10:00:00Z|0|")
    with pytest.raises(SandboxError, match="the runtime exited 125, but the container's command"):
        box.run(tmp_path, ["make"], token=None)


def test_a_container_that_cant_be_inspected_or_removed_is_lingering(monkeypatch, tmp_path):
    box = started(monkeypatch, [])

    def failing(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, "", "Error: the client crashed")

    monkeypatch.setattr(sandbox.subprocess, "run", failing)
    with pytest.raises(sandbox.Lingering):
        box.run(tmp_path, ["make"], token=None)
    assert [c for c in box._created if c[0] == "container"]


def test_a_command_that_prints_a_runtime_error_still_ran(monkeypatch, tmp_path):
    """Only the container's state says it didn't run: a build can print anything."""
    box = started(monkeypatch, [], stderr="Error: the runtime failed", returncode=125)
    assert box.run(tmp_path, ["make"], token=None) == Result(
        125, "out", "Error: the runtime failed"
    )


def test_a_commands_output_is_kept_to_its_end(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "OUTPUT_BYTES", 1000)
    script = "i=0; while [ $i -lt 5000 ]; do echo line$i; i=$((i+1)); done; echo last >&2"
    code, out, err = sandbox._bounded_run(["sh", "-c", script], dict(os.environ), 30)
    assert code == 0
    assert len(out) <= 1000 and out.endswith("line4999\n")
    assert err == "last\n"


def test_a_command_out_of_time_has_no_code(tmp_path):
    assert sandbox._bounded_run(["sleep", "30"], dict(os.environ), 0.5)[0] is None


def test_a_failed_start_takes_down_what_it_started(monkeypatch):
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))
    monkeypatch.setattr(sandbox, "ensure_image", lambda runtime, name: Image(name, "2" * 64))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv[1:])
        failed = argv[1:3] == ["network", "connect"]
        return subprocess.CompletedProcess(argv, 1 if failed else 0, "", "Error: refused")

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    box = Sandbox()
    hosts = []
    monkeypatch.setattr(box, "_wait_for_proxy", lambda: hosts.append(box.hosts))
    with pytest.raises(SandboxError, match="refused"), box:
        pass
    assert calls[-3:] == [
        ["rm", "--force", "--volumes", box.proxy_name],
        ["network", "rm", box.egress],
        ["network", "rm", box.internal],
    ]
    assert box._hosts_dir is None


def test_the_hosts_file_names_only_localhost_and_goes_with_the_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))
    monkeypatch.setattr(sandbox, "ensure_image", lambda runtime, name: Image(name, "2" * 64))
    monkeypatch.setattr(
        sandbox.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "10.0.0.2\n", ""),
    )
    monkeypatch.setattr(Sandbox, "_wait_for_proxy", lambda self: None)
    with Sandbox() as box:
        hosts = box.hosts
        assert hosts.read_text() == "127.0.0.1 localhost\n::1 localhost\n"
        assert stat.S_IMODE(hosts.stat().st_mode) == 0o644
    assert not hosts.parent.exists()
    with pytest.raises(SandboxError, match="isn't started"):
        _ = box.hosts


# What the agent controls: its output, the proxy's log and the workspace


def test_redact_replaces_every_value():
    text = f"a {TOKEN} b {TOKEN}x {TOKEN[:10]}"
    assert redact(text, {TOKEN, "", TOKEN[:10]}) == "a [redacted] b [redacted]x [redacted]"
    assert redact("nothing", set()) == "nothing"


def refusal(target):
    return f'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "{target}"\n'


def request(line):
    return f"CONNECT   Dec 05 10:00:00.000 [7]: Request (file descriptor 4): {line}\n"


def test_refused_reports_host_names_only():
    hostname_token = "sk-ant-oat01-abc"  # noqa: S105 - a stand-in that is a valid host name
    log = "".join(
        refusal(target)
        for target in (
            "example.com:443",
            f"{TOKEN}_x:443",  # not a host name
            f"{hostname_token}:443",
            f"x.{hostname_token}.evil.test:443",
            "http://api.nuget.org/v3/index.json?key=secret",
            "http://example.com:8080/",
            "http://user:pass@example.com/",
            "example.com:443",
            "bad host:443",
            "example.com:99999",
            "-leading.example:443",
            "a" * 300 + ":443",
            "",
        )
    )
    assert refused_hosts(log, {TOKEN, hostname_token}) == [
        "example.com:443",
        "[not a host name]",
        "[redacted]:443",
        "x.[redacted].evil.test:443",
        "api.nuget.org:80",
        "example.com:8080",
    ]


@pytest.mark.parametrize(
    "target",
    [
        "[::1]:443",
        "http://[::1]/x",
        ":443",
        'evil.test"x:443',  # a quote in the target: not cut short at it
        "a\ufffdb.example:443",  # a byte that wasn't UTF-8, decoded
        "bad host:443",
        "",
    ],
)
def test_a_target_that_isnt_a_host_name_is_reported_as_unknown(target):
    assert refused_hosts(refusal(target), set()) == ["[not a host name]"]


def test_a_refusal_cut_short_is_reported_as_unknown():
    # tinyproxy cuts a log line at about 800 bytes, so the closing quote is gone.
    line = 'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "'
    log = line + "x" * 763 + "\n" + line + "example.com:44\n"
    assert refused_hosts(log, set()) == ["[not a host name]"]


def test_a_connect_refused_for_its_port_is_reported_without_a_host():
    log = (
        request("CONNECT example.com:22 HTTP/1.1")
        + "INFO      Dec 05 10:00:00.000 [7]: Refused CONNECT method on port 22\n"
        + "INFO      Dec 05 10:00:00.000 [7]: Refused CONNECT method on port 99999\n"
        + refusal("example.com:443")
    )
    assert refused_hosts(log, set()) == [
        "[unknown host]:22",
        "[not a host name]",
        "example.com:443",
    ]


def test_a_request_line_cant_pose_as_a_refusal():
    log = request('GET / HTTP/1.1 Proxying refused on filtered url "fake.example:443"')
    log += request("GET / HTTP/1.1 Refused CONNECT method on port 22")
    assert refused_hosts(log, set()) == []


def test_a_run_redacts_the_token_in_its_output(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls, stdout=f"key={TOKEN}\n", stderr=f"{TOKEN} again")
    result = box.run(tmp_path, ["env"], token=TOKEN)
    assert result == Result(0, "key=[redacted]\n", "[redacted] again")


def test_the_proxy_log_and_refusals_are_redacted(monkeypatch, tmp_path):
    hostname_token = "sk-ant-oat01-abc"  # noqa: S105 - a stand-in that is a valid host name
    calls = []
    box = started(monkeypatch, calls, stdout=refusal(f"{hostname_token}:443"))
    box.run(tmp_path, ["true"], token=f" {hostname_token}\n")
    assert hostname_token not in box.proxy_log()
    assert box.refused() == ["[redacted]:443"]


def test_refusals_are_read_once_the_proxy_has_stopped(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls, stdout=refusal(f"{TOKEN}.example:443"))
    box.run(tmp_path, ["true"], token=TOKEN)
    assert box.refused_when_stopped() == ["[redacted].example:443"]
    commands = [argv[1:3] for argv, _ in calls[1:]]
    assert commands == [["stop", "--time"], ["logs", box.proxy_name]]
    # Nothing runs once the proxy is gone.
    with pytest.raises(SandboxError, match="isn't started"):
        box.run(tmp_path, ["true"], token=TOKEN)


def test_a_proxy_log_that_cant_be_read_is_an_error_not_no_refusals(monkeypatch, tmp_path):
    calls = []
    box = started(monkeypatch, calls)

    def failing(argv, **kwargs):
        calls.append((argv, kwargs))
        code = 1 if argv[1] == "logs" else 0
        return subprocess.CompletedProcess(argv, code, "", "no such container")

    monkeypatch.setattr(sandbox.subprocess, "run", failing)
    with pytest.raises(SandboxError, match="read the proxy log"):
        box.refused_when_stopped()


def fake_runtime(tmp_path, script):
    """An executable that stands in for the container runtime, running the shell script."""
    path = tmp_path / "fake-runtime"
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    return str(path)


def test_output_that_isnt_utf8_is_decoded_not_fatal(monkeypatch, tmp_path):
    box = started(monkeypatch, [])
    monkeypatch.undo()  # the real subprocess.run, on a runtime that writes stray bytes
    box.runtime = fake_runtime(
        tmp_path,
        r"""[ "$1" = inspect ] && { echo '2026-12-14T10:00:00Z|0|'; exit 0; }
printf 'a\377b\n'; printf 'c\376\n' >&2
printf 'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "x\377.example:443"\n'
printf 'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "ok.example:443"\n'""",
    )
    result = box.run(tmp_path, ["true"], token=TOKEN)
    assert result.stdout.startswith("a\ufffdb\n")
    assert result.stderr == "c\ufffd\n"
    assert "x\ufffd.example:443" in box.proxy_log()
    assert box.refused() == ["[not a host name]", "ok.example:443"]


def test_a_proxy_log_too_long_to_read_whole_makes_refusals_unknown(monkeypatch, tmp_path):
    box = started(monkeypatch, [])
    monkeypatch.undo()  # the real log reader, on a runtime that writes more than it reads
    monkeypatch.setattr(sandbox, "PROXY_LOG_BYTES", 1000)
    refusal_line = (
        'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "ok.example:443"'
    )
    box.runtime = fake_runtime(
        tmp_path,
        f"""printf '%s\n' '{refusal_line}'
i=0; while [ $i -lt 100000 ]; do echo 'GET http://example.com/ HTTP/1.1'; i=$((i+1)); done""",
    )
    assert len(box.proxy_log()) <= 1000 + 1
    with pytest.raises(SandboxError, match="longer than"):
        box.refused()
    with pytest.raises(SandboxError, match="longer than"):
        box.refused_when_stopped()
    # Within the bound, the same log is read whole.
    monkeypatch.setattr(sandbox, "PROXY_LOG_BYTES", 10_000_000)
    box.proxy_url = "http://10.0.0.2:8888"
    assert box.refused_when_stopped() == ["ok.example:443"]


def test_a_runtime_failure_message_is_redacted(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))
    monkeypatch.setattr(
        sandbox.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 125, "", "no such container"),
    )
    monkeypatch.setattr(
        sandbox, "_bounded_run", lambda argv, env, timeout, sink=None: (125, "", f"Error: {TOKEN}")
    )
    box = Sandbox()
    box.agent = Image("localhost/sdlc-agent:abc", "1" * 64)
    box.proxy_url = "http://10.0.0.2:8888"
    box._hosts_dir = tmp_path
    with pytest.raises(SandboxError) as raised:
        box.run(tmp_path, ["true"], token=TOKEN)
    assert TOKEN not in str(raised.value)
    assert "[redacted]" in str(raised.value)


def test_only_regular_files_outside_git_go_back(tmp_path):
    (tmp_path / "src" / "deep").mkdir(parents=True)
    (tmp_path / "src" / "a.go").write_text("a")
    (tmp_path / "src" / "deep" / "b.cs").write_text("b")
    (tmp_path / ".gitignore").write_text("bin/")
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    (tmp_path / ".git" / "config").write_text("[core]\n\tfsmonitor = touch /tmp/pwned\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / ".git").write_text("gitdir: ../.git/modules/sub")
    (tmp_path / "sub" / ".GIT").mkdir()
    (tmp_path / "sub" / ".GIT" / "config").write_text("x")
    (tmp_path / "link").symlink_to("/etc/passwd")
    (tmp_path / "dirlink").symlink_to(tmp_path / ".git")
    os.mkfifo(tmp_path / "src" / "fifo")
    allowed, rejected = regular_files(tmp_path)
    assert allowed == [Path(".gitignore"), Path("src/a.go"), Path("src/deep/b.cs")]
    assert rejected == [Path("dirlink"), Path("link"), Path("src/fifo")]


def test_the_files_that_steer_git_dont_go_back(tmp_path):
    (tmp_path / "src" / "deep").mkdir(parents=True)
    (tmp_path / "src" / "a.go").write_text("a")
    (tmp_path / ".gitattributes").write_text("* filter=lfs\n")
    (tmp_path / ".gitmodules").write_text('[submodule "x"]\n')
    (tmp_path / "src" / "deep" / ".lfsconfig").write_text("[lfs]\n")
    (tmp_path / "src" / ".GitAttributes").write_text("* diff=x\n")
    (tmp_path / "src" / ".gitmodules").mkdir()
    (tmp_path / "src" / ".gitmodules" / "inside").write_text("x")
    allowed, rejected = regular_files(tmp_path)
    assert allowed == [Path("src/a.go")]
    assert rejected == [
        Path(".gitattributes"),
        Path(".gitmodules"),
        Path("src/.GitAttributes"),
        Path("src/.gitmodules"),
        Path("src/deep/.lfsconfig"),
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_an_unreadable_directory_is_an_error_not_a_gap(tmp_path):
    (tmp_path / "closed").mkdir()
    (tmp_path / "closed" / "file").write_text("x")
    (tmp_path / "closed").chmod(0)
    try:
        with pytest.raises(SandboxError, match="can't read the workspace"):
            regular_files(tmp_path)
    finally:
        (tmp_path / "closed").chmod(stat.S_IRWXU)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any directory")
def test_a_directory_that_cant_be_searched_is_an_error_not_a_gap(tmp_path):
    # Readable, so its names are listed, but not searchable, so they can't be looked at.
    (tmp_path / "listed").mkdir()
    (tmp_path / "listed" / "file").write_text("x")
    (tmp_path / "listed").chmod(stat.S_IRUSR)
    try:
        with pytest.raises(SandboxError, match="can't read the workspace"):
            regular_files(tmp_path)
    finally:
        (tmp_path / "listed").chmod(stat.S_IRWXU)


# The workspace


def test_the_workspace_is_a_copy_without_remotes(repository):
    with workspace(repository) as path:
        assert path != repository
        assert git(path, "remote") == ""
        assert (path / "proxy" / "go.mod").read_text() == (repository / "proxy/go.mod").read_text()
        (path / "new").write_text("x")
    assert not path.exists()
    assert git(repository, "remote") == "origin\n"
    assert not (repository / "new").exists()


# The build directories


def test_the_image_tag_follows_the_build_directory(tmp_path):
    shutil.copytree(build_dir("proxy"), tmp_path / "proxy")
    before = build_hash(tmp_path / "proxy")
    assert build_hash(tmp_path / "proxy") == before
    (tmp_path / "proxy" / "allowlist").write_text("^example\\.com:443$\n")
    assert build_hash(tmp_path / "proxy") != before
    assert re.fullmatch(r"localhost/sdlc-agent:[0-9a-f]{16}", sandbox.image_tag("agent"))


def test_the_agent_image_uses_the_pinned_versions():
    dockerfile = (build_dir("agent") / "Dockerfile").read_text()
    froms = re.findall(r"^FROM (\S+)", dockerfile, re.MULTILINE)
    assert all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in froms)
    # The .NET SDK of the native queries, and the Go release of its golang image.
    assert native.DOTNET_IMAGE in froms
    assert f"golang:{sandbox.GO_VERSION}-" in froms[0]
    assert native.GO_IMAGE.split(":")[1].split("-")[0] == sandbox.GO_VERSION.rsplit(".", 1)[0]
    assert f"claude-code-linux-x64-{sandbox.CLAUDE_CODE_VERSION}.tgz" in dockerfile
    assert re.search(r"[0-9a-f]{128}  /tmp/claude-code\.tgz", dockerfile)
    # python3 and the interpreter's own packages, each at an exact version.
    # Every package the apt layer adds, each at an exact version, from a fixed snapshot.
    packages = dict(re.findall(r"^ +([a-z0-9][a-z0-9.+-]*)=(\S+) \\$", dockerfile, re.M))
    assert packages == sandbox.PYTHON3_PACKAGES
    assert packages["python3"] == sandbox.PYTHON3_VERSION
    assert re.search(r"^ARG UBUNTU_SNAPSHOT=[0-9]{8}T[0-9]{6}Z$", dockerfile, re.M)
    assert dockerfile.count('--snapshot "$UBUNTU_SNAPSHOT"') == 2
    for variable in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER"):
        assert f"{variable}=1" in dockerfile
    # Building on Aspire 17 runs its CLI, whose calls the proxy refuses.
    assert "ASPIRE_CLI_TELEMETRY_OPTOUT=true" in dockerfile
    assert "features__updateNotificationsEnabled=false" in dockerfile
    assert "ANTHROPIC" not in dockerfile


def test_the_proxy_image_uses_the_pinned_version():
    dockerfile = (build_dir("proxy") / "Dockerfile").read_text()
    assert re.search(r"^FROM \S+@sha256:[0-9a-f]{64}$", dockerfile, re.MULTILINE)
    assert f"tinyproxy={sandbox.TINYPROXY_VERSION}-r" in dockerfile


def allowlist() -> list[re.Pattern[str]]:
    lines = (build_dir("proxy") / "allowlist").read_text().splitlines()
    return [re.compile(line.split("#")[0].strip()) for line in lines if line.split("#")[0].strip()]


def test_the_allowlist_admits_only_port_443_of_its_hosts():
    patterns = allowlist()
    assert all(p.pattern.startswith("^") and p.pattern.endswith(r":443$") for p in patterns)

    def admitted(target):
        return any(p.search(target) for p in patterns)

    for host in ("api.anthropic.com", "api.nuget.org", "proxy.golang.org", "sum.golang.org"):
        assert admitted(f"{host}:443")
        assert not admitted(f"{host}:80")
        assert not admitted(f"http://{host}/")
    for target in ("example.com:443", "github.com:443", "api.anthropic.com.evil.test:443"):
        assert not admitted(target)
    config = (build_dir("proxy") / "tinyproxy.conf").read_text()
    for line in ("FilterDefaultDeny Yes", "FilterURLs Yes", "ConnectPort 443", "FilterType ere"):
        assert line in config


# The sandbox itself, with a container runtime and the Claude token


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


_live = pytest.mark.skipif(
    not runtime_works() or not os.environ.get("SDLC_CLAUDE_TOKEN", "").strip(),
    reason="needs a container runtime and SDLC_CLAUDE_TOKEN",
)


def live(test):
    """A test that runs the agent's sandbox, building its images: `-m image` selects it."""
    return pytest.mark.image(_live(test))


@pytest.fixture(scope="module")
def box():
    with Sandbox() as started_box:
        yield started_box


@pytest.fixture
def run(box, repository):
    def in_sandbox(script: str, timeout: float = 600, interpreter: str = "sh") -> Result:
        with workspace(repository) as path:
            return box.run(
                path,
                [interpreter, "-c", script],
                token=os.environ["SDLC_CLAUDE_TOKEN"],
                timeout=timeout,
            )

    return in_sandbox


@live
def test_claude_code_answers(box, run):
    result = run(f'claude -p "Say ok, and nothing else." --model {MODEL} --output-format json')
    assert result.returncode == 0, result.stderr[-2000:]
    answer = json.loads(result.stdout)
    assert answer["is_error"] is False
    assert "ok" in answer["result"].lower()
    assert MODEL in answer["modelUsage"]
    # Claude Code contacts only the model API, so the proxy refuses it nothing.
    assert not [t for t in box.refused() if "anthropic" in t or "datadog" in t]


@live
def test_only_localhost_resolves_from_the_hosts_file(run):
    script = """cat /etc/hosts; echo hosts=$?
getent hosts localhost >/dev/null; echo getent=$?
mkdir -p /tmp/lookup && cd /tmp/lookup && cat > main.go <<'EOF'
package main

import ("fmt"; "net")

func main() { a, err := net.LookupHost("localhost"); fmt.Println("go", a, err) }
EOF
GODEBUG=netdns=go go run main.go"""
    result = run(script)
    hosts, _, rest = result.stdout.partition("hosts=0\n")
    assert hosts == "127.0.0.1 localhost\n::1 localhost\n"
    assert "getent=0" in rest
    # Go's own resolver, which reads /etc/hosts itself.
    assert re.search(r"^go \[127\.0\.0\.1 ::1\] <nil>$", rest, re.MULTILINE), rest
    # No name or address of the host's /etc/hosts, compared without showing them.
    host = {socket.gethostname()}
    for line in Path("/etc/hosts").read_text().splitlines():
        host.update(line.split("#")[0].split())
    leaked = bool((host - {"localhost", "127.0.0.1", "::1"}) & set(hosts.split()))
    assert not leaked, "a name of the host's /etc/hosts reached the container"


@live
def test_the_environment_holds_only_the_claude_token(run):
    # Names only: the token's value must not end up in the test's output.
    result = run("env | cut -d= -f1 | sort")
    names = set(result.stdout.split())
    assert TOKEN_ENV in names
    assert not {n for n in names if re.search("GITHUB|GH_|ANTHROPIC|SDLC|SECRET", n)}
    assert not {n for n in names if "TOKEN" in n} - {TOKEN_ENV}


@live
def test_nothing_else_is_reachable(box, run):
    result = run(
        "curl -fsS -m 10 https://example.com; echo proxied=$?; "
        "curl -fsS -m 10 --noproxy '*' https://example.com; echo direct=$?; "
        "curl -fsS -m 10 --noproxy '*' https://1.1.1.1; echo address=$?; "
        "curl -fsS -m 10 http://api.nuget.org/v3/index.json; echo plain=$?; "
        "getent hosts example.com; echo dns=$?"
    )
    codes = dict(re.findall(r"^(\w+)=(\d+)$", result.stdout, re.MULTILINE))
    assert set(codes) == {"proxied", "direct", "address", "plain", "dns"}
    assert all(code != "0" for code in codes.values()), codes
    assert "example.com:443" in box.refused()


@live
def test_the_token_is_redacted_in_output_and_refusals(box, run):
    # A CONNECT to the token's value as a host, as an agent could send to log it.
    result = run(
        'p="${HTTPS_PROXY#http://}"; exec 3<>"/dev/tcp/${p%:*}/${p##*:}"; '
        "printf 'CONNECT %s:443 HTTP/1.1\\r\\n\\r\\n' \"$CLAUDE_CODE_OAUTH_TOKEN\" >&3; "
        "timeout 5 cat <&3 >/dev/null; "
        'echo "$CLAUDE_CODE_OAUTH_TOKEN"; echo "$CLAUDE_CODE_OAUTH_TOKEN" >&2',
        interpreter="bash",
    )
    token = os.environ["SDLC_CLAUDE_TOKEN"].strip()
    assert result.stdout == result.stderr == "[redacted]\n"
    assert token not in box.proxy_log()
    assert not [t for t in box.refused() if token in t]


@live
def test_a_run_out_of_time_leaves_no_volume(box, repository):
    # The home volume is anonymous: found through the labelled container while it runs.
    name = f"sdlc-agent-{box._suffix}-{box._runs + 1}"
    volumes = []

    def find_volume():
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not volumes:
            listed = subprocess.run(
                [box.runtime, "ps", "--filter", f"label={sandbox.LABEL}", "--format", "{{.Names}}"],
                capture_output=True,
                text=True,
                check=False,
            )
            if name in listed.stdout.split():
                mounts = subprocess.run(
                    [
                        box.runtime,
                        "inspect",
                        "--format",
                        '{{range .Mounts}}{{if eq .Destination "/home/agent"}}{{.Name}}'
                        "{{end}}{{end}}",
                        name,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                volumes.extend(mounts.stdout.split())
            time.sleep(0.2)

    finder = threading.Thread(target=find_volume, daemon=True)
    finder.start()
    try:
        with workspace(repository) as path, pytest.raises(SandboxError, match="ran out of time"):
            box.run(
                path,
                ["sh", "-c", "echo x > /home/agent/written && sleep 600"],
                token=os.environ["SDLC_CLAUDE_TOKEN"],
                timeout=20,
            )
        finder.join()
        [volume] = volumes
        gone = subprocess.run([box.runtime, "volume", "inspect", volume], capture_output=True)
        assert gone.returncode != 0
    finally:
        # Whatever the outcome, nothing of this run outlives the test.
        subprocess.run([box.runtime, "rm", "--force", "--volumes", name], capture_output=True)
        for volume in volumes:
            subprocess.run([box.runtime, "volume", "rm", "--force", volume], capture_output=True)


@live
def test_restore_and_module_download_go_through_the_proxy(run):
    result = run(
        "dotnet restore AzureEgressProxy.slnx --locked-mode && (cd proxy && go mod download)"
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-3000:]


@live
def test_the_agent_cant_push(box, run, repository):
    result = run(
        "git remote; echo remotes=$?; "
        "git push 2>&1; echo push=$?; "
        "git push https://github.com/alanta/azure-egress-proxy.git HEAD:refs/heads/sdlc-test 2>&1;"
        " echo url=$?"
    )
    codes = dict(re.findall(r"^(\w+)=(\d+)$", result.stdout, re.MULTILINE))
    assert result.stdout.startswith("remotes=0")  # no remote listed
    assert codes["push"] != "0"
    assert codes["url"] != "0"
    assert "github.com:443" in box.refused()
    assert git(repository, "remote") == "origin\n"


def test_a_failed_build_keeps_its_tail_for_the_traceback_and_its_last_line_for_the_record(
    monkeypatch,
):
    said = "\n".join(f"step {i}" for i in range(50)) + "\nE: Unable to fetch some archives\n"

    def runtime(argv, **kwargs):
        if argv[1] == "image":
            return subprocess.CompletedProcess(argv, 1, "", "no such image")
        return subprocess.CompletedProcess(argv, 100, "", said)

    monkeypatch.setattr(sandbox.subprocess, "run", runtime)
    with pytest.raises(SandboxError) as raised:
        sandbox.ensure_image("podman", "agent")
    assert str(raised.value) == "couldn't build the agent image: E: Unable to fetch some archives"
    [note] = raised.value.__notes__
    assert note.endswith("step 49\nE: Unable to fetch some archives")
    assert len(note.splitlines()) == 1 + sandbox.TAIL_LINES
