"""The agent's sandbox (design decision 5): a container behind an allowlisting proxy.

The agent image and the proxy image are built here, from `containers/agent` and
`containers/proxy`, on bases pinned by digest. Each is tagged with a hash of its build
directory, so a changed definition builds a new image and an unchanged one is reused; the
record names each by that tag and its image id.

A sandbox is two networks and the proxy:
- an internal network, which has no route out, holding the agent's containers and the proxy;
- a network of its own that the proxy, and only the proxy, uses to reach the allowlist.

The agent's container gets the proxy as `HTTP(S)_PROXY`, no DNS, and one credential: the
Claude token, as `CLAUDE_CODE_OAUTH_TOKEN`, passed by name so its value is never on a command
line. Nothing else of the host's environment, no GitHub token and no `ANTHROPIC_API_KEY`
reach it. Its only mount is the workspace: a copy of the checkout without git remotes. Only
files are taken back from the workspace, never its `.git`, which the agent could have
pointed at hooks.
"""

import hashlib
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from types import TracebackType

from sdlc.native import CONTAINER_TMP, container_runtime
from sdlc.subject import SubjectError, _git

# The versions the build directories pin; tests check that they agree.
CLAUDE_CODE_VERSION = "2.1.336"
GO_VERSION = "1.27.4"
DOTNET_SDK_VERSION = "10.0.404"
TINYPROXY_VERSION = "1.11.3"

AGENT = "agent"
PROXY = "proxy"
PROXY_PORT = 8888
HOME = "/home/agent"
WORK = "/work"
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - a variable name
LABEL = "sdlc.sandbox"
PROXY_VARIABLES = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
NO_PROXY = "localhost,127.0.0.1,::1"

# Variables of our own environment that the runtime's process doesn't get either, though it
# passes nothing on unasked: credentials, and settings that would steer Claude Code.
WITHHELD = re.compile(
    r"^(ANTHROPIC_|CLAUDE|GITHUB_|GH_|SDLC_.*TOKEN)|TOKEN|SECRET|PASSWORD|API_KEY", re.IGNORECASE
)
READY = "Accepting connections"
REFUSED = re.compile(r'Proxying refused on filtered url "([^"]*)"')


class SandboxError(Exception):
    """The sandbox couldn't be built, started, used or taken down."""


@dataclass(frozen=True)
class Image:
    tag: str  # localhost/sdlc-<name>:<hash of the build directory>
    id: str  # the image id, hex

    @property
    def pinned(self) -> str:
        """The tag with the image id, the way the record names an image."""
        return f"{self.tag}@sha256:{self.id}"


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


def build_dir(name: str) -> Path:
    return Path(str(files("sdlc").joinpath(f"containers/{name}")))


def build_hash(directory: Path) -> str:
    """A hash of every file in the build directory, by path and content."""
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        relative = path.relative_to(directory).as_posix()
        if "__pycache__" in relative:
            continue
        digest.update(relative.encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def image_tag(name: str) -> str:
    return f"localhost/sdlc-{name}:{build_hash(build_dir(name))[:16]}"


def ensure_image(runtime: str, name: str) -> Image:
    """The image built from `containers/<name>`, building it when its tag doesn't exist yet."""
    tag = image_tag(name)
    found = _call(runtime, "image", "inspect", "--format", "{{.Id}}", tag, check=False)
    if found.returncode != 0:
        _call(runtime, "build", "--tag", tag, str(build_dir(name)), what=f"build the {name} image")
        found = _call(runtime, "image", "inspect", "--format", "{{.Id}}", tag)
    image_id = found.stdout.strip().removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", image_id):
        raise SandboxError(f"the {name} image has no usable id: {image_id[:80]!r}")
    return Image(tag, image_id)


def runtime_env(environ: dict[str, str], token: str) -> dict[str, str]:
    """The environment of the runtime's own process: ours without credentials, plus the token
    under the one name the container is given."""
    env = {key: value for key, value in environ.items() if not WITHHELD.search(key)}
    env[TOKEN_ENV] = token
    return env


def run_args(
    runtime: str,
    podman: bool,
    *,
    image: str,
    name: str,
    network: str,
    proxy_url: str,
    workspace: Path,
    command: list[str],
    uid: int,
    gid: int,
) -> list[str]:
    """The command line that runs a command in the agent's container.

    It holds no secret: the token goes by name, from the runtime's environment.
    """
    args = [runtime, "run", "--rm", "--name", name, "--label", LABEL]
    args += ["--network", network, "--dns", "127.0.0.1"]
    # The files the agent writes stay ours, so the workspace can be read and deleted.
    args += ["--user", f"{uid}:{gid}"]
    if podman:
        # keep-id maps our user to the same id inside; the host's environment and proxy
        # settings are not passed in, whatever containers.conf says.
        args += ["--userns=keep-id", "--env-host=false", "--http-proxy=false"]
    args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "4096"]
    # A read-only root; the home directory, which holds every cache, is a fresh volume that
    # goes with the container, and /tmp is memory. Builds and tests run binaries from both.
    args += ["--read-only", "--tmpfs", f"{CONTAINER_TMP}:rw,exec,nosuid,nodev,mode=1777"]
    args += ["--mount", f"type=volume,destination={HOME}"]
    args += ["--volume", f"{workspace}:{WORK}:Z", "--workdir", WORK]
    for variable in PROXY_VARIABLES:
        args += ["--env", f"{variable}={proxy_url}"]
    args += ["--env", f"NO_PROXY={NO_PROXY}", "--env", f"no_proxy={NO_PROXY}"]
    args += ["--env", TOKEN_ENV]
    return [*args, image, *command]


