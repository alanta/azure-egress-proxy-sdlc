"""The release PR's title and body (integrated-release, design decision 10; task 8.2)."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_deliver import ACCOUNT, SUBJECT, TOKEN, FakeGitHub

from sdlc import closed, deliver, integration_branch, prepare_report, release
from sdlc.dependabot import Response
from sdlc.prepare_record import MOVE_KINDS

RECORDS = Path(__file__).parent / "fixtures" / "records"
TIP = "5555555555555555555555555555555555555555"
X_NET = "gomod:proxy/go.mod:golang.org/x/net"
GO = "gomod:proxy/go.mod:go"
ASPIRE = "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk"


def scan():
    """The v4 scan fixture: go-proxy (security on x/net, and lifecycle) and microsoft."""
    return json.loads((RECORDS / "valid.json").read_text())


def target(dependency, current, version, **extra):
    return {"dependency": dependency, "current": current, "version": version, **extra}


def prepared():
    """The v2 prepare fixture made releasable, holding go-proxy and microsoft from the scan
    fixture, with a unit left out and one held."""
    record = json.loads((RECORDS / "prepare.valid.json").read_text())
    selected = {u["name"]: u for u in scan()["selection"]["units"]}
    units = {u["name"]: u for u in record["units"]}
    go_proxy = units["go-proxy"]
    go_proxy["targets"] = [
        {k: t[k] for k in ("dependency", "current", "version")}
        for t in selected["go-proxy"]["targets"]
    ]
    go_proxy["review"] = [{"kind": "breaking"}, {"kind": "agent"}, {"kind": "directive_raise"}]
    microsoft = units["actions-minor-patch"]
    microsoft.update(
        name="microsoft",
        reasons=["batch"],
        breaking=False,
        targets=[target(ASPIRE, "13.5.0", "13.6.1")],
        review=[
            {"kind": "transitive_modules", "modules": ["nuget:Polly", "nuget:Polly.Core"]},
        ],
    )
    integration = record["integration"]
    del integration["search"], integration["repair"]
    integration["ci"] = {
        "state": "passed",
        "head": TIP,
        "check_runs": [{"name": "CI result", "status": "completed", "conclusion": "success"}],
        "failed_checks": [],
    }
    integration["dry_run"] = {
        "state": "passed",
        "head": TIP,
        "dispatched": False,
        "run": "https://github.com/alanta-factory/azure-egress-proxy/actions/runs/49166236782",
        "outputs": ["binaries", "images"],
    }
    integration["releasable"] = {"value": True, "waits_for": []}
    unit = units["npm-minor-patch"]
    unit.update(outcome="already_attempted", steps=[])
    return record


def only(record, *names):
    """The record with only the named units integrated."""
    for u in record["units"]:
        if u["outcome"] == "integrated" and u["name"] not in names:
            u["outcome"] = "deferred"
    return record


def test_a_routine_release_of_one_package():
    record = only(prepared(), "microsoft")
    record["units"][[u["name"] for u in record["units"]].index("microsoft")]["review"] = []
    assert release.title(record, scan()) == "\u2b06\ufe0f Update Aspire.AppHost.Sdk to 13.6.1"


def test_go_proxys_title_names_go_first_and_counts_the_rest():
    record = only(prepared(), "go-proxy")
    go_proxy = release.released(record)[0]
    go_proxy["targets"] = [
        target(GO, "1.25.14", "1.27.5"),
        target("gomod:proxy/go.mod:github.com/klauspost/compress", "v1.19.2", "v1.20.2"),
        target("gomod:proxy/go.mod:golang.org/x/crypto", "v0.55.0", "v0.58.1"),
        target(X_NET, "v0.58.0", "v0.64.0"),
    ]
    # Derived targets don't count.
    go_proxy["derived_targets"] = [
        {
            "dependency": "dockerfile:proxy/Dockerfile:docker.io/library/golang",
            "current": "1.25-alpine",
            "version": "1.27-alpine",
            "raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.27.5"},
        }
    ]
    assert release.title(record, scan()) == "\u2b06\ufe0f Update Go to 1.27.5 and 3 more"


def test_a_package_in_two_files_counts_once():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["targets"].append(
        target("nuget:src/Other/Other.csproj:Aspire.AppHost.Sdk", "13.5.0", "13.6.1")
    )
    assert release.title(record, scan()) == "\u2b06\ufe0f Update Aspire.AppHost.Sdk to 13.6.1"


def test_unsafe_characters_are_replaced_and_long_names_cut():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["review"] = []
    unit["targets"] = [target("npm:package.json:a b`<x>[y](z)" + "n" * 200, "1", "2 3\n")]
    title = release.title(record, scan())
    assert title.startswith("\u2b06\ufe0f Update a_b__x__y__z_n")
    name = title.removeprefix("\u2b06\ufe0f Update ").split(" to ")[0]
    assert len(name) == release.NAME_LIMIT
    assert title.endswith(" to 2_3_")
    unit["targets"] += [target(f"npm:package.json:p{i}", "1", "2") for i in range(3)]
    assert len(release.title(record, scan())) <= release.TITLE_LIMIT


def test_the_body_lists_units_reasons_modules_validation_left_out_and_held():
    body = release.body(prepared(), scan())
    assert TIP in body
    assert body.startswith("## Needs review\n")
    assert body.index("## Needs review") < body.index("Prepared by the SDLC")
    assert "- go-proxy: a breaking update; the agent made part of the change; raises a Go " in body
    assert "### go-proxy" in body and "### microsoft" in body
    # The scan's evidence and targets come along: x/net's advisory.
    assert "golang.org/x/net" in body and "Advisory" in body
    assert "- **Made by:** the agent" in body
    assert "- **Local verification:** passed in the run that built it" in body
    assert "## Review: supply chain" in body
    assert "- microsoft: adds 2 modules transitively: nuget:Polly, nuget:Polly.Core" in body
    assert "- **CI on the fork:** passed on " + TIP in body
    assert (
        "[the PR inside the fork](https://github.com/alanta-factory/azure-egress-proxy/pull/3)"
        in body
    )
    assert "- **Release dry run:** passed ([run](https://github.com/" in body
    assert "built binaries and images" in body
    assert "\n\n\n" not in body
    assert "## Left out" in body and "- gomod-minor-patch: left out, verification failed" in body
    assert "## Held for the maintainer" in body
    assert "- supply chain: security-docker-alpine\n" in body
    # The host the proxy refused is what the agent or the build asked for: not in a PR body.
    assert "dl.example.org" not in body


def test_the_body_is_the_same_for_the_same_record():
    assert release.body(prepared(), scan()) == release.body(prepared(), scan())


@pytest.mark.parametrize(
    ("dependency", "said"),
    [
        (X_NET, "no tagged release reaches the fix, so it pins a commit"),
        (GO, "it pins a commit"),
    ],
)
def test_a_pseudo_version_says_why_only_for_a_security_target(dependency, said):
    record = only(prepared(), "go-proxy")
    release.released(record)[0]["review"] = [{"kind": "pseudo_version", "dependency": dependency}]
    body = release.body(record, scan())
    assert f"pseudo-version target {dependency}: {said}" in body
    if dependency == GO:
        assert "no tagged release" not in body


def test_upstream_text_in_the_body_is_escaped():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["review"] = [{"kind": "transitive_modules", "modules": ["nuget:<img src=x>"]}]
    body = release.body(record, copy.deepcopy(scan()))
    assert "<img" not in body and "&lt;img" in body


def test_a_repaired_integration_needs_review():
    record = only(prepared(), "microsoft")
    release.released(record)[0]["review"] = []
    assert "## Needs review" not in release.body(record, scan())
    record["integration"]["repair"] = {"state": "passed", "failed_checks": ["CI result"]}
    assert "needs review" not in release.title(record, scan()).lower()
    assert "- integration: the agent repaired the integration's CI" in release.body(record, scan())


# Opening, updating and closing the release PR (tasks 8.1 and 8.3), on a fake GitHub.

READ = "github_pat_read-only-token-for-tests"
OLD_TIP = "4" * 40


def group(unit, version="v0.45.0", reasons=("security",)):
    return integration_branch.Group(
        unit=unit,
        commits=["1" * 40],
        targets=[target(X_NET if unit == "go-proxy" else ASPIRE, "1", version)],
        reasons=list(reasons),
        repair=False,
        steps=[],
        derived=[],
        review=[],
    )


class Fork:
    """The factory's side of a run, with the fork's release branch and the heads' units."""

    def __init__(self, monkeypatch, github, *, selected=("go-proxy",), window_open=False):
        self.release_head = None
        self.pushes = []
        self.on_tip = [group("go-proxy")]
        self.on_pr: dict[int, list | str] = {}
        monkeypatch.setattr(release, "_fork_head", lambda checkout, run: self.release_head)
        monkeypatch.setattr(release, "_tip_groups", lambda checkout, tip: self.on_tip)
        monkeypatch.setattr(release, "_groups_at", self.groups_at)
        scanned = scan()
        scanned["selection"]["units"] = [
            u for u in scanned["selection"]["units"] if u["name"] in selected
        ]
        scanned["selection"]["batch_window"]["open"] = window_open
        self.guard = True
        self.guard_again = True  # the guard as read again right before the push
        self.rechecked = []
        self.built_on = scanned["subject"]["commit"]
        self.run = SimpleNamespace(
            recheck=self.recheck,
            fork=deliver.fork_for(SUBJECT, ACCOUNT),
            base="main",
            machine_token=TOKEN,
            send=github,
            scan=scanned,
            subject_url=None,
            may_push=lambda: self.guard,
            push=self.push,
            tokens=lambda: (TOKEN, READ),
            closed_reader=lambda: closed.Reader(
                subject=SUBJECT,
                subject_url="unused",
                account=ACCOUNT,
                base="main",
                token=READ,
                get=github.listing(READ),
            ),
        )

    def groups_at(self, checkout, run, number, head):
        """The integration on a PR's head: built on `self.built_on`, the scanned commit."""
        found = self.on_pr[number]
        if isinstance(found, str):
            return found
        return integration_branch.Integration(OLD_TIP, self.built_on, found)

    def recheck(self, checkout, tip):
        self.rechecked.append(tip)
        return self.guard and self.guard_again

    def push(self, checkout, branch, head, lease):
        assert branch == "sdlc/release" and lease == self.release_head
        self.pushes.append(head)
        self.release_head = head


