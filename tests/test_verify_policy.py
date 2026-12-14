import os
import subprocess
from pathlib import Path

import pytest

from sdlc.verify_policy import (
    NO_POLICY,
    POLICY_PATH,
    Check,
    VerifyPolicyError,
    glob_matches,
    load_at,
    load_trial,
    parse,
)

TRIAL = Path(__file__).parents[1] / "policies" / "azure-egress-proxy.verify.json5"
CHECK = '{name: "x", run: ["python3", "s.py"], paths: ["a/**"]}'


def test_the_trial_file_loads():
    policy = load_trial(TRIAL)
    assert policy.source == {"source": "trial", "path": str(TRIAL)}
    assert policy.checks == (
        Check(
            "Go toolchain consistency",
            ("python3", "scripts/ci/check-go-toolchain.py"),
            ("proxy/go.mod", "**/Dockerfile*", ".github/workflows/**"),
        ),
    )


def test_a_missing_trial_file_fails(tmp_path):
    with pytest.raises(VerifyPolicyError, match="doesn't exist"):
        load_trial(tmp_path / "nope.json5")


def test_a_check_may_name_its_directory():
    [check] = parse(
        b'{checks: [{name: "x", run: ["make"], paths: ["**"], directory: "src/a"}]}', "t"
    )
    assert check.directory == "src/a"


def test_no_checks_is_a_policy_without_checks():
    assert parse(b"{}", "t") == ()
    assert parse(b"{checks: []}", "t") == ()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{checks: [], extends: ["x"]}', "unknown keys: ['extends']"),
        (
            '{checks: [{name: "x", run: ["a"], paths: ["b"], shell: true}]}',
            "unknown keys: ['shell']",
        ),
        ('{checks: [{name: "x", run: ["a"]}]}', "has no paths"),
        ('{checks: [{run: ["a"], paths: ["b"]}]}', "has no name"),
        ('{checks: {name: "x"}}', "checks isn't a list"),
        ('{checks: ["x"]}', "isn't an object"),
        ('{checks: [{name: 1, run: ["a"], paths: ["b"]}]}', "name isn't a plain name"),
        ('{checks: [{name: "x;y", run: ["a"], paths: ["b"]}]}', "name isn't a plain name"),
        ('{checks: [{name: "x", run: "python3 s.py", paths: ["b"]}]}', "run isn't a list"),
        ('{checks: [{name: "x", run: [], paths: ["b"]}]}', "run isn't a list"),
        ('{checks: [{name: "x", run: ["a", 1], paths: ["b"]}]}', "run isn't a list"),
        ('{checks: [{name: "x", run: ["a", ""], paths: ["b"]}]}', "run isn't a list"),
        ('{checks: [{name: "x", run: ["a"], paths: "b"}]}', "paths isn't a list"),
        ('{checks: [{name: "x", run: ["a"], paths: []}]}', "paths isn't a list"),
        ('{checks: [{name: "x", run: ["a"], paths: ["b"], directory: 3}]}', "directory isn't"),
        ('{checks: [{name: "x", run: ["a"], paths: ["b"], directory: "../up"}]}', "directory"),
        ('{checks: [{name: "x", run: ["a"], paths: ["b"], directory: "/abs"}]}', "directory"),
        ('{checks: [{name: "x", run: ["a"], paths: ["b"], directory: "a/./b"}]}', "directory"),
        (f"{{checks: [{CHECK}, {CHECK}]}}", "names a check twice"),
        (f"{{checks: [{CHECK}], checks: []}}", "can't be parsed"),
        ('{checks: [{name: "x", run: ["a"], run: ["b"], paths: ["c"]}]}', "can't be parsed"),
        ('{checks: [{name: "x", run: ["python3", "../s.py"], paths: ["b"]}]}', "`..`"),
        ('{checks: [{name: "x", run: ["python3", "a/../s.py"], paths: ["b"]}]}', "`..`"),
        ('{checks: [{name: "x", run: ["python3", "--s=../s.py"], paths: ["b"]}]}', "`..`"),
        ('{checks: [{name: "x", run: ["python3", "/work/s.py"], paths: ["b"]}]}', "/work"),
        ('{checks: [{name: "x", run: ["python3", "--s=/work/s.py"], paths: ["b"]}]}', "/work"),
        ("[]", "isn't an object"),
        ("{checks: [", "can't be parsed"),
    ],
)
def test_a_policy_that_isnt_followed_fails(text, message):
    with pytest.raises(VerifyPolicyError, match=message.replace("[", r"\[").replace("]", r"\]")):
        parse(text.encode(), "t")


