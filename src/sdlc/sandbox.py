"""The agent's sandbox (design decision 5): a container behind an allowlisting proxy.

The agent image and the proxy image are built here, from `containers/agent` and
`containers/proxy`, on bases pinned by digest. Each is tagged with a hash of its build
directory, so a changed definition builds a new image and an unchanged one is reused; the
record names each by that tag and its image id.

A sandbox is two networks and the proxy:
- an internal network, which has no route out, holding the agent's containers and the proxy;
- a network of its own that the proxy, and only the proxy, uses to reach the allowlist.

The agent's container gets the proxy in every proxy variable, and one credential: the Claude
token, as `CLAUDE_CODE_OAUTH_TOKEN`, passed by name so its value is never on a command line.
Nothing else of the host's environment, no GitHub token and no `ANTHROPIC_API_KEY` reach it.
A verification's container (design decision 6) gets no credential at all, not even that one.
Either may be given plain settings that the code chose, such as `GOTOOLCHAIN`, by value.
It resolves no names: the internal network's DNS server doesn't forward, and the proxy
resolves the allowlisted hosts. Its /etc/hosts is a fixed file that names only localhost, so
nothing of the host's own /etc/hosts reaches it. Its only other mount is the workspace: a
copy of the checkout without git remotes.

Everything the agent leaves behind is its own text and its own files, and is untrusted:
- Its stdout and stderr, and what the proxy logged for it, are never recorded verbatim. The
  value of every token given to the sandbox is replaced by `[redacted]` in them, and
  `refused` reports only host names, with a placeholder for any other target. Redaction is
  a last line of defence, not a guarantee: the agent can encode or split a token, for
  example as host labels, or past the point where tinyproxy cuts a long log line.
- The workspace's `.git` and every file that isn't a regular one are the agent's too: git
  config such as `core.fsmonitor` or `core.hooksPath`, hooks, symlinks, FIFOs, devices. So
  after a run the host never runs git in the workspace and never clones or fetches from it.
  It copies back only the files `regular_files` lists, once the agent's container is gone:
  regular files by `lstat`, none under a `.git`, none of the files that steer git
  (`.gitattributes`, `.gitmodules`, `.lfsconfig`), opening each without following links.
- The agent can write a token's value into any file of the workspace, and a copied-back
  file ends up in a public draft PR. So whoever copies files back must search each of them
  for every token's value, and refuse the unit if one holds it.
"""

import hashlib
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from types import TracebackType
from typing import IO

from sdlc.native import CONTAINER_TMP, container_runtime
from sdlc.subject import SubjectError, _git, child_env

# The versions the build directories pin; tests check that they agree.
CLAUDE_CODE_VERSION = "2.1.336"
GO_VERSION = "1.27.4"
DOTNET_SDK_VERSION = "10.0.404"
# What the agent image's apt layer adds or upgrades, each at the exact version its Dockerfile
# pins from the Ubuntu snapshot. The record names python3 and the interpreter's package, which
# security updates move while python3 stays.
PYTHON3_PACKAGES = {
    "python3": "3.12.3-0ubuntu2.1",
    "python3-minimal": "3.12.3-0ubuntu2.1",
    "libpython3-stdlib": "3.12.3-0ubuntu2.1",
    "python3.12": "3.12.3-1ubuntu0.18",
    "python3.12-minimal": "3.12.3-1ubuntu0.18",
    "libpython3.12-minimal": "3.12.3-1ubuntu0.18",
    "libpython3.12-stdlib": "3.12.3-1ubuntu0.18",
    "libexpat1": "2.6.1-2ubuntu0.9",
    "libreadline8t64": "8.2-4build1",
    "libsqlite3-0": "3.45.1-1ubuntu2.12",
    "media-types": "10.1.0",
    "netbase": "6.4",
    "readline-common": "8.2-4build1",
}
PYTHON3_VERSION = PYTHON3_PACKAGES["python3"]
PYTHON3_INTERPRETER = "python3.12"
TINYPROXY_VERSION = "1.11.3"

AGENT = "agent"
PROXY = "proxy"
PROXY_PORT = 8888
HOME = "/home/agent"
WORK = "/work"
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - a variable name
LABEL = "sdlc.sandbox"
PROXY_VARIABLES = (
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
    "FTP_PROXY",
    "ftp_proxy",
)
NO_PROXY = "localhost,127.0.0.1,::1"