def releasable_record():
    record = only(prepared(), "go-proxy")
    record["integration"]["tip"] = TIP
    return record


def unreleasable_record():
    record = releasable_record()
    record["integration"]["releasable"] = {"value": False, "waits_for": ["CI is pending"]}
    return record


def deliver_it(fork, record):
    return release.deliver_release(
        None, fork.run, record["units"], record["integration"], record["escalations"]
    )


def open_release_pr(github, number, sha):
    github.add(number, "sdlc/release", title="old", body="old")
    github.prs[number]["head"]["sha"] = sha
    github.prs[number]["draft"] = False


def test_a_first_releasable_tip_opens_one_pr_ready_for_review(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github)
    record = releasable_record()
    found = deliver_it(fork, record)
    assert found == {
        "action": "opened",
        "pr": {"number": 1, "url": f"https://github.com/{SUBJECT}/pull/1"},
        "head": TIP,
    }
    assert fork.pushes == [TIP]
    [(_, _, payload)] = [w for w in github.writes() if w[0] == "POST"]
    assert payload["head"] == f"{ACCOUNT}:sdlc/release" and payload["base"] == "main"
    assert payload["draft"] is False
    assert payload["title"] == release.title(record, fork.run.scan)
    assert payload["body"] == release.body(record, fork.run.scan)


