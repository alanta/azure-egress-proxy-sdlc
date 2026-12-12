"""What a repair gives the agent besides the unit: the delivered change's diff and
the failed checks' output.

The output is untrusted: CI ran code that an agent or upstream wrote. It is read with the scan's
read-only token, never the machine token. GitHub serves a public repository's job logs to any
signed-in reader and to no anonymous one, and only for a GitHub Actions job, whose id is its
check run's. The logs endpoint answers with a redirect to a signed download URL, which is
used only when it is https on one of LOG_HOSTS, and fetched without any credential and without
following a further redirect.

Only failed checks are kept, at most MAX_CHECKS. Each log is cut to the part that ends at its
last `##[error]` line, when it has one, then to its last LOG_CHARS characters, and all of them
together to LOGS_CHARS; a cut says so. ANSI escapes, control and format characters, and the
runner's timestamps are stripped, and the value of every token the run knows is redacted. A
log that can't be read is unavailable, with no reason given to the agent; the repair still
runs with the checks' names and conclusions, and the record says the output was unavailable.

The diff is the delivered change against the scanned commit, from host git, cut to DIFF_CHARS.
None of this reaches the record; it is put in the prompt as escaped JSON data.
"""

import http.client
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from sdlc import dependabot, sandbox
from sdlc.ci import Get
from sdlc.dependabot import API
from sdlc.dependabot import Unavailable as _Unavailable
from sdlc.prepare_record import FAILED
from sdlc.subject import SAFE, SubjectError, git_env

# Bounds on what the agent is given.
MAX_CHECKS = 10
NAME_CHARS = 200
LOG_CHARS = 8_000
LOGS_CHARS = 32_000
# Less room than this left for the output in all, and no further log is read.
MIN_OUTPUT = 500
DIFF_CHARS = 60_000
# Bounds on what is downloaded of one log: more is unavailable; only its tail is kept.
LOG_DOWNLOAD = 20 * 1024 * 1024
LOG_WINDOW = 256 * 1024
# The whole download, from its request to its last byte, takes TIMEOUT seconds at most.
TIMEOUT = 30
CHUNK = 64 * 1024

# Whether the agent got the failed checks' output: of every one, of some, or of none.
READ = "read"
PARTIAL = "partial"
UNAVAILABLE = "unavailable"

ERROR_LINE = "##[error]"
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?", re.MULTILINE)
_KEPT_CONTROLS = ("\n", "\t")

# The hosts GitHub serves a job's log from, by their domain.
LOG_HOSTS = (".actions.githubusercontent.com", ".blob.core.windows.net")

# Downloads a log from a signed URL, without a credential. Raises Unavailable.
Download = Callable[[str], bytes]


class Unavailable(Exception):
    """A log can't be read."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def download(url: str) -> bytes:
    """The tail of a log, LOG_WINDOW bytes at most, from a signed https URL, with no credential
    and no redirect followed. Raises Unavailable when it can't be read, or is longer than
    LOG_DOWNLOAD, or takes longer than TIMEOUT in all."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise Unavailable("the log's download URL isn't https")
    request = urllib.request.Request(url)  # noqa: S310 - https only, checked above
    deadline = time.monotonic() + TIMEOUT
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            if response.status != 200:
                raise Unavailable(f"the log's download answered {response.status}")
            tail = b""
            size = 0
            while chunk := response.read(CHUNK):
                if time.monotonic() > deadline:
                    raise Unavailable(f"the log took longer than {TIMEOUT} seconds")
                size += len(chunk)
                if size > LOG_DOWNLOAD:
                    raise Unavailable(f"the log is longer than {LOG_DOWNLOAD} bytes")
                tail = (tail + chunk)[-LOG_WINDOW:]
            return tail
    except urllib.error.HTTPError as error:
        raise Unavailable(f"the log's download answered {error.code}") from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise Unavailable("the log couldn't be downloaded") from error


