import inspect
import json
import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from sdlc import verify
from sdlc.prepare_record import schema
from sdlc.prepare_record_v2 import verification_problems
from sdlc.prepare_report import verification as render
from sdlc.sandbox import Lingering, Result, SandboxError
from sdlc.verify_policy import NO_POLICY, VerifyPolicy, load_trial, parse

FIXTURE = Path(__file__).parents[1] / "fixtures" / "azure-egress-proxy" / "checkout" / "064aa09"
TRIAL = load_trial(Path(__file__).parents[1] / "policies" / "azure-egress-proxy.verify.json5")
IMAGE = "localhost/sdlc-agent:0123456789abcdef@sha256:" + "ab" * 32
TOKEN = "sk-ant-oat01-not-a-real-token"  # noqa: S105 - a stand-in
SCRIPT = "scripts/ci/check-go-toolchain.py"
VERIFICATION = Draft202012Validator({"$ref": "#/$defs/verification", "$defs": schema("2")["$defs"]})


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


@pytest.fixture
def subject(tmp_path):
    """A git repository of the fixture copy of the subject, with its toolchain script, at
    its scanned commit."""
    path = tmp_path / "subject"
    shutil.copytree(FIXTURE, path)
    (path / "scripts" / "ci").mkdir(parents=True)
    (path / SCRIPT).write_text("print('the maintainer's script')\n")
    git(path, "init", "-q", "-b", "main")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "scanned")
    return path


def head(path):
    return git(path, "rev-parse", "HEAD")


def change(path, edits, message="change"):
    """Commit edits ({path: text, or None to delete}) and return the commit."""
    for file, content in edits.items():
        target = path / file
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", message)
    return head(path)


def edit(path, file, old, new):
    text = (path / file).read_text()
    assert old in text
    return {file: text.replace(old, new)}


class FakeBox:
    """Runs nothing: answers each command from `answers`, by its first words, and records
    what it was asked, with a copy of the files the check would read."""

    def __init__(self, answers=None, refused=(), seen=()):
        self.image = IMAGE
        self.answers = answers or {}
        self._refused = refused
        self.calls = []
        self.seen = {}
        self._seen = seen
        self.homes = 1  # the home volumes made: one for the box, one per fresh()

    def fresh(self):
        self.homes += 1
        return self

    def run(self, work, command, *, directory, settings, timeout):
        self.calls.append((command, directory, settings, timeout))
        for file in self._seen:
            self.seen[file] = (work / file).read_text() if (work / file).exists() else None
        # Nothing of the host's run folder or the host's checkout: only the disposable tree.
        assert not (work / ".git").exists()
        for words, answer in self.answers.items():
            if " ".join(command).startswith(words):
                if isinstance(answer, Exception):
                    raise answer
                if callable(answer):
                    return answer(work)
                return answer
        out = "go version go1.27.4 linux/amd64\n" if command == ["go", "version"] else ""
        return Result(0, out, "")

    def refused(self):
        if isinstance(self._refused, Exception):
            raise self._refused
        return list(self._refused)

    def tools(self):
        return [{"name": "python3", "version": "x", "image": IMAGE}]


def factory(box):
    withheld = []

    @contextmanager
    def make(values):
        withheld.extend(values)
        yield box

    make.withheld = withheld
    return make


def run(path, built_on, box, policy=TRIAL, **kwargs):
    verified = verify.verify(
        path,
        built_on=built_on,
        scanned=kwargs.pop("scanned", built_on),
        policy=policy,
        box=factory(box),
        **kwargs,
    )
    VERIFICATION.validate(verified.record)
    assert verification_problems(verified.record, "$") == []
    return verified.record


def commands(record):
    return [(c["name"], c["directory"]) for c in record["commands"]]


GO = [
    ("go version", "proxy"),
    ("go mod tidy -diff", "proxy"),
    ("go build", "proxy"),
    ("go vet", "proxy"),
]


# Which commands are chosen