@contextmanager
def workspace(checkout: Path) -> Iterator[Path]:
    """A copy of the checkout for the agent to work in, with its git remotes removed."""
    with tempfile.TemporaryDirectory(prefix="sdlc-workspace-") as work:
        path = Path(work) / "checkout"
        shutil.copytree(checkout, path, symlinks=True)
        try:
            for remote in _git("remote", cwd=path).split():
                _git("remote", "remove", remote, cwd=path)
        except SubjectError as error:
            raise SandboxError(f"can't remove the workspace's git remotes: {error}") from error
        yield path


class Sandbox:
    """The networks and the proxy, from entering until leaving; `run` starts the agent's
    containers in them. Everything started is removed on the way out, also after a failure."""

    def __init__(self) -> None:
        self.runtime, self.podman = container_runtime()
        suffix = secrets.token_hex(4)
        self.internal = f"sdlc-sandbox-{suffix}"
        self.egress = f"sdlc-egress-{suffix}"
        self.proxy_name = f"sdlc-proxy-{suffix}"
        self._suffix = suffix
        self._runs = 0
        self._created: list[tuple[str, str]] = []  # (kind, name), in creation order
        self.agent: Image | None = None
        self.proxy: Image | None = None
        self.proxy_url = ""

    def __enter__(self) -> "Sandbox":
        try:
            self._start()
        except BaseException:
            self._stop()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        problems = self._stop()
        if problems and kind is None:
            raise SandboxError("couldn't take the sandbox down: " + "; ".join(problems))

    def _start(self) -> None:
        self.agent = ensure_image(self.runtime, AGENT)
        self.proxy = ensure_image(self.runtime, PROXY)
        labels = ["--label", LABEL]
        _call(self.runtime, "network", "create", "--internal", *labels, self.internal)
        self._created.append(("network", self.internal))
        _call(self.runtime, "network", "create", *labels, self.egress)
        self._created.append(("network", self.egress))
        self._created.append(("container", self.proxy_name))
        _call(
            self.runtime,
            "run",
            "--detach",
            "--name",
            self.proxy_name,
            *labels,
            "--network",
            self.egress,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            self.proxy.id,
            what="start the proxy",
        )
        _call(self.runtime, "network", "connect", self.internal, self.proxy_name)
        address = _call(
            self.runtime,
            "inspect",
            "--format",
            f'{{{{(index .NetworkSettings.Networks "{self.internal}").IPAddress}}}}',
            self.proxy_name,
        ).stdout.strip()
        if not re.fullmatch(r"[0-9.]+", address):
            raise SandboxError(f"the proxy has no address on the sandbox network: {address!r}")
        self.proxy_url = f"http://{address}:{PROXY_PORT}"
        self._wait_for_proxy()

    def _wait_for_proxy(self, timeout: float = 15) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if READY in self.proxy_log():
                return
            time.sleep(0.2)
        raise SandboxError("the proxy didn't start accepting connections")

    def _stop(self) -> list[str]:
        problems = []
        for kind, name in reversed(self._created):
            command = ["rm", "--force", name] if kind == "container" else ["network", "rm", name]
            result = _call(self.runtime, *command, check=False)
            if result.returncode != 0 and not _absent(result.stderr):
                problems.append(f"{kind} {name}: {_last_line(result.stderr)}")
        self._created.clear()
        return problems

    def run(
        self, workspace: Path, command: list[str], *, token: str, timeout: float | None = None
    ) -> Result:
        """Run a command in a fresh agent container on the workspace, and return what it did.

        A non-zero exit is a result, not an error; a container that couldn't run or ran out
        of time is a SandboxError.
        """
        if self.agent is None or not self.proxy_url:
            raise SandboxError("the sandbox isn't started")
        if not token.strip():
            raise SandboxError("no Claude token for the sandbox")
        self._runs += 1
        name = f"sdlc-agent-{self._suffix}-{self._runs}"
        args = run_args(
            self.runtime,
            self.podman,
            image=self.agent.id,
            name=name,
            network=self.internal,
            proxy_url=self.proxy_url,
            workspace=workspace,
            command=command,
            uid=os.getuid(),
            gid=os.getgid(),
        )
        self._created.append(("container", name))
        try:
            result = subprocess.run(  # noqa: S603 - fixed command; values are data
                args,
                env=runtime_env(dict(os.environ), token),
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            _call(self.runtime, "rm", "--force", name, check=False)
            raise SandboxError(f"the sandbox ran out of time after {timeout} seconds") from error
        except OSError as error:
            raise SandboxError(f"the container runtime couldn't start: {error}") from error
        # The container removed itself. One that may still run, after a timeout or an
        # interruption, stays on the list, so leaving the sandbox removes it.
        self._created.remove(("container", name))
        if result.returncode in (125, 126, 127) and _runtime_failed(result.stderr):
            raise SandboxError(f"the agent's container couldn't run: {_last_line(result.stderr)}")
        return Result(result.returncode, result.stdout, result.stderr)

    def proxy_log(self) -> str:
        result = _call(self.runtime, "logs", self.proxy_name, check=False)
        return result.stdout + result.stderr

    def refused(self) -> list[str]:
        """What the proxy refused so far, each request target once, in order."""
        return list(dict.fromkeys(REFUSED.findall(self.proxy_log())))

    def tools(self) -> list[dict[str, str]]:
        if self.agent is None or self.proxy is None:
            raise SandboxError("the sandbox isn't started")
        return [
            {"name": "claude-code", "version": CLAUDE_CODE_VERSION, "image": self.agent.pinned},
            {"name": "go", "version": GO_VERSION, "image": self.agent.pinned},
            {"name": "dotnet-sdk", "version": DOTNET_SDK_VERSION, "image": self.agent.pinned},
            {"name": "tinyproxy", "version": TINYPROXY_VERSION, "image": self.proxy.pinned},
        ]


def _call(
    runtime: str, *args: str, check: bool = True, what: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the container runtime; with `check`, a failure is a SandboxError."""
    try:
        result = subprocess.run(  # noqa: S603 - the configured container runtime
            [runtime, *args], capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise SandboxError(f"the container runtime couldn't start: {error}") from error
    if check and result.returncode != 0:
        doing = what or f"{runtime} {' '.join(args[:2])}"
        raise SandboxError(f"couldn't {doing}: {_last_line(result.stderr or result.stdout)}")
    return result


def _last_line(output: str) -> str:
    lines = [
        line
        for line in output.splitlines()
        if line.strip() and not line.startswith("Emulate Docker CLI")
    ]
    return lines[-1][-500:] if lines else "no output"


def _absent(stderr: str) -> bool:
    return bool(re.search(r"no such|not found|no container|unknown network", stderr, re.I))


def _runtime_failed(stderr: str) -> bool:
    """Whether a 125-127 exit came from the runtime rather than the command in the container."""
    return bool(re.search(r"^(Error|docker:)", stderr, re.MULTILINE))