READY = "Accepting connections"
# How much of each of the proxy log's streams is read. The agent's requests fill the log, so
# it is bounded; a log that is longer makes what the proxy refused unknown, never a clean list.
PROXY_LOG_BYTES = 5 * 1024 * 1024
PROXY_LOG_TOO_LONG = (
    f"the proxy's log is longer than {PROXY_LOG_BYTES} bytes, so what it refused is unknown"
)
# tinyproxy's own log lines of a refusal: the target refused by the allowlist, or the port of
# a CONNECT refused by `ConnectPort`. Anchored to the line's level and time, so a request
# line that quotes this text isn't one. A target can't hold a line break, but it can hold a
# quote, and tinyproxy cuts a line at about 800 bytes, dropping the closing quote.
REFUSAL = re.compile(
    r'^(?:NOTICE +[^\]\n]*\]: Proxying refused on filtered url "(?P<target>.*)'
    r"|INFO +[^\]\n]*\]: Refused CONNECT method on port (?P<port>.*))$",
    re.MULTILINE,
)
REDACTED = "[redacted]"
# What `refused` reports for a refusal it can't name a host for: unknown, never left out.
NOT_A_HOST = "[not a host name]"
UNKNOWN_HOST = "[unknown host]"
# Files that steer the host's git when copied into a checkout: never copied back.
GIT_STEERING = frozenset({".gitattributes", ".gitmodules", ".lfsconfig"})
HOSTS = "127.0.0.1 localhost\n::1 localhost\n"
# The settings the code may pass to a container by value, each with the values it may take:
# nothing else, so never a credential or a variable the sandbox or the image sets. GOTOOLCHAIN
# is `local` or one exact release, never `auto`, `path` or a `+` form that switches further.
SETTINGS = {
    "GOTOOLCHAIN": re.compile(r"local|go1\.[0-9]{1,4}(?:\.[0-9]{1,4}|(?:alpha|beta|rc)[0-9]{1,4})"),
}
# A host name or IPv4 address, optionally with a port: what `refused` may report.
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
HOST = re.compile(rf"(?:{_LABEL}\.)*{_LABEL}\.?(?::[0-9]{{1,5}})?")
# A plain HTTP request target: a URL, reduced to its host and port.
URL = re.compile(r"(?i)http://([^/@?#\s]+)(?:[/?#]|$)")

# How much of a failed build's output its traceback shows: enough for apt's `E:` lines.
TAIL_LINES = 30

# The longest line a sink is given; a longer one is skipped, never held whole.
LINE_BYTES = 1 << 20

# Takes each line of a container's output as it comes: the stream, `stdout` or `stderr`, and
# the line without its line break, decoded with errors replaced; None for a line longer than
# LINE_BYTES, which was skipped. It is called from one thread per stream.
Sink = Callable[[str, str | None], None]


class SandboxError(Exception):
    """The sandbox couldn't be built, started, used or taken down. `output` is what the failed
    command said, when one did."""

    output: str = ""


class Lingering(SandboxError):
    """A container of a run may still be running, with the workspace mounted: nothing more
    should be done with that workspace."""


class UnreadableWorkspace(SandboxError):
    """A path of the workspace couldn't be read. `path` is relative to the workspace, when it
    is known; its name is the agent's, so untrusted text. The message doesn't hold it."""

    def __init__(self, message: str, path: Path | None = None) -> None:
        super().__init__(message)
        self.path = path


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
    """What a command in the agent's container did.

    `stdout` and `stderr` are untrusted text the agent controls, with every token's value
    replaced by `[redacted]`. The agent can still encode a secret or write anything else in
    them, so they must never be recorded or shown verbatim.
    """

    returncode: int
    stdout: str
    stderr: str


