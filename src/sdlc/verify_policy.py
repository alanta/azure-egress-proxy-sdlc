"""The subject's verification policy: the checks it declares for verification (design decision 6).

The policy is a JSON5 file with one key, `checks`: a list of checks, each with
- `name`: what the record and the report call it;
- `run`: the command as an argument list, which runs without a shell;
- `paths`: globs, relative to the checkout's root, of the paths whose change runs the check;
- `directory` (optional): where it runs, relative to the checkout's root.

It is read from the subject at the scanned commit, as `.github/update-verify.json5`, never from a
branch, so a change can't rewrite the checks that judge it; or from a trial file
(`--trial-verify`), as `--trial-policy` stands in for the update policy. It is read strictly:
an unknown key, a wrong type or a glob this module can't match fails the run before anything is
applied, instead of a check being skipped by guesswork.

Globs match a whole path, `/`-separated: `*` and `?` match within one path segment, and a `**`
segment matches any number of segments, none included, or one or more when it is last:
`**/Dockerfile*` matches `Dockerfile` and `proxy/Dockerfile.dev`, and `.github/workflows/**`
every file under that directory.

A policy that can't be read stops the whole run, closing the PRs of units that are gone
included: nothing is applied, pushed or closed on a policy the system can't follow.
"""

import re
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

import json5

from sdlc.subject import SAFE, SubjectError, _git, git_env

POLICY_PATH = ".github/update-verify.json5"
KEYS = {"checks"}
CHECK_KEYS = {"name", "run", "paths", "directory"}
REQUIRED = ("name", "run", "paths")
# Bounds on what a policy may hold, which the record and the report repeat.
MAX_CHECKS = 50
MAX_ARGUMENTS = 50
MAX_TEXT = 500
MAX_NAME = 100
MAX_BYTES = 64 * 1024
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()/:+-]*")
# What a glob segment may hold: no character classes, braces or negation, which would need a
# matcher of their own.
SEGMENT = re.compile(r"[A-Za-z0-9._*?+-]+")


class VerifyPolicyError(Exception):
    """The verification policy can't be read, or holds something the system doesn't follow."""


@dataclass(frozen=True)
class Check:
    name: str
    run: tuple[str, ...]
    paths: tuple[str, ...]
    directory: str | None = None

    def matches(self, path: str) -> bool:
        """Whether a changed path, relative to the checkout's root, runs this check."""
        return any(glob_matches(pattern, path) for pattern in self.paths)


@dataclass(frozen=True)
class VerifyPolicy:
    source: dict[str, str]  # {"source": "subject" | "trial" | "none", "path": ...}
    checks: tuple[Check, ...] = ()


NO_POLICY = VerifyPolicy({"source": "none"})


def load_trial(path: Path) -> VerifyPolicy:
    """The policy in a trial file."""
    where = str(path)
    if not path.is_file():
        raise VerifyPolicyError(f"trial verification policy {where} doesn't exist")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise VerifyPolicyError(
            f"trial verification policy {where} can't be read: {error}"
        ) from error
    return VerifyPolicy({"source": "trial", "path": where}, parse(data, where))


def load_at(checkout: Path, commit: str) -> VerifyPolicy:
    """The policy at a commit of the checkout, as git holds it: whatever the working tree or a
    branch says. No policy file is no declared checks."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise VerifyPolicyError(f"{commit[:80]!r} isn't a full commit hash")
    try:
        listed = _git("ls-tree", "-z", commit, "--", POLICY_PATH, cwd=checkout)
        directory = _git(
            "ls-tree",
            "-z",
            commit,
            "--",
            PurePosixPath(POLICY_PATH).parent.as_posix(),
            cwd=checkout,
        )
    except SubjectError as error:
        raise VerifyPolicyError(f"can't read {POLICY_PATH} at {commit}: {error}") from error
    if not listed:
        # A `.github` that is a link or a file would hide a policy git can't list.
        if directory and directory.split(" ", 2)[1] != "tree":
            raise VerifyPolicyError(f".github at {commit} isn't a directory")
        return NO_POLICY
    mode, kind, rest = listed.split(" ", 2)
    if kind != "blob" or mode not in ("100644", "100755"):
        raise VerifyPolicyError(f"{POLICY_PATH} at {commit} isn't a regular file")
    blob = rest.split("\t", 1)[0]
    data = _blob(checkout, blob, f"{POLICY_PATH} at {commit}")
    source = {"source": "subject", "path": POLICY_PATH}
    return VerifyPolicy(source, parse(data, f"{POLICY_PATH} at {commit}"))


def entry_at(checkout: Path, commit: str, path: str) -> tuple[bytes, bool] | str | None:
    """What a commit has at a path: a regular file's bytes and whether it is executable,
    "tree" for a directory, "other" for a link or a submodule, None for nothing. Raises
    SubjectError when git can't say."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit) or not _relative(path):
        raise SubjectError(f"can't look up {path[:80]!r} at {commit[:80]!r}")
    # Literally: an argument such as `:(glob)*` names a path, never pathspec magic.
    literal = {"GIT_LITERAL_PATHSPECS": "1"}
    listed = _git("ls-tree", "-z", commit, "--", path, cwd=checkout, env=literal)
    if not listed:
        return None
    mode, kind, rest = listed.split(" ", 2)
    if rest.split("\t", 1)[1] != path + "\0":
        return None
    if kind == "tree":
        return "tree"
    if kind != "blob" or mode not in ("100644", "100755"):
        return "other"
    try:
        return _blob(checkout, rest.split("\t", 1)[0], f"{path} at {commit}"), mode == "100755"
    except VerifyPolicyError as error:
        raise SubjectError(str(error)) from error