def test_a_newer_releasable_tip_updates_the_open_pr(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github)
    fork.release_head = OLD_TIP
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "updated" and found["pr"]["number"] == 7 and found["head"] == TIP
    assert fork.pushes == [TIP]
    [(method, url, payload)] = github.writes()
    assert method == "PATCH" and url.endswith("/pulls/7") and set(payload) == {"title", "body"}


def test_the_same_releasable_tip_leaves_the_pr_as_it_is(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github)
    record = releasable_record()
    deliver_it(fork, record)
    github.prs[1]["head"]["sha"] = TIP
    calls = len(github.writes())
    found = deliver_it(fork, record)
    assert found["action"] == "kept" and found["reason"] == release.SAME
    assert len(github.writes()) == calls and fork.pushes == [TIP]


def test_an_unreleasable_tip_leaves_the_pr_and_the_branch(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github)
    fork.release_head = OLD_TIP
    fork.on_pr[7] = [group("go-proxy")]
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "kept" and "CI is pending" in found["reason"]
    assert fork.pushes == [] and github.writes() == []


def test_an_unreleasable_tip_without_a_pr_opens_none(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github)
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "none" and "CI is pending" in found["reason"]
    assert fork.pushes == [] and github.writes() == []


def test_gone_units_close_the_pr_with_the_reason(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    github.prs[7]["user"] = {"login": ACCOUNT}
    github.pinned_head = OLD_TIP
    fork = Fork(monkeypatch, github, selected=())
    fork.on_pr[7] = [group("go-proxy")]
    record = unreleasable_record()
    found = deliver_it(fork, record)
    assert found == {
        "action": "closed",
        "pr": {"number": 7, "url": f"https://github.com/{SUBJECT}/pull/7"},
        "reason": release.GONE,
    }
    [comment] = github.comments[7]
    assert comment.startswith(deliver.CLOSING_MARKER) and "go-proxy" in comment
    assert github.prs[7]["state"] == "closed"


def test_a_batch_unit_outside_its_window_isnt_gone(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github, selected=(), window_open=False)
    fork.on_pr[7] = [group("microsoft", reasons=("batch",))]
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "kept" and github.writes() == []
    # Inside the window, a batch unit that isn't selected is gone.
    fork = Fork(monkeypatch, github, selected=(), window_open=True)
    fork.on_pr[7] = [group("microsoft", reasons=("batch",))]
    github.pinned_head = OLD_TIP
    assert deliver_it(fork, unreleasable_record())["action"] == "closed"


def test_a_pr_whose_units_cant_be_read_is_kept(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github, selected=())
    fork.on_pr[7] = "its head couldn't be fetched"
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "kept" and "can't be read" in found["reason"]
    assert github.writes() == []


def test_an_unreleasable_commit_never_reaches_the_release_branch(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github, selected=())
    assert deliver_it(fork, unreleasable_record())["action"] == "none"
    assert fork.pushes == []
    assert deliver_it(fork, releasable_record())["action"] == "opened"
    assert fork.pushes == [TIP]


def test_nothing_is_pushed_or_opened_while_the_guard_isnt_met(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github)
    fork.guard = False
    found = deliver_it(fork, releasable_record())
    assert found == {"action": "none", "reason": release.NO_GUARD}
    assert fork.pushes == [] and github.writes() == []


def test_a_failed_open_is_recorded_as_failed(monkeypatch):
    github = FakeGitHub(draft=False)
    github.fail["POST"] = deliver_response(422, "A pull request already exists")
    fork = Fork(monkeypatch, github)
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "failed" and "already exists" in found["error"]
    assert TOKEN not in found["error"]


def deliver_response(status, message):
    return Response(status, {}, json.dumps({"message": message}).encode())


def closed_by(github, number, who, sha=OLD_TIP):
    open_release_pr(github, number, sha)
    github.prs[number]["user"] = {"login": ACCOUNT}
    github.pinned_head = sha
    github.close(number, who)
    github.pinned_head = None


def test_the_maintainers_close_stops_a_new_pr_for_the_same_units(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, "maintainer")
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy")]
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "none"
    assert "#7 was closed without being merged, by the maintainer" in found["reason"]
    assert fork.pushes == [] and github.writes() == []


def test_new_targets_bring_the_release_back(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, "maintainer")
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy", version="v0.44.0")]
    assert deliver_it(fork, releasable_record())["action"] == "opened"


def test_new_units_bring_the_release_back(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, "maintainer")
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy")]
    fork.on_tip = [group("go-proxy"), group("microsoft", reasons=("batch",))]
    assert deliver_it(fork, releasable_record())["action"] == "opened"


def test_the_systems_own_close_doesnt_stop_a_new_pr(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, ACCOUNT)
    github.comments[7] = [f"{deliver.CLOSING_MARKER}\nclosed by the system"]
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy")]
    assert deliver_it(fork, releasable_record())["action"] == "opened"


def test_an_unknown_closer_is_respected(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, ACCOUNT)  # the machine account, without the system's comment
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy")]
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "none" and "isn't known" in found["reason"]


def test_a_head_that_cant_be_read_is_respected(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, "maintainer")
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = "its head couldn't be fetched"
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "none" and "count as the same" in found["reason"]


def test_a_reopened_release_pr_is_handled_as_open(monkeypatch):
    github = FakeGitHub(draft=False)
    closed_by(github, 7, "maintainer")
    github.prs[7]["state"] = "open"  # the maintainer reopened it
    github.prs[7]["head"]["sha"] = OLD_TIP
    fork = Fork(monkeypatch, github)
    fork.release_head = OLD_TIP
    found = deliver_it(fork, releasable_record())
    assert found["action"] == "updated" and found["pr"]["number"] == 7


def test_a_merged_release_pr_doesnt_stop_the_next(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    github.prs[7]["user"] = {"login": ACCOUNT}
    github.pinned_head = OLD_TIP
    github.close(7, "maintainer", merged=True)
    github.pinned_head = None
    fork = Fork(monkeypatch, github)
    fork.on_pr[7] = [group("go-proxy")]
    assert deliver_it(fork, releasable_record())["action"] == "opened"


def test_the_guard_is_read_again_right_before_the_release_push(monkeypatch):
    github = FakeGitHub(draft=False)
    fork = Fork(monkeypatch, github)
    fork.guard_again = False
    found = deliver_it(fork, releasable_record())
    assert found == {"action": "none", "reason": release.NO_GUARD}
    assert fork.rechecked == [TIP] and fork.pushes == [] and github.writes() == []
    # The same tip already on sdlc/release isn't pushed again, so it isn't read again.
    fork = Fork(monkeypatch, github)
    fork.release_head = TIP
    assert deliver_it(fork, releasable_record())["action"] == "opened"
    assert fork.rechecked == [] and fork.pushes == []


def test_the_release_pr_is_opened_so_only_the_factory_moves_its_branch(monkeypatch):
    github = FakeGitHub(draft=False)
    deliver_it(Fork(monkeypatch, github), releasable_record())
    [(_, _, payload)] = github.writes()
    assert payload["maintainer_can_modify"] is False


def test_a_scan_without_dependencies_cant_close_the_pr(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github, selected=())
    fork.run.scan["inventory"] = []
    fork.on_pr[7] = [group("go-proxy")]
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "kept" and "no dependencies at all" in found["reason"]
    assert github.writes() == []


def test_a_run_older_than_the_pr_cant_close_it(monkeypatch):
    github = FakeGitHub(draft=False)
    open_release_pr(github, 7, OLD_TIP)
    fork = Fork(monkeypatch, github, selected=())
    fork.built_on = "9" * 40  # not the scanned commit, and not in the (absent) checkout
    fork.on_pr[7] = [group("go-proxy")]
    found = deliver_it(fork, unreleasable_record())
    assert found["action"] == "kept" and "can't tell whether its units are gone" in found["reason"]
    assert github.writes() == []


def test_a_raised_target_is_said_to_be_raised_by_gos_version_selection():
    reason = {"kind": "raised_target", "dependency": "gomod:go.mod:x/crypto", "version": "v0.60.0"}
    said = release.review_text(reason, set())
    assert "gomod:go.mod:x/crypto" in said and "v0.60.0" in said
    assert "Go's version selection" in said


def test_the_body_says_each_raise_and_pin_beyond_the_plan():
    record = prepared()
    microsoft = next(u for u in record["units"] if u["name"] == "microsoft")
    lock = "src/AppHost/packages.lock.json"
    http = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"
    forced = {"file": lock, "package": "Aspire.Hosting.AppHost", "version": "10.0.14"}
    microsoft["review"] = [
        {"kind": "sdk_raise", "dependency": ASPIRE, "version": "13.6.5"},
        {"kind": "forced_raise", "dependency": http, "version": "10.0.14", "required_by": forced},
        {"kind": "raised_target", "dependency": f"locked:{lock}:MessagePack", "version": "2.5.307"},
        {
            "kind": "pin",
            "dependency": "nuget:Directory.Packages.props:Microsoft.Bcl.Cryptography",
            "version": "10.0.16",
            "projects": [
                "src/ControlPlane.Tests/ControlPlane.Tests.csproj",
                "src/ControlPlane/ControlPlane.csproj",
            ],
        },
    ]
    microsoft["check"]["derived_targets"] = [
        target(ASPIRE, "13.5.4", "13.6.5", sets=[f"locked:{lock}:Aspire.Hosting"]),
        target(http, "10.0.12", "10.0.14", required_by=forced),
    ]
    body = release.body(record, scan())
    assert (
        "- microsoft: raises the MSBuild SDK Aspire.AppHost.Sdk to 13.6.5; raises the central "
        "version of Microsoft.Extensions.Http to 10.0.14, required by Aspire.Hosting.AppHost in "
        f"{lock}; locked:{lock}:MessagePack went past its target to 2.5.307: NuGet's resolution "
        "raised it, since another package of its lock file requires that version; pins "
        "Microsoft.Bcl.Cryptography 10.0.16 in src/ControlPlane.Tests/ControlPlane.Tests.csproj "
        "and src/ControlPlane/ControlPlane.csproj"
    ) in body
    assert (
        f"- **Derived target:** {ASPIRE} 13.5.4 to 13.6.5, the MSBuild SDK raise that sets "
        f"locked:{lock}:Aspire.Hosting"
    ) in body
    assert (
        f"- **Derived target:** {http} 10.0.12 to 10.0.14, the minimum Aspire.Hosting.AppHost "
        f"requires in {lock}"
    ) in body


HOSTILE_LOCK = "src/@x/packages.lock.json"
HOSTILE_SET = f"locked:{HOSTILE_LOCK}:a_b"
HOSTILE_PIN = "nuget:Directory.Packages.props:a_b"


@pytest.mark.parametrize(
    "reason, derived, said",
    [
        (
            {
                "kind": "pin",
                "dependency": HOSTILE_PIN,
                "version": "1",
                "projects": ["src/@x/p.csproj"],
            },
            None,
            "pins a\\_b 1 in src/@&#8203;x/p.csproj",
        ),
        (
            {
                "kind": "forced_raise",
                "dependency": HOSTILE_PIN,
                "version": "1",
                "required_by": {"file": HOSTILE_LOCK, "package": "@x", "version": "1"},
            },
            None,
            "raises the central version of a\\_b to 1, required by @&#8203;x in "
            "src/@&#8203;x/packages.lock.json",
        ),
        (
            {"kind": "sdk_raise", "dependency": ASPIRE, "version": "13.6.5"},
            target(ASPIRE, "13.5.4", "13.6.5", sets=[HOSTILE_SET]),
            "the MSBuild SDK raise that sets locked:src/@&#8203;x/packages.lock.json:a\\_b",
        ),
    ],
)
def test_a_raise_or_pin_beyond_the_plan_is_escaped_in_the_body_and_the_report(
    reason, derived, said
):
    record = prepared()
    microsoft = next(u for u in record["units"] if u["name"] == "microsoft")
    microsoft["review"] = [reason]
    microsoft["check"]["derived_targets"] = [derived] if derived else []
    for shown in (release.body(record, scan()), prepare_report.render(record)):
        assert said in shown
        assert "a_b" not in shown and "@x" not in shown


def test_each_move_kind_says_why_it_needs_review():
    assert tuple(prepare_report.MOVES_NEED_REVIEW) == MOVE_KINDS