def redact(text: str, values: Iterable[str]) -> str:
    """The text with every occurrence of each of the values replaced by `[redacted]`."""
    for value in sorted({v for v in values if v}, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return text


def refused_hosts(log: str, values: Iterable[str]) -> list[str]:
    """The targets the proxy refused, each once, in order, as `host` or `host:port`.

    The target is whatever the agent asked for. A plain HTTP URL is reduced to its host and
    port, and a token's value in a host name is replaced by `[redacted]`. Every other refusal
    is still reported: a target that isn't a host name, such as an IPv6 address, or one cut
    short in the log, as `[not a host name]`; a CONNECT refused for its port, whose log line
    names no host, as `[unknown host]:<port>`.
    """
    hosts = []
    for refusal in REFUSAL.finditer(log):
        if refusal["port"] is not None:
            port = refusal["port"]
            valid = re.fullmatch(r"[0-9]{1,5}", port) and 0 < int(port) < 65536
            hosts.append(f"{UNKNOWN_HOST}:{port}" if valid else NOT_A_HOST)
        else:
            host = _host(refusal["target"])
            hosts.append(redact(host, values) if host else NOT_A_HOST)
    return list(dict.fromkeys(hosts))


def _host(logged: str) -> str | None:
    """The host, or host and port, of a refused target as logged, if it names one."""
    if not logged.endswith('"'):
        return None  # cut short: the rest of the target is unknown
    target = logged[:-1]
    url = URL.match(target)
    if url:
        target = url.group(1) if ":" in url.group(1) else f"{url.group(1)}:80"
    if len(target) > 260 or not HOST.fullmatch(target):
        return None
    port = target.rpartition(":")[2] if ":" in target else ""
    return target if not port or 0 < int(port) < 65536 else None


def regular_files(workspace: Path) -> tuple[list[Path], list[Path]]:
    """The workspace's files that may be copied back, and the ones that may not, relative.

    Copied back are regular files by `lstat`, outside any `.git`. Refused are symlinks,
    FIFOs, sockets and devices, and the files that steer git (`.gitattributes`,
    `.gitmodules`, `.lfsconfig`) in any directory; a symlink to a directory is refused, not
    followed. Anything under a `.git` is neither. The names are the agent's, so they are
    untrusted text too. A path that can't be read or searched is an UnreadableWorkspace, with
    the path, not a gap in the list.
    """
    allowed: list[Path] = []
    rejected: list[Path] = []

    def unreadable(error: OSError) -> None:
        raise UnreadableWorkspace(
            f"can't read the workspace: {error.strerror}", relative_path(error.filename, workspace)
        ) from error

    for root, directories, names in os.walk(workspace, onerror=unreadable):
        here = Path(root)
        for directory in list(directories):
            path = here / directory
            if directory.lower() == ".git":
                directories.remove(directory)
            elif directory.lower() in GIT_STEERING or not stat.S_ISDIR(_lstat(path, workspace)):
                directories.remove(directory)
                rejected.append(path.relative_to(workspace))
        for name in names:
            path = here / name
            if name.lower() == ".git":
                continue  # a gitdir link, as in a submodule
            regular = name.lower() not in GIT_STEERING and stat.S_ISREG(_lstat(path, workspace))
            (allowed if regular else rejected).append(path.relative_to(workspace))
    return sorted(allowed), sorted(rejected)


def _lstat(path: Path, workspace: Path) -> int:
    """The mode of the path itself, not of what it links to."""
    try:
        return path.lstat().st_mode
    except OSError as error:
        raise UnreadableWorkspace(
            f"can't read the workspace: {error.strerror}", path.relative_to(workspace)
        ) from error


def relative_path(name: object, workspace: Path) -> Path | None:
    """A path an OSError names, relative to the workspace, or None when it isn't in it."""
    if not isinstance(name, (str, bytes)):
        return None
    path = Path(os.fsdecode(name))
    return path.relative_to(workspace) if path.is_relative_to(workspace) else None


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
        build = ("build", "--tag", tag, str(build_dir(name)))
        try:
            _call(runtime, *build, what=f"build the {name} image")
        except SandboxError as error:
            # The message keeps the last line, as records show it; the traceback, as CI's log
            # shows it, gets the build's tail, where apt's `E:` lines are.
            if error.output:
                error.add_note(f"The build's output ended with:\n{_tail(error.output)}")
            raise
        found = _call(runtime, "image", "inspect", "--format", "{{.Id}}", tag)
    image_id = found.stdout.strip().removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", image_id):
        raise SandboxError(f"the {name} image has no usable id: {image_id[:80]!r}")
    return Image(tag, image_id)


def runtime_env(environ: dict[str, str], token: str | None) -> dict[str, str]:
    """The environment of the runtime's own process: ours without credentials, plus the token,
    when there is one, under the one name the container is given."""
    env = child_env(environ)
    if token is not None:
        env[TOKEN_ENV] = token
    return env


def check_settings(settings: dict[str, str]) -> None:
    """Refuse a setting that isn't one the sandbox passes on, with a value it may take."""
    for name, value in settings.items():
        allowed = SETTINGS.get(name)
        if allowed is None or not isinstance(value, str) or not allowed.fullmatch(value):
            raise SandboxError(f"not a setting the sandbox passes on: {str(name)[:64]!r}")


def run_args(
    runtime: str,
    podman: bool,
    *,
    image: str,
    name: str,
    network: str,
    proxy_url: str,
    workspace: Path,
    hosts: Path,
    command: list[str],
    uid: int,
    gid: int,
    token: bool = True,
    settings: dict[str, str] | None = None,
    directory: str = ".",
    home: str | None = None,
) -> list[str]:
    """The command line that runs a command in the agent's container.

    It holds no secret: the token goes by name, from the runtime's environment, and only when
    `token` says so. `settings` are plain values the code chose. `hosts` is the file that
    becomes the container's /etc/hosts. `directory` is where the command runs, inside the
    workspace; `home` a volume of the sandbox's own for the home directory, else a fresh one.
    """
    check_settings(settings or {})
    workdir = WORK if directory == "." else f"{WORK}/{_inside_workspace(directory)}"
    # Not removed on exit: whether it started is read from its state before it is removed.
    args = [runtime, "run", "--name", name, "--label", LABEL]
    # The internal network's DNS server doesn't forward: podman's aardvark serves only the
    # network's container names for an `--internal` network. Under podman, resolv.conf
    # still names that server; the flag is there in case a runtime's server would forward.
    args += ["--network", network, "--dns", "127.0.0.1"]
    # The files the agent writes stay ours, so the workspace can be read and deleted.
    args += ["--user", f"{uid}:{gid}"]
    if podman:
        # keep-id maps our user to the same id inside; the host's environment and proxy
        # settings are not passed in, whatever containers.conf says.
        args += ["--userns=keep-id", "--env-host=false", "--http-proxy=false"]
        # No /etc/hosts entries of podman's own, such as host.containers.internal, and none
        # of the host's: without a hosts file, podman starts from a copy of the host's.
        args += ["--no-hosts"]
    args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "4096"]
    # A read-only root; the home directory, which holds every cache, is a fresh volume that
    # goes with the container, and /tmp is memory. Builds and tests run binaries from both.
    args += ["--read-only", "--tmpfs", f"{CONTAINER_TMP}:rw,exec,nosuid,nodev,mode=1777"]
    if home is None:
        args += ["--mount", f"type=volume,destination={HOME}"]
    else:
        if not re.fullmatch(r"sdlc-home-[0-9a-f]{8}-[0-9]{1,6}", home):
            raise SandboxError("not a home volume of the sandbox")
        args += ["--mount", f"type=volume,source={home},destination={HOME}"]
    args += ["--volume", f"{workspace}:{WORK}:Z", "--workdir", workdir]
    # The image's /etc/hosts is empty, and then not even localhost resolves for Go. A fixed
    # file names only localhost. Both runtimes leave a mounted /etc/hosts alone: podman
    # doesn't write into it, and docker doesn't mount its own file over it.
    args += ["--volume", f"{hosts}:/etc/hosts:ro,Z"]
    for variable in PROXY_VARIABLES:
        args += ["--env", f"{variable}={proxy_url}"]
    args += ["--env", f"NO_PROXY={NO_PROXY}", "--env", f"no_proxy={NO_PROXY}"]
    for name, value in sorted((settings or {}).items()):
        args += ["--env", f"{name}={value}"]
    if token:
        args += ["--env", TOKEN_ENV]
    return [*args, image, *command]