def _blob(checkout: Path, blob: str, where: str) -> bytes:
    """A blob's bytes as git stores them: no decoding, no filters."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", blob):
        raise VerifyPolicyError(f"can't read {where}: git listed no object")
    try:
        result = subprocess.run(  # noqa: S603 - fixed git command, arguments are data
            ["git", *SAFE, "cat-file", "blob", blob],  # noqa: S607 - git from PATH
            cwd=checkout,
            env=git_env(),
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise VerifyPolicyError(f"can't read {where}: {error}") from error
    if result.returncode != 0:
        raise VerifyPolicyError(f"can't read {where}: git cat-file failed")
    return result.stdout


def parse(data: bytes, where: str) -> tuple[Check, ...]:
    """The checks of a policy file's content, read strictly."""
    if len(data) > MAX_BYTES:
        raise VerifyPolicyError(f"verification policy {where} is over {MAX_BYTES} bytes")
    try:
        # Strictly: a key given twice would otherwise take its last value without a word.
        config = json5.loads(data.decode("utf-8"), allow_duplicate_keys=False)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise VerifyPolicyError(f"verification policy {where} can't be parsed: {error}") from error
    if not isinstance(config, dict):
        raise VerifyPolicyError(f"verification policy {where} isn't an object")
    unknown = sorted(str(key)[:40] for key in config if key not in KEYS)
    if unknown:
        raise VerifyPolicyError(f"verification policy {where} has unknown keys: {unknown}")
    checks = config.get("checks", [])
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS:
        raise VerifyPolicyError(
            f"verification policy {where}: checks isn't a list of at most {MAX_CHECKS}"
        )
    parsed = tuple(_check(check, f"{where}, check {i + 1}") for i, check in enumerate(checks))
    names = [check.name for check in parsed]
    if len(set(names)) != len(names):
        raise VerifyPolicyError(f"verification policy {where} names a check twice")
    return parsed


def _check(check: Any, where: str) -> Check:
    if not isinstance(check, dict):
        raise VerifyPolicyError(f"{where} isn't an object")
    unknown = sorted(str(key)[:40] for key in check if key not in CHECK_KEYS)
    if unknown:
        raise VerifyPolicyError(f"{where} has unknown keys: {unknown}")
    missing = [key for key in REQUIRED if key not in check]
    if missing:
        raise VerifyPolicyError(f"{where} has no {', '.join(missing)}")
    name = check["name"]
    if not isinstance(name, str) or len(name) > MAX_NAME or not NAME.fullmatch(name):
        raise VerifyPolicyError(f"{where}: name isn't a plain name of at most {MAX_NAME}")
    run = _strings(check["run"], f"{where}: run", MAX_ARGUMENTS)
    if any(".." in re.split(r"[/=]", argument) for argument in run):
        # Verification puts the scanned commit's file at each path an argument names; one
        # that leaves its directory is refused rather than resolved.
        raise VerifyPolicyError(f"{where}: run has an argument with a `..` component")
    if any(
        value == "/work" or value.startswith("/work/")
        for argument in run
        for value in (argument, *argument.split("=", 1)[1:])
    ):
        # The tree's path in the container: a script named so would be the change's copy.
        raise VerifyPolicyError(f"{where}: run names a path in /work; name it relative instead")
    paths = _strings(check["paths"], f"{where}: paths", MAX_ARGUMENTS)
    for pattern in paths:
        if not _valid_glob(pattern):
            raise VerifyPolicyError(f"{where}: {pattern[:80]!r} isn't a glob the system matches")
    directory = check.get("directory")
    if directory is not None and not (
        isinstance(directory, str) and len(directory) <= MAX_TEXT and _relative(directory)
    ):
        raise VerifyPolicyError(f"{where}: directory isn't a path inside the checkout")
    return Check(name, run, paths, directory)


def _strings(value: Any, where: str, most: int) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not 0 < len(value) <= most
        or not all(isinstance(v, str) and 0 < len(v) <= MAX_TEXT and "\0" not in v for v in value)
    ):
        raise VerifyPolicyError(f"{where} isn't a list of 1 to {most} non-empty strings")
    return tuple(value)


def _relative(path: str) -> bool:
    """Whether a path is relative, `/`-separated and stays inside the checkout."""
    parts = path.split("/")
    return (
        bool(path)
        and "\\" not in path
        and "\0" not in path
        and not path.startswith("/")
        and all(part not in ("", ".", "..") for part in parts)
    )


def _valid_glob(pattern: str) -> bool:
    return _relative(pattern) and all(
        part == "**" or ("**" not in part and SEGMENT.fullmatch(part))
        for part in pattern.split("/")
    )


@cache
def _glob_regex(pattern: str) -> re.Pattern[str]:
    regex = ""
    parts = pattern.split("/")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == "**":
            # Last, one or more segments; elsewhere, none or more. `[^/]` matches a newline,
            # which a git path may hold, where `.` wouldn't.
            regex += "(?:[^/]+/)*[^/]+" if last else "(?:[^/]+/)*"
            continue
        regex += "".join(
            "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in part
        )
        if not last:
            regex += "/"
    return re.compile(regex)


def glob_matches(pattern: str, path: str) -> bool:
    """Whether a `/`-separated path relative to the checkout's root matches a policy glob."""
    return bool(_glob_regex(pattern).fullmatch(PurePosixPath(path).as_posix()))
