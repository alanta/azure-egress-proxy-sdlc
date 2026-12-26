"""The integration branch's trailers and groups, on local git repositories."""

import json
import os
import subprocess

import pytest

from sdlc import branch, integration_branch
from sdlc.integration_branch import (
    DERIVED_KEY,
    REVIEW,
    RULES,
    RULES_KEY,
    UNIT,
    Integration,
    IntegrationError,
    Unreadable,
    message,
    parse,
    read,
    read_at,
    stamp,
)
from sdlc.prepare_record import canonical_targets

IDENTITY = ("alanta-factory", "4242+alanta-factory@users.noreply.github.com")

GO = [
    {
        "dependency": "gomod:proxy/go.mod:golang.org/x/net",
        "current": "v0.30.0",
        "version": "v0.31.0",
    }
]
DOCKER = [{"dependency": "dockerfile:Dockerfile:python", "current": "3.12", "version": "3.13"}]
APPLY = {"kind": "applier"}
AGENT = {
    "kind": "agent",
    "model": "claude-test",
    "image": "sdlc-agent@sha256:" + "0" * 64,
    "claude_code_version": "2.0.0",
    "prompt_sha256": "1" * 64,
    "result": {"turns": 3, "cost_usd": 0.1, "session_id": "0c3e1a52-1b2c-4d5e-8f90-123456789abc"},
}
DERIVED_TARGETS = [
    {
        "dependency": "dockerfile:proxy/Dockerfile:golang",
        "current": "1.25-alpine",
        "version": "1.26-alpine",
        "raise": {"file": "proxy/go.mod", "from": "1.25.0", "to": "1.26.0"},
    }
]
REVIEW_REASONS = [
    {"kind": "path", "path": "proxy/Dockerfile"},
    {"kind": "directive_raise"},
]


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "go.mod").write_text("go 1.25.0\n")
    (repo / "Dockerfile").write_text("FROM python:3.12\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    return repo


def head(repo, ref="HEAD"):
    return git(repo, "rev-parse", ref)


def step(repo, unit, targets, what, *, role=None, scanned=None, derived=(), review=(), file=None):
    """Commit a change to `file` (or a file of the unit's own) as a step of the unit, then
    stamp it as the host does after its check."""
    scanned = scanned or head(repo, "main")
    built_on = head(repo)
    path = repo / (file or f"{unit}.txt")
    path.write_text(path.read_text() + what if path.exists() else what)
    recorded = APPLY if role is None else AGENT | {"role": role}
    reasons = [] if unit == "integration" else ["batch"]
    if unit == "integration":
        # A unit's branch can't hold no targets; the integration's repair is stamped directly.
        git(repo, "add", "--all")
        git(repo, "commit", "--quiet", "-m", "Repair the integration")
    else:
        branch.commit_step(
            repo,
            f"{role or 'apply'} {unit}",
            recorded,
            scanned,
            targets,
            role == "repair",
            reasons=reasons,
        )
    review = [*review, *([{"kind": "agent"}] if role else [])]
    return stamp(
        repo,
        unit,
        recorded | {"this_run": True, "changed_files": [path.name]},
        built_on,
        scanned,
        targets if unit != "integration" else [],
        reasons,
        list(derived),
        review,
        identity=IDENTITY,
    )


def build(repo, *groups):
    """The integration branch at the scanned commit `main`, with each (unit, targets, roles)."""
    scanned = head(repo, "main")
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    for unit, targets, roles in groups:
        for role in roles:
            step(repo, unit, targets, f"{role}\n", role=role, scanned=scanned)
    return scanned


def test_two_units_with_a_repair_read_back_as_two_groups(repo):
    scanned = build(repo, ("go-proxy", GO, [None, "repair"]), ("docker-minor", DOCKER, [None]))
    found = read_at(repo, head(repo))
    assert isinstance(found, Integration), found
    assert found.base == scanned
    assert [g.unit for g in found.groups] == ["go-proxy", "docker-minor"]
    proxy, docker = found.groups
    assert len(proxy.commits) == 2 and proxy.repair
    assert [s.get("role", "apply") for s in proxy.steps] == ["apply", "repair"]
    assert all(not s["this_run"] for s in proxy.steps)
    assert proxy.steps[0]["changed_files"] == ["go-proxy.txt"]
    assert not docker.repair and len(docker.commits) == 1
    assert proxy.targets == GO and proxy.reasons == ["batch"]
    # The prefixes are the groups' top commits; the last is the tip.
    assert found.prefixes == [proxy.commits[-1], head(repo)]
    assert found.prefixes[0] == head(repo, "HEAD~1")
    assert proxy.record() == {"unit": "go-proxy", "top": proxy.top, "commits": 2, "repair": True}
    assert proxy.identities == docker.identities == {IDENTITY}


def test_a_group_reads_back_its_targets_commit_sha(repo):
    action = {"dependency": "ci.yml:actions/upload-artifact", "current": "v7", "version": "v7"}
    pinned = [action | {"digest": "a" * 40}]
    build(repo, ("actions", pinned, [None]), ("go-proxy", GO, [None]))
    found = read_at(repo, head(repo))
    assert isinstance(found, Integration), found
    assert [g.targets for g in found.groups] == [pinned, GO]


def test_a_group_reads_back_every_author_and_committer(repo):
    build(repo, ("go-proxy", GO, [None, "repair"]))
    other = {"GIT_COMMITTER_NAME": "sdlc", "GIT_COMMITTER_EMAIL": "sdlc@noreply.invalid"}
    subprocess.run(
        ["git", "commit", "--quiet", "--amend", "--no-edit", "--author", "sdlc <s@x.invalid>"],
        cwd=repo,
        check=True,
        env=os.environ | other,
    )
    [group] = read_at(repo, head(repo)).groups
    assert group.identities == {IDENTITY, ("sdlc", "s@x.invalid"), ("sdlc", "sdlc@noreply.invalid")}


def test_a_kept_group_reads_back_its_derived_targets_and_review_reasons(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "go-proxy", GO, "x\n", derived=DERIVED_TARGETS, review=REVIEW_REASONS)
    found = read_at(repo, head(repo))
    (group,) = found.groups
    assert group.derived == DERIVED_TARGETS
    # In the canonical order: by kind, then path or dependency.
    assert group.review == [
        {"kind": "directive_raise"},
        {"kind": "path", "path": "proxy/Dockerfile"},
    ]


def test_the_top_commit_of_a_group_gives_its_values(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "go-proxy", GO, "a\n", review=[{"kind": "path", "path": "a"}])
    step(repo, "go-proxy", GO, "b\n", role="repair", review=REVIEW_REASONS, derived=DERIVED_TARGETS)
    (group,) = read_at(repo, head(repo)).groups
    assert group.derived == DERIVED_TARGETS
    assert {"kind": "path", "path": "a"} not in group.review


def test_the_integration_repair_is_a_group_of_its_own_at_the_top(repo):
    build(repo, ("go-proxy", GO, [None]))
    step(repo, "integration", [], "fix\n", role="repair")
    found = read_at(repo, head(repo))
    assert [g.unit for g in found.groups] == ["go-proxy", "integration"]
    assert found.groups[-1].repair and found.groups[-1].targets == []


def test_an_integration_repair_below_a_unit_is_unreadable(repo):
    build(repo, ("go-proxy", GO, [None]))
    step(repo, "integration", [], "fix\n", role="repair")
    step(repo, "docker-minor", DOCKER, "x\n")
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "top group" in found.why


def test_a_commit_without_trailers_makes_it_unreadable(repo):
    build(repo, ("go-proxy", GO, [None]))
    (repo / "other.txt").write_text("someone else\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "A foreign commit")
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "not a subject line and the trailers" in found.why


def test_a_foreign_commit_below_the_units_makes_it_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    (repo / "other.txt").write_text("someone else\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "A foreign commit\n\nSdlc-Unit: go-proxy")
    step(repo, "go-proxy", GO, "x\n", scanned=scanned)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "missing" in found.why


def test_a_repeated_unit_makes_it_unreadable(repo):
    build(repo, ("go-proxy", GO, [None]), ("docker-minor", DOCKER, [None]))
    step(repo, "go-proxy", GO, "again\n", role="repair")
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "two groups" in found.why


def test_a_base_that_isnt_an_ancestor_makes_it_unreadable(repo):
    git(repo, "checkout", "--quiet", "-b", "elsewhere")
    (repo / "side.txt").write_text("side\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "side")
    elsewhere = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", "main")
    step(repo, "go-proxy", GO, "x\n", scanned=elsewhere)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "isn't an ancestor" in found.why


def test_commits_naming_different_bases_make_it_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "go-proxy", GO, "x\n", scanned="f" * 40)
    step(repo, "docker-minor", DOCKER, "y\n", scanned=scanned)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "another base" in found.why


def test_a_group_starting_with_a_repair_is_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "go-proxy", GO, "x\n", role="repair", scanned=scanned)
    assert isinstance(read_at(repo, head(repo)), Unreadable)


def test_a_group_naming_other_targets_is_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "go-proxy", GO, "x\n", scanned=scanned)
    step(repo, "go-proxy", DOCKER, "y\n", role="repair", scanned=scanned)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "other targets" in found.why


def test_a_merge_makes_it_unreadable(repo):
    scanned = build(repo, ("go-proxy", GO, [None]))
    git(repo, "checkout", "--quiet", "-b", "side", scanned)
    (repo / "side.txt").write_text("side\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "side")
    git(repo, "checkout", "--quiet", "sdlc/integration")
    git(repo, "merge", "--quiet", "--no-ff", "--no-edit", "side")
    assert isinstance(read_at(repo, head(repo)), Unreadable)


def test_stamping_keeps_the_tree_and_the_subject(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    (repo / "a.txt").write_text("a\n")
    branch.commit_step(repo, "Apply go-proxy", APPLY, scanned, GO, False, reasons=["batch"])
    tree, before = head(repo, "HEAD^{tree}"), head(repo)
    stamped = stamp(
        repo, "go-proxy", APPLY, scanned, scanned, GO, ["batch"], [], [], identity=IDENTITY
    )
    assert stamped != before and head(repo, "HEAD^{tree}") == tree
    assert git(repo, "log", "-1", "--format=%s") == "Apply go-proxy"
    # Committed as the machine account, whoever committed the step.
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == "{0} <{1}>|{0} <{1}>".format(
        *IDENTITY
    )
    parsed = parse(git(repo, "log", "-1", "--format=%B"))
    assert parsed["unit"] == "go-proxy" and parsed["step"] == APPLY


@pytest.mark.parametrize(
    ("unit", "step_", "targets", "reasons", "derived"),
    [
        ("integration", APPLY, GO, ["batch"], []),  # the integration's repair names no targets
        ("Not A Name", APPLY, GO, ["batch"], []),
        ("go-proxy", APPLY | {"failed": "check_failed"}, GO, ["batch"], []),
        ("go-proxy", APPLY, GO, ["batch"], [{"dependency": "x"}]),
        ("integration", APPLY, [], [], []),  # the integration's repair is the agent's
        ("go-proxy", APPLY, [], ["batch"], []),  # a unit has targets
    ],
)
def test_stamping_refuses_what_the_record_wouldnt_accept(
    repo, unit, step_, targets, reasons, derived
):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "x")
    before = head(repo)
    with pytest.raises(IntegrationError):
        stamp(
            repo,
            unit,
            step_,
            head(repo, "HEAD^"),
            head(repo, "HEAD^"),
            targets,
            reasons,
            derived,
            [],
            identity=IDENTITY,
        )
    assert head(repo) == before


def test_stamping_refuses_a_commit_not_on_the_commit_it_was_built_on(repo):
    scanned = head(repo)
    # HEAD is still the scanned commit: nothing was committed for the unit.
    with pytest.raises(IntegrationError, match="isn't built on"):
        stamp(repo, "go-proxy", APPLY, scanned, scanned, GO, ["batch"], [], [], identity=IDENTITY)
    assert head(repo) == scanned
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "empty")
    with pytest.raises(IntegrationError, match="changes nothing"):
        stamp(repo, "go-proxy", APPLY, scanned, scanned, GO, ["batch"], [], [], identity=IDENTITY)


def test_upstream_text_cant_add_a_trailer():
    hostile = [{"dependency": "d", "current": "1\nSdlc-Unit: evil", "version": "2"}]
    text = message("Apply x", "x", APPLY, "a" * 40, hostile, ["batch"], False, [], [])
    trailers = text.split("\n\n")[-1].splitlines()
    assert [t.split(": ")[0] for t in trailers] == list(integration_branch.KEYS)
    assert parse(text)["targets"][0]["current"] == "1\nSdlc-Unit: evil"


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.replace(f"{DERIVED_KEY}: []", f"{DERIVED_KEY}: [ ]"),
        lambda t: t.replace(f"{REVIEW}: []", f'{REVIEW}: [{{"kind":"nope"}}]'),
        lambda t: t.replace(f"{UNIT}: x", f"{UNIT}: X"),
        lambda t: t.replace(f"{UNIT}: x\n", ""),
        lambda t: t + "\nSdlc-Extra: 1",
        lambda t: t.replace('"kind":"applier"', '"kind":"applier","budget_usd":1'),
        lambda t: t.replace(f"{RULES_KEY}: {RULES}", f"{RULES_KEY}: 0{RULES}"),
        lambda t: t.replace(f"{RULES_KEY}: {RULES}", f"{RULES_KEY}: 0"),
        lambda t: t.replace(f"{RULES_KEY}: {RULES}", f"{RULES_KEY}: two"),
        lambda t: t.replace(f"{RULES_KEY}: {RULES}", f"{RULES_KEY}: \u0662"),
        lambda t: t + f"\n{RULES_KEY}: {RULES}",
        lambda t: t.replace(
            f"{REVIEW}: []\n{RULES_KEY}: {RULES}", f"{RULES_KEY}: {RULES}\n{REVIEW}: []"
        ),
    ],
)
def test_parse_refuses_any_other_form(change):
    text = message("Apply x", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [], [])
    parse(text)
    with pytest.raises(ValueError):
        parse(change(text))


