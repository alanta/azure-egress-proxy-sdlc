import subprocess
from pathlib import Path

import pytest

from sdlc.subject import Revision, SubjectError, checkout, resolve


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A local repository standing in for the subject on GitHub."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "go.mod").write_text("go 1.25.14\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    first = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "v0.1.0")
    git(repo, "tag", "--annotate", "v0.1.1", "-m", "annotated")
    (repo / "go.mod").write_text("go 1.27.1\n")
    git(repo, "commit", "--quiet", "-am", "second")
    second = git(repo, "rev-parse", "HEAD")
    return repo, first, second


def test_branch_resolves_to_its_current_commit(origin):
    repo, _, second = origin
    assert resolve("alanta/demo", "main", url=str(repo)) == Revision("alanta/demo", "main", second)


@pytest.mark.parametrize("tag", ["v0.1.0", "v0.1.1"])
def test_tags_resolve_to_the_commit_not_the_tag_object(origin, tag):
    repo, first, _ = origin
    assert resolve("alanta/demo", tag, url=str(repo)).commit == first


def test_full_hash_names_itself(origin):
    repo, first, _ = origin
    assert resolve("alanta/demo", first, url=str(repo)).commit == first


def test_unknown_ref_fails(origin):
    repo, _, _ = origin
    with pytest.raises(SubjectError, match="no branch or tag named 'nope'"):
        resolve("alanta/demo", "nope", url=str(repo))


def test_checkout_holds_exactly_that_commit_and_is_removed(origin):
    repo, first, _ = origin
    with checkout(Revision("alanta/demo", "v0.1.0", first), url=str(repo)) as path:
        assert (path / "go.mod").read_text() == "go 1.25.14\n"
        kept = Path(path)
    assert not kept.exists()


def test_checkout_of_a_commit_the_remote_lacks_fails_and_cleans_up(origin, tmp_path):
    repo, _, _ = origin
    missing = Revision("alanta/demo", "x", "0" * 40)
    before = set(Path(tmp_path).iterdir())
    with pytest.raises(SubjectError), checkout(missing, url=str(repo)):
        pass
    assert set(Path(tmp_path).iterdir()) == before


def test_checkout_leaves_the_origin_untouched(origin):
    repo, _, second = origin
    status_before = git(repo, "status", "--porcelain")
    with checkout(Revision("alanta/demo", "main", second), url=str(repo)):
        pass
    assert git(repo, "rev-parse", "HEAD") == second
    assert git(repo, "status", "--porcelain") == status_before


# The tokens a prepare run holds, as its environment has them.
SECRETS = {
    "SDLC_GITHUB_TOKEN": "github_pat_read-token-for-tests",
    "SDLC_MACHINE_TOKEN": "ghp_machine-token-for-tests",
    "SDLC_CLAUDE_TOKEN": "sk-ant-oat01-claude-token-for-tests",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-oauth-token-for-tests",
}


def test_children_get_no_token_from_our_environment(monkeypatch):
    from sdlc.subject import child_env, git_env

    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SDLC_CONTAINER_RUNTIME", "podman")
    for env in (child_env(), git_env()):
        assert not set(env) & set(SECRETS)
        assert not set(env.values()) & set(SECRETS.values())
        assert env["SDLC_CONTAINER_RUNTIME"] == "podman"
    # Only a credential given deliberately, as to the one push, is there.
    given = SECRETS["SDLC_MACHINE_TOKEN"]
    assert git_env(SDLC_MACHINE_TOKEN=given)["SDLC_MACHINE_TOKEN"] == given


def test_container_runs_get_no_token_and_no_writable_git(monkeypatch, tmp_path):
    from sdlc import coverage, native, osv, renovate, sandbox

    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    (tmp_path / ".git").mkdir()
    seen = []

    def fake(args, **kwargs):
        seen.append((list(args), kwargs.get("env")))
        out = "podman version 5" if kwargs.get("text") or kwargs.get("encoding") else b""
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr=out[:0])

    monkeypatch.setattr(subprocess, "run", fake)
    native.container("image", "/src", tmp_path, {"A": "1"}, "true")
    with pytest.raises(osv.OsvError):
        osv.run(tmp_path, ["go.sum"])
    renovate.validate("{}")
    coverage.tracked_files(tmp_path)
    sandbox._call("podman", "ps", check=False)
    assert len(seen) >= 6
    for args, env in seen:
        # Without an env of its own, a child would inherit every token.
        assert env is not None, args
        assert not set(env) & set(SECRETS), args
        assert not set(env.values()) & set(SECRETS.values()), args
    [run] = [args for args, _ in seen if "image" in args]
    mounts = [run[i + 1] for i, arg in enumerate(run) if arg == "--volume"]
    assert mounts == [f"{tmp_path}:/src:Z", f"{tmp_path / '.git'}:/src/.git:ro,Z"]
