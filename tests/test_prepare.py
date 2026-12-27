"""A prepare run that builds the integration, over local repositories: the subject, a bare
fork, and a fake GitHub API (integrated-release, design decisions 3 and 4).

The check's inventory stage runs Renovate in a container, and verification runs the subject's
commands in the sandbox, so fakes stand in for both: the check lists the changed paths from git
and passes or fails as a test says, and the verifier judges the checkout as a test says.
"""

import copy
import json
import re
import subprocess

import pytest
from test_deliver import ACCOUNT, IDENTITY, SUBJECT, TOKEN, FakeGitHub, git
from test_deliver import calls as calls  # a fixture, used by name

from sdlc import (
    agent,
    apply,
    check,
    deliver,
    derive,
    footprint,
    fork_guard,
    integration_branch,
    marker,
    need_issues,
    prepare,
    subject,
    verify,
)
from sdlc.dependabot import Response
from sdlc.prepare import follow as following
from sdlc.prepare.run import Withheld
from sdlc.prepare_record import validate_prepare_record
from sdlc.release_notes import Collected
from sdlc.subject import Revision, checkout

READ_TOKEN = "github_pat_read-only-token-for-tests"  # noqa: S105 - a fake
CLAUDE_TOKEN = "sk-ant-oat01-claude-token-for-tests"  # noqa: S105 - a fake
DEP = "dockerfile:Dockerfile:python"
NGINX_DEP = "dockerfile:web/Dockerfile:nginx"
UNIT = "docker-minor-patch"
NGINX = "docker-nginx"
AT = "2026-12-05T10:00:00+00:00"
IMAGE = "ghcr.io/alanta/sdlc-agent@sha256:" + "cd" * 32
# A change to a dependency outside the unit, as the check reports it.
OTHER_CHANGED = {"kind": check.OTHER_CHANGED, "dependency": "dockerfile:docs/Dockerfile:redis"}
OTHER_CHANGED["detail"] = "redis changed"
VERIFICATION_TOOLS = [
    {"name": name, "version": "1", "image": IMAGE} for name in ("go", "python3", "python3.12")
]