def test_a_commit_names_the_gate_rules_it_was_judged_by():
    text = message("Apply x", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [], [])
    assert text.endswith(f"\n{RULES_KEY}: {RULES}")
    assert parse(text)["rules"] == RULES
    # A commit written before the trailer was judged by the first version.
    earlier = text.removesuffix(f"\n{RULES_KEY}: {RULES}")
    assert parse(earlier)["rules"] == 1 < RULES


def test_review_reasons_are_canonical_and_unique():
    text = message(
        "Apply x",
        "x",
        APPLY,
        "a" * 40,
        DOCKER,
        ["batch"],
        False,
        [],
        [*REVIEW_REASONS, REVIEW_REASONS[0]],
    )
    review = json.loads(text.split(f"{REVIEW}: ")[1].splitlines()[0])
    assert review == [{"kind": "directive_raise"}, {"kind": "path", "path": "proxy/Dockerfile"}]


def test_read_from_the_fork(repo, tmp_path):
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(repo), str(fork))
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", str(repo), str(clone))
    assert read(clone, str(fork)) is None

    build(repo, ("go-proxy", GO, [None]))
    git(repo, "push", "--quiet", str(fork), "sdlc/integration")
    found = read(clone, str(fork))
    assert isinstance(found, Integration)
    assert found.tip == head(repo) and [g.unit for g in found.groups] == ["go-proxy"]