def _inside_workspace(directory: str) -> str:
    """A directory relative to the workspace's root, refused when it could leave it."""
    parts = directory.split("/")
    if (
        not directory
        or len(directory) > 500
        or not all(re.fullmatch(r"[A-Za-z0-9._+@-]+", p) and p not in (".", "..") for p in parts)
    ):
        raise SandboxError(f"not a directory of the workspace: {directory[:80]!r}")
    return directory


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
        self._secrets: set[str] = set()  # every token given to a run, to redact
        self._hosts_dir: Path | None = None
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

    @property
    def hosts(self) -> Path:
        if self._hosts_dir is None:
            raise SandboxError("the sandbox isn't started")
        return self._hosts_dir / "hosts"

    def _start(self) -> None:
        self._hosts_dir = Path(tempfile.mkdtemp(prefix="sdlc-sandbox-"))
        self.hosts.write_text(HOSTS)
        self.hosts.chmod(0o644)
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
            # The proxy's log is read for its readiness and its refusals. Podman's default
            # journald driver drops lines when journald rate-limits a busy run, so readiness
            # was never seen and refusals could go missing; a file log keeps every line.
            # Docker and podman both take `json-file`.
            "--log-driver",
            "json-file",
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

    def _wait_for_proxy(self, timeout: float = 90) -> None:
        # A prepare run starts the sandbox after other containers' builds and restores, when
        # the runtime can be slow: 15 seconds once wasn't enough.
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if READY in self.proxy_log():
                return
            time.sleep(0.2)
        state = _call(
            self.runtime, "inspect", "--format", "{{.State.Status}}", self.proxy_name, check=False
        ).stdout.strip()
        raise SandboxError(
            f"the proxy didn't start accepting connections in {timeout} seconds; "
            f"its container is {state[:40] or 'unknown'}"
        )

    def _stop(self) -> list[str]:
        problems = []
        for kind, name in reversed(self._created):
            command = {
                "container": _remove(name),
                "volume": ["volume", "rm", "--force", name],
            }.get(kind, ["network", "rm", name])
            result = _call(self.runtime, *command, check=False)
            if result.returncode != 0 and not _absent(result.stderr):
                problems.append(f"{kind} {name}: {_last_line(result.stderr)}")
        self._created.clear()
        if self._hosts_dir is not None:
            shutil.rmtree(self._hosts_dir, ignore_errors=True)
            self._hosts_dir = None
        return problems

    def run(
        self,
        workspace: Path,
        command: list[str],
        *,
        token: str | None,
        timeout: float | None = None,
        settings: dict[str, str] | None = None,
        directory: str = ".",
        home: str | None = None,
        sink: Sink | None = None,
    ) -> Result:
        """Run a command in a fresh agent container on the workspace, and return what it did.

        With `token` None, as for verification, the container gets no credential at all.
        `settings` are plain values the code chose, such as `GOTOOLCHAIN`. A non-zero exit is
        a result, not an error; a container that couldn't run or ran out of time is a
        SandboxError, which carries none of the container's output. With `sink`, each line of
        the container's output is handed to it, redacted, as it comes (`Sink`).
        """
        if self.agent is None or not self.proxy_url:
            raise SandboxError("the sandbox isn't started")
        if token is not None and not token.strip():
            raise SandboxError("no Claude token for the sandbox")
        check_settings(settings or {})
        if token is not None:
            self._secrets.update({token, token.strip()})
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
            hosts=self.hosts,
            command=command,
            uid=os.getuid(),
            gid=os.getgid(),
            token=token is not None,
            settings=settings,
            directory=directory,
            home=home,
        )
        self._created.append(("container", name))

        def redacted(stream: str, line: str | None) -> None:
            if sink is not None:
                sink(stream, None if line is None else redact(line, self._secrets))

        env = runtime_env(dict(os.environ), token)
        returncode, out, err = _bounded_run(args, env, timeout, redacted if sink else None)
        if returncode is None:
            # Its output isn't kept: it isn't redacted.
            if not self._remove(name):
                raise Lingering(
                    f"the sandbox ran out of time after {timeout} seconds, and its container "
                    "couldn't be removed"
                )
            raise SandboxError(f"the sandbox ran out of time after {timeout} seconds")
        # Whether the command ran, and how it exited, is the container's state, never its
        # output, which the command writes: a build can print a runtime's error line and exit
        # 125 too. The error goes last: its text can hold anything.
        state = _call(
            self.runtime,
            "inspect",
            "--format",
            "{{.State.StartedAt}}|{{.State.ExitCode}}|{{.State.Error}}",
            name,
            check=False,
        )
        started, _, rest = state.stdout.strip().partition("|")
        exit_code, _, error = rest.partition("|")
        # A container that couldn't be removed may still run, whatever its state said: it
        # still has the workspace mounted.
        if not self._remove(name):
            raise Lingering("the agent's container couldn't be removed")
        stdout, stderr = redact(out, self._secrets), redact(err, self._secrets)
        if state.returncode != 0 or not started or started.startswith("0001-01-01") or error:
            # The runtime's error line, which only the runtime wrote: the command never ran.
            raise SandboxError(f"the agent's container couldn't run: {_last_line(stderr)}")
        if exit_code != str(returncode):
            # The runtime failed after the command started, such as while waiting for it.
            raise SandboxError(
                f"the runtime exited {returncode}, but the container's command "
                f"{'exited ' + exit_code[:12] if exit_code else 'has no exit code'}"
            )
        return Result(returncode, stdout, stderr)

    def _remove(self, name: str) -> bool:
        """Remove a container of a run; one that can't be removed stays on the list, so
        leaving the sandbox tries again."""
        result = _call(self.runtime, *_remove(name), check=False)
        if result.returncode != 0 and not _absent(result.stderr):
            return False
        self._created.remove(("container", name))
        return True

    def volume(self) -> str:
        """A volume of the sandbox's own, which containers can share as their home directory,
        as a verification's commands do; removed with the sandbox."""
        self._runs += 1
        name = f"sdlc-home-{self._suffix}-{self._runs}"
        self._created.append(("volume", name))
        _call(self.runtime, "volume", "create", "--label", LABEL, name, what="create a volume")
        return name

    def withhold(self, values: Iterable[str]) -> None:
        """Redact these values too from everything the sandbox returns, without giving them to
        any container: the tokens of an agent step whose tree a verification builds."""
        self._secrets.update(v for value in values for v in (value, value.strip()) if v.strip())

    def proxy_log(self) -> str:
        """The proxy's log, redacted, up to PROXY_LOG_BYTES of each stream. The requests in it
        are the agent's: untrusted text."""
        return redact(self._proxy_output()[0], self._secrets)

    def refused(self) -> list[str]:
        """The hosts the proxy refused so far, each once, in order (see `refused_hosts`).
        Raises SandboxError when the log is too long to read whole: unknown, never a list."""
        log, complete = self._proxy_output()
        if not complete:
            raise SandboxError(PROXY_LOG_TOO_LONG)
        return refused_hosts(log, self._secrets)

    def refused_when_stopped(self) -> list[str]:
        """The hosts the proxy refused, read once the proxy has stopped, so its log is flushed
        and complete. After this the sandbox runs nothing more. Raises SandboxError when the
        proxy can't be stopped or its log read whole: what it refused is then unknown, never
        none."""
        if not self.proxy_url:
            raise SandboxError("the sandbox isn't started")
        _call(self.runtime, "stop", "--time", "10", self.proxy_name, what="stop the proxy")
        self.proxy_url = ""
        log, complete = self._proxy_output(check=True)
        if not complete:
            raise SandboxError(PROXY_LOG_TOO_LONG)
        return refused_hosts(log, self._secrets)

    def _proxy_output(self, *, check: bool = False) -> tuple[str, bool]:
        """The proxy's log, its stdout and then its stderr, and whether it was read whole."""
        code, stdout, stderr, complete = _read_logs(self.runtime, self.proxy_name, PROXY_LOG_BYTES)
        if check and complete and code != 0:
            raise SandboxError(f"couldn't read the proxy log: {_last_line(stderr or stdout)}")
        return stdout + "\n" + stderr, complete

    def tools(self) -> list[dict[str, str]]:
        if self.agent is None or self.proxy is None:
            raise SandboxError("the sandbox isn't started")
        return [
            {"name": "claude-code", "version": CLAUDE_CODE_VERSION, "image": self.agent.pinned},
            {"name": "go", "version": GO_VERSION, "image": self.agent.pinned},
            {"name": "dotnet-sdk", "version": DOTNET_SDK_VERSION, "image": self.agent.pinned},
            {"name": "python3", "version": PYTHON3_VERSION, "image": self.agent.pinned},
            {
                "name": PYTHON3_INTERPRETER,
                "version": PYTHON3_PACKAGES[PYTHON3_INTERPRETER],
                "image": self.agent.pinned,
            },
            {"name": "tinyproxy", "version": TINYPROXY_VERSION, "image": self.proxy.pinned},
        ]