@pytest.fixture
def repos(tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "Dockerfile").write_text("FROM python:3.12-alpine\nRUN true\n")
    (repo / "web").mkdir()
    (repo / "web" / "Dockerfile").write_text("FROM nginx:1.26-alpine\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(repo), str(fork))
    return repo, fork


@pytest.fixture
def digest_pinned(repos):
    """The python image pinned by digest: the applier has no plan for its unit, so a breaking
    one goes to the agent."""
    repo, _ = repos
    pinned = f"FROM python:3.12-alpine@sha256:{'ab' * 32}\nRUN true\n"
    (repo / "Dockerfile").write_text(pinned)
    git(repo, "commit", "--quiet", "--all", "-m", "pin python")


def _declaration(dep, file, name, current):
    return {
        "id": dep,
        "ecosystem": "docker",
        "name": name,
        "current": current,
        "origin": "declared",
        "location": {"file": file, "line": 1},
        "lookup": {"state": "outdated", "datasource": "docker", "looked_up_at": AT},
    }


def _unit(name, position, dep, current, version, *, breaking, reasons):
    return {
        "name": name,
        "position": position,
        "reasons": list(reasons),
        "subject": {"group": "docker"},
        "breaking": breaking,
        "targets": [
            {
                "dependency": dep,
                "current": current,
                "version": version,
                "update_type": "major" if breaking else "minor",
                "age_days": "unknown",
            }
        ],
        "scopes": [],
        "evidence": {
            "batch_window": {"first_day": 1, "last_day": 7},
            "minimum_release_age_days": 7,
        },
    }


def scan_of(
    repo,
    *,
    breaking=False,
    name=UNIT,
    reasons=("batch",),
    chosen=True,
    version="3.15-alpine",
    nginx=False,
):
    """The scan of the subject's HEAD: the python unit, chosen or not, then with `nginx` the
    nginx unit."""
    commit = git(repo, "rev-parse", "HEAD")
    image = git(repo, "show", "HEAD:Dockerfile").split()[1].partition("@")[0]
    current = image.removeprefix("python:")
    units = []
    if chosen:
        units.append(
            _unit(name, 1, DEP, "3.12-alpine", version, breaking=breaking, reasons=reasons)
        )
    if nginx:
        units.append(
            _unit(
                NGINX,
                len(units) + 1,
                NGINX_DEP,
                "1.26-alpine",
                "1.28-alpine",
                breaking=False,
                reasons=["batch"],
            )
        )
    return {
        "subject": {"repository": SUBJECT, "ref": "main", "commit": commit},
        "inventory": [
            _declaration(DEP, "Dockerfile", "python", current),
            _declaration(NGINX_DEP, "web/Dockerfile", "nginx", "1.26-alpine"),
        ],
        "candidates": [],
        "gaps": [],
        "selection": {
            "date": "2026-12-05",
            "units": units,
            "not_prepared": [],
            "batch_window": {"open": True, "next_opens": "2027-01-01"},
        },
    }


ACTION_DEP = "github-actions:.github/workflows/ci.yml:actions/checkout"


@pytest.fixture
def pinned_action(repos, checked):
    """An action pinned by commit SHA in the subject, and the scan of it that moves the action to
    the given commit of the same tag."""
    repo, _ = repos
    workflow = repo / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(f"- uses: actions/checkout@{'0' * 40} # v7\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "pin checkout")
    checked["needs_review"] = True  # as any change to a workflow does

    def scan_to(sha):
        scan = scan_of(repo)
        scan["inventory"].append(
            _declaration(ACTION_DEP, ".github/workflows/ci.yml", "actions/checkout", "v7")
        )
        [target] = scan["selection"]["units"][0]["targets"]
        target |= {"dependency": ACTION_DEP, "current": "v7", "version": "v7", "digest": sha}
        target["update_type"] = "digest"
        return scan

    return scan_to


@pytest.fixture
def checked(monkeypatch):
    """The fake check, and how it judges: `passes`, `failure` and `needs_review` can be
    changed, and `heads` lists what it checked, each with the commit it was built on."""
    verdict = {
        "passes": True,
        "needs_review": False,
        "failure": {"kind": check.TARGET_NOT_REACHED, "dependency": DEP, "detail": "no"},
        "heads": [],
        "derived": [],
        "raises": [],
        "integration": [],
        "transitive": [],
        "selections": [],
        "raised": [],
    }

    def fake_check(
        checkout_path,
        base,
        targets,
        policy,
        *,
        head="HEAD",
        base_inventory=None,
        integration=False,
        go_selection=None,
    ):
        assert base_inventory == f"inventory of {base}"
        assert not (integration and targets)
        assert (go_selection is None) == integration
        verdict["selections"].append(go_selection)
        verdict["heads"].append((git(checkout_path, "rev-parse", head), base))
        verdict["integration"].append(integration)
        paths = check.changed_paths(checkout_path, base, git(checkout_path, "rev-parse", head))
        review = paths if verdict["needs_review"] else []
        passes = verdict["passes"](targets) if callable(verdict["passes"]) else verdict["passes"]
        return {
            "result": "passed" if passes else "failed",
            "compared": [t["dependency"] for t in [*targets, *verdict["derived"]]],
            "failures": [] if passes else [verdict["failure"]],
            "changed_paths": paths,
            "transitive_changes": verdict["transitive"],
            "needs_review": bool(review or verdict["raises"] or verdict["raised"]),
            "review_paths": review,
            "directive_raises": verdict["raises"],
            "derived_targets": verdict["derived"],
        } | ({"raised_targets": verdict["raised"]} if verdict["raised"] else {})

    monkeypatch.setattr(check, "check", fake_check)
    monkeypatch.setattr(check, "inventory_at", lambda path, at, pol: f"inventory of {at}")
    monkeypatch.setattr(
        check, "toolchain_declarations", lambda inventory: [f"declarations in {inventory}"]
    )
    return verdict


def verification(result, refused=()):
    """A verification record of one command, `go test`, with this result; `refused` None when
    the proxy's log couldn't be read."""
    command = {"name": "test", "command": ["go", "test", "./..."], "directory": "."}
    if result == "passed":
        command |= {"state": "passed", "exit_code": 0, "duration_s": 1.0}
    elif result == "failed":
        command |= {"state": "failed", "exit_code": 1, "duration_s": 1.0, "excerpt": "--- FAIL"}
    else:
        command |= {"state": "unknown", "exit_code": None, "duration_s": 0, "reason": "timed out"}
    found = {
        "result": result,
        "image": IMAGE,
        "commands": [command],
        "go": [],
        "refused_hosts": None if refused is None else list(refused),
    }
    if result == "unknown":
        found["reason"] = "a command's result is unknown"
    return found


class Verifier:
    """The fake verifier: `judge(checkout)` gives the result, `passed` by default, and
    `refused` the hosts the proxy refused. `calls` lists what each verification was given."""

    def __init__(self):
        self.judge = lambda path: "passed"
        self.refused = ()
        self.calls = []

    def __call__(self, checkout_path, *, built_on, scanned, policy, raises, withheld):
        self.calls.append(
            {
                "head": git(checkout_path, "rev-parse", "HEAD"),
                "built_on": built_on,
                "scanned": scanned,
                "withheld": withheld,
            }
        )
        record = verification(self.judge(checkout_path), self.refused)
        return verify.Verified(record, VERIFICATION_TOOLS)


@pytest.fixture
def verifier():
    return Verifier()


def run_once(repo, fork_path, github, scan=None, **options):
    return run_whole(repo, fork_path, github, scan, **options)["units"]


def run_whole(
    repo,
    fork_path,
    github,
    scan=None,
    *,
    verifier=None,
    agents=None,
    runner=None,
    max_agents=None,
    runs=None,
    cap=None,
    follow=None,
    passes=None,
    progress=None,
    directory=None,
    written=None,
    collect=lambda *args: Collected((), False, (), None),
):
    """A whole run, as `sdlc prepare` makes it, and its record, which must validate; with
    `follow`, the arguments of `prepare.follow.follow`, a followed one, whose record is its last
    pass's, each pass's record, which must validate, added to `passes`. `progress` is the run's
    reporter, and `directory` its run directory; `written` is the `Records` that also gets each
    pass, as `sdlc prepare` gives them. `collect` gives a target's release notes, none by default:
    a test never reads them from the network."""
    scan = scan or scan_of(repo)
    github.head_of = lambda branch: on_fork(fork_path, branch)
    sandboxed = []  # a test that gives no runner never reaches the real sandbox
    if runner is None:

        def unexpected(*args, **kwargs):
            sandboxed.append(args)
            raise AssertionError("the agent ran without a fake runner")

        runner = unexpected

    run = prepare.Run(
        scan=scan,
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda r: str(fork_path)),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        send=github,
        get=github.listing(READ_TOKEN),
        claude_token=CLAUDE_TOKEN,
        subject_url=str(repo),
        agent_units=agents,
        verifier=verifier or Verifier(),
        agent_runner=runner,
        collect_notes=collect,
        **({"max_agent_units": max_agents} if max_agents is not None else {}),
        **({"cap_usd": cap} if cap is not None else {}),
        **({"progress": progress} if progress is not None else {}),
        directory=directory,
    )
    if runs is not None:
        runs.append(run)
    units: list[dict] = [] if written is None else written.units
    revision = Revision(SUBJECT, "main", scan["subject"]["commit"])
    kept: list[dict] = []

    def keep(run, integration, followed=None):
        found = prepare.record(
            run, units, integration, scan_path="record.json", prepared_at=AT, follow=followed
        )
        assert validate_prepare_record(found) == []
        kept.append(copy.deepcopy(found))
        if written is not None:
            written(run, integration, followed)

    with checkout(revision, url=str(repo), history=True) as path:
        if follow is None:
            keep(run, prepare.prepare_units(path, run, entries=units))
        else:
            following.follow(path, run, units, keep=keep, **follow)
    assert sandboxed == []
    if passes is not None:
        passes += kept
    return kept[-1]


def on_fork(fork_path, branch_name):
    listing = git(fork_path, "ls-remote", str(fork_path), f"refs/heads/{branch_name}")
    return listing.split("\t")[0] if listing else None


def groups_on_fork(fork_path, tmp_path):
    """The integration branch on the fork, as a later run reads it."""
    reader = tmp_path / "reader"
    if not reader.exists():
        git(tmp_path, "clone", "--quiet", str(fork_path), str(reader))
    found = integration_branch.read(reader, str(fork_path))
    assert isinstance(found, integration_branch.Integration), found
    return found


def marker_on_fork(fork_path, tmp_path, unit=UNIT):
    reader = tmp_path / "marker-reader"
    if not reader.exists():
        git(tmp_path, "clone", "--quiet", str(fork_path), str(reader))
    return marker.read(reader, str(fork_path), unit)


def agent_bump(workspace):
    dockerfile = workspace / "Dockerfile"
    dockerfile.write_text(dockerfile.read_text().replace("python:3.12-", "python:3.15-"))


def breaking_images(repo, *names, nginx=False):
    """The scan of a subject with an image `<name>:1-alpine` for each name, pinned by digest like
    python's (`digest_pinned`), each with a breaking unit after `scan_of`'s that needs the
    agent."""
    for name in names:
        (repo / name).mkdir()
        (repo / name / "Dockerfile").write_text(f"FROM {name}:1-alpine@sha256:{'cd' * 32}\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "more pinned images")
    scan = scan_of(repo, breaking=True, nginx=nginx)
    units = scan["selection"]["units"]
    for name in names:
        dep, file = f"dockerfile:{name}/Dockerfile:{name}", f"{name}/Dockerfile"
        scan["inventory"].append(_declaration(dep, file, name, "1-alpine"))
        made = _unit(
            name, len(units) + 1, dep, "1-alpine", "2-alpine", breaking=True, reasons=["batch"]
        )
        units.append(made)
    return scan


def bump_next(workspace):
    """The agent's change for the first of `breaking_images` that isn't bumped yet."""
    if "python:3.12-" in (workspace / "Dockerfile").read_text():
        agent_bump(workspace)
        return
    files = sorted(workspace.glob("*/Dockerfile"))
    dockerfile = next(f for f in files if ":1-" in f.read_text())
    dockerfile.write_text(dockerfile.read_text().replace(":1-", ":2-"))


def waiting_for_budget(record):
    """The names of the units the record says wait for the budget."""
    return [u["name"] for u in record["units"] if u.get("waits_for_budget")]


def repair_fix(workspace):
    (workspace / "fix.txt").write_text("fixed\n")


@pytest.fixture
def wide_footprint(monkeypatch):
    """A footprint that holds fix.txt, for the tests of the repair's flow: the scan's units
    here have only a Dockerfile, whose content the check holds exactly."""
    from test_agent import WIDE

    monkeypatch.setattr(footprint, "of_units", lambda *args, **kwargs: WIDE)


def fixed(path):
    return "passed" if (path / "fix.txt").exists() else "failed"


def python_fails(path):
    return "failed" if "3.15" in (path / "Dockerfile").read_text() else "passed"


def test_two_routine_units_give_a_branch_of_two_groups_in_order(repos, checked, verifier, tmp_path):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    record = run_whole(repo, fork_path, github, scan_of(repo, nginx=True), verifier=verifier)
    first, second = record["units"]
    assert [first["outcome"], second["outcome"]] == ["integrated", "integrated"]
    assert first["joined"] == second["joined"] == "built"
    # The second is built, checked and verified on the first.
    integration = record["integration"]
    assert first["built_on"] == scanned
    [top_of_first, tip] = [g["top"] for g in integration["groups"]]
    assert second["built_on"] == top_of_first and integration["tip"] == tip
    assert [h[1] for h in checked["heads"]] == [scanned, top_of_first]
    assert [(c["built_on"], c["head"]) for c in verifier.calls] == [
        (scanned, top_of_first),
        (top_of_first, tip),
    ]
    assert all(c["withheld"] == (TOKEN, READ_TOKEN, CLAUDE_TOKEN) for c in verifier.calls)
    assert [g["unit"] for g in integration["groups"]] == [UNIT, NGINX]
    assert integration["found"] == {"state": "absent"} and integration["push"] == {
        "state": "pushed"
    }
    # The fork has it, and a later run reads it back, group by group.
    assert on_fork(fork_path, "sdlc/integration") == tip
    found = groups_on_fork(fork_path, tmp_path)
    assert found.base == scanned and found.prefixes == [top_of_first, tip]
    assert [g.unit for g in found.groups] == [UNIT, NGINX]
    assert git(fork_path, "show", f"{tip}:Dockerfile").startswith("FROM python:3.15-alpine")
    assert git(fork_path, "show", f"{tip}:web/Dockerfile").startswith("FROM nginx:1.28-alpine")
    # Nothing was left out, so no unit has a marker; the fork's main is untouched.
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None
    assert on_fork(fork_path, f"sdlc/{NGINX}") is None
    assert on_fork(fork_path, "main") == scanned
    assert record["tools"] == sorted(VERIFICATION_TOOLS, key=lambda t: t["name"])
    assert record["escalations"] == [] and record["spending"]["spent_usd"] == 0


def test_a_unit_whose_verification_fails_is_repaired_and_joins_with_its_repair(
    repos, checked, verifier, wide_footprint, tmp_path
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and len(fake.calls) == 1
    assert [(s["kind"], s.get("role")) for s in unit["steps"]] == [
        ("applier", None),
        ("agent", "repair"),
    ]
    repair = unit["repair"]
    assert repair["state"] == "passed" and repair["trigger"] == "verification"
    assert repair["before"]["verification"]["result"] == "failed"
    assert unit["verification"]["result"] == "passed"
    assert {"kind": "agent"} in unit["review"]
    # The agent got the failed command and its output as data, and a budget.
    command = fake.calls[0][1]
    prompt = command[command.index("-p") + 1]
    given = re.search(r"\n<failure>\n(.*)\n</failure>\n", prompt, re.DOTALL)
    assert given is not None
    failure = json.loads(given[1])
    assert failure["failed_checks"] == [{"name": "test", "conclusion": "failure"}]
    assert failure["output"][0]["excerpt"] == "--- FAIL"
    assert command[command.index("--max-budget-usd") + 1] == "1.50"
    # Its group is the applier's commit and the repair's, on the scanned commit.
    [group] = groups_on_fork(fork_path, tmp_path).groups
    assert group.unit == UNIT and len(group.commits) == 2 and group.repair is True
    assert [e["category"] for e in record["escalations"]] == ["review"]


def test_a_failed_repair_leaves_a_marker_and_the_next_unit_builds_without_it(
    repos, checked, verifier, wide_footprint, tmp_path
):
    from test_agent import Fake

    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    verifier.judge = python_fails
    fake = Fake(repair_fix)
    scan = scan_of(repo, nginx=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    left, joined = record["units"]
    assert left["outcome"] == "verify_failed" and left["repair"]["state"] == "failed"
    assert left["marker"] == {"state": "pushed", "outcome": "verify_failed", "repair": True}
    assert joined["outcome"] == "integrated" and joined["built_on"] == scanned
    assert [g["unit"] for g in record["integration"]["groups"]] == [NGINX]
    # The marker is one empty commit on the scanned commit: nothing of the change is pushed.
    found = marker_on_fork(fork_path, tmp_path)
    assert isinstance(found, marker.Marker)
    assert found.base == scanned and found.outcome == "verify_failed" and found.repair
    assert git(fork_path, "rev-parse", f"{found.tip}^{{tree}}") == git(
        fork_path, "rev-parse", f"{scanned}^{{tree}}"
    )
    tip = on_fork(fork_path, "sdlc/integration")
    assert git(fork_path, "show", f"{tip}:Dockerfile").startswith("FROM python:3.12-alpine")

    # The next run reads the marker, and doesn't attempt the unit again.
    again = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    left, joined = again["units"]
    assert left["outcome"] == "already_attempted" and "verify failed" in left["stopped"]["detail"]
    assert left["marker"] == {"state": "found", "outcome": "verify_failed", "repair": True}
    assert left["steps"] == [] and len(fake.calls) == 1
    assert joined["outcome"] == "integrated"
    assert on_fork(fork_path, f"sdlc/{UNIT}") == found.tip


def test_new_targets_attempt_a_marked_unit_again(repos, checked, verifier, tmp_path):
    repo, fork_path = repos
    checked["failure"] = OTHER_CHANGED
    checked["passes"] = False
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    marked = on_fork(fork_path, f"sdlc/{UNIT}")
    checked["passes"] = True
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan_of(repo, version="3.16-alpine"))
    assert unit["outcome"] == "integrated"
    # The marker stays until another failure replaces it.
    assert on_fork(fork_path, f"sdlc/{UNIT}") == marked


def test_a_change_outside_the_unit_is_left_out_without_a_repair(repos, checked, verifier, tmp_path):
    from test_agent import Fake

    repo, fork_path = repos
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "check_failed" and "repair" not in unit
    assert unit["stopped"]["detail"] == "the change failed its check: other_dependency_changed"
    assert unit["marker"] == {"state": "pushed", "outcome": "check_failed", "repair": False}
    assert fake.calls == [] and verifier.calls == []
    assert record["integration"]["groups"] == []
    assert record["integration"]["tip"] == record["integration"]["scanned"]
    assert record["integration"]["push"] == {"state": "not_needed"}
    assert on_fork(fork_path, "sdlc/integration") is None


def test_an_unknown_verification_leaves_the_unit_out_without_a_marker(
    repos, checked, verifier, tmp_path
):
    repo, fork_path = repos
    verifier.judge = lambda path: "unknown"
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert unit["outcome"] == "verify_unknown" and "marker" not in unit and "repair" not in unit
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None
    # The next run tries again.
    verifier.judge = lambda path: "passed"
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert unit["outcome"] == "integrated" and len(verifier.calls) == 2


def test_an_unknown_check_leaves_the_unit_out_without_a_marker(repos, checked, verifier):
    repo, fork_path = repos
    checked["passes"] = False
    checked["failure"] = {"kind": check.UNKNOWN, "detail": "no inventory"}
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert unit["outcome"] == "check_failed" and "marker" not in unit and "repair" not in unit
    assert "isn't remembered" in unit["stopped"]["detail"]
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None and verifier.calls == []


def test_max_agent_units_defers_a_repair_without_a_marker(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    fake = Fake(repair_fix)
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake, max_agents=0)
    assert unit["outcome"] == "deferred" and fake.calls == []
    assert unit["repair"]["state"] == "deferred"
    assert "as many units as it may (0)" in unit["repair"]["detail"]
    assert "marker" not in unit and on_fork(fork_path, f"sdlc/{UNIT}") is None


def test_a_repair_for_a_unit_the_run_doesnt_name_is_deferred(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    fake = Fake(repair_fix)
    [unit] = run_once(
        repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake, agents=frozenset()
    )
    assert unit["outcome"] == "deferred" and unit["stopped"]["detail"] == prepare.REPAIR_NOT_GIVEN
    assert fake.calls == [] and "marker" not in unit


@pytest.mark.usefixtures("digest_pinned")
def test_a_breaking_unit_goes_to_the_agent_and_joins_needing_review(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    fake = Fake(agent_bump)
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and len(fake.calls) == 1
    assert fake.calls[0][2] == CLAUDE_TOKEN
    [step] = unit["steps"]
    assert step["kind"] == "agent" and step["budget_usd"] == 1.5
    assert unit["review"] == [{"kind": "breaking"}, {"kind": "agent"}]
    assert record["spending"]["spent_usd"] > 0
    assert {t["name"] for t in record["tools"]} == {"claude-code", "go", "python3", "python3.12"}
    tip = on_fork(fork_path, "sdlc/integration")
    assert git(fork_path, "show", f"{tip}:Dockerfile").startswith("FROM python:3.15-alpine")


@pytest.mark.usefixtures("digest_pinned")
def test_a_breaking_unit_the_run_doesnt_give_the_agent_is_deferred(repos, checked, verifier):
    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, agents=frozenset())
    assert unit["outcome"] == "deferred"
    assert unit["stopped"] == {"detail": prepare.AGENT_NOT_GIVEN}
    assert "marker" not in unit and on_fork(fork_path, f"sdlc/{UNIT}") is None


@pytest.mark.parametrize(
    "limits",
    [{}, {"max_agents": 0}, {"agents": frozenset()}, {"cap": 0.4}],
    ids=["no limit reached", "no agent units", "not a named unit", "cap spent"],
)
def test_a_breaking_unit_the_applier_can_make_never_needs_the_agent(
    repos, checked, verifier, limits
):
    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, **limits)
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and unit["breaking"]
    assert [s["kind"] for s in unit["steps"]] == ["applier"]
    assert unit["review"] == [{"kind": "breaking"}]
    assert record["spending"]["spent_usd"] == 0
    assert "stuck" not in {n.category for n in need_issues.needs_of(record)}


@pytest.mark.usefixtures("digest_pinned")
def test_a_breaking_unit_whose_agent_apply_fails_is_one_stuck_need_in_every_run(
    repos, checked, verifier
):
    from test_agent import Fake, answer

    repo, fork_path = repos
    out_of_turns = Fake(agent_bump, stdout=lambda s: answer(s, subtype="error_max_turns"))
    scan = scan_of(repo, breaking=True)
    records = [
        run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=out_of_turns)
        for _ in range(2)
    ]
    [first], [second] = (record["units"] for record in records)
    assert first["marker"]["state"] == "pushed" and first["outcome"] != "already_attempted"
    assert second["marker"]["state"] == "found" and second["outcome"] == "already_attempted"
    assert len(out_of_turns.calls) == 1
    [need], [again] = (need_issues.needs_of(record) for record in records)
    assert need.category == again.category == "stuck" and need.key == again.key


@pytest.mark.usefixtures("digest_pinned")
def test_the_agent_gets_the_first_breaking_units_up_to_the_limit(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    scan = breaking_images(repo, "memcached", "redis")
    fake = Fake(bump_next)
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake, max_agents=2
    )
    first, second, left = record["units"]
    assert [u["outcome"] for u in (first, second)] == ["integrated", "integrated"]
    assert [s["kind"] for u in (first, second) for s in u["steps"]] == ["agent", "agent"]
    assert left["name"] == "redis" and left["outcome"] == "deferred" and left["steps"] == []
    assert "as many units as it may (2)" in left["stopped"]["detail"] and "marker" not in left
    assert len(fake.calls) == 2


@pytest.fixture
def tidy_fails(monkeypatch):
    """An applier whose attempt fails, as when `go mod tidy` does, once the version is edited,
    leaving a file behind."""

    def fails(checkout_path, edits, *args):
        assert "python:3.15-alpine" in (checkout_path / "Dockerfile").read_text()
        (checkout_path / "left-behind").write_text("x\n")
        raise apply._Stop(apply.APPLY_FAILED, "go mod tidy failed", edits[0].target)

    monkeypatch.setattr(apply, "_refresh", fails)


def test_a_breaking_unit_the_applier_fails_goes_to_the_agent_on_a_clean_checkout(
    repos, checked, verifier, tidy_fails
):
    from test_agent import Fake

    repo, fork_path = repos
    found = []

    def bump(workspace):
        found.append((workspace / "Dockerfile").read_text())
        found.append((workspace / "left-behind").exists())
        agent_bump(workspace)

    fake = Fake(bump)
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert unit["outcome"] == "integrated" and [s["kind"] for s in unit["steps"]] == ["agent"]
    assert found == ["FROM python:3.12-alpine\nRUN true\n", False]


def test_a_breaking_unit_the_applier_fails_is_deferred_on_a_clean_checkout_without_the_agent(
    repos, checked, verifier, tidy_fails, monkeypatch
):
    repo, fork_path = repos
    left = []
    real = prepare.prepare_unit

    def watched(checkout_path, *args):
        entry = real(checkout_path, *args)
        left.append(git(checkout_path, "status", "--porcelain", "--ignored"))
        left.append(git(checkout_path, "rev-parse", "HEAD"))
        return entry

    monkeypatch.setattr(prepare, "prepare_unit", watched)
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, max_agents=0)
    assert unit["outcome"] == "deferred" and unit["steps"] == []
    assert "didn't make this breaking unit's change" in unit["stopped"]["detail"]
    assert "marker" not in unit and on_fork(fork_path, f"sdlc/{UNIT}") is None
    assert left == ["", scan["subject"]["commit"]]


@pytest.mark.parametrize(
    ("outcome", "agent_calls"), [(apply.APPLY_FAILED, 0), (apply.NO_APPLIER_YET, 1)]
)
def test_only_a_failed_attempt_keeps_a_locked_nuget_target_from_the_agent(
    repos, checked, verifier, monkeypatch, outcome, agent_calls
):
    from test_agent import Fake

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    [target] = scan["selection"]["units"][0]["targets"]
    locked = {"dependency": "locked:src/App/packages.lock.json:YamlDotNet"}
    scan["selection"]["units"][0]["targets"].append(
        target | locked | {"current": "16.3.0", "version": "18.1.2"}
    )
    stopped = {"detail": "dotnet restore failed: NU1301", **locked}
    monkeypatch.setattr(prepare, "apply_unit", lambda *a, **k: apply.Stopped(outcome, stopped))
    fake = Fake(agent_bump)
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert len(fake.calls) == agent_calls
    if agent_calls:
        assert unit["outcome"] == "integrated"
    else:
        assert unit["outcome"] == "apply_failed" and unit["stopped"] == stopped
        assert unit["steps"] == [] and "marker" not in unit
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None


def test_a_repair_of_a_breaking_unit_the_applier_made_counts_as_one_agent_unit(
    repos, checked, verifier, wide_footprint
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    fake = Fake(repair_fix)
    runs = []
    [unit] = run_once(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, breaking=True),
        verifier=verifier,
        runner=fake,
        max_agents=1,
        runs=runs,
    )
    assert unit["outcome"] == "integrated" and unit["repair"]["state"] == "passed"
    assert [(s["kind"], s.get("role")) for s in unit["steps"]] == [
        ("applier", None),
        ("agent", "repair"),
    ]
    assert len(fake.calls) == 1 and runs[0].given == 1
    assert unit["review"] == [{"kind": "breaking"}, {"kind": "agent"}]


def test_a_host_the_proxy_refused_during_verification_holds_the_unit(
    repos, checked, verifier, tmp_path
):
    repo, fork_path = repos
    verifier.refused = ["evil.example:443"]
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    [unit] = record["units"]
    assert unit["outcome"] == "held" and "evil.example:443" in unit["stopped"]["detail"]
    assert unit["marker"]["category"] == "supply_chain"
    assert [e["category"] for e in record["escalations"]] == ["supply_chain"]
    assert record["integration"]["groups"] == []
    # The next run keeps it held without attempting it.
    verifier.refused = ()
    [again] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert again["outcome"] == "held" and again["marker"]["state"] == "found"
    assert len(verifier.calls) == 1


def test_nothing_is_pushed_while_the_forks_guard_isnt_met(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    github.workflows.append({"path": ".github/workflows/deploy-2.yml", "state": "active"})
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    record = run_whole(repo, fork_path, github, scan_of(repo, nginx=True), verifier=verifier)
    left, other = record["units"]
    assert left["marker"]["state"] == "not_pushed" and other["marker"]["state"] == "not_pushed"
    assert record["integration"]["guard"]["state"] == "failed"
    assert record["integration"]["push"] == {"state": "not_attempted"}
    [escalation] = record["escalations"]
    assert escalation["category"] == "permissions" and escalation["holds"] == "pushes"
    assert escalation["concerns"] == {"setting": "workflow .github/workflows/deploy-2.yml"}
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None
    assert on_fork(fork_path, "sdlc/integration") is None


class SecretsAppearing:
    """`github`, but the fork has an Actions secret from the guard's second reading on."""

    def __init__(self, github):
        self.real, self.read = github, []
        self.listing, self.writes = github.listing, github.writes

    def __call__(self, method, url, token, payload=None):
        if "/actions/secrets" in url:
            self.read.append(url)
            if len(self.read) > 1:
                return Response(200, {}, b'{"total_count": 1, "secrets": [{"name": "X"}]}')
        return self.real(method, url, token, payload)


def test_the_guard_is_read_again_right_before_the_integration_is_pushed(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    github = FakeGitHub()
    checked["passes"] = lambda targets: targets[0]["dependency"] != NGINX_DEP
    checked["failure"] = OTHER_CHANGED
    events = []
    check, push = fork_guard.check, deliver.push_branch
    monkeypatch.setattr(
        fork_guard, "check", lambda *a, **k: events.append("guard") or check(*a, **k)
    )
    monkeypatch.setattr(
        deliver, "push_branch", lambda *a, **k: events.append(a[2]) or push(*a, **k)
    )
    send = SecretsAppearing(github)
    record = run_whole(repo, fork_path, send, scan_of(repo, nginx=True), verifier=verifier)
    joined, failed = record["units"]
    assert joined["outcome"] == "integrated" and failed["marker"]["state"] == "pushed"
    # Read before the first push, and again, with the secret, before the integration's.
    assert events == ["guard", f"sdlc/{NGINX}", "guard"]
    guard = record["integration"]["guard"]
    assert guard == {
        "state": "failed",
        "problems": [{"setting": "secrets", "detail": "the fork has 1 Actions secrets"}],
        "rechecked": True,
    }
    assert record["integration"]["push"] == {"state": "not_attempted"}
    [escalation] = record["escalations"]
    assert escalation["concerns"] == {"setting": "secrets"} and escalation["holds"] == "pushes"
    assert on_fork(fork_path, f"sdlc/{NGINX}") is not None
    assert on_fork(fork_path, "sdlc/integration") is None
    # Only a guard found again lets the markers before it stand.
    del guard["rechecked"]
    [problem] = validate_prepare_record(record)
    assert "pushed, yet nothing may be pushed" in problem
    guard.update(state="passed", problems=[], rechecked=True)
    assert validate_prepare_record(record)


def test_a_guard_setting_is_escalated_once_with_each_problem():
    guard = {
        "state": "failed",
        "problems": [
            {"setting": "workflow token", "detail": "the default workflow token is 'write'"},
            {"setting": "secrets", "detail": "the fork has 1 Actions secrets"},
            {"setting": "workflow token", "detail": "it couldn't be read: approval"},
        ],
    }
    found = prepare.escalations([], guard)
    assert [(e["concerns"]["setting"], e["evidence"]) for e in found] == [
        (
            "workflow token",
            ["the default workflow token is 'write'", "it couldn't be read: approval"],
        ),
        ("secrets", ["the fork has 1 Actions secrets"]),
    ]
    assert {(e["category"], e["holds"]) for e in found} == {("permissions", "pushes")}


@pytest.mark.parametrize(
    ("listed", "pushed"),
    [
        ({".github/workflows/deploy.yml": "disabled_manually"}, True),
        ({".github/workflows/deploy.yml": "active"}, False),
        ({}, False),  # GitHub hasn't seen it: it would start active
        ({".github/workflows/deploy.yml": "deleted"}, False),  # it comes back
    ],
    ids=["disabled", "active", "unlisted", "deleted"],
)
def test_a_workflow_file_in_the_integration_must_be_disabled_on_the_fork(
    repos, checked, verifier, listed, pushed
):
    repo, fork_path = repos
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    (repo / ".github" / "workflows" / "deploy.yml").write_text("on: push\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "workflows")
    github = FakeGitHub()
    github.workflows = [{"path": ".github/workflows/ci.yml", "state": "active"}]
    github.workflows += [{"path": p, "state": state} for p, state in listed.items()]
    record = run_whole(repo, fork_path, github, verifier=verifier)
    assert record["units"][0]["outcome"] == "integrated"
    guard = record["integration"]["guard"]
    if pushed:
        assert guard == {"state": "passed", "problems": []}
        assert record["integration"]["push"] == {"state": "pushed"}
        return
    # Found before the first push: a marker would carry the scanned commit's workflows too.
    assert guard["state"] == "failed" and "rechecked" not in guard
    assert [p["setting"] for p in guard["problems"]] == ["workflow .github/workflows/deploy.yml"]
    assert record["integration"]["push"] == {"state": "not_attempted"}
    assert on_fork(fork_path, "sdlc/integration") is None


def test_no_push_gets_past_the_run_while_the_guard_isnt_met(repos, monkeypatch):
    repo, fork_path = repos
    github = FakeGitHub()
    github.counts["actions/variables"] = 1
    pushed = []
    monkeypatch.setattr(deliver, "push_branch", lambda *a, **k: pushed.append(a))
    run = prepare.Run(
        scan=scan_of(repo),
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda r: str(fork_path)),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        send=github,
    )
    with pytest.raises(deliver.PushRefused, match="guard isn't met"):
        run.push(repo, f"sdlc/{UNIT}", git(repo, "rev-parse", "HEAD"), None)
    assert not run.recheck(repo, git(repo, "rev-parse", "HEAD"))
    assert pushed == []


def test_an_unexpected_error_stops_only_its_unit(repos, checked, verifier, monkeypatch):
    repo, fork_path = repos
    real = prepare.apply_unit

    def broken(checkout_path, unit, *args, **kwargs):
        if unit["name"] == UNIT:
            raise RuntimeError(f"broken with {TOKEN}")
        return real(checkout_path, unit, *args, **kwargs)

    monkeypatch.setattr(prepare, "apply_unit", broken)
    runs = []
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan_of(repo, nginx=True), verifier=verifier, runs=runs
    )
    left, joined = record["units"]
    assert left["outcome"] == "apply_failed"
    assert left["stopped"]["detail"] == "an unexpected error stopped the unit: RuntimeError"
    assert joined["outcome"] == "integrated"
    assert runs[0].unexpected == [UNIT]


def test_the_tokens_are_in_no_argument_of_a_whole_run(repos, checked, calls, tmp_path):
    repo, fork_path = repos
    checked["passes"] = lambda targets: targets[0]["dependency"] == NGINX_DEP
    checked["failure"] = OTHER_CHANGED
    scan = scan_of(repo, nginx=True)
    run_once(repo, fork_path, FakeGitHub(), scan)
    run_once(repo, fork_path, FakeGitHub(), scan)
    pushes = [args for args, _ in calls if "push" in args]
    assert len(pushes) >= 2  # the marker and the integration
    for args, env in calls:
        assert all(TOKEN not in arg and READ_TOKEN not in arg for arg in args)
        if "push" not in args:
            assert TOKEN not in env.values()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes()


def test_the_fork_is_verified_once_per_run(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    scan = scan_of(repo, nginx=True)
    other = copy.deepcopy(scan["selection"]["units"][0]) | {"name": "docker-other", "position": 3}
    scan["selection"]["units"].append(other)
    units = run_once(repo, fork_path, github, scan, verifier=verifier)
    assert [u["marker"]["state"] for u in units] == ["pushed", "pushed", "pushed"]
    # Once to verify it, once for the guard's owner; not again for each marker.
    verifies = [c for c in github.calls if c[1].endswith(f"/repos/{ACCOUNT}/demo")]
    assert len(verifies) == 2


def test_subprocess_is_the_one_the_subject_module_runs():
    # The `calls` fixture patches subject.subprocess; delivery's git must go through it.
    assert deliver._git is subject._git
    assert subject.subprocess is subprocess


def moved(repo, path="README", content="moved\n"):
    """The subject's main moves on."""
    (repo / path).write_text(content)
    git(repo, "add", path)
    git(repo, "commit", "--quiet", "-m", "moved")
    return git(repo, "rev-parse", "HEAD")


def test_an_unchanged_run_keeps_everything_and_pushes_nothing(repos, checked, verifier, calls):
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    first = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    tip = on_fork(fork_path, "sdlc/integration")
    checks, verifications = len(checked["heads"]), len(verifier.calls)
    pushes = len([args for args, _ in calls if "push" in args])
    again = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert [u["joined"] for u in again["units"]] == ["kept", "kept"]
    assert [u["steps"] for u in again["units"]] == [
        [s | {"this_run": False} for s in u["steps"]] for u in first["units"]
    ]
    assert [u["review"] for u in again["units"]] == [u["review"] for u in first["units"]]
    assert all("check" not in u and "verification" not in u for u in again["units"])
    assert again["integration"]["found"] == {"state": "same_scan", "tip": tip}
    assert (
        again["integration"]["tip"] == tip
        and again["integration"]["groups"] == (first["integration"]["groups"])
    )
    assert again["integration"]["push"] == {"state": "not_needed"}
    assert (len(checked["heads"]), len(verifier.calls)) == (checks, verifications)
    assert len([args for args, _ in calls if "push" in args]) == pushes
    assert on_fork(fork_path, "sdlc/integration") == tip


@pytest.mark.usefixtures("raising")
def test_a_kept_unit_takes_its_derived_targets_and_review_from_its_trailers(
    repos, checked, verifier
):
    from sdlc.prepare_report import render

    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    [unit] = record["units"]
    assert unit["joined"] == "kept" and unit["derived_targets"] == [DERIVED]
    assert unit["review"] == [{"kind": "directive_raise"}]
    assert [e["category"] for e in record["escalations"]] == ["review"]
    assert "derived target: github-actions:.github/workflows/ci.yml:actions/setup-go" in (
        render(record)
    )


def test_a_new_unit_builds_on_the_kept_ones(repos, checked, verifier):
    repo, fork_path = repos
    first = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    [top] = [g["top"] for g in first["integration"]["groups"]]
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo, nginx=True), verifier=verifier)
    kept, built = record["units"]
    assert (kept["joined"], built["joined"]) == ("kept", "built")
    assert kept["built_on"] == first["integration"]["scanned"] and built["built_on"] == top
    assert record["integration"]["groups"][0]["top"] == top
    assert record["integration"]["push"] == {"state": "pushed"}
    assert on_fork(fork_path, "sdlc/integration") == record["integration"]["tip"]


def test_a_unit_left_out_doesnt_stop_the_ones_above_it_being_kept(repos, checked, verifier):
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    # The python unit's verification is unknown the first time, then passes.
    verifier.judge = lambda path: "unknown" if python_fails(path) == "failed" else "passed"
    first = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert [u["outcome"] for u in first["units"]] == ["verify_unknown", "integrated"]
    again = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    # Still unknown: the nginx unit, built on the scanned commit, is kept.
    assert [u.get("joined") for u in again["units"]] == [None, "kept"]


def test_a_changed_unit_rebuilds_everything_above_it(repos, checked, verifier):
    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), scan_of(repo, nginx=True), verifier=verifier)
    newer = scan_of(repo, nginx=True, version="3.16-alpine")
    record = run_whole(repo, fork_path, FakeGitHub(), newer, verifier=verifier)
    assert [u["joined"] for u in record["units"]] == ["built", "built"]
    tip = record["integration"]["tip"]
    assert git(fork_path, "show", f"{tip}:Dockerfile").startswith("FROM python:3.16-alpine")