def test_a_fork_that_cant_be_read_is_an_error(repo, tmp_path):
    with pytest.raises(IntegrationError):
        read(repo, str(tmp_path / "missing.git"))


def test_only_an_integration_repair_is_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    step(repo, "integration", [], "fix\n", role="repair")
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert "above the units" in found.why


def hand_written(
    repo,
    scanned,
    unit,
    recorded,
    *,
    targets=GO,
    reasons='["batch"]',
    repair="false",
    review="[]",
    allow_empty=False,
    extra="",
):
    """A commit whose message someone wrote by hand, in the trailers' form."""
    if not allow_empty:
        (repo / "hand.txt").write_text(head(repo))
    text = (
        f"By hand\n\nSdlc-Unit: {unit}\nSdlc-Base: {scanned}\n"
        f"Sdlc-Targets: {canonical_targets(targets)}\nSdlc-Reasons: {reasons}\n"
        f"Sdlc-Repair: {repair}\n"
        f"Sdlc-Step: {json.dumps(recorded, sort_keys=True, separators=(',', ':'))}\n"
        f"Sdlc-Derived: []\nSdlc-Review: {review}{extra}"
    )
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--allow-empty", "--cleanup=verbatim", "-m", text)


@pytest.mark.parametrize(
    ("unit", "recorded", "kwargs", "why"),
    [
        (
            "go-proxy",
            AGENT | {"role": "apply", "failed": "check_failed"},
            {"allow_empty": True, "review": '[{"kind":"agent"}]'},
            "failed attempt",
        ),
        ("go-proxy", APPLY, {"allow_empty": True}, "changes nothing"),
        ("integration", APPLY, {"targets": [], "reasons": "[]"}, "one repair by the agent"),
        (
            "integration",
            AGENT | {"role": "repair"},
            {"reasons": "[]", "repair": "true", "review": '[{"kind":"agent"}]'},
            "names targets",
        ),
        ("go-proxy", APPLY, {"repair": "true"}, "disagrees with its steps"),
        ("go-proxy", APPLY, {"reasons": '["security"]'}, "other reasons"),
        ("go-proxy", AGENT | {"role": "apply"}, {}, "review reasons disagree"),
    ],
)
def test_hand_written_groups_are_unreadable(repo, unit, recorded, kwargs, why):
    scanned = build(repo, ("docker-minor", DOCKER, [None]))
    if unit == "integration" or why == "other reasons":
        hand_written(repo, scanned, "go-proxy", APPLY)
    hand_written(repo, scanned, unit, recorded, **kwargs)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable)
    assert why in found.why