def _call(
    runtime: str, *args: str, check: bool = True, what: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the container runtime; with `check`, a failure is a SandboxError."""
    try:
        result = subprocess.run(  # noqa: S603 - the configured container runtime
            [runtime, *args],
            env=child_env(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as error:
        raise SandboxError(f"the container runtime couldn't start: {error}") from error
    if check and result.returncode != 0:
        doing = what or f"{runtime} {' '.join(args[:2])}"
        failed = SandboxError(f"couldn't {doing}: {_last_line(result.stderr or result.stdout)}")
        failed.output = result.stderr or result.stdout
        raise failed
    return result


def _read_logs(runtime: str, container: str, limit: int) -> tuple[int, str, str, bool]:
    """A container's log as `<runtime> logs` gives it: the exit code, stdout and stderr, each
    read up to `limit` bytes, and whether both were read whole. A stream that is longer stops
    the command, so no more than that is ever held."""
    try:
        process = subprocess.Popen(  # noqa: S603 - the configured container runtime
            [runtime, "logs", container],
            env=child_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as error:
        raise SandboxError(f"the container runtime couldn't start: {error}") from error
    read: dict[str, bytes] = {}
    cut = threading.Event()

    def drain(name: str, stream: IO[bytes]) -> None:
        data = stream.read(limit + 1)
        if len(data) > limit:
            cut.set()
            process.kill()  # the other stream then ends too
            data = data[:limit]
        read[name] = data

    assert process.stdout is not None and process.stderr is not None  # noqa: S101 - PIPEs
    threads = [
        threading.Thread(target=drain, args=("stdout", process.stdout), daemon=True),
        threading.Thread(target=drain, args=("stderr", process.stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    code = process.wait()
    process.stdout.close()
    process.stderr.close()
    decoded = [read.get(n, b"").decode("utf-8", errors="replace") for n in ("stdout", "stderr")]
    return code, decoded[0], decoded[1], not cut.is_set()


# How much of each of a command's output streams is kept: the end of it. A command in the
# sandbox runs code an agent or a package wrote, which can print without end.
OUTPUT_BYTES = 5 * 1024 * 1024


def _bounded_run(
    args: list[str], env: dict[str, str], timeout: float | None, sink: Sink | None = None
) -> tuple[int | None, str, str]:
    """Run the runtime's command: its exit code, None when it ran out of time, and the last
    OUTPUT_BYTES of its stdout and stderr, decoded with errors replaced. With `sink`, each line
    is handed to it as it is read."""
    try:
        process = subprocess.Popen(  # noqa: S603 - fixed command; values are data
            args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except OSError as error:
        raise SandboxError(f"the container runtime couldn't start: {error}") from error
    kept: dict[str, bytes] = {}

    def drain(name: str, stream: IO[bytes]) -> None:
        tail = bytearray()
        skipping = False  # the rest of a line too long for the sink
        sinking = sink is not None  # until the sink fails: the stream is still read to its end
        while chunk := (stream.readline(LINE_BYTES + 1) if sink else stream.read(65536)):
            tail += chunk
            if len(tail) > 2 * OUTPUT_BYTES:
                del tail[:-OUTPUT_BYTES]
            if not sinking or sink is None:
                continue
            whole = chunk.endswith(b"\n")
            try:
                if not skipping:
                    line = chunk.removesuffix(b"\n").decode("utf-8", errors="replace")
                    sink(name, line if whole or len(chunk) <= LINE_BYTES else None)
            except Exception:  # a sink that fails must not stop the draining
                sinking = False
            skipping = not whole and (skipping or len(chunk) > LINE_BYTES)
        kept[name] = bytes(tail[-OUTPUT_BYTES:])

    assert process.stdout is not None and process.stderr is not None  # noqa: S101 - PIPEs
    threads = [
        threading.Thread(target=drain, args=("stdout", process.stdout), daemon=True),
        threading.Thread(target=drain, args=("stderr", process.stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        returncode: int | None = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        returncode = None
    for thread in threads:
        thread.join()
    process.stdout.close()
    process.stderr.close()
    decoded = [kept.get(n, b"").decode("utf-8", errors="replace") for n in ("stdout", "stderr")]
    return returncode, decoded[0], decoded[1]


def _remove(container: str) -> list[str]:
    """Remove a container, with its anonymous volumes: the home directory holds the agent's
    caches. Docker and podman both take `--volumes`."""
    return ["rm", "--force", "--volumes", container]


def _tail(output: str, lines: int = TAIL_LINES) -> str:
    """The last lines of a command's output that say something, each cut to 500 characters."""
    said = [
        line[-500:]
        for line in output.splitlines()
        if line.strip() and not line.startswith("Emulate Docker CLI")
    ]
    return "\n".join(said[-lines:]) if said else "no output"


def _last_line(output: str) -> str:
    lines = [
        line
        for line in output.splitlines()
        if line.strip() and not line.startswith("Emulate Docker CLI")
    ]
    return lines[-1][-500:] if lines else "no output"


def _absent(stderr: str) -> bool:
    return bool(re.search(r"no such|not found|no container|unknown network", stderr, re.I))