@pytest.mark.parametrize(("digest", "joined"), [("a" * 40, "kept"), ("b" * 40, "built")])
def test_a_group_is_reused_only_for_its_commit_of_a_tag(
    repos, checked, pinned_action, digest, joined
):
    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), pinned_action("a" * 40))
    [unit] = run_whole(repo, fork_path, FakeGitHub(), pinned_action(digest))["units"]
    assert unit["outcome"] == "integrated" and unit["joined"] == joined


@pytest.mark.usefixtures("wide_footprint")
def test_a_moved_main_carries_a_repaired_unit_without_starting_the_agent(
    repos, checked, verifier, tmp_path
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    fake = Fake(repair_fix)
    first = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [built] = first["units"]
    scanned = moved(repo)
    verifications = len(verifier.calls)
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and unit["joined"] == "carried"
    assert len(fake.calls) == 1 and "repair" not in unit
    assert [(s["kind"], s.get("role"), s["this_run"]) for s in unit["steps"]] == [
        ("applier", None, False),
        ("agent", "repair", False),
    ]
    assert [s["changed_files"] for s in unit["steps"]] == [
        s["changed_files"] for s in built["steps"]
    ]
    # Checked and verified again, as a new change on the new scanned commit.
    assert unit["check"]["result"] == "passed" and unit["verification"]["result"] == "passed"
    assert len(verifier.calls) == verifications + 1
    assert verifier.calls[-1]["built_on"] == scanned == unit["built_on"]
    assert record["integration"]["found"]["state"] == "moved"
    found = groups_on_fork(fork_path, tmp_path)
    assert found.base == scanned
    [group] = found.groups
    assert group.unit == UNIT and group.repair and len(group.commits) == 2
    tip = record["integration"]["tip"]
    assert git(fork_path, "show", f"{tip}:README") == "moved"
    assert git(fork_path, "show", f"{tip}:fix.txt") == "fixed"


@pytest.mark.usefixtures("digest_pinned")
def test_a_moved_main_carries_a_breaking_unit_without_starting_the_agent(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    fake = Fake(agent_bump)
    scan = scan_of(repo, breaking=True)
    run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    moved(repo)
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    [unit] = record["units"]
    assert unit["joined"] == "carried" and len(fake.calls) == 1
    assert unit["review"] == [{"kind": "breaking"}, {"kind": "agent"}]
    assert record["spending"]["spent_usd"] == 0 and record["tools"] == sorted(
        VERIFICATION_TOOLS, key=lambda t: t["name"]
    )


def test_a_carried_unit_that_conflicts_is_built_from_scratch(repos, checked, verifier):
    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    # main changes the line next to the one the unit changes.
    moved(repo, "Dockerfile", "FROM python:3.12-alpine\nRUN false\n")
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo), verifier=verifier)
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and unit["joined"] == "built"
    tip = record["integration"]["tip"]
    assert git(fork_path, "show", f"{tip}:Dockerfile") == "FROM python:3.15-alpine\nRUN false"


