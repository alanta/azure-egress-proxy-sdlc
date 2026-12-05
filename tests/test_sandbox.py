import json
import os
import re
import shutil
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
def test_the_container_is_locked_down(podman):
    argv = args(podman)
    assert options(argv, "--network") == ["sdlc-sandbox-test"]
    assert options(argv, "--dns") == ["127.0.0.1"]
    assert options(argv, "--cap-drop") == ["ALL"]
    assert options(argv, "--security-opt") == ["no-new-privileges"]
    assert "--read-only" in argv
    assert options(argv, "--user") == ["1000:1000"]
    # The workspace is the only host path mounted; the home directory is a fresh volume.
    assert options(argv, "--volume") == ["/work-on-host/ws:/work:Z"]
    assert options(argv, "--mount") == ["type=volume,destination=/home/agent"]
    assert not [a for a in argv if "docker.sock" in a or a.startswith("--privileged")]
    # The image and the command come last.
    assert argv[-4:] == ["0" * 64, "claude", "-p", "say ok"]


def test_podman_passes_nothing_of_the_host_on():
    argv = args(podman=True)
    assert {"--userns=keep-id", "--env-host=false", "--http-proxy=false"} <= set(argv)
    assert "--no-hosts" in argv
    # Docker has neither option; its /etc/hosts names no host address unless asked to.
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


def started(monkeypatch, calls, stdout="out", stderr=""):
    """A Sandbox that believes it is started, with subprocess.run recorded."""
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout, stderr)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    box = Sandbox()
    box.agent = Image("localhost/sdlc-agent:abc", "1" * 64)
    box.proxy_url = "http://10.0.0.2:8888"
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

    def slow(argv, **kwargs):
        calls.append(argv[1:])
        if argv[1] == "run":
            raise subprocess.TimeoutExpired(argv, 5)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sandbox.subprocess, "run", slow)
    with pytest.raises(SandboxError, match="ran out of time"):
        box.run(tmp_path, ["sleep", "60"], token=TOKEN, timeout=5)
    name = calls[0][calls[0].index("--name") + 1]
    assert calls[1] == ["rm", "--force", "--volumes", name]
    # Leaving the sandbox tries again, in case the container outlived the first removal.
    assert ("container", name) in box._created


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
    with pytest.raises(SandboxError, match="refused"), box:
        pass
    assert calls[-3:] == [
        ["rm", "--force", "--volumes", box.proxy_name],
        ["network", "rm", box.egress],
        ["network", "rm", box.internal],
    ]


# What the agent controls: its output, the proxy's log and the workspace


def test_redact_replaces_every_value():
    text = f"a {TOKEN} b {TOKEN}x {TOKEN[:10]}"
    assert redact(text, {TOKEN, "", TOKEN[:10]}) == "a [redacted] b [redacted]x [redacted]"
    assert redact("nothing", set()) == "nothing"


def refusal(target):
    return f'NOTICE    Dec 05 10:00:00.000 [7]: Proxying refused on filtered url "{target}"\n'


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
        "[redacted]:443",
        "x.[redacted].evil.test:443",
        "api.nuget.org:80",
        "example.com:8080",
    ]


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


def test_a_runtime_failure_message_is_redacted(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "container_runtime", lambda: ("podman", True))
    monkeypatch.setattr(
        sandbox.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 125, "", f"Error: {TOKEN}"),
    )
    box = Sandbox()
    box.agent = Image("localhost/sdlc-agent:abc", "1" * 64)
    box.proxy_url = "http://10.0.0.2:8888"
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
    for variable in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER"):
        assert f"{variable}=1" in dockerfile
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


live = pytest.mark.skipif(
    not runtime_works() or not os.environ.get("SDLC_CLAUDE_TOKEN", "").strip(),
    reason="needs a container runtime and SDLC_CLAUDE_TOKEN",
)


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

    finder = threading.Thread(target=find_volume)
    finder.start()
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