def failed_output(
    repository: str,
    runs: list[dict[str, Any]],
    token: str | None,
    *,
    get: Get,
    fetch: Download = download,
    tokens: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], str]:
    """The failed checks among `runs` (as `ci.read` gives them), at most MAX_CHECKS, each with
    its name, conclusion and output (None when it couldn't be read), and whether the output
    of all of them, some or none was read. `token` is the scan's read-only token."""
    failed = [r for r in runs if r.get("conclusion") in FAILED][:MAX_CHECKS]
    secrets = [t for t in tokens if t and t.strip()]
    checks = []
    room = LOGS_CHARS
    for run in failed:
        name = run["name"]
        shown = name if len(name) <= NAME_CHARS else name[:NAME_CHARS] + "[cut]"
        check: dict[str, Any] = {"name": shown, "conclusion": run["conclusion"], "output": None}
        if room >= MIN_OUTPUT and token and run.get("id") is not None:
            try:
                raw = _log(repository, run["id"], token, get, fetch)
            except (Unavailable, _Unavailable):
                raw = None
            if raw is not None:
                text = excerpt(sandbox.redact(clean(raw), secrets), min(LOG_CHARS, room))
                room -= len(text)
                check["output"] = text
        checks.append(check)
    read = sum(c["output"] is not None for c in checks)
    state = READ if checks and read == len(checks) else PARTIAL if read else UNAVAILABLE
    return checks, state


def _log(repository: str, job: int, token: str, get: Get, fetch: Download) -> str:
    """A GitHub Actions job's log, as text. Raises Unavailable."""
    url = f"{API}/repos/{repository}/actions/jobs/{job}/logs"
    try:
        response = get(url, token, max_bytes=LOG_DOWNLOAD)
    except dependabot.TooLong as error:
        raise Unavailable(f"the log is longer than {LOG_DOWNLOAD} bytes") from error
    except (OSError, http.client.HTTPException) as error:
        raise Unavailable("GitHub's API couldn't be reached") from error
    if response.status == 200:
        body = response.body[-LOG_WINDOW:]
    elif response.status in (301, 302, 303, 307, 308) and response.headers.get("location"):
        location = response.headers["location"]
        if not _log_host(location):
            raise Unavailable("the log's download URL isn't https on GitHub's log hosts")
        body = fetch(location)
    else:
        raise Unavailable(f"GitHub answered {response.status}")
    return body.decode("utf-8", errors="replace")


def _log_host(url: str) -> bool:
    """Whether `url` is https on one of GitHub's log hosts."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and host.endswith(LOG_HOSTS)


def clean(text: str) -> str:
    """The text without ANSI escapes, carriage returns, control or format characters (tabs
    and newlines kept), or the runner's timestamp at the start of each line."""
    text = _ESCAPES.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(
        c
        for c in text
        if c in _KEPT_CONTROLS or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
    )
    return _TIMESTAMP.sub("", text)


def excerpt(text: str, limit: int) -> str:
    """The part of a cleaned log up to its last `##[error]` line, when it has one, cut to its
    last `limit` characters at a line's start, saying how much was cut."""
    at = text.rfind(ERROR_LINE)
    if at >= 0:
        end = text.find("\n", at)
        text = text if end < 0 else text[:end]
    if len(text) <= limit:
        return text
    note = f"[{len(text)} characters, the first ones cut]\n"
    if limit <= len(note):
        return note[:limit]
    kept = text[len(text) - (limit - len(note)) :]
    if "\n" in kept:
        kept = kept[kept.index("\n") + 1 :]
    return note + kept


def diff(checkout: Path, base: str, head: str) -> str:
    """The change from `base` to `head` in the host's checkout, as git shows it without any
    configured driver, cut to DIFF_CHARS, saying so. Raises SubjectError when git fails."""
    result = subprocess.run(  # noqa: S603 - fixed git command, commits are data
        [  # noqa: S607 - git from PATH
            "git",
            *SAFE,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            base,
            head,
            "--",
        ],
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError("git diff failed")
    text = clean(result.stdout.decode("utf-8", errors="replace"))
    if len(text) <= DIFF_CHARS:
        return text
    kept = text[:DIFF_CHARS]
    kept = kept[: kept.rfind("\n") + 1] if "\n" in kept else kept
    return f"{kept}[the diff has {len(text)} characters; the rest is cut]\n"