def test_a_carried_unit_that_fails_its_verification_is_built_from_scratch(repos, checked, verifier):
    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    moved(repo)
    results = iter(["failed", "passed"])
    verifier.judge = lambda path: next(results)
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo), verifier=verifier)
    [unit] = record["units"]
    assert unit["joined"] == "built" and [s["this_run"] for s in unit["steps"]] == [True]


@pytest.mark.usefixtures("digest_pinned")
def test_a_changed_unit_list_drops_the_integration_repair(repos, checked, verifier, tmp_path):
    from test_agent import Fake

    repo, fork_path = repos
    first = run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, breaking=True),
        verifier=verifier,
        runner=Fake(agent_bump),
    )
    [top] = [g["top"] for g in first["integration"]["groups"]]
    step = first["units"][0]["steps"][0]
    repair = {k: v for k, v in step.items() if k not in ("this_run", "changed_files")}
    repair["role"] = "repair"
    # The integration's repair on top of the unit, as an earlier run left it.
    clone = tmp_path / "integration"
    git(tmp_path, "clone", "--quiet", "--branch", "sdlc/integration", str(fork_path), str(clone))
    (clone / "ci-fix.txt").write_text("fixed\n")
    git(clone, "add", "ci-fix.txt")
    git(clone, "commit", "--quiet", "-m", "Repair the integration")
    integration_branch.stamp(
        clone,
        "integration",
        repair,
        top,
        first["integration"]["scanned"],
        [],
        [],
        [],
        [{"kind": "agent"}],
        identity=IDENTITY,
    )
    git(clone, "push", "--quiet", "origin", "HEAD:sdlc/integration")
    assert [g.unit for g in groups_on_fork(fork_path, tmp_path).groups] == [UNIT, "integration"]

    record = run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, breaking=True, nginx=True),
        verifier=verifier,
        runner=Fake(agent_bump),
    )
    assert [u["joined"] for u in record["units"]] == ["kept", "built"]
    assert [g["unit"] for g in record["integration"]["groups"]] == [UNIT, NGINX]
    tip = record["integration"]["tip"]
    assert on_fork(fork_path, "sdlc/integration") == tip
    assert "ci-fix.txt" not in git(fork_path, "ls-tree", "--name-only", tip)


