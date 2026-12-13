import copy
import json
import subprocess
from pathlib import Path

import pytest

from sdlc.branch import (
    IDENTITY,
    BranchError,
    Found,
    Unreadable,
    branch_name,
    canonical_targets,
    commit_marker,
    commit_step,
    decide,
    message,
    parse,
    read,
    start,
)
from sdlc.prepare_record import validate_prepare_record
from sdlc.subject import Revision, checkout

TARGETS = [
    {"dependency": "go.mod:golang.org/x/net", "current": "v0.30.0", "version": "v0.31.0"},
    {
        "dependency": "Directory.Packages.props:Azure.Identity",
        "current": "1.12.0",
        "version": "1.13.1",
        "update_type": "minor",
        "age_days": 9,
    },
]
APPLY = {"kind": "applier"}
REPAIR = {
    "kind": "agent",
    "role": "repair",
    "model": "claude-test",
    "image": "sdlc-agent@sha256:" + "0" * 64,
    "claude_code_version": "2.0.0",
    "prompt_sha256": "1" * 64,
    "result": {"turns": 3, "cost_usd": 0.1, "session_id": "0c3e1a52-1b2c-4d5e-8f90-123456789abc"},
}
PREPARE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"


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
    """A local repository standing in for the subject and its fork."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "go.mod").write_text("require golang.org/x/net v0.30.0\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    return repo


def head(repo):
    return git(repo, "rev-parse", "HEAD")


def build_and_push(origin, unit, targets=TARGETS, repair=False):
    """Build a change for the unit on the scanned commit and put it on the "fork"."""
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, unit, scanned)
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        step = commit_step(path, "Apply", APPLY, scanned, targets, repair, reasons=["batch"])
        git(path, "push", "--quiet", str(origin), f"HEAD:refs/heads/{branch_name(unit)}")
    return scanned, step


def read_and_decide(origin, unit, targets=TARGETS):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        existing = read(path, str(origin), unit)
        return existing, decide(existing, scanned, targets, ["batch"])


def test_unchanged_main_and_targets_skip_the_rebuild(origin):
    scanned, step = build_and_push(origin, "batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert not decision.rebuild
    assert isinstance(existing, Found)
    assert existing.base == scanned
    assert existing.repair is False
    assert existing.steps == [step | {"this_run": False}]
    assert step == {"kind": "applier", "changed_files": ["go.mod"], "this_run": True}


def test_moved_main_rebuilds(origin):
    build_and_push(origin, "batch-go")
    (origin / "README.md").write_text("moved\n")
    git(origin, "add", ".")
    git(origin, "commit", "--quiet", "-m", "moved")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found)
    assert decision.rebuild
    assert "built on" in decision.reason


def test_changed_targets_rebuild(origin):
    build_and_push(origin, "batch-go")
    other = [TARGETS[0] | {"version": "v0.32.0"}, TARGETS[1]]
    _, decision = read_and_decide(origin, "batch-go", other)
    assert decision.rebuild
    assert "other targets" in decision.reason
    _, fewer = read_and_decide(origin, "batch-go", TARGETS[:1])
    assert fewer.rebuild


def test_targets_compare_whatever_their_order_and_extra_fields(origin):
    build_and_push(origin, "batch-go")
    reordered = [{k: v for k, v in TARGETS[1].items() if k != "age_days"}, TARGETS[0]]
    _, decision = read_and_decide(origin, "batch-go", reordered)
    assert not decision.rebuild


def test_missing_branch_rebuilds(origin):
    existing, decision = read_and_decide(origin, "batch-go")
    assert existing is None
    assert decision.rebuild


def test_garbled_trailers_rebuild(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        git(path, "commit", "--quiet", "-am", f"x\n\nSdlc-Base: {scanned}\nSdlc-Targets: [{{")
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert decision.rebuild


def test_a_branch_whose_earlier_step_is_garbled_rebuilds(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("hand edit\n")
        git(path, "commit", "--quiet", "-am", "a commit without trailers")
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert decision.rebuild


def test_a_repair_is_read_back_after_the_apply(origin):
    scanned, _ = build_and_push(origin, "batch-go")
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        existing = read(path, str(origin), "batch-go")
        start(path, "batch-go", existing.commit)
        (path / "fix.txt").write_text("fixed\n")
        commit_step(path, "Repair", REPAIR, scanned, TARGETS, True, reasons=["batch"])
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert not decision.rebuild
    assert existing.repair is True
    assert [s["changed_files"] for s in existing.steps] == [["go.mod"], ["fix.txt"]]
    assert existing.steps[1] == REPAIR | {"changed_files": ["fix.txt"], "this_run": False}


def test_an_unreachable_fork_is_an_error_not_a_missing_branch(origin, tmp_path):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        with pytest.raises(BranchError):
            read(path, str(tmp_path / "no-such-fork"), "batch-go")


def test_steps_commit_with_the_system_identity(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        assert git(path, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
            "{0} <{1}>|{0} <{1}>".format(*IDENTITY)
        )
        assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == "sdlc/batch-go"
        assert git(path, "rev-parse", "HEAD~1") == scanned
        with pytest.raises(BranchError, match="changed nothing"):
            commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])


def test_a_moved_file_lists_its_old_and_new_paths(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "infra").mkdir()
        git(path, "mv", "go.mod", "infra/go.mod")
        step = commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        assert step["changed_files"] == ["go.mod", "infra/go.mod"]


def test_trailers_round_trip():
    step = {"kind": "applier", "changed_files": ["go.mod"], "this_run": True}
    text = message("Apply", step, "a" * 40, TARGETS, True, reasons=["batch"])
    parsed = parse(text)
    assert parsed["base"] == "a" * 40
    assert parsed["repair"] is True
    assert canonical_targets(parsed["targets"]) == canonical_targets(TARGETS)
    assert parsed["step"] == {"kind": "applier"}
    assert parsed["reasons"] == ["batch"]


def test_reasons_are_kept_in_the_selections_order():
    text = message("s", APPLY, "a" * 40, TARGETS, False, reasons=["lifecycle", "security"])
    assert 'Sdlc-Reasons: ["security","lifecycle"]' in text
    assert parse(text)["reasons"] == ["security", "lifecycle"]


@pytest.mark.parametrize("reasons", [[], ["urgent"], ["batch", 1]])
def test_a_step_needs_a_units_reasons(origin, reasons):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        with pytest.raises(BranchError):
            commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=reasons)


@pytest.mark.parametrize(
    "written",
    [
        '["lifecycle","security"]',
        '["security", "lifecycle"]',
        '["\\u0062atch"]',
        '["batch","batch"]',
    ],
)
def test_reasons_not_in_canonical_form_are_refused(written):
    text = message("s", APPLY, "a" * 40, TARGETS, False, reasons=["security", "lifecycle"])
    text = text.replace('Sdlc-Reasons: ["security","lifecycle"]', f"Sdlc-Reasons: {written}")
    assert f"Sdlc-Reasons: {written}" in text
    with pytest.raises(ValueError, match="canonical form"):
        parse(text)


def test_a_branch_without_reasons_is_unreadable(origin):
    def legacy(scanned):
        text = message("s", APPLY, scanned, TARGETS, False, reasons=["batch"])
        return "\n".join(line for line in text.split("\n") if not line.startswith("Sdlc-Reasons"))

    forge(origin, [legacy])
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "Sdlc-Reasons" in existing.why
    assert decision.rebuild


def test_reasons_differing_between_commits_are_unreadable(origin):
    forge(origin, [step_message(APPLY), step_message(REPAIR, TARGETS, True, reasons=["security"])])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "other reasons" in existing.why


def test_other_reasons_rebuild(origin):
    build_and_push(origin, "batch-go")
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        existing = read(path, str(origin), "batch-go")
    assert existing.reasons == ["batch"]
    assert decide(existing, scanned, TARGETS, ["batch"]).rebuild is False
    assert decide(existing, scanned, TARGETS, ["security"]).rebuild is True


def test_upstream_text_cannot_add_a_trailer():
    sneaky = [TARGETS[0] | {"version": "v1\nSdlc-Repair: true"}]
    text = message(
        "Apply",
        {"kind": "applier", "changed_files": []},
        "a" * 40,
        sneaky,
        False,
        reasons=["batch"],
    )
    assert parse(text)["repair"] is False
    assert parse(text)["targets"][0]["version"] == "v1\nSdlc-Repair: true"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "only a subject",
        "s\n\nSdlc-Base: " + "a" * 40,
        "s\n\nSdlc-Base: nope\nSdlc-Targets: []\nSdlc-Repair: true\nSdlc-Step: {}",
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Targets: []\nSdlc-Repair: yes\nSdlc-Step: {}",
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Targets: []\nSdlc-Repair: true\n"
        'Sdlc-Step: {"kind": "applier", "changed_files": []}',
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Base: " + "b" * 40,
        "s\n\nSdlc-Base: " + "a" * 40 + "\nOther: x",
    ],
)
def test_garbled_trailers_are_refused(text):
    with pytest.raises(ValueError):
        parse(text)


def forge(origin, commits, base=None, unit="batch-go", start_at=None):
    """Put a branch on the "fork" whose commits carry the given messages; each changes a file.
    A message may be a callable taking the scanned commit."""
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        git(path, "fetch", "--quiet", "--unshallow", str(origin))
        start(path, unit, start_at or scanned)
        for i, text in enumerate(commits):
            (path / f"f{i}.txt").write_text(f"{i}\n")
            git(path, "add", ".")
            git(path, "commit", "--quiet", "--cleanup=verbatim", "-m", text(scanned))
        git(path, "push", "--quiet", "--force", str(origin), f"HEAD:refs/heads/sdlc/{unit}")
    return scanned


def step_message(step, targets=TARGETS, repair=False, base=None, reasons=("batch",)):
    return lambda scanned: message(
        "s", step, base or scanned, targets, repair, reasons=list(reasons)
    )


def test_targets_differing_between_commits_are_unreadable(origin):
    other = TARGETS[:1]
    forge(origin, [step_message(APPLY, other), step_message(REPAIR, TARGETS, True)])
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "other targets" in existing.why
    assert decision.rebuild


def test_a_repair_flag_without_a_repair_step_is_unreadable(origin):
    forge(origin, [step_message(APPLY, repair=True)])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "Sdlc-Repair" in existing.why


def test_a_repair_step_without_the_repair_flag_is_unreadable(origin):
    forge(origin, [step_message(APPLY), step_message(REPAIR, repair=False)])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)


@pytest.mark.parametrize(
    ("steps", "why"),
    [
        ([(REPAIR, True)], "first step isn't an apply"),
        ([(APPLY, False), (APPLY, False)], "more than one apply"),
        ([(APPLY, False), (REPAIR, True), (REPAIR, True)], "more than one repair"),
    ],
)
def test_steps_that_break_the_records_rules_are_unreadable(origin, steps, why):
    forge(origin, [step_message(step, repair=repair) for step, repair in steps])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert why in existing.why


def test_a_base_that_isnt_an_ancestor_is_unreadable(origin):
    first = head(origin)
    (origin / "README.md").write_text("moved\n")
    git(origin, "add", ".")
    git(origin, "commit", "--quiet", "-m", "moved")
    # Built on the first commit, but claiming the scanned one: decide alone would keep it.
    forge(origin, [step_message(APPLY)], start_at=first)
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "ancestor" in existing.why
    assert decision.rebuild


def test_a_merge_commit_is_unreadable(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "a.txt").write_text("a\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        git(path, "checkout", "--quiet", "-b", "side", scanned)
        (path / "b.txt").write_text("b\n")
        git(path, "add", ".")
        git(path, "commit", "--quiet", "-m", "side")
        git(path, "checkout", "--quiet", "sdlc/batch-go")
        text = message("merge", APPLY, scanned, TARGETS, False, reasons=["batch"])
        git(path, "merge", "--quiet", "--no-ff", "--cleanup=verbatim", "-m", text, "side")
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "merge" in existing.why


def test_a_forged_step_trailer_is_unreadable(origin):
    forge(origin, [step_message({"kind": "agent", "role": "apply"})])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "doesn't hold a step" in existing.why


def test_changed_files_come_from_the_commit_not_the_trailer(origin):
    def claims(scanned):
        text = message("s", APPLY, scanned, TARGETS, False, reasons=["batch"])
        return text.replace('{"kind":"applier"}', '{"changed_files":["go.mod"],"kind":"applier"}')

    forge(origin, [claims])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    forge(origin, [step_message(APPLY)])
    existing, _ = read_and_decide(origin, "batch-go")
    assert existing.steps[0]["changed_files"] == ["f0.txt"]


def test_a_branch_that_only_ends_in_the_name_is_not_the_units(origin):
    build_and_push(origin, "batch-go")
    git(origin, "branch", "-m", "sdlc/batch-go", "other/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert existing is None
    assert decision.rebuild


def test_a_record_built_from_the_branch_validates(origin):
    scanned, _ = build_and_push(origin, "batch-go")
    unit_targets = [{k: t[k] for k in ("dependency", "current", "version")} for t in TARGETS]
    existing, decision = read_and_decide(origin, "batch-go", unit_targets)
    assert not decision.rebuild
    assert existing.targets != unit_targets  # canonical order, not the unit's
    record = json.loads(PREPARE.read_text())
    record["scan"]["commit"] = scanned
    unit = copy.deepcopy(next(u for u in record["units"] if u["outcome"] == "checks_passed"))
    unit.update(
        name="batch-go",
        targets=unit_targets,
        steps=existing.steps,
        branch={
            "name": branch_name("batch-go"),
            "base": existing.base,
            "targets": existing.targets,
            "repair": existing.repair,
            "state": "unchanged",
        },
        delivery={"push": "not_needed", "pr": "unchanged"},
    )
    unit["check"].update(
        compared=sorted(t["dependency"] for t in unit_targets),
        changed_paths=existing.steps[0]["changed_files"],
        transitive_changes=[],
        directive_raises=[],
        needs_review=False,
    )
    record.update(units=[unit], closed_prs=[], batch_prs_left_open=[], prs_not_closed=[])
    assert validate_prepare_record(record) == []


def test_commit_step_refuses_a_step_the_record_wouldnt_accept(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        with pytest.raises(BranchError, match="not a step"):
            commit_step(
                path, "Apply", {"kind": "agent"}, scanned, TARGETS, False, reasons=["batch"]
            )
        assert git(path, "rev-parse", "HEAD") == scanned


@pytest.mark.parametrize("name", ["", "../x", "Upper", "x.lock", "a..b", "-x"])
def test_branch_name_refuses_what_isnt_a_unit_name(name):
    with pytest.raises(ValueError):
        branch_name(name)


def test_git_ignores_the_callers_git_environment(origin, monkeypatch, tmp_path):
    scanned = head(origin)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "A Person")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "garbage")
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        monkeypatch.delenv("GIT_DIR")
        assert git(path, "log", "-1", "--format=%an") == IDENTITY[0]


def test_git_runs_no_fsmonitor_or_hook_the_checkouts_config_names(origin, tmp_path):
    # A tool run on the checkout could write its git config; the host's git must not run
    # what that config names, for any command a branch is built with.
    scanned = head(origin)
    ran = tmp_path / "ran"
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    script = f'#!/bin/sh\necho "$0" >> {ran}\n'
    for hook in ("pre-commit", "post-commit", "post-checkout", "post-index-change"):
        (hooks / hook).write_text(script)
        (hooks / hook).chmod(0o755)
    monitor = tmp_path / "fsmonitor"
    monitor.write_text(script)
    monitor.chmod(0o755)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        git(path, "config", "core.hooksPath", str(hooks))
        git(path, "config", "core.fsmonitor", str(monitor))
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False, reasons=["batch"])
        read(path, str(origin), "batch-go")
    assert not ran.exists()


FAILED_APPLY = REPAIR | {"role": "apply", "failed": "check_failed"}


def push_marker(origin, unit="batch-go", step=FAILED_APPLY):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, unit, scanned)
        (path / "left-behind.txt").write_text("an unchecked change\n")
        marker = commit_marker(path, "Record", step, scanned, TARGETS, False, reasons=["batch"])
        git(path, "push", "--quiet", "--force", str(origin), f"HEAD:refs/heads/sdlc/{unit}")
    return scanned, marker


def test_a_marker_is_an_empty_commit_read_back_as_the_failed_attempt(origin):
    scanned, marker = push_marker(origin)
    assert git(origin, "rev-parse", f"{marker}^") == scanned
    assert git(origin, "rev-parse", f"{marker}^{{tree}}") == git(
        origin, "rev-parse", f"{scanned}^{{tree}}"
    )
    trailer = git(origin, "log", "-1", "--format=%B", marker).splitlines()[-1]
    assert trailer == "Sdlc-Step: " + json.dumps(
        FAILED_APPLY, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found) and not decision.rebuild
    assert existing.failed == "check_failed"
    assert existing.steps == [FAILED_APPLY | {"this_run": False, "changed_files": []}]
    # GitHub starts no CI for it; a failed apply's marker has no change below it but the base.
    assert git(origin, "log", "-1", "--format=%s", marker) == "Record [skip ci]"
    assert existing.commit == marker and existing.change == scanned


def test_a_marker_without_skip_ci_as_earlier_runs_wrote_is_read_back(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        text = message(
            "Record a failed attempt", FAILED_APPLY, scanned, TARGETS, False, reasons=["batch"]
        )
        git(path, "commit", "--quiet", "--allow-empty", "--cleanup=verbatim", "-m", text)
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found) and not decision.rebuild
    assert existing.failed == "check_failed" and existing.change == scanned


def test_a_branch_without_a_marker_is_its_own_change(origin):
    build_and_push(origin, "batch-go")
    tip = git(origin, "rev-parse", "sdlc/batch-go")
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found) and existing.change == existing.commit == tip


def test_a_marker_needs_a_failed_attempt(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        for step in (REPAIR | {"role": "apply"}, APPLY, FAILED_APPLY | {"failed": "maybe"}):
            with pytest.raises(BranchError):
                commit_marker(path, "Record", step, scanned, TARGETS, False, reasons=["batch"])


def test_a_marker_that_changes_files_is_unreadable(origin):
    forge(origin, [step_message(FAILED_APPLY)])
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable) and decision.rebuild
    assert "is a marker, yet it changes files" in existing.why


def test_a_marker_before_another_step_is_unreadable(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        commit_marker(path, "Record", FAILED_APPLY, scanned, TARGETS, False, reasons=["batch"])
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        commit_step(path, "Repair", REPAIR, scanned, TARGETS, True, reasons=["batch"])
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "not the branch's last" in existing.why


def test_an_empty_step_that_isnt_a_marker_is_unreadable(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        text = message("s", APPLY, scanned, TARGETS, False, reasons=["batch"])
        git(path, "commit", "--quiet", "--allow-empty", "--cleanup=verbatim", "-m", text)
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "changes nothing, yet it isn't a marker" in existing.why


def test_a_failed_repair_marker_sits_on_the_change_it_tried_to_repair(origin):
    """A repair reuses the marker: a failed repair is an empty commit on the delivered change,
    with Sdlc-Repair true, so no further repair is attempted."""
    scanned, _ = build_and_push(origin, "batch-go")
    delivered = git(origin, "rev-parse", "sdlc/batch-go")
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        git(path, "fetch", "--quiet", str(origin), "sdlc/batch-go")
        start(path, "batch-go", "FETCH_HEAD")
        failed = REPAIR | {"failed": "agent_error"}
        commit_marker(path, "Record", failed, scanned, TARGETS, True, reasons=["batch"])
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found) and existing.repair and existing.failed == "agent_error"
    assert [s.get("role", "apply") for s in existing.steps] == ["apply", "repair"]
    # The PR's change, whose CI is read, is the delivered one below the marker.
    assert existing.change == delivered and existing.commit != delivered


def test_a_step_trailer_not_in_canonical_form_is_unreadable(origin):
    def spaced(scanned):
        text = message("s", APPLY, scanned, TARGETS, False, reasons=["batch"])
        return text.replace('Sdlc-Step: {"kind":"applier"}', 'Sdlc-Step: {"kind": "applier"}')

    forge(origin, [spaced])
    existing, _ = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert "Sdlc-Step isn't in canonical form" in existing.why


def repair_marker_on_delivered(origin, *, repair=True, repaired_first=False):
    """A failed repair's marker on top of the delivered change, as a forger might write it."""
    scanned, _ = build_and_push(origin, "batch-go")
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        git(path, "fetch", "--quiet", str(origin), "sdlc/batch-go")
        start(path, "batch-go", "FETCH_HEAD")
        if repaired_first:
            (path / "fix.txt").write_text("fixed\n")
            commit_step(path, "Repair", REPAIR, scanned, TARGETS, True, reasons=["batch"])
        failed = REPAIR | {"failed": "refused"}
        text = message("Record", failed, scanned, TARGETS, repair, reasons=["batch"])
        git(path, "commit", "--quiet", "--allow-empty", "--cleanup=verbatim", "-m", text)
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    return read_and_decide(origin, "batch-go")[0]


def test_a_failed_repair_marker_without_the_repair_flag_is_unreadable(origin):
    existing = repair_marker_on_delivered(origin, repair=False)
    assert isinstance(existing, Unreadable) and "Sdlc-Repair" in existing.why


def test_a_failed_repair_marker_after_a_repair_is_unreadable(origin):
    existing = repair_marker_on_delivered(origin, repaired_first=True)
    assert isinstance(existing, Unreadable) and "more than one repair" in existing.why


def test_a_failed_repair_marker_as_written_is_read_back(origin):
    existing = repair_marker_on_delivered(origin)
    assert isinstance(existing, Found) and existing.repair and existing.failed == "refused"