def test_a_hand_written_commit_in_the_canonical_form_is_read(repo):
    scanned = build(repo, ("docker-minor", DOCKER, [None]))
    hand_written(repo, scanned, "go-proxy", APPLY)
    assert isinstance(read_at(repo, head(repo)), Integration)


def test_a_branch_at_its_base_or_on_a_missing_one_is_unreadable(repo):
    scanned = head(repo)
    git(repo, "checkout", "--quiet", "-B", "sdlc/integration", scanned)
    hand_written(repo, "e" * 40, "go-proxy", APPLY)
    found = read_at(repo, head(repo))
    assert isinstance(found, Unreadable) and "history" in found.why
    assert isinstance(read_at(repo, scanned), Unreadable)


def test_derived_targets_are_canonical_whatever_their_order():
    other = DERIVED_TARGETS[0] | {"current": "1.24-alpine"}
    one = message(
        "a", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [DERIVED_TARGETS[0], other], []
    )
    two = message(
        "a", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [other, DERIVED_TARGETS[0]], []
    )
    assert one == two


def test_nuget_derived_targets_round_trip_with_their_causes():
    lock = "src/AppHost/packages.lock.json"
    derived = [
        {
            "dependency": "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk",
            "current": "13.5.4",
            "version": "13.6.5",
            "sets": [f"locked:{lock}:Aspire.Hosting"],
        },
        {
            "dependency": "nuget:Directory.Packages.props:Microsoft.Extensions.Http",
            "current": "10.0.12",
            "version": "10.0.14",
            "required_by": {
                "file": lock,
                "package": "Aspire.Hosting.AppHost",
                "version": "10.0.14",
            },
        },
    ]
    recorded = [d | {"note": "not recorded"} for d in derived]
    text = message("Apply x", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, recorded, [])
    assert sorted(parse(text)["derived"], key=lambda d: d["dependency"]) == sorted(
        derived, key=lambda d: d["dependency"]
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.replace("Sdlc-Repair: false", "Sdlc-Repair: false "),
        lambda t: t.replace("\n\n", "\n\nmore\n\n", 1),
        lambda t: "\n".join(
            [*t.split("\n")[:2], t.split("\n")[3], t.split("\n")[2], *t.split("\n")[4:]]
        ),
    ],
)
def test_parse_refuses_what_message_never_writes(change):
    text = message("Apply x", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [], [])
    with pytest.raises(ValueError):
        parse(change(text))


@pytest.mark.parametrize("unit", ["x\n", "integration\n"])
def test_a_name_with_a_newline_isnt_written(unit):
    with pytest.raises(ValueError):
        message("a", unit, APPLY, "a" * 40, DOCKER, ["batch"], False, [], [])


def test_a_subject_starting_with_a_blank_line_is_read():
    text = message("\nApply x", "x", APPLY, "a" * 40, DOCKER, ["batch"], False, [], [])
    assert parse(text)["unit"] == "x"
