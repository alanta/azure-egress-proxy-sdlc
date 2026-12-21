"""The subject repository: resolve a ref to a commit and check that commit out to throw away.

The subject is only ever read. Its clone lives in a temporary directory that is removed when
the scan ends, and nothing is pushed or configured on the remote. Git runs without the
user's or the system's configuration, so URL rewrites, credential helpers and hooks set up
for daily work can't change what the scan sees.
"""

import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

COMMIT = re.compile(r"^[0-9a-f]{40}$")


class SubjectError(Exception):
    """The subject repository or ref can't be read."""


@dataclass(frozen=True)
class Revision:
    repository: str
    ref: str
    commit: str


def github_url(repository: str) -> str:
    return f"https://github.com/{repository}.git"


# Variables of our environment that no child process gets: credentials (the tokens of the scan,
# the machine account and Claude among them), and settings that would steer Claude Code. A
# child that needs a credential is given it by name, deliberately.
WITHHELD = re.compile(
    r"^(ANTHROPIC_|CLAUDE|GITHUB_|GH_|SDLC_.*TOKEN)|TOKEN|SECRET|PASSWORD|API_KEY", re.IGNORECASE
)

# Options every git command runs with: git config in a repository the host didn't write, such
# as a checkout a container could reach, may name an fsmonitor or hooks, which git would run.
# No user's exclude or attributes file either: git reads `$XDG_CONFIG_HOME/git/ignore` and
# `.../attributes` even without global config, and what git ignores and stages, and how, must
# be the repository's own rules.
SAFE = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.excludesFile=/dev/null",
    "-c",
    "core.attributesFile=/dev/null",
)


def child_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment of a child process: ours, or `environ`, without any credential."""
    environ = dict(os.environ) if environ is None else environ
    return {k: v for k, v in environ.items() if not WITHHELD.search(k)}


def git_env(**deliberate: str) -> dict[str, str]:
    """The environment git runs in: the caller's without credentials and without any GIT_
    variable it set, such as GIT_DIR, GIT_INDEX_FILE, GIT_CONFIG_* or an author's name or
    date, and without the user's or the system's configuration. Only the variables given
    here are added, such as the one credential a push needs."""
    return {
        **{k: v for k, v in child_env().items() if not k.startswith("GIT_")},
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        **deliberate,
    }


def _git(*args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(  # noqa: S603 - fixed git command, arguments are data
        ["git", *SAFE, *args],  # noqa: S607 - git from PATH, like any developer tool
        cwd=cwd,
        env=git_env(**(env or {})),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        # The command, after any `-c name=value` options.
        command = next(
            (a for i, a in enumerate(args) if a != "-c" and args[i - 1 : i] != ("-c",)), ""
        )
        raise SubjectError(f"git {command} failed: {result.stderr.strip()}")
    return result.stdout


def git_blob(checkout: Path, spec: str) -> bytes:
    """A file of the checkout's repository as git stores it, as bytes: by a blob's id or
    `commit:path`. Raises SubjectError when git can't read it."""
    result = subprocess.run(  # noqa: S603 - fixed git command, the object is data
        ["git", *SAFE, "cat-file", "blob", spec],  # noqa: S607 - git from PATH
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError(f"git cat-file failed for {spec}")
    return result.stdout


def commit_as(checkout: Path, identity: tuple[str, str], *args: str) -> str:
    """Run a git command that makes commits, such as `commit` or `cherry-pick`, in the checkout,
    with `identity` as their author and committer, unsigned and with no hooks: every commit a
    prepare run makes goes through here. Raises SubjectError."""
    name, email = identity
    return _git(
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.hooksPath=/dev/null",
        *args,
        cwd=checkout,
        env={
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        },
    )


def resolve(repository: str, ref: str, url: str | None = None) -> Revision:
    """Resolve a branch, tag or full commit hash to the commit it names right now."""
    url = url or github_url(repository)
    if COMMIT.match(ref):
        # A full hash names itself; checkout() fails if the remote doesn't have it.
        return Revision(repository, ref, ref)

    listing = _git(
        "ls-remote", url, f"refs/heads/{ref}", f"refs/tags/{ref}", f"refs/tags/{ref}^{{}}"
    )
    refs = {}
    for line in listing.splitlines():
        commit, name = line.split("\t")
        refs[name] = commit
    # An annotated tag lists both the tag object and, with ^{}, the commit it points to.
    if f"refs/heads/{ref}" in refs:
        return Revision(repository, ref, refs[f"refs/heads/{ref}"])
    for name in (f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}"):
        if name in refs:
            return Revision(repository, ref, refs[name])
    raise SubjectError(f"{repository} has no branch or tag named {ref!r}")


@contextmanager
def checkout(
    revision: Revision, url: str | None = None, *, history: bool = False
) -> Iterator[Path]:
    """Yield a directory holding exactly that commit; it is deleted afterwards. With history,
    it has the commit's ancestors too, so a branch built on it can be pushed to a fork that
    doesn't have the commit yet."""
    url = url or github_url(revision.repository)
    with tempfile.TemporaryDirectory(prefix="sdlc-subject-") as tmp:
        path = Path(tmp)
        _git("init", "--quiet", cwd=path)
        depth = [] if history else ["--depth=1"]
        _git("fetch", "--quiet", *depth, url, revision.commit, cwd=path)
        _git("checkout", "--quiet", "--detach", "FETCH_HEAD", cwd=path)
        head = _git("rev-parse", "HEAD", cwd=path).strip()
        if head != revision.commit:
            raise SubjectError(f"checked out {head}, expected {revision.commit}")
        yield path
