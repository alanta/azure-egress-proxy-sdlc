import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sdlc import native
from sdlc.gotoolchain import LOCAL, Toolchain, toolchain
from sdlc.sandbox import (
    GO_VERSION,
    PYTHON3_PACKAGES,
    PYTHON3_VERSION,
    TOKEN_ENV,
    Sandbox,
    workspace,
)

IMAGE = "1.27.4"


# What GOTOOLCHAIN the code sets


@pytest.mark.parametrize(
    ("go", "line", "expected"),
    [
        # The image has it: local, whatever was accepted.
        ("1.25.14", None, LOCAL),
        ("1.27.4", None, LOCAL),
        ("1.27", None, LOCAL),
        ("1.27rc1", None, LOCAL),
        ("1.25.14", "go1.27.4", LOCAL),
        ("1.25.14", "default", LOCAL),
        (None, None, LOCAL),
    ],
)
def test_a_go_the_image_has_runs_locally(go, line, expected):
    assert toolchain(go, line, accepted=(), local=IMAGE) == Toolchain(expected)


def test_an_accepted_go_directive_above_the_image_sets_its_release():
    assert toolchain("1.27.5", None, {("go", "1.27.5")}, local=IMAGE) == Toolchain("go1.27.5")


def test_a_language_version_asks_for_its_first_release():
    assert toolchain("1.28", None, {("go", "1.28")}, local=IMAGE) == Toolchain("go1.28.0")


def test_a_pre_release_asks_for_itself():
    assert toolchain("1.28rc2", None, {("go", "1.28rc2")}, local=IMAGE) == Toolchain("go1.28rc2")


def test_the_toolchain_directive_wins_when_it_is_higher():
    accepted = {("go", "1.27.0"), ("toolchain", "go1.27.6")}
    assert toolchain("1.27.0", "go1.27.6", accepted, local=IMAGE) == Toolchain("go1.27.6")


def test_a_tie_takes_either_accepted_directive():
    accepted = {("toolchain", "go1.27.5")}
    assert toolchain("1.27.5", "go1.27.5", accepted, local=IMAGE) == Toolchain("go1.27.5")
    accepted = {("go", "1.27.5")}
    assert toolchain("1.27.5", "go1.27.5", accepted, local=IMAGE) == Toolchain("go1.27.5")


def test_the_go_directive_wins_when_it_is_higher():
    # Go itself takes the higher of the two; a lower toolchain line can't hold it back.
    accepted = {("go", "1.27.6"), ("toolchain", "go1.27.5")}
    assert toolchain("1.27.6", "go1.27.5", accepted, local=IMAGE) == Toolchain("go1.27.6")


@pytest.mark.parametrize(
    ("go", "line", "accepted", "named"),
    [
        # Not accepted at all.
        ("1.27.9", None, set(), "go1.27.9"),
        # The base's value was accepted, not this one.
        ("1.27.9", None, {("go", "1.27.5")}, "go1.27.9"),
        # The toolchain line decides, and only the go directive was accepted.
        ("1.27.5", "go1.27.9", {("go", "1.27.5")}, "go1.27.9"),
        # The same value under the other directive isn't the one accepted.
        ("1.27.9", None, {("toolchain", "1.27.9")}, "go1.27.9"),
    ],
)
def test_a_release_the_check_didnt_accept_isnt_set(go, line, accepted, named):
    result = toolchain(go, line, accepted, local=IMAGE)
    assert result.setting is None
    assert named in result.refused
    assert "auto" not in result.refused


@pytest.mark.parametrize(
    ("go", "line"),
    [
        ("1", None),
        ("v1.27.5", None),
        ("1.27.5 ", None),
        ("1.27.5", "go1.27.5-custom"),
        ("1.27.5", "1.27.5"),
        ("1.27.5", "auto"),
        ("1.27.5", "local"),
    ],
)
def test_a_value_that_isnt_a_version_isnt_set(go, line):
    accepted = {("go", go), ("toolchain", line)}
    result = toolchain(go, line, accepted, local=IMAGE)
    assert result.setting is None
    assert "isn't a Go version" in result.refused


def test_the_image_go_is_the_default():
    assert toolchain(GO_VERSION, None, ()) == Toolchain(LOCAL)


@pytest.mark.parametrize(
    "go", ["9" * 500, "1." + "9" * 5000, "1.27." + "9" * 300, "1." + "9" * 10 + ".0"]
)
def test_a_long_version_is_refused_in_bounded_text(go):
    result = toolchain(go, None, {("go", go)})
    assert result.setting is None
    assert len(result.refused) < 120


def test_the_longest_release_set_stays_bounded():
    go = "999999999.999999999.999999999"
    result = toolchain(go, None, {("go", go)})
    assert result == Toolchain(f"go{go}")
    refused = toolchain(go, None, ())
    assert len(refused.refused) < 120


# In the built image, with no credential


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


_runtime = pytest.mark.skipif(not runtime_works(), reason="no container runtime available")


def containers(test):
    """A test that runs containers, building or pulling their images: `-m image` selects it."""
    return pytest.mark.image(_runtime(test))