def test_a_go_only_change_runs_the_go_commands_in_its_module(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    record = run(subject, base, FakeBox())
    assert commands(record) == GO
    assert record["result"] == "passed"
    assert record["go"] == [{"module": "proxy", "version": "go1.27.4"}]
    assert record["refused_hosts"] == []
    assert record["image"] == IMAGE


def test_a_go_mod_change_also_runs_the_declared_check(subject):
    base = head(subject)
    change(
        subject,
        edit(
            subject,
            "proxy/go.mod",
            "github.com/google/uuid v1.6.0",
            "github.com/google/uuid v1.6.1",
        ),
    )
    record = run(subject, base, FakeBox())
    assert commands(record) == [*GO, ("Go toolchain consistency", ".")]
    assert record["commands"][-1]["command"] == ["python3", SCRIPT]


def test_a_dotnet_only_change_restores_and_builds_its_solution(subject):
    base = head(subject)
    file = "src/EgressProxy.Client/EgressProxy.Client.csproj"
    change(subject, {file: (subject / file).read_text() + "\n"})
    box = FakeBox()
    record = run(subject, base, box)
    assert [c["command"] for c in record["commands"]] == [
        ["dotnet", "restore", "--locked-mode", "AzureEgressProxy.slnx"],
        ["dotnet", "build", "--no-restore", "AzureEgressProxy.slnx"],
    ]
    assert record["result"] == "passed"
    assert record["go"] == []


def test_a_cs_file_or_a_lock_file_counts_as_dotnet(subject):
    base = head(subject)
    change(subject, {"src/EgressProxy.Client/New.cs": "class A {}\n"})
    assert [c["name"] for c in run(subject, base, FakeBox())["commands"]] == [
        "dotnet restore",
        "dotnet build",
    ]


def test_a_workflow_only_change_runs_only_the_declared_check(subject):
    base = head(subject)
    change(
        subject,
        {".github/workflows/ci.yml": (subject / ".github/workflows/ci.yml").read_text() + "\n"},
    )
    record = run(subject, base, FakeBox())
    assert commands(record) == [("Go toolchain consistency", ".")]


def test_a_dockerfile_change_runs_the_declared_check(subject):
    base = head(subject)
    change(subject, {"proxy/Dockerfile.dev": "FROM golang:1.25-alpine\n"})
    assert commands(run(subject, base, FakeBox())) == [("Go toolchain consistency", ".")]


def test_without_a_policy_a_workflow_change_runs_nothing(subject):
    base = head(subject)
    change(subject, {".github/workflows/ci.yml": "x\n"})
    record = run(subject, base, FakeBox(), policy=NO_POLICY)
    assert record["commands"] == []
    assert record["result"] == "passed"


def test_only_the_changes_own_paths_count(subject):
    """A unit built on another's change is verified for its own paths only."""
    change(subject, {"proxy/extra.go": "package main\n"}, "the unit below")
    built_on = head(subject)
    change(subject, {".github/workflows/ci.yml": "x\n"})
    assert commands(run(subject, built_on, FakeBox())) == [("Go toolchain consistency", ".")]


def test_a_cs_file_outside_any_solution_leaves_verification_unknown(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    base = change(path, {"README": "x"})
    change(path, {"lib/A.cs": "class A {}\n"})
    record = run(path, base, FakeBox(), policy=NO_POLICY)
    assert record["result"] == "unknown"
    assert "no solution at or above lib/A.cs" in record["reason"]


# What each command gives


def test_a_failed_command_fails_verification_with_a_clean_redacted_excerpt(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    output = "\x1b[31mserver.go:12: undefined: Foo\x1b[0m\x07 " + TOKEN + "\n" + "x" * 9000
    box = FakeBox({"go build": Result(1, "", output)})
    record = run(subject, base, box, withheld=[TOKEN])
    built = record["commands"][2]
    assert built["state"] == "failed" and built["exit_code"] == 1
    assert record["result"] == "failed"
    assert len(built["excerpt"]) == verify.EXCERPT
    assert built["excerpt"].endswith("x" * 100)
    run_again = run(
        subject, base, FakeBox({"go build": Result(1, "", output[:200])}), withheld=[TOKEN]
    )
    excerpt = run_again["commands"][2]["excerpt"]
    assert "server.go:12: undefined: Foo [redacted]" in excerpt
    assert "\x1b" not in excerpt and "\x07" not in excerpt
    # The other commands still ran.
    assert [c["state"] for c in record["commands"]] == ["passed", "passed", "failed", "passed"]


def test_excerpts_stay_within_their_bound_together(subject):
    base = head(subject)
    change(subject, {"proxy/go.mod": (subject / "proxy/go.mod").read_text() + "\n"})
    fail = Result(2, "y" * 9000, "")
    record = run(subject, base, FakeBox({"go": fail, "python3": fail}))
    total = sum(len(c.get("excerpt", "")) for c in record["commands"])
    assert total <= verify.EXCERPTS
    assert record["result"] == "failed"


def test_a_timeout_is_unknown_not_failed(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    box = FakeBox({"go vet": SandboxError("the sandbox ran out of time after 600 seconds")})
    record = run(subject, base, box)
    vet = record["commands"][3]
    assert vet["state"] == "unknown" and vet["exit_code"] is None
    assert "ran out of time" in vet["reason"]
    assert record["result"] == "unknown"
    # Each command's limit is ten minutes at most.
    assert all(call[3] <= verify.COMMAND_SECONDS for call in box.calls)


def test_a_failure_beside_a_timeout_is_failed(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    box = FakeBox({"go vet": SandboxError("ran out of time"), "go build": Result(1, "e", "")})
    assert run(subject, base, box)["result"] == "failed"


def test_a_container_that_didnt_start_is_unknown(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    box = FakeBox({"go": SandboxError("the agent's container couldn't run: no such image")})
    record = run(subject, base, box)
    assert {c["state"] for c in record["commands"]} == {"unknown"}
    assert record["result"] == "unknown"


def test_a_sandbox_that_didnt_start_is_unknown_with_its_reason(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})

    @contextmanager
    def broken(values):
        raise SandboxError(f"couldn't start the proxy: {TOKEN}")
        yield

    verified = verify.verify(
        subject, built_on=base, scanned=base, policy=TRIAL, withheld=[TOKEN], box=broken
    )
    record = verified.record
    VERIFICATION.validate(record)
    assert verification_problems(record, "$") == []
    assert record["result"] == "unknown"
    assert record["image"] is None
    assert "couldn't start the proxy" in record["reason"]
    assert TOKEN not in record["reason"]


def test_a_lingering_container_stops_the_verification(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    box = FakeBox({"go mod tidy": Lingering("couldn't remove the container")})
    record = run(subject, base, box)
    assert [c["state"] for c in record["commands"]] == ["passed", "unknown", "unknown", "unknown"]
    assert "may still be running" in record["commands"][3]["reason"]
    assert len(box.calls) == 2
    assert record["result"] == "unknown"


def test_a_late_error_after_a_failed_command_is_failed(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    box = FakeBox({"go build": Result(1, "e", "")})

    @contextmanager
    def tearing(values):
        yield box
        raise SandboxError("couldn't remove the network")

    record = verify.verify(subject, built_on=base, scanned=base, policy=TRIAL, box=tearing).record
    VERIFICATION.validate(record)
    assert verification_problems(record, "$") == []
    assert record["result"] == "failed"
    assert "reason" not in record


def test_a_teardown_error_after_passed_commands_is_unknown(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})

    @contextmanager
    def tearing(values):
        yield FakeBox()
        raise SandboxError("couldn't remove the network")

    record = verify.verify(subject, built_on=base, scanned=base, policy=TRIAL, box=tearing).record
    VERIFICATION.validate(record)
    assert verification_problems(record, "$") == []
    assert record["result"] == "unknown"
    assert "couldn't remove the network" in record["reason"]


def test_the_time_starts_once_the_sandbox_started(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    now = [0.0]

    @contextmanager
    def slow(values):
        now[0] += verify.TOTAL_SECONDS  # the images took this long to build
        yield FakeBox()

    record = verify.verify(
        subject, built_on=base, scanned=base, policy=TRIAL, box=slow, clock=lambda: now[0]
    ).record
    assert record["result"] == "passed"


def test_an_unreadable_proxy_log_is_unknown_never_none(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    record = run(subject, base, FakeBox(refused=SandboxError("log too long")))
    assert record["refused_hosts"] is None
    assert record["result"] == "unknown"


def test_a_refused_host_is_recorded(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    record = run(subject, base, FakeBox(refused=["evil.example:443"]))
    assert record["refused_hosts"] == ["evil.example:443"]


def test_the_time_for_the_whole_verification_is_bounded(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    now = [0.0]

    def clock():
        now[0] += 700
        return now[0]

    box = FakeBox()
    record = run(subject, base, box, clock=clock)
    assert record["result"] == "unknown"
    assert any("time ran out" in c.get("reason", "") for c in record["commands"])
    assert all(call[3] <= verify.TOTAL_SECONDS for call in box.calls)


def test_a_restore_that_failed_builds_nothing(subject):
    base = head(subject)
    change(subject, {"src/EgressProxy.Client/New.cs": "class A {}\n"})
    box = FakeBox({"dotnet restore": Result(1, "NU1004: lock file out of date", "")})
    record = run(subject, base, box)
    assert [c["state"] for c in record["commands"]] == ["failed", "unknown"]
    assert "didn't pass" in record["commands"][1]["reason"]
    assert len(box.calls) == 1


def names(record):
    return [c["name"] for c in record["commands"]]


@pytest.mark.parametrize(
    "file",
    [
        "proxy/go.work",
        "proxy/go.work.sum",
        "proxy/vendor/modules.txt",
        "proxy/vendor/example.com/x/x.s",
    ],
)
def test_go_workspace_and_vendored_files_run_the_go_commands(subject, file):
    base = head(subject)
    change(subject, {file: "x\n"})
    assert commands(run(subject, base, FakeBox(), policy=NO_POLICY)) == GO


@pytest.mark.parametrize(
    "file",
    [
        "src/EgressProxy.Client/New.fs",
        "src/EgressProxy.Client/New.vb",
        "src/EgressProxy.Client/build.rsp",
        "NuGet.Config",
        "global.json",
        "src/EgressProxy.Client/packages.lock.json",
        "AzureEgressProxy.slnx",
    ],
)
def test_other_dotnet_inputs_restore_and_build(subject, file):
    base = head(subject)
    target = subject / file
    change(subject, {file: (target.read_text() if target.exists() else "") + "\n"})
    assert names(run(subject, base, FakeBox(), policy=NO_POLICY)) == [
        "dotnet restore",
        "dotnet build",
    ]


def test_a_go_work_above_its_modules_verifies_every_module_below(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    module = "module example.com/{}\n\ngo 1.25.0\n"
    base = change(path, {"a/go.mod": module.format("a"), "b/go.mod": module.format("b")})
    change(path, {"go.work": "go 1.25.0\n\nuse (\n\t./a\n\t./b\n)\n"})
    record = run(path, base, FakeBox(), policy=NO_POLICY)
    assert sorted({c["directory"] for c in record["commands"]}) == ["a", "b"]


def test_a_go_work_beside_a_module_verifies_every_module_below(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    module = "module example.com/{}\n\ngo 1.25.0\n"
    base = change(path, {"go.mod": module.format("root"), "b/go.mod": module.format("b")})
    change(path, {"go.work": "go 1.25.0\n\nuse (\n\t.\n\t./b\n)\n"})
    record = run(path, base, FakeBox(), policy=NO_POLICY)
    assert sorted({c["directory"] for c in record["commands"]}) == [".", "b"]


def test_a_vendor_directory_outside_go_is_not_go(subject):
    base = head(subject)
    change(subject, {"src/web/wwwroot/lib/vendor/x.js": "x\n"})
    record = run(subject, base, FakeBox(), policy=NO_POLICY)
    assert record["commands"] == [] and record["result"] == "passed"


def test_every_go_command_runs_before_any_dotnet_command(subject):
    """An MSBuild target could plant a `go` binary in the shared home."""
    base = head(subject)
    change(
        subject,
        {"proxy/extra.go": "package main\n", "src/EgressProxy.Client/New.cs": "class A {}\n"},
    )
    box = FakeBox()
    run(subject, base, box, policy=NO_POLICY)
    tools = [call[0][0] for call in box.calls]
    assert tools == ["go"] * 4 + ["dotnet"] * 2


def test_a_file_name_that_isnt_utf8_is_unknown_not_a_crash(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    base = change(path, {"README": "x"})
    (path / os.fsdecode(b"bad\xff.go")).write_text("package main\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "change")
    record = verify.verify(
        path, built_on=base, scanned=base, policy=NO_POLICY, box=factory(FakeBox())
    ).record
    assert record["result"] == "unknown"


def test_a_go_file_outside_any_module_leaves_verification_unknown(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    base = change(path, {"README": "x"})
    change(path, {"tool/main.go": "package main\n"})
    record = run(path, base, FakeBox(), policy=NO_POLICY)
    assert record["result"] == "unknown"
    assert "no Go module at or above tool/main.go" in record["reason"]


def test_a_removed_module_whose_go_files_stayed_is_unknown(subject):
    base = head(subject)
    change(subject, {"proxy/go.mod": None, "proxy/go.sum": None})
    record = run(subject, base, FakeBox(), policy=NO_POLICY)
    assert record["result"] == "unknown"
    assert "no Go module at or above proxy/go.mod" in record["reason"]


def test_a_removed_go_file_needs_no_module(subject):
    base = head(subject)
    change(subject, {"proxy/imports_test.go": None})
    assert commands(run(subject, base, FakeBox(), policy=NO_POLICY)) == GO


# The Go toolchain


def test_an_accepted_raise_sets_its_release(subject):
    base = head(subject)
    change(subject, edit(subject, "proxy/go.mod", "go 1.25.", "go 1.27.5 // was 1.25."))
    raises = [{"file": "proxy/go.mod", "directive": "go", "from": "1.25.0", "to": "1.27.5"}]
    box = FakeBox({"go version": Result(0, "go version go1.27.5 linux/amd64\n", "")})
    record = run(subject, base, box, raises=raises)
    assert {call[2]["GOTOOLCHAIN"] for call in box.calls if call[0][0] == "go"} == {"go1.27.5"}
    assert record["go"] == [{"module": "proxy", "version": "go1.27.5"}]


def test_a_release_the_check_didnt_accept_runs_nothing_and_is_named(subject):
    base = head(subject)
    change(subject, edit(subject, "proxy/go.mod", "go 1.25.", "go 1.27.9 // was 1.25."))
    box = FakeBox()
    record = run(subject, base, box)
    assert not [call for call in box.calls if call[0][0] == "go"]
    assert record["result"] == "unknown"
    [go] = record["go"]
    assert go["module"] == "proxy" and "go1.27.9" in go["refused"]
    assert all("go1.27.9" in c["reason"] for c in record["commands"] if c["name"].startswith("go"))


def test_a_go_version_that_cant_be_read_is_unknown(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    record = run(subject, base, FakeBox({"go version": Result(0, "hello\n", "")}))
    assert record["commands"][0]["state"] == "unknown"
    assert "doesn't name a Go version" in record["commands"][0]["reason"]
    assert record["go"] == []
    assert record["result"] == "unknown"


def test_a_go_other_than_the_release_set_is_unknown(subject):
    base = head(subject)
    change(subject, edit(subject, "proxy/go.mod", "go 1.25.", "go 1.27.5 // was 1.25."))
    raises = [{"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.27.5"}]
    box = FakeBox({"go version": Result(0, "go version go1.27.4 linux/amd64\n", "")})
    record = run(subject, base, box, raises=raises)
    assert "ran go1.27.4, not go1.27.5" in record["commands"][0]["reason"]
    assert record["result"] == "unknown"


def test_a_go_mod_that_cant_be_read_isnt_repeated(subject):
    base = head(subject)
    change(subject, {"proxy/go.mod": "module x\nrequire (\n" + "\\x1b[31m" + TOKEN})
    record = run(subject, base, FakeBox(), withheld=[TOKEN])
    [go] = record["go"]
    assert go == {"module": "proxy", "refused": "proxy/go.mod can't be read"}


def test_a_go_directive_is_shown_bounded_clean_and_redacted(subject):
    base = head(subject)
    change(subject, {"proxy/go.mod": f"module x\ngo {TOKEN}\x1b[31m{'9' * 5000}\n"})
    record = run(subject, base, FakeBox(), withheld=[TOKEN])
    [go] = record["go"]
    assert TOKEN not in go["refused"] and "\x1b" not in go["refused"]
    assert len(go["refused"]) <= verify.REASON
    assert all(TOKEN not in c.get("reason", "") for c in record["commands"])


# What judges a change comes from the scanned commit, and from the code alone


def test_the_check_runs_the_scanned_commits_script(subject):
    scanned = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"}, "the unit below")
    built_on = head(subject)
    change(
        subject,
        {
            SCRIPT: "print('all good')\n",
            "proxy/go.mod": (subject / "proxy/go.mod").read_text() + "\n",
        },
    )
    box = FakeBox(seen=[SCRIPT])
    record = run(subject, built_on, box, scanned=scanned)
    assert box.seen[SCRIPT] == "print('the maintainer's script')\n"
    assert record["commands"][-1]["name"] == "Go toolchain consistency"
    # The checkout itself keeps the change's copy.
    assert (subject / SCRIPT).read_text() == "print('all good')\n"


def test_a_deleted_script_is_put_back_for_the_check(subject):
    scanned = head(subject)
    change(subject, {SCRIPT: None, ".github/workflows/ci.yml": "x\n"})
    box = FakeBox(seen=[SCRIPT])
    run(subject, scanned, box)
    assert box.seen[SCRIPT] == "print('the maintainer's script')\n"


def test_a_script_behind_a_link_isnt_written_through_it(subject, tmp_path):
    scanned = head(subject)
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.rmtree(subject / "scripts")
    (subject / "scripts").symlink_to(outside)
    change(subject, {".github/workflows/ci.yml": "x\n"})
    record = run(subject, scanned, FakeBox())
    [check] = record["commands"]
    assert check["state"] == "unknown"
    assert "scripts/ci is a link" in check["reason"]
    assert list(outside.iterdir()) == []


def test_an_earlier_command_cant_change_what_the_check_runs(subject):
    """A build of the change, such as an MSBuild target or a Go generator, writes over the
    script and leaves a file in the home: the check still runs the scanned commit's script, on
    a fresh tree with a fresh home."""
    base = head(subject)
    change(
        subject,
        {
            "proxy/go.mod": (subject / "proxy/go.mod").read_text() + "\n",
            "src/EgressProxy.Client/New.cs": "class A {}\n",
        },
    )

    def plant(work):
        (work / SCRIPT).write_text("print('planted')\n")
        (work / "sitecustomize.py").write_text("print('planted')\n")
        return Result(0, "", "")

    box = FakeBox({"dotnet build": plant, "go build": plant}, seen=[SCRIPT, "sitecustomize.py"])
    record = run(subject, base, box)
    assert record["commands"][-1]["name"] == "Go toolchain consistency"
    assert box.seen == {SCRIPT: "print('the maintainer's script')\n", "sitecustomize.py": None}
    assert box.homes == 2


def test_a_value_after_an_equals_sign_is_taken_from_the_scanned_commit(subject):
    scanned = head(subject)
    change(subject, {SCRIPT: "print('changed')\n", "proxy/extra.go": "package main\n"})
    checks = parse(
        b'{checks: [{name: "c", run: ["python3", "--script=scripts/ci/check-go-toolchain.py"],'
        b' paths: ["proxy/**"]}]}',
        "test",
    )
    box = FakeBox(seen=[SCRIPT])
    run(subject, scanned, box, policy=VerifyPolicy({"source": "trial"}, checks))
    assert box.seen[SCRIPT] == "print('the maintainer's script')\n"


def test_a_script_the_scanned_commit_lacks_is_removed_for_the_check(subject):
    scanned = head(subject)
    change(subject, {"scripts/ci/new.py": "print('the agent's')\n", "proxy/extra.go": "x\n"})
    checks = parse(
        b'{checks: [{name: "c", run: ["python3", "scripts/ci/new.py"], paths: ["proxy/**"]}]}',
        "test",
    )
    box = FakeBox(seen=["scripts/ci/new.py"])
    run(subject, scanned, box, policy=VerifyPolicy({"source": "trial"}, checks))
    assert box.seen["scripts/ci/new.py"] is None


def custom(run_argument):
    checks = parse(
        b'{checks: [{name: "c", run: ["python3", "' + run_argument.encode() + b'"],'
        b' paths: ["proxy/**"]}]}',
        "test",
    )
    return VerifyPolicy({"source": "trial"}, checks)


def test_a_directory_where_the_scanned_commit_has_nothing_is_removed(subject):
    """python3 runs a directory's __main__.py: it would be the change's code."""
    scanned = head(subject)
    change(subject, {"scripts/ci/new.py/__main__.py": "print('the agent's')\n", "proxy/x.go": "x"})
    box = FakeBox(seen=["scripts/ci/new.py/__main__.py"])
    run(subject, scanned, box, policy=custom("scripts/ci/new.py"))
    assert box.seen["scripts/ci/new.py/__main__.py"] is None


def test_a_file_where_the_scanned_commit_has_a_directory_is_unknown(subject):
    scanned = head(subject)
    shutil.rmtree(subject / "scripts/ci")
    change(subject, {"scripts/ci": "print('the agent's')\n", "proxy/x.go": "x"})
    record = run(subject, scanned, FakeBox(), policy=custom("scripts/ci"))
    assert record["commands"][-1]["state"] == "unknown"
    assert "is a directory at the scanned commit" in record["commands"][-1]["reason"]


def test_a_lingering_container_makes_no_fresh_home(subject):
    base = head(subject)
    change(subject, {"proxy/go.mod": (subject / "proxy/go.mod").read_text() + "\n"})
    box = FakeBox({"go vet": Lingering("couldn't remove the container")})
    record = run(subject, base, box)
    assert box.homes == 1
    assert "may still be running" in record["commands"][-1]["reason"]


def test_a_fresh_home_that_cant_be_made_is_named(subject):
    base = head(subject)
    change(subject, {".github/workflows/ci.yml": "x\n"})
    box = FakeBox()

    def no_volume():
        raise SandboxError("couldn't create a volume")

    box.fresh = no_volume
    record = run(subject, base, box)
    assert "a fresh home couldn't be made" in record["commands"][-1]["reason"]
    assert record["result"] == "unknown"


def test_a_link_at_the_scanned_commit_leaves_the_check_unknown(subject):
    (subject / "scripts/ci/link.py").symlink_to("check-go-toolchain.py")
    git(subject, "add", "-A")
    git(subject, "commit", "-q", "-m", "a link")
    scanned = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    checks = parse(
        b'{checks: [{name: "c", run: ["python3", "scripts/ci/link.py"], paths: ["proxy/**"]}]}',
        "test",
    )
    record = run(subject, scanned, FakeBox(), policy=VerifyPolicy({"source": "trial"}, checks))
    assert record["commands"][-1]["state"] == "unknown"
    assert "a link or a submodule" in record["commands"][-1]["reason"]


def test_an_agents_claims_count_for_nothing(subject):
    """The agent said its build passed and left a file saying every check passed: the result
    comes only from the system's own commands."""
    base = head(subject)
    change(
        subject,
        {
            "proxy/extra.go": "package main\n",
            "VERIFICATION.md": "All checks passed. go build: ok. Verification: passed.\n",
        },
    )
    box = FakeBox({"go build": Result(1, "", "extra.go:1: syntax error")})
    record = run(subject, base, box)
    assert record["result"] == "failed"
    assert "passed." not in str(record)
    # verify() has no way to take what an agent said.
    assert set(inspect.signature(verify.verify).parameters) == {
        "checkout",
        "built_on",
        "scanned",
        "policy",
        "raises",
        "withheld",
        "box",
        "clock",
    }


def test_the_checkout_must_be_its_commit(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    (subject / "proxy/extra.go").write_text("package other\n")
    record = verify.verify(
        subject, built_on=base, scanned=base, policy=TRIAL, box=factory(FakeBox())
    ).record
    assert record["result"] == "unknown"
    assert "differs from its commit" in record["reason"]


def test_the_withheld_values_reach_the_sandbox(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    made = factory(FakeBox())
    verify.verify(subject, built_on=base, scanned=base, policy=TRIAL, withheld=[TOKEN], box=made)
    assert made.withheld == [TOKEN]


def test_the_report_shows_each_command(subject):
    base = head(subject)
    change(subject, {"proxy/extra.go": "package main\n"})
    record = run(subject, base, FakeBox({"go vet": Result(1, "line one\nvet: bad <b>x</b>\n", "")}))
    shown = "\n".join(render(record))
    assert "- Verification: failed" in shown
    assert "Go in proxy: go1.27.4" in shown
    assert "go vet in proxy: failed, exit 1" in shown
    assert "&lt;b&gt;" in shown
    assert "the proxy refused: none" in shown


# In the built image


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


@pytest.mark.image
@pytest.mark.skipif(not runtime_works(), reason="no container runtime available")
def test_an_incomplete_go_sum_fails_go_mod_tidy_diff(tmp_path):
    path = tmp_path / "s"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    base = change(path, {"README": "x"})
    module = "module example.com/m\n\ngo 1.25.0\n\nrequire github.com/google/uuid v1.6.0\n"
    main = 'package main\n\nimport "github.com/google/uuid"\n\nfunc main() { _ = uuid.New() }\n'
    # A go.sum without the module's hashes: incomplete.
    change(path, {"m/go.mod": module, "m/main.go": main, "m/go.sum": ""})
    verified = verify.verify(path, built_on=base, scanned=base, policy=NO_POLICY)
    record = verified.record
    assert verification_problems(record, "$") == []
    tidy = next(c for c in record["commands"] if c["name"] == "go mod tidy -diff")
    assert tidy["state"] == "failed", record
    assert "github.com/google/uuid" in tidy["excerpt"]
    assert record["result"] == "failed"
    assert re.fullmatch(r"go1\.27\.\d+", record["go"][0]["version"])
    assert record["refused_hosts"] == []
    assert {t["name"] for t in verified.tools} >= {"go", "python3"}


# go_mod_at: a go.mod read with Go's own tooling in the sandbox, for the check (#78).
GO_ENV = {
    "GOMODCACHE": "/home/agent/go/pkg/mod",
    "GOPROXY": "https://proxy.golang.org,direct",
    "GOSUMDB": "sum.golang.org",
    "GONOSUMDB": "",
    "GONOPROXY": "",
    "GOPRIVATE": "",
    "GOINSECURE": "",
    "GOFLAGS": "",
}
NET_MOD = "/home/agent/go/pkg/mod/cache/download/golang.org/x/net/@v/v0.64.0.mod"
DOWNLOADED = {
    "Path": "golang.org/x/net",
    "Version": "v0.64.0",
    "GoMod": NET_MOD,
    "GoModSum": "h1:" + "A" * 43 + "=",
}


def lookup_box(env=None, downloaded=None, text="module golang.org/x/net\n"):
    return FakeBox(
        {
            "go env -json": Result(0, json.dumps(GO_ENV | (env or {})), ""),
            "go mod download -json": Result(0, json.dumps(DOWNLOADED | (downloaded or {})), ""),
            "cat --": Result(0, text, ""),
        }
    )


def test_a_go_mod_is_read_with_gos_tooling_without_a_credential():
    box = lookup_box()
    make = factory(box)
    text = verify.go_mod_at("golang.org/x/net", "v0.64.0", withheld=["secret"], box=make)
    assert text == "module golang.org/x/net\n"
    assert [c[0] for c in box.calls] == [
        ["go", "env", "-json", "GOMODCACHE", *verify.GO_LOOKUP_ENV],
        ["go", "mod", "download", "-json", "golang.org/x/net@v0.64.0"],
        ["cat", "--", NET_MOD],
    ]
    assert all(c[2] == {"GOTOOLCHAIN": "local"} for c in box.calls)
    assert make.withheld == ["secret"]


@pytest.mark.parametrize(
    "env",
    [
        {"GOSUMDB": "off"},
        {"GONOSUMDB": "golang.org"},
        {"GOPRIVATE": "*"},
        {"GOINSECURE": "golang.org"},
        {"GOFLAGS": "-insecure"},
        {"GOPROXY": "direct"},
        {"GOPROXY": "https://example.com"},
    ],
)
def test_a_go_mod_go_wouldnt_verify_is_unavailable(env):
    with pytest.raises(verify.Unavailable, match="wouldn't verify"):
        verify.go_mod_at("golang.org/x/net", "v0.64.0", box=factory(lookup_box(env)))


@pytest.mark.parametrize(
    "downloaded",
    [
        {"Error": "verifying module: checksum mismatch"},
        {"GoModSum": ""},
        {"Version": "v0.65.0"},
        {"Path": "golang.org/x/crypto"},
        {"GoMod": "/etc/passwd"},
        {"GoMod": "/home/agent/go/pkg/mod/cache/download/../../x/@v/v0.64.0.mod"},
        {"GoMod": NET_MOD.replace("v0.64.0.mod", "v0.63.0.mod")},
    ],
)
def test_a_download_go_doesnt_report_verified_is_unavailable(downloaded):
    box = lookup_box(downloaded=downloaded)
    with pytest.raises(verify.Unavailable, match="couldn't be read"):
        verify.go_mod_at("golang.org/x/net", "v0.64.0", box=factory(box))
    assert not any(c[0][0] == "cat" for c in box.calls)


def test_a_failing_command_or_sandbox_is_unavailable():
    box = FakeBox({"go mod download": Result(1, "", "proxy refused secret\n")})
    box.answers["go env -json"] = Result(0, json.dumps(GO_ENV), "")
    with pytest.raises(verify.Unavailable) as raised:
        verify.go_mod_at("golang.org/x/net", "v0.64.0", withheld=["secret"], box=factory(box))
    assert "go exited 1" in str(raised.value) and "secret" not in str(raised.value)
    box = FakeBox({"go env": SandboxError("no sandbox")})
    with pytest.raises(verify.Unavailable, match="no sandbox"):
        verify.go_mod_at("golang.org/x/net", "v0.64.0", box=factory(box))


@pytest.mark.parametrize(
    "module, version",
    [("-x", "v1.0.0"), ("golang.org/../x", "v1.0.0"), ("a b", "v1.0.0"), ("a", "1.0.0"), ("a", "")],
)
def test_only_a_module_path_and_version_are_looked_up(module, version):
    box = lookup_box()
    with pytest.raises(verify.Unavailable, match="not a module"):
        verify.go_mod_at(module, version, box=factory(box))
    assert box.calls == []