@pytest.mark.parametrize(
    "pattern", ["/abs", "../up", "a/../b", "a//b", "[ab]", "{a,b}", "!a", "a\\b", "a**", "**b/c"]
)
def test_a_glob_the_system_cant_match_fails(pattern):
    text = f'{{checks: [{{name: "x", run: ["a"], paths: ["{pattern}"]}}]}}'.replace("\\", "\\\\")
    with pytest.raises(VerifyPolicyError, match="isn't a glob the system matches"):
        parse(text.encode(), "t")


def test_a_policy_too_big_fails():
    with pytest.raises(VerifyPolicyError, match="over"):
        parse(b"{checks: []}" + b" " * 70000, "t")


def test_a_policy_that_isnt_utf8_fails():
    with pytest.raises(VerifyPolicyError, match="can't be parsed"):
        parse(b"{checks: [\xff]}", "t")


@pytest.mark.parametrize(
    ("pattern", "path", "matches"),
    [
        ("proxy/go.mod", "proxy/go.mod", True),
        ("proxy/go.mod", "proxy/go.sum", False),
        ("proxy/go.mod", "other/proxy/go.mod", False),
        ("**/Dockerfile*", "Dockerfile", True),
        ("**/Dockerfile*", "proxy/Dockerfile", True),
        ("**/Dockerfile*", "a/b/Dockerfile.dev", True),
        ("**/Dockerfile*", "a/b/NotDockerfile", False),
        ("**/Dockerfile*", "Dockerfile/x", False),
        (".github/workflows/**", ".github/workflows/ci.yml", True),
        (".github/workflows/**", ".github/workflows/sub/x.yml", True),
        (".github/workflows/**", ".github/workflowsx/ci.yml", False),
        (".github/workflows/**", ".github/ci.yml", False),
        ("src/*.cs", "src/a.cs", True),
        ("src/*.cs", "src/a/b.cs", False),
        ("src/?.cs", "src/a.cs", True),
        ("src/?.cs", "src/ab.cs", False),
        ("a.b", "aXb", False),
        ("a+b", "a+b", True),
        (".github/workflows/**", ".github/workflows/a\nb.yml", True),
        (".github/workflows/**", ".github/workflows", False),
        ("**/Dockerfile*", "a\nb/Dockerfile", True),
    ],
)
def test_globs_match_whole_paths(pattern, path, matches):
    assert glob_matches(pattern, path) is matches
    assert Check("x", ("a",), (pattern,)).matches(path) is matches


# Read from the scanned commit, whatever the branch holds


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def policy(path, name):
    (path / ".github").mkdir(exist_ok=True)
    (path / POLICY_PATH).write_text(f'{{checks: [{{name: "{name}", run: ["a"], paths: ["**"]}}]}}')


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "subject"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    return path


def test_the_policy_is_read_from_the_scanned_commit(repository):
    policy(repository, "scanned")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "scanned")
    scanned = git(repository, "rev-parse", "HEAD")
    # The branch changes the policy, and the working tree changes it again.
    git(repository, "checkout", "-q", "-b", "sdlc/integration")
    policy(repository, "changed-on-the-branch")
    git(repository, "commit", "-qam", "weaken")
    policy(repository, "changed-in-the-tree")
    loaded = load_at(repository, scanned)
    assert loaded.source == {"source": "subject", "path": POLICY_PATH}
    assert [c.name for c in loaded.checks] == ["scanned"]


def test_no_policy_file_declares_no_checks(repository):
    (repository / "README").write_text("x")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "c")
    assert load_at(repository, git(repository, "rev-parse", "HEAD")) == NO_POLICY


def test_a_policy_that_isnt_a_regular_file_fails(repository):
    (repository / ".github").mkdir()
    (repository / POLICY_PATH).symlink_to("/etc/passwd")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "c")
    with pytest.raises(VerifyPolicyError, match="isn't a regular file"):
        load_at(repository, git(repository, "rev-parse", "HEAD"))


def test_a_github_directory_that_is_a_link_fails(repository, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (repository / ".github").symlink_to(tmp_path / "elsewhere")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "c")
    with pytest.raises(VerifyPolicyError, match="isn't a directory"):
        load_at(repository, git(repository, "rev-parse", "HEAD"))


def test_the_policy_is_read_as_bytes(repository):
    policy(repository, "café")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "c")
    with pytest.raises(VerifyPolicyError, match="name isn't a plain name"):
        load_at(repository, git(repository, "rev-parse", "HEAD"))


def test_a_commit_that_isnt_a_hash_fails(repository):
    with pytest.raises(VerifyPolicyError, match="isn't a full commit hash"):
        load_at(repository, "--output=/tmp/x")


def test_an_unknown_commit_fails(repository):
    with pytest.raises(VerifyPolicyError, match="can't read"):
        load_at(repository, "a" * 40)