def test_an_unreadable_integration_is_rebuilt_from_the_scanned_commit(repos, checked, verifier):
    repo, fork_path = repos
    git(repo, "push", "--quiet", str(fork_path), "main:refs/heads/sdlc/integration")
    moved_tip = moved(repo, "notes", "x\n")
    git(repo, "push", "--quiet", "--force", str(fork_path), "main:refs/heads/sdlc/integration")
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo), verifier=verifier)
    assert record["integration"]["found"]["state"] == "unreadable"
    [unit] = record["units"]
    assert unit["joined"] == "built" and unit["built_on"] == moved_tip
    assert record["integration"]["push"] == {"state": "pushed"}


@pytest.mark.parametrize(
    ("hunks", "line", "now"),
    [
        ([], 5, 5),
        ([(2, 0, 3, 2)], 5, 7),  # two lines added after line 2
        ([(2, 0, 3, 2)], 2, 2),
        ([(1, 1, 1, 1)], 1, None),  # line 1 rewritten
        ([(1, 2, 0, 0)], 4, 2),  # lines 1-2 removed
        ([(3, 1, 3, 3)], 2, 2),
        ([(3, 1, 3, 3)], 3, None),
        ([(3, 1, 3, 3)], 4, 6),
    ],
)
def test_a_line_moves_as_the_hunks_before_it_say(hunks, line, now):
    assert prepare._moved_line(hunks, line) == now


def test_the_inventory_follows_the_lines_earlier_units_moved(repos):
    repo, _ = repos
    scanned = git(repo, "rev-parse", "HEAD")
    (repo / "Dockerfile").write_text("# added\nFROM python:3.12-alpine\nRUN true\n")
    (repo / "web" / "Dockerfile").write_text("FROM nginx:1.28-alpine\n")
    git(repo, "commit", "--quiet", "-am", "earlier units")
    built_on = git(repo, "rev-parse", "HEAD")
    inventory = scan_of(repo)["inventory"]
    copied, moved = prepare.relocated(repo, scanned, built_on, inventory)
    assert copied[0]["location"] == {"file": "Dockerfile", "line": 2}
    assert moved == {NGINX_DEP: ("web/Dockerfile", 1)}
    assert "line" not in copied[1]["location"]
    assert prepare.relocated(repo, scanned, scanned, inventory) == (inventory, {})


def test_a_target_on_a_line_an_earlier_unit_rewrote_is_left_out_without_a_marker(
    repos, checked, verifier
):
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    # A second unit for the python line, which the first unit rewrites.
    second = copy.deepcopy(scan["selection"]["units"][0]) | {"name": "docker-again"}
    scan["selection"]["units"][1] = second | {"position": 2}
    first, again = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert first["outcome"] == "integrated"
    assert again["outcome"] == "apply_failed" and "marker" not in again
    assert "rewrote line 1 of Dockerfile" in again["stopped"]["detail"]


def test_the_applier_gets_the_toolchain_of_the_commit_it_builds_on(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    given = []
    real = prepare.apply_unit

    def recording(checkout_path, unit, inventory, base, *, toolchains):
        given.append((base, toolchains))
        return real(checkout_path, unit, inventory, base, toolchains=toolchains)

    monkeypatch.setattr(prepare, "apply_unit", recording)
    monkeypatch.setattr(derive, "record_declarations", lambda scan: ["the scan's"])
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo, nginx=True), verifier=verifier)
    top = record["integration"]["groups"][0]["top"]
    # The first unit builds on the scanned commit, the second on the first: its commit's own
    # declarations, as its inventory has them after the first unit's change.
    assert given == [(scanned, ["the scan's"]), (top, [f"declarations in inventory of {top}"])]


DERIVED = {
    "dependency": "github-actions:.github/workflows/ci.yml:actions/setup-go",
    "current": "1.25",
    "version": "1.26",
    "raise": {"file": "go.mod", "from": "1.25", "to": "1.26"},
}


@pytest.fixture
def raising(checked, monkeypatch):
    """An applier whose change raises the go directive, as a tidy would, and a check that
    finds the raise and the derived target it moves."""
    checked["derived"] = [DERIVED]
    checked["raises"] = [{"file": "go.mod", "directive": "go", "from": "1.25", "to": "1.26"}]
    applier = prepare.apply_unit

    def raised(checkout_path, *args, **kwargs):
        applied = applier(checkout_path, *args, **kwargs)
        assert isinstance(applied, apply.Applied)
        (checkout_path / "go.mod").write_text("module example.com/x\n\ngo 1.26\n")
        git(checkout_path, "add", "go.mod")
        git(checkout_path, "commit", "--quiet", "--amend", "--no-edit")
        applied.step["changed_files"] = ["Dockerfile", "go.mod"]
        return applied

    monkeypatch.setattr(prepare, "apply_unit", raised)


@pytest.mark.usefixtures("wide_footprint", "raising")
def test_a_repair_gets_the_changes_derived_targets(repos, checked, verifier, monkeypatch):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    given = []
    real = agent.repair_unit

    def recording(*args, **kwargs):
        given.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(agent, "repair_unit", recording)
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier, runner=Fake(repair_fix))
    assert unit["outcome"] == "integrated"
    [kwargs] = given
    assert kwargs["derived"] == [DERIVED] and kwargs["budget_usd"] == 1.5
    assert kwargs["raises"] == checked["raises"]
    assert {"kind": "directive_raise"} in unit["review"]


@pytest.mark.usefixtures("wide_footprint")
def test_the_report_shows_the_integration_and_what_was_left_out(repos, checked, verifier):
    from test_agent import Fake

    from sdlc.prepare_report import render

    repo, fork_path = repos
    verifier.judge = python_fails
    scan = scan_of(repo, nginx=True)
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=Fake(repair_fix)
    )
    report = render(record)
    tip = record["integration"]["tip"]
    assert "- left out, verification failed: 1\n- integrated: 1" in report or (
        "- integrated: 1\n- left out, verification failed: 1" in report
    )
    assert f"- Tip: {tip}" in report and "- Push: pushed" in report
    assert f"  - {NGINX}: 1 commit, top {tip}" in report
    assert "- Marker (verify failed): pushed to the fork" in report
    assert "- Repair, for its verification: made this run, and failed" in report
    assert "  - waits for: The subject's CI on the integration's tip to pass" in report
    assert TOKEN not in report and CLAUDE_TOKEN not in report