def module(tmp_path, go_line):
    """A git repository holding one Go module that asks for the given Go."""
    path = tmp_path / "subject"
    (path / "proxy").mkdir(parents=True)
    (path / "proxy" / "go.mod").write_text(f"module example.com/proxy\n\ngo {go_line}\n")
    (path / "proxy" / "main.go").write_text(
        'package main\n\nimport "fmt"\n\nfunc main() { fmt.Println("ok") }\n'
    )
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=path, check=True
        )
    return path


def verify(box, path, script, settings=None):
    with workspace(path) as work:
        return box.run(work, ["sh", "-c", script], token=None, timeout=900, settings=settings)


@containers
def test_an_accepted_release_is_fetched_through_the_proxy(tmp_path, monkeypatch):
    # Credentials in the host's environment, which must reach no verification container.
    monkeypatch.setenv(TOKEN_ENV, "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "github_pat_" + "y" * 40)
    monkeypatch.setenv("GH_TOKEN", "ghp_" + "z" * 36)
    # A published release that is newer than the image's.
    path = module(tmp_path, "1.28rc1")
    chosen = toolchain("1.28rc1", None, {("go", "1.28rc1")})
    assert chosen == Toolchain("go1.28rc1")
    with Sandbox() as box:
        result = verify(
            box,
            path,
            "cd proxy && go version && go build ./... && echo built; env | cut -d= -f1",
            settings={"GOTOOLCHAIN": chosen.setting},
        )
        log = box.proxy_log()
        refused = box.refused()
    assert result.returncode == 0, result.stderr[-2000:]
    assert re.search(r"^go version go1\.28rc1 linux/", result.stdout, re.MULTILINE)
    assert "built" in result.stdout.split()
    # No credential of any kind reached the container.
    names = set(result.stdout.split())
    assert TOKEN_ENV not in names
    assert not {n for n in names if re.search("TOKEN|GITHUB|GH_|ANTHROPIC|SDLC|SECRET", n)}
    # The release came through the sandbox's proxy, and it refused nothing.
    assert "proxy.golang.org" in log
    assert refused == []


@containers
def test_a_release_the_check_didnt_accept_isnt_fetched(tmp_path):
    path = module(tmp_path, "1.27.9")
    chosen = toolchain("1.27.9", None, {("go", "1.27.5")})
    assert chosen.setting is None
    assert "go1.27.9" in chosen.refused
    # Without a setting of its own, the image's GOTOOLCHAIN=local holds: the go command names
    # the release and fetches nothing.
    with Sandbox() as box:
        result = verify(box, path, "cd proxy && go build ./...")
        log = box.proxy_log()
    assert result.returncode != 0
    assert "1.27.9" in result.stderr
    assert "GOTOOLCHAIN=local" in result.stderr
    assert "golang.org" not in log
    assert "Established connection" not in log


@containers
def test_python3_runs_and_nothing_else_is_reachable(tmp_path):
    path = module(tmp_path, "1.25.14")
    with Sandbox() as box:
        result = verify(
            box,
            path,
            "python3 --version; echo python=$?; "
            "dpkg-query --showformat='${Version}\\n' --show python3; "
            "curl -fsS -m 10 https://example.com >/dev/null; echo curl=$?",
        )
        refused = box.refused()
        tools = box.tools()
        delta = installed_beyond_the_base(box)
    codes = dict(re.findall(r"^(\w+)=(\d+)$", result.stdout, re.MULTILINE))
    assert codes["python"] == "0"
    assert re.search(r"^Python 3\.12\.\d+$", result.stdout, re.MULTILINE)
    # The image holds the package version the record names.
    assert PYTHON3_VERSION in result.stdout.split()
    assert codes["curl"] != "0"
    assert "example.com:443" in refused
    # The apt layer added or upgraded exactly the packages it pins, at their versions.
    assert delta == PYTHON3_PACKAGES
    [python] = [t for t in tools if t["name"] == "python3"]
    assert python["version"] == PYTHON3_VERSION
    assert re.search(r"@sha256:[0-9a-f]{64}$", python["image"])


def installed_beyond_the_base(box):
    """The packages of the agent image that its .NET SDK base doesn't have at that version."""
    query = ["dpkg-query", "--show", "--showformat=${Package}=${Version}\\n"]

    def packages(image):
        listed = subprocess.run(
            [box.runtime, "run", "--rm", "--network", "none", image, *query],
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
        return dict(line.split("=", 1) for line in listed.stdout.split())

    base, agent = packages(native.DOTNET_IMAGE), packages(box.agent.id)
    return {name: version for name, version in agent.items() if base.get(name) != version}


def test_the_appliers_go_image_is_the_release_local_means():
    from sdlc.native import GO_IMAGE
    from sdlc.sandbox import GO_VERSION

    # The applier's image is tagged by its line; its digest is the release GO_VERSION names,
    # which the agent's image copies its Go from. Bump them together.
    assert GO_IMAGE.startswith("docker.io/library/golang:" + GO_VERSION.rsplit(".", 1)[0] + "-")
    agent = Path(__file__).parents[1] / "src/sdlc/containers/agent/Dockerfile"
    assert f"golang:{GO_VERSION}-" in agent.read_text()