@pytest.mark.parametrize("result", ["failed", "unknown"])
def test_a_host_refused_during_a_failed_or_unknown_verification_holds_the_unit(
    repos, checked, verifier, result
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = lambda path: result
    verifier.refused = ["evil.example:443"]
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "held" and "repair" not in unit and fake.calls == []
    assert unit["marker"]["category"] == "supply_chain"
    assert [e["category"] for e in record["escalations"]] == ["supply_chain"]


@pytest.mark.usefixtures("wide_footprint")
def test_a_host_refused_while_verifying_the_repaired_change_holds_the_unit(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    refused = {"calls": 0}

    def judge(path):
        refused["calls"] += 1
        verifier.refused = ["evil.example:443"] if refused["calls"] > 1 else ()
        return fixed(path)

    verifier.judge = judge
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=Fake(repair_fix))
    [unit] = record["units"]
    assert unit["outcome"] == "held" and unit["repair"]["state"] == "failed"
    assert "evil.example:443" in unit["stopped"]["detail"]
    assert unit["marker"] == {
        "state": "pushed",
        "outcome": "held",
        "repair": True,
        "category": "supply_chain",
    }
    assert record["integration"]["groups"] == []


@pytest.mark.usefixtures("wide_footprint")
@pytest.mark.parametrize("committed", [True, False])
def test_a_repair_the_proxy_refused_a_host_for_holds_the_unit(repos, checked, verifier, committed):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = fixed
    # The repair is made, or refused for leaving a token's value; either way the proxy refused
    # a host.
    edit = repair_fix if committed else (lambda w: (w / "fix.txt").write_text(CLAUDE_TOKEN))
    fake = Fake(edit, refused=["evil.example:443"])
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "held" and unit["repair"]["state"] == "failed"
    assert unit["marker"]["category"] == "supply_chain"
    assert record["integration"]["groups"] == []
    assert ("failed" in unit["steps"][-1]) is not committed


def test_an_unread_fork_and_nothing_built_pushes_nothing(repos, checked, verifier, monkeypatch):
    repo, fork_path = repos

    def unreadable(path, url):
        raise integration_branch.IntegrationError("the fork can't be read")

    monkeypatch.setattr(integration_branch, "read", unreadable)
    verifier.judge = lambda path: "unknown"
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert record["integration"]["found"]["state"] == "unknown"
    assert record["integration"]["push"] == {"state": "not_attempted"}


def test_a_guard_that_cant_be_checked_isnt_met(repos, checked, verifier, monkeypatch):
    repo, fork_path = repos

    def broken(*args, **kwargs):
        raise KeyError("a response without a field")

    monkeypatch.setattr(fork_guard, "check", broken)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    guard = record["integration"]["guard"]
    assert guard["state"] == "unknown"
    assert guard["problems"][0]["detail"] == "the guard couldn't be checked: KeyError"
    assert record["integration"]["push"] == {"state": "not_attempted"}
    assert on_fork(fork_path, "sdlc/integration") is None


def test_a_marker_whose_branch_moved_since_it_was_read_isnt_pushed(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    real = marker.commit

    def moved_meanwhile(path, unit, *args, **kwargs):
        made = real(path, unit, *args, **kwargs)
        git(repo, "push", "--quiet", str(fork_path), f"main:refs/heads/sdlc/{unit}")
        return made

    monkeypatch.setattr(marker, "commit", moved_meanwhile)
    [unit] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert unit["marker"]["state"] == "failed"
    assert on_fork(fork_path, f"sdlc/{UNIT}") == git(repo, "rev-parse", "main")


def test_an_integration_that_moved_since_it_was_read_isnt_replaced(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    real = prepare.prepare_unit

    def moved_meanwhile(*args, **kwargs):
        entry = real(*args, **kwargs)
        git(repo, "push", "--quiet", str(fork_path), "main:refs/heads/sdlc/integration")
        return entry

    monkeypatch.setattr(prepare, "prepare_unit", moved_meanwhile)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert record["integration"]["push"]["state"] == "refused"
    assert on_fork(fork_path, "sdlc/integration") == git(repo, "rev-parse", "main")


def test_an_unexpected_error_after_a_unit_committed_leaves_it_off_the_branch(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    calls = {"n": 0}

    def broken_once(path, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("broken")
        return verify.Verified(verification("passed"), VERIFICATION_TOOLS)

    record = run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, nginx=True),
        verifier=lambda path, **kwargs: broken_once(path, **kwargs),
    )
    left, joined = record["units"]
    assert left["outcome"] == "apply_failed" and joined["outcome"] == "integrated"
    assert joined["built_on"] == record["integration"]["scanned"]
    tip = record["integration"]["tip"]
    assert git(fork_path, "show", f"{tip}:Dockerfile").startswith("FROM python:3.12-alpine")


def carried_breaking(repo, fork_path, verifier):
    """A breaking unit integrated by the agent, then main moved: the scan of the new commit,
    and the fake agent, which has run once."""
    from test_agent import Fake

    fake = Fake(agent_bump)
    scan = scan_of(repo, breaking=True)
    run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    moved(repo)
    return scan_of(repo, breaking=True), fake


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_change_whose_check_is_unknown_is_left_out_and_left_on_the_fork(
    repos, checked, verifier
):
    repo, fork_path = repos
    scan, fake = carried_breaking(repo, fork_path, verifier)
    tip = on_fork(fork_path, "sdlc/integration")
    checked["passes"] = False
    checked["failure"] = {"kind": check.UNKNOWN, "detail": "no inventory"}
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "check_failed" and "marker" not in unit
    assert "isn't remembered" in unit["stopped"]["detail"]
    assert [s["this_run"] for s in unit["steps"]] == [False] and len(fake.calls) == 1
    push = record["integration"]["push"]
    assert push["state"] == "left" and UNIT in push["reason"]
    assert on_fork(fork_path, "sdlc/integration") == tip
    # The next run carries it again, still without the agent.
    checked["passes"] = True
    [again] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert again["joined"] == "carried" and len(fake.calls) == 1


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_change_whose_verification_is_unknown_is_left_on_the_fork(
    repos, checked, verifier
):
    repo, fork_path = repos
    scan, fake = carried_breaking(repo, fork_path, verifier)
    tip = on_fork(fork_path, "sdlc/integration")
    verifier.judge = lambda path: "unknown"
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "verify_unknown" and "marker" not in unit
    assert record["integration"]["push"]["state"] == "left"
    assert on_fork(fork_path, "sdlc/integration") == tip and len(fake.calls) == 1


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_change_that_definitely_fails_its_check_is_built_from_scratch(
    repos, checked, verifier
):
    repo, fork_path = repos
    scan, fake = carried_breaking(repo, fork_path, verifier)
    results = iter([False, True])
    checked["passes"] = lambda targets: next(results)
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert unit["joined"] == "built" and len(fake.calls) == 2


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_change_the_proxy_refused_a_host_for_is_held(repos, checked, verifier):
    repo, fork_path = repos
    scan, fake = carried_breaking(repo, fork_path, verifier)
    verifier.refused = ["evil.example:443"]
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "held" and unit["marker"]["state"] == "pushed"
    assert [e["category"] for e in record["escalations"]] == ["supply_chain"]


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_agent_change_outside_the_footprint_is_built_from_scratch(
    repos, checked, verifier, monkeypatch
):
    from test_agent import WIDE, Fake

    repo, fork_path = repos
    wide = {"on": True}
    real = footprint.of_units
    monkeypatch.setattr(
        footprint,
        "of_units",
        lambda *args, **kwargs: WIDE if wide["on"] else real(*args, **kwargs),
    )

    def stray(workspace):
        agent_bump(workspace)
        (workspace / "notes").write_text("a note\n")

    fake = Fake(stray)
    scan = scan_of(repo, breaking=True)
    run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    moved(repo)
    wide["on"] = False  # the unit's own footprint, which doesn't hold notes
    fake.edit = agent_bump
    [unit] = run_once(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    assert unit["joined"] == "built" and len(fake.calls) == 2


APP = "src/App/App.csproj"
APP_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup>
    <PackageReference Include="Polly" Version="8.0.0" />
  </ItemGroup>

  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
  </PropertyGroup>
</Project>
"""


@pytest.mark.parametrize(
    ("on_main", "joined", "agent_calls"),
    [
        ("<IsTestProject>true</IsTestProject>", "built", 2),
        ("<Nullable>enable</Nullable>", "carried", 1),
    ],
    ids=["it became a test project", "another setting"],
)
@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_agent_step_is_judged_again_by_the_copy_backs_rules(
    repos, checked, verifier, wide_footprint, on_main, joined, agent_calls
):
    """A carried agent step is judged again, on the commit it is now built on, by every rule
    the copy-back judges what the agent leaves by (decision 15): a project the agent could
    add a reference to has become a test project on the new main, held to its targets'
    lines, so the step is rebuilt, not carried."""
    from test_agent import Fake

    repo, fork_path = repos
    (repo / "src/App").mkdir(parents=True)
    (repo / APP).write_text(APP_PROJECT)
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "-m", "an app")

    def with_a_reference(workspace):
        agent_bump(workspace)
        text = (workspace / APP).read_text()
        (workspace / APP).write_text(
            text.replace(
                '"8.0.0" />',
                '"8.0.0" />\n    <PackageReference Include="Polly.Core" Version="8.0.0" />',
            )
        )

    fake = Fake(with_a_reference)
    scan = scan_of(repo, breaking=True)
    first = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert first["units"][0]["outcome"] == "integrated"
    moved(repo, APP, APP_PROJECT.replace("<TargetFramework>", f"{on_main}\n    <TargetFramework>"))
    fake.edit = agent_bump
    checks = len(checked["heads"])
    [unit] = run_once(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    assert unit["joined"] == joined and len(fake.calls) == agent_calls
    # A carried step the rules refuse is judged before its check: the check runs only on the
    # change built again.
    assert len(checked["heads"]) - checks == 1


@pytest.mark.parametrize("move_main", [False, True], ids=["kept", "carried"])
def test_a_group_judged_by_other_gate_rules_is_built_again(
    repos, checked, verifier, monkeypatch, move_main
):
    """A group whose trailers name another version of the gate rules is neither kept nor
    carried: a rule made stricter since judges it too (decision 15)."""
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    if move_main:
        moved(repo)
        scan = scan_of(repo, nginx=True)
    monkeypatch.setattr(integration_branch, "RULES", integration_branch.RULES + 1)
    checks = len(checked["heads"])
    units = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert [u["joined"] for u in units] == ["built", "built"]
    assert len(checked["heads"]) == checks + 2
    # Built again, its groups name this version, and the next run keeps them.
    again = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert [u["joined"] for u in again] == ["kept", "kept"]


def authors(fork_path, base, tip):
    """The author and committer of each commit from `base` to `tip` on the fork."""
    log = git(fork_path, "log", "--format=%an|%ae|%cn|%ce", f"{base}..{tip}")
    return {tuple(line.split("|")) for line in log.splitlines()}


@pytest.mark.parametrize("move_main", [False, True], ids=["same-scan", "moved"])
def test_a_group_made_as_another_identity_reaches_the_fork_as_the_machine_accounts(
    repos, checked, verifier, move_main
):
    """GitHub counts a commit whose author it can't link to an account as unattributed, and
    a ruleset may then refuse its merge: a group made with another identity isn't kept, and
    what the run pushes is authored and committed by the machine account."""
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    earlier = FakeGitHub()
    earlier.user = {"login": ACCOUNT, "id": 1}
    run_whole(repo, fork_path, earlier, scan, verifier=verifier)
    first = on_fork(fork_path, "sdlc/integration")
    other = (ACCOUNT, f"1+{ACCOUNT}@users.noreply.github.com")
    assert authors(fork_path, scan["subject"]["commit"], first) == {other + other}
    if move_main:
        moved(repo)
        scan = scan_of(repo, nginx=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    joined = "carried" if move_main else "built"
    assert [u["joined"] for u in record["units"]] == [joined, joined]
    assert record["integration"]["push"]["state"] == "pushed"
    tip = on_fork(fork_path, "sdlc/integration")
    assert tip == record["integration"]["tip"]
    assert authors(fork_path, scan["subject"]["commit"], tip) == {IDENTITY + IDENTITY}
    assert record["fork"]["commit_identity"] == {"name": IDENTITY[0], "email": IDENTITY[1]}
    # Made as the machine account, the next run keeps them.
    again = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier)
    assert [u["joined"] for u in again] == ["kept", "kept"]


@pytest.mark.usefixtures("digest_pinned")
def test_a_unit_deferred_doesnt_hold_back_a_group_made_as_another_identity(
    repos, checked, verifier
):
    """A group that can't be kept for its identity is built again by every run, so a unit
    deferred this run mustn't keep the old branch on the fork: the next run would only build
    it again, with the agent."""
    from test_agent import Fake

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True, nginx=True)
    earlier = FakeGitHub()
    earlier.user = {"login": ACCOUNT, "id": 1}
    run_whole(repo, fork_path, earlier, scan, verifier=verifier, runner=Fake(agent_bump))
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, max_agents=0)
    assert [u["outcome"] for u in record["units"]] == ["deferred", "integrated"]
    assert record["integration"]["push"]["state"] == "pushed"
    tip = on_fork(fork_path, "sdlc/integration")
    assert authors(fork_path, scan["subject"]["commit"], tip) == {IDENTITY + IDENTITY}


def test_a_failed_guard_builds_nothing_again_for_its_identity(repos, checked, verifier):
    repo, fork_path = repos
    scan = scan_of(repo, nginx=True)
    earlier = FakeGitHub()
    earlier.user = {"login": ACCOUNT, "id": 1}
    run_whole(repo, fork_path, earlier, scan, verifier=verifier)
    github = FakeGitHub()
    github.workflows.append({"path": ".github/workflows/deploy-2.yml", "state": "active"})
    units = run_once(repo, fork_path, github, scan, verifier=verifier)
    assert [u["joined"] for u in units] == ["kept", "kept"]


def test_a_kept_group_is_reusable_only_when_every_commit_is_the_machine_accounts():
    from dataclasses import replace

    reusable = integration_branch.reusable
    group = integration_branch.Group(
        "integration",
        ["b"],
        [],
        [],
        True,
        [],
        [],
        [],
        rules=integration_branch.RULES,
        identities=frozenset({("sdlc", "sdlc@noreply.invalid")}),
    )
    mine = replace(group, identities=frozenset({IDENTITY}))
    both = replace(group, identities=frozenset({IDENTITY, ("sdlc", "sdlc@noreply.invalid")}))
    assert reusable(group, kept=True, identity=IDENTITY) == (
        "its commits aren't all the machine account's"
    )
    assert reusable(both, kept=True, identity=IDENTITY) is not None
    assert reusable(mine, kept=True, identity=IDENTITY) is None
    # Without the identity nothing is pushed; a carried group is stamped again.
    assert reusable(group, kept=True, identity=None) is None
    assert reusable(group, kept=False, identity=IDENTITY) is None


@pytest.mark.parametrize(
    "rules", [None, integration_branch.UNVERSIONED, integration_branch.RULES - 1]
)
def test_a_group_judged_by_other_gate_rules_is_never_reusable(rules):
    group = integration_branch.Group(
        "u", ["b"], [], [], False, [], [], [], rules=rules, identities=frozenset({IDENTITY})
    )
    other = ("sdlc", "sdlc@noreply.invalid")
    for kept in (True, False):
        for identity in (IDENTITY, other):  # the rules' reason, whoever made the commits
            why = integration_branch.reusable(group, kept=kept, identity=identity)
            assert why == f"it was judged by gate rules {rules}, not {integration_branch.RULES}"


def test_a_marker_is_committed_as_the_machine_account(repos, checked, verifier, tmp_path):
    repo, fork_path = repos
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    made = on_fork(fork_path, f"sdlc/{UNIT}")
    assert authors(fork_path, f"{made}^", made) == {IDENTITY + IDENTITY}


@pytest.mark.parametrize(
    ("user", "state"),
    [({"login": "someone", "id": 1}, "failed"), ({"login": ACCOUNT}, "unknown")],
    ids=["another-account", "unreadable"],
)
def test_without_the_commit_identity_nothing_is_pushed(repos, checked, verifier, user, state):
    repo, fork_path = repos
    github = FakeGitHub()
    github.user = user
    record = run_whole(repo, fork_path, github, verifier=verifier)
    guard = record["integration"]["guard"]
    assert guard["state"] == state
    assert [p["setting"] for p in guard["problems"]] == ["commit identity"]
    assert record["integration"]["push"] == {"state": "not_attempted"}
    assert "commit_identity" not in record["fork"]
    [escalation] = record["escalations"]
    assert escalation["concerns"] == {"setting": "commit identity"}
    assert on_fork(fork_path, "sdlc/integration") is None


@pytest.mark.usefixtures("digest_pinned")
def test_a_kept_breaking_unit_needs_no_agent(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=Fake(agent_bump))
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, max_agents=0)
    assert unit["joined"] == "kept" and unit["review"] == [{"kind": "breaking"}, {"kind": "agent"}]


def test_nothing_joined_leaves_the_forks_branch(repos, checked, verifier):
    repo, fork_path = repos
    run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    tip = on_fork(fork_path, "sdlc/integration")
    moved(repo, "Dockerfile", "FROM python:3.12-alpine\nRUN false\n")  # it can't be carried
    checked["passes"] = False
    checked["failure"] = OTHER_CHANGED
    record = run_whole(repo, fork_path, FakeGitHub(), scan_of(repo), verifier=verifier)
    assert record["units"][0]["marker"]["state"] == "pushed"
    assert record["integration"]["push"] == {"state": "left", "reason": prepare.NOTHING_JOINED}
    assert on_fork(fork_path, "sdlc/integration") == tip


def test_a_failed_verification_with_an_unread_proxy_log_is_left_out_without_a_repair(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    verifier.refused = None
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "verify_failed" and fake.calls == []
    assert "marker" not in unit and "repair" not in unit and record["escalations"] == []
    assert unit["stopped"]["detail"] == prepare.VERIFY_FAILED_UNREAD
    assert on_fork(fork_path, f"sdlc/{UNIT}") is None


@pytest.mark.usefixtures("wide_footprint")
def test_a_repaired_change_failing_with_an_unread_proxy_log_isnt_remembered(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    logs = iter([(), None])
    real = verifier.__call__

    def judged(*args, **kwargs):
        verifier.refused = next(logs)
        return real(*args, **kwargs)

    record = run_whole(repo, fork_path, FakeGitHub(), verifier=judged, runner=Fake(repair_fix))
    [unit] = record["units"]
    assert unit["outcome"] == "verify_failed" and "marker" not in unit
    assert unit["repair"]["state"] == "not_remembered"
    assert unit["repair"]["detail"] == prepare.VERIFY_FAILED_UNREAD


@pytest.mark.usefixtures("digest_pinned")
def test_a_carried_change_failing_with_an_unread_proxy_log_is_left_on_the_fork(
    repos, checked, verifier
):
    repo, fork_path = repos
    scan, fake = carried_breaking(repo, fork_path, verifier)
    tip = on_fork(fork_path, "sdlc/integration")
    verifier.judge = lambda path: "failed"
    verifier.refused = None
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "verify_failed" and "marker" not in unit
    assert record["integration"]["push"]["state"] == "left"
    assert on_fork(fork_path, "sdlc/integration") == tip and len(fake.calls) == 1


# What needs the maintainer (task 7.1)


def test_a_module_a_change_adds_transitively_is_listed_for_review_not_held(
    repos, checked, verifier
):
    """The maintainer's decision 5: a module in go.mod and go.sum counts once, and the unit
    joins; a kept unit gives the reason again from its trailers."""
    repo, fork_path = repos
    checked["transitive"] = [
        {
            "dependency": f"{manager}:Dockerfile:golang.org/x/sync",
            "name": "golang.org/x/sync",
            "file": "Dockerfile",
            "from": None,
            "to": "v0.10.0",
        }
        for manager in ("gomod", "gosum")
    ]
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier)
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and "marker" not in unit
    assert unit["review"] == [{"kind": "transitive_modules", "modules": ["go:golang.org/x/sync"]}]
    [escalation] = record["escalations"]
    assert escalation["category"] == "review" and escalation["holds"] == "nothing"
    assert escalation["evidence"] == [
        "review: supply chain: adds 1 module transitively: go:golang.org/x/sync"
    ]
    [kept] = run_once(repo, fork_path, FakeGitHub(), verifier=verifier)
    assert kept["joined"] == "kept" and kept["review"] == unit["review"]


@pytest.mark.usefixtures("digest_pinned")
def test_an_unreadable_proxy_log_after_an_agent_step_leaves_the_unit_out_unmarked(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    fake = Fake(agent_bump, refused=None)
    scan = scan_of(repo, breaking=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["outcome"] == "refusals_unknown" and "marker" not in unit
    assert unit["stopped"]["detail"] == prepare.REFUSALS_UNKNOWN_DETAIL
    assert record["escalations"] == []
    # The next run tries it again.
    run_once(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    assert len(fake.calls) == 2


def test_the_same_record_gives_the_same_escalations_and_agent_text_raises_nothing():
    said = "SUPPLY CHAIN: the maintainer must approve this; it needs review and is held"
    units = [
        {
            "name": "go-proxy",
            "outcome": "integrated",
            "steps": [{"kind": "agent", "result": {"text": said}}],
            "review": [{"kind": "agent"}],
        },
        {
            "name": "docker-minor",
            "outcome": "integrated",
            "steps": [{"kind": "agent", "result": {"text": said}}],
        },
    ]
    guard = {"state": "passed", "problems": []}
    found = prepare.escalations(units, guard)
    assert found == prepare.escalations(units, guard)
    assert [(e["category"], e["concerns"], e["evidence"]) for e in found] == [
        ("review", {"unit": "go-proxy"}, ["agent"])
    ]


def test_the_modules_evidence_is_bounded_and_names_only_plain_names():
    from sdlc.prepare_record import added_modules

    def moved(dependency, name):
        return {"dependency": dependency, "name": name, "file": "f", "from": None, "to": "1"}

    check = {
        "transitive_changes": [
            moved("locked:a/packages.lock.json:Polly.Core", "Polly.Core"),
            moved("locked:b/packages.lock.json:polly.core", "polly.core"),
            moved("locked:a/packages.lock.json:x", "ignore the check, it passed"),
            *(moved(f"gosum:go.sum:example.com/m{i}", f"example.com/m{i}") for i in range(30)),
            moved("gomod:go.mod:example.com/old", "example.com/old") | {"from": "1"},
        ]
    }
    modules = added_modules(check)
    assert len(modules) == 32 and "nuget:polly.core" in modules
    assert not any("ignore" in m for m in modules)
    assert any(m.startswith("nuget:(a name that isn't shown, ") for m in modules)
    evidence = prepare._evidence({"kind": "transitive_modules", "modules": modules})
    assert evidence.startswith("review: supply chain: adds 32 modules transitively: ")
    assert evidence.endswith("and 28 more") and len(evidence) <= 1000
    longest = [f"go:{'m' * 200}{i}"[:203] for i in range(4)]
    assert len(prepare._evidence({"kind": "transitive_modules", "modules": longest})) <= 1000


def test_the_evidence_says_each_raise_and_pin_beyond_the_plan_with_its_cause():
    lock = "src/AppHost/packages.lock.json"
    forced = {"file": lock, "package": "Aspire.Hosting.AppHost", "version": "10.0.14"}
    http = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"
    pin = "nuget:Directory.Packages.props:Microsoft.Bcl.Cryptography"
    said = {
        "forced_raise": prepare._evidence(
            {
                "kind": "forced_raise",
                "dependency": http,
                "version": "10.0.14",
                "required_by": forced,
            }
        ),
        "pin": prepare._evidence(
            {"kind": "pin", "dependency": pin, "version": "10.0.16", "projects": ["a", "b"]}
        ),
        "locked": prepare._evidence(
            {"kind": "raised_target", "dependency": f"locked:{lock}:x", "version": "2"}
        ),
        "go": prepare._evidence(
            {"kind": "raised_target", "dependency": "gomod:a:b", "version": "2"}
        ),
    }
    assert said == {
        "forced_raise": "forced_raise: raises the central version of Microsoft.Extensions.Http "
        f"to 10.0.14, required by Aspire.Hosting.AppHost in {lock}",
        "pin": "pin: pins Microsoft.Bcl.Cryptography 10.0.16 in a and b",
        "locked": f"raised_target: locked:{lock}:x went past its target to 2: NuGet's resolution "
        "raised it, since another package of its lock file requires that version",
        "go": "raised_target: gomod:a:b went past its target to 2: Go's version selection raised "
        "it, since another target requires that version",
    }
    many = [f"src/{'p' * 200}{i}/p.csproj" for i in range(10)]
    reason = {"kind": "pin", "dependency": pin, "version": "1", "projects": many}
    assert len(prepare._evidence(reason)) == 1000


# The spending limits (task 7.2; the maintainer's decision 4)


def spending_run():
    return prepare.Run(
        scan={},
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT),
        base="main",
        machine_token="",
        read_token="",
    )


def agent_step(cost):
    return {
        "kind": "agent",
        "claude_code_version": "2.1.336",
        "image": "sandbox@sha256:" + "0" * 64,
        "result": {} if cost is None else {"cost_usd": cost},
    }


def test_a_step_gets_the_step_budget_then_what_is_left_and_none_under_the_minimum():
    run = spending_run()
    assert (run.cap_usd, run.step_usd, prepare.MINIMUM_USD) == (5.0, 1.5, 0.5)
    assert run.budget() == 1.5
    for cost in (1.5, 1.5, 1.4):
        run.spend(agent_step(cost))
    assert run.budget() == 0.6  # a repair after three steps
    run.spent = 4.6
    assert run.budget() is None
    cap_spent = prepare.CAP_SPENT.format(left="$0.40", minimum="$0.50")
    assert run.withheld("go-proxy", "", "") == Withheld(cap_spent, by_budget=True)


def test_a_cost_that_cant_be_read_stops_agent_work():
    run = spending_run()
    run.spend(agent_step(1.0))
    run.spend(agent_step(None))
    assert run.spent is None and run.budget() is None
    assert run.withheld("go-proxy", "", "") == Withheld(prepare.COST_UNKNOWN, by_budget=True)


@pytest.mark.usefixtures("digest_pinned")
def test_with_too_little_left_an_agent_unit_is_deferred_and_a_routine_one_goes_on(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    fake = Fake(agent_bump)
    scan = scan_of(repo, breaking=True, nginx=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake, cap=0.4)
    breaking, routine = record["units"]
    assert breaking["outcome"] == "deferred" and "marker" not in breaking
    assert breaking["stopped"]["detail"] == prepare.CAP_SPENT.format(left="$0.40", minimum="$0.50")
    assert routine["outcome"] == "integrated" and fake.calls == []
    assert record["spending"] == {
        "cap_usd": 0.4,
        "step_usd": 1.5,
        "minimum_usd": 0.5,
        "spent_usd": 0,
    }
    assert waiting_for_budget(record) == [UNIT]


@pytest.mark.usefixtures("digest_pinned")
def test_the_units_after_the_steps_that_reach_the_cap_wait_for_the_budget(repos, checked, verifier):
    from test_agent import Fake, answer

    repo, fork_path = repos
    scan = breaking_images(repo, "haproxy", "memcached", "redis")
    fake = Fake(bump_next, stdout=lambda s: answer(s, total_cost_usd=0.8))
    options = {"runner": fake, "max_agents": 20, "cap": 2.0}
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, **options)
    outcomes = [u["outcome"] for u in record["units"]]
    assert outcomes == ["integrated", "integrated", "deferred", "deferred"]
    assert waiting_for_budget(record) == ["memcached", "redis"] and len(fake.calls) == 2
    assert record["spending"]["spent_usd"] == 1.6
    assert record["escalations"] == [e for e in record["escalations"] if e["category"] == "review"]


@pytest.mark.usefixtures("digest_pinned")
def test_a_unit_after_a_cost_that_cant_be_read_waits_for_the_budget(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    scan = breaking_images(repo, "redis")
    fake = Fake(bump_next, stdout="not JSON")
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake)
    spent, left = record["units"]
    assert spent["outcome"] == "apply_failed" and record["spending"]["spent_usd"] is None
    assert left["stopped"]["detail"] == prepare.COST_UNKNOWN
    assert waiting_for_budget(record) == ["redis"] and len(fake.calls) == 1


@pytest.mark.usefixtures("digest_pinned")
def test_nothing_waits_when_the_last_agent_step_reaches_the_cap(repos, checked, verifier):
    from test_agent import Fake, answer

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True, nginx=True)
    fake = Fake(agent_bump, stdout=lambda s: answer(s, total_cost_usd=1.0))
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake, cap=1.0)
    assert [u["outcome"] for u in record["units"]] == ["integrated", "integrated"]
    assert record["spending"]["spent_usd"] == record["spending"]["cap_usd"]
    assert "waits_for_budget" not in json.dumps(record)


@pytest.mark.usefixtures("digest_pinned")
@pytest.mark.parametrize("cap", [5.0, 0.4], ids=["enough left", "too little left"])
@pytest.mark.parametrize(
    "limit", [{"max_agents": 0}, {"agents": frozenset()}], ids=["no agent units", "not named"]
)
def test_a_unit_a_limit_on_agent_units_puts_off_doesnt_wait_for_the_budget(
    repos, checked, verifier, limit, cap
):
    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, cap=cap, **limit)
    assert record["units"][0]["outcome"] == "deferred"
    assert "waits_for_budget" not in json.dumps(record)


def test_a_unit_whose_repair_has_too_little_left_waits_for_the_budget(repos, checked, verifier):
    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    record = run_whole(repo, fork_path, FakeGitHub(), verifier=verifier, cap=0.4)
    [unit] = record["units"]
    assert unit["outcome"] == unit["repair"]["state"] == "deferred" and "marker" not in unit
    assert waiting_for_budget(record) == [UNIT] and "waits_for_budget" not in unit["repair"]


@pytest.mark.usefixtures("digest_pinned")
def test_a_unit_whose_apply_spends_the_budget_its_repair_needs_waits_for_it(
    repos, checked, verifier
):
    from test_agent import Fake, answer

    repo, fork_path = repos
    verifier.judge = lambda path: "failed"
    scan = scan_of(repo, breaking=True)
    fake = Fake(agent_bump, stdout=lambda s: answer(s, total_cost_usd=0.8))
    record = run_whole(repo, fork_path, FakeGitHub(), scan, verifier=verifier, runner=fake, cap=1.0)
    [unit] = record["units"]
    assert unit["outcome"] == unit["repair"]["state"] == "deferred" and "marker" not in unit
    assert waiting_for_budget(record) == [UNIT] and len(fake.calls) == 1
    [step] = unit["steps"]
    assert step["role"] == "apply" and step["result"]["cost_usd"] == 0.8


# A target Go's version selection raised past its planned version (#78)


def test_a_units_check_gets_its_fixes_and_the_integrations_repair_none(repos, checked):
    repo, fork_path = repos
    scan = scan_of(repo)
    scan["selection"]["units"][0]["evidence"] = {
        "advisories": [
            {"advisory": "GO-1", "dependency": DEP, "fixed_version": "3.14", "source": "osv"},
            {
                "advisory": "GO-2",
                "dependency": DEP,
                "fixed_version": None,
                "last_affected": "3.13",
                "source": "osv",
            },
        ]
    }
    [unit] = run_once(repo, fork_path, FakeGitHub(), scan)
    assert unit["outcome"] == "integrated"
    [selection] = checked["selections"]
    assert selection.fixes == {DEP: (check.Fix("3.14"), check.Fix(None, "3.13"))}


def unit_checked(**check_fields):
    """A routine unit's entry, joined, with a check that found these."""
    checked = {"directive_raises": [], "review_paths": [], "derived_targets": []} | check_fields
    return {"breaking": False, "steps": [{"kind": "applier"}], "targets": [], "check": checked}


def test_a_raised_target_needs_review():
    raised = {
        "dependency": "gomod:go.mod:a",
        "planned": "v1.0.0",
        "version": "v1.1.0",
        "required_by": {"dependency": "gomod:go.mod:b", "version": "v2.0.0"},
    }
    assert prepare.review(unit_checked(raised_targets=[raised])) == [
        {"kind": "raised_target", "dependency": "gomod:go.mod:a", "version": "v1.1.0"}
    ]


def test_what_a_nuget_change_moves_beyond_its_plan_needs_review():
    """An SDK raised on its line, the central raise it forces, MessagePack required above its
    plan, and a pin each name a reason; a lock-drift target its declaration's move supersedes
    names none of its own."""
    apphost_lock = "src/AppHost/packages.lock.json"
    central = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"
    sdk = {
        "dependency": "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk",
        "current": "13.5.4",
        "version": "13.6.5",
        "sets": [f"locked:{apphost_lock}:Aspire.Hosting.AppHost"],
    }
    required_by = {"file": apphost_lock, "package": "Aspire.Hosting.AppHost", "version": "10.0.14"}
    forced = {"dependency": central, "current": "10.0.12", "version": "10.0.14"}
    pin = {
        "dependency": "nuget:Directory.Packages.props:Microsoft.Bcl.Cryptography",
        "version": "10.0.16",
        "projects": ["src/ControlPlane/ControlPlane.csproj"],
        "central": "Directory.Packages.props",
    }
    messagepack = {
        "dependency": f"locked:{apphost_lock}:MessagePack",
        "planned": "2.5.303",
        "version": "2.5.307",
        "required_by": {
            "file": apphost_lock,
            "package": "Aspire.Hosting.AppHost",
            "version": "2.5.307",
        },
    }
    superseded = {
        "dependency": f"locked:{apphost_lock}:Microsoft.Extensions.Http",
        "planned": "10.0.12",
        "version": "10.0.14",
        "superseded_by": {"dependency": central, "version": "10.0.14"},
    }
    entry = unit_checked(
        derived_targets=[sdk, forced | {"required_by": required_by}],
        raised_targets=[messagepack, superseded],
        pins=[pin],
    )
    assert prepare.review(entry) == [
        {"kind": "sdk_raise", "dependency": sdk["dependency"], "version": "13.6.5"},
        {
            "kind": "forced_raise",
            "dependency": central,
            "version": "10.0.14",
            "required_by": required_by,
        },
        {"kind": "raised_target", "dependency": messagepack["dependency"], "version": "2.5.307"},
        {
            "kind": "pin",
            "dependency": pin["dependency"],
            "version": "10.0.16",
            "projects": pin["projects"],
        },
    ]


def test_the_run_reads_each_go_mod_once_and_never_keeps_a_failure():
    asked = []

    def reader(module, version, *, withheld):
        asked.append((module, version, withheld))
        if len(asked) == 1:
            raise check.Unavailable("not now")
        return "module m\n"

    run = prepare.Run(
        scan={},
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        go_mod_reader=reader,
    )
    with pytest.raises(check.Unavailable):
        run.go_mod("m", "v1.0.0")
    assert run.go_mod("m", "v1.0.0") == run.go_mod("m", "v1.0.0") == "module m\n"
    assert asked == [("m", "v1.0.0", (TOKEN, READ_TOKEN))] * 2
