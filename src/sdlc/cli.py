"""Command-line entry point: `sdlc <command>`."""

import argparse
import os
import re
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from sdlc import (
    consistency,
    coverage,
    deliver,
    dependabot,
    govulncheck,
    lifecycle,
    native,
    osv,
    outputs,
    policy,
    renovate,
    selection,
    status_issue,
    verify_policy,
)
from sdlc import prepare as preparing
from sdlc.need_issue_text import Background, run_url
from sdlc.prepare import MAX_AGENT_UNITS
from sdlc.prepare.follow import FOLLOW_TIMEOUT, follow
from sdlc.prepare.records import Records
from sdlc.progress import Progress
from sdlc.record import SCHEMA_VERSION, assembled_problems
from sdlc.report import count
from sdlc.subject import Revision, SubjectError, checkout, resolve

READ_TOKEN_ENV = "SDLC_GITHUB_TOKEN"  # noqa: S105 - a variable name
MACHINE_TOKEN_ENV = "SDLC_MACHINE_TOKEN"  # noqa: S105 - a variable name
CLAUDE_TOKEN_ENV = "SDLC_CLAUDE_TOKEN"  # noqa: S105 - a variable name
FORK_ACCOUNT = "SDLC_FORK_ACCOUNT"
DEFAULT_FORK_ACCOUNT = "alanta-factory"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sdlc",
        description="Keep a subject repository up to date.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    scan_help = {
        "--repo": "Subject repository, as owner/name.",
        "--ref": "Branch, tag or commit to scan (default: main).",
        "--trial-policy": "Update policy to use instead of the one in the subject, "
        "for trying one out.",
        "--out": "Where to write the record and report, each scan in "
        "<out>/<owner>/<name>/<commit>/<time>/ (default: runs).",
    }
    scan = commands.add_parser(
        "scan",
        help="Scan a pinned revision of a subject repository for dependencies and updates.",
        description=(
            "Inventory the dependencies of a subject repository at a pinned revision, "
            "find update candidates, and check them against advisories and lifecycle data. "
            "Writes a JSON record and a Markdown report rendered from it to a run directory "
            "under --out. Read-only: nothing is written to the subject repository. Lookups "
            "use the read-only token in SDLC_GITHUB_TOKEN when it is set."
        ),
    )
    scan.add_argument("--repo", required=True, help=scan_help["--repo"])
    scan.add_argument("--ref", default="main", help=scan_help["--ref"])
    scan.add_argument("--trial-policy", type=Path, help=scan_help["--trial-policy"])
    scan.add_argument("--out", type=Path, default=Path("runs"), help=scan_help["--out"])

    prepare = commands.add_parser(
        "prepare",
        help="Scan, then integrate the selected updates on the machine account's fork and "
        "open one release PR once they are releasable.",
        description=(
            "Run the scan exactly as `sdlc scan` does, then integrate the units it selected, "
            "in order, on sdlc/integration on the machine account's fork: apply each unit "
            "with the deterministic applier, give a breaking unit it didn't change to the agent "
            "in its sandbox, check and verify each change on the units before it. Run the subject's"
            " CI and a release dry run on the fork, and once the integration is releasable, push "
            "it to sdlc/release and open or update one release PR on the subject. "
            "Writes prepare.json and prepare.md next to the scan's record. Needs three tokens, "
            f"checked before anything runs: the scan's read-only token in {READ_TOKEN_ENV}, the "
            f"machine account's in {MACHINE_TOKEN_ENV} and the Claude token in {CLAUDE_TOKEN_ENV}."
        ),
    )
    prepare.add_argument("--repo", required=True, help=scan_help["--repo"])
    prepare.add_argument("--ref", default="main", help=scan_help["--ref"])
    prepare.add_argument("--trial-policy", type=Path, help=scan_help["--trial-policy"])
    prepare.add_argument(
        "--trial-verify",
        type=Path,
        help="Verification policy to use instead of the subject's "
        f"{verify_policy.POLICY_PATH} at the scanned commit (JSON5).",
    )
    prepare.add_argument("--out", type=Path, default=Path("runs"), help=scan_help["--out"])
    prepare.add_argument(
        "--fork-account",
        default=os.environ.get(FORK_ACCOUNT, DEFAULT_FORK_ACCOUNT),
        help=f"The machine account that owns the fork (default: ${FORK_ACCOUNT}, "
        f"else {DEFAULT_FORK_ACCOUNT}).",
    )
    prepare.add_argument(
        "--agent-unit",
        action="append",
        metavar="UNIT",
        help="Give the agent only this unit: a breaking unit the deterministic applier didn't "
        "make, or the repair of a unit's change that failed; repeat for more. The agent's other "
        "work is deferred to a later run. Without it, the agent gets every such unit and repair.",
    )
    prepare.add_argument(
        "--max-agent-units",
        type=_count,
        default=MAX_AGENT_UNITS,
        metavar="N",
        help="Give the agent at most N units in this run, breaking units the deterministic "
        "applier didn't make and repairs, in the selection's order (default: "
        f"{MAX_AGENT_UNITS}). Those beyond it are deferred to a later run.",
    )
    prepare.add_argument(
        "--date",
        type=_date,
        metavar="YYYY-MM-DD",
        help="Select as on this date instead of the scan's, such as inside a batch window on a "
        "scratch repository (default: the scan's date). The record names the date used.",
    )
    prepare.add_argument(
        "--follow",
        action="store_true",
        help="Wait on each stage GitHub runs (the fork's CI, the release dry run, the release "
        "PR's CI) and carry on, until the release PR's CI on the subject is known, a stage "
        "fails or can't be read, or --follow-timeout passes.",
    )
    prepare.add_argument(
        "--follow-timeout",
        type=_minutes,
        default=FOLLOW_TIMEOUT,
        metavar="MINUTES",
        help=f"How long --follow waits in all (default: {FOLLOW_TIMEOUT}); ignored without it.",
    )
    prepare.add_argument(
        "--no-status-issue",
        action="store_true",
        help="Read and write no issue: neither the status issue on the subject nor the need "
        "issues on the fork. The record says they were skipped.",
    )
    return parser


def _count(value: str) -> int:
    if not value.isdigit():
        raise argparse.ArgumentTypeError(f"{value!r} isn't a count of units")
    return int(value)


def _minutes(value: str) -> int:
    if not value.isdigit() or int(value) == 0:
        raise argparse.ArgumentTypeError(f"{value!r} isn't a number of minutes")
    return int(value)


def _date(value: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't a date as YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} isn't a date as YYYY-MM-DD") from error


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "scan":
        return scan(args.repo, args.ref, args.trial_policy, args.out)
    if args.command == "prepare":
        agent_units = frozenset(args.agent_unit) if args.agent_unit is not None else None
        return prepare(
            args.repo,
            args.ref,
            args.trial_policy,
            args.out,
            args.fork_account,
            agent_units,
            args.max_agent_units,
            args.trial_verify,
            args.date,
            args.follow_timeout if args.follow else None,
            args.no_status_issue,
        )
    return 2


def scan(
    repository: str, ref: str, trial_policy: Path | None = None, out: Path = Path("runs")
) -> int:
    return run_scan(repository, ref, trial_policy, out).code


def prepare(
    repository: str,
    ref: str,
    trial_policy: Path | None,
    out: Path,
    fork_account: str,
    agent_units: frozenset[str] | None = None,
    max_agent_units: int = MAX_AGENT_UNITS,
    trial_verify: Path | None = None,
    on: date | None = None,
    follow_minutes: int | None = None,
    no_status_issue: bool = False,
) -> int:
    if not re.fullmatch(r"[A-Za-z0-9-]+", fork_account):
        print(
            f"error: {fork_account!r} is not a GitHub account name; nothing was scanned "
            "or written.",
            file=sys.stderr,
        )
        return 1
    missing = [
        name
        for name in (READ_TOKEN_ENV, MACHINE_TOKEN_ENV, CLAUDE_TOKEN_ENV)
        if not os.environ.get(name, "").strip()
    ]
    if missing:
        print(
            f"error: {', '.join(missing)} not set; nothing was scanned or written. "
            "scripts/with-github-token.py --with machine,claude sets them from the keyring.",
            file=sys.stderr,
        )
        return 1
    trial_checks = None
    if trial_verify is not None:
        # A trial policy that can't be read fails the run before anything is scanned; it is
        # read once, so what the run uses is what was checked.
        try:
            trial_checks = verify_policy.load_trial(trial_verify)
        except verify_policy.VerifyPolicyError as error:
            print(f"error: {error}; nothing was scanned or written.", file=sys.stderr)
            return 1
    scanned = run_scan(repository, ref, trial_policy, out, on)
    record_path, record = scanned.record_path, scanned.record
    if scanned.code or record_path is None or record is None:
        return scanned.code or 1
    records = Records(record_path, [], "scan" if on is None else "option")
    tokens = tuple(
        os.environ[name].strip() for name in (MACHINE_TOKEN_ENV, READ_TOKEN_ENV, CLAUDE_TOKEN_ENV)
    )
    try:
        run = prepare_units(
            repository,
            ref,
            record,
            scanned.policy,
            fork_account,
            records,
            agent_units,
            max_agent_units,
            trial_checks,
            follow_minutes,
        )
    except Exception as error:
        message = deliver.redact(str(error), *tokens)
        # The units done may have pushed markers; the fork keeps them, and the next run reads
        # them. Without the integration's state there is no record that holds together.
        kept = "; the earlier passes' records are kept" if records.last is not None else ""
        print(f"error: {message}; no prepare record written{kept}", file=sys.stderr)
        return 1

    def keep(prepared: dict, attempts: dict[str, dict]) -> dict:
        background = Background(record, attempts, run_url(os.environ))
        return status_issue.keep(
            prepared, background, run.machine_token, tokens=run.tokens(), send=run.send
        )

    if not records.finish(None if no_status_issue else keep):
        return 1
    if run.unexpected:
        print(f"error: an unexpected error stopped {', '.join(run.unexpected)}", file=sys.stderr)
        return 1
    return 0


@dataclass(frozen=True)
class Scanned:
    """The scan's exit code, and the record's path and content and the policy's baseline text
    when the record was written."""

    code: int
    record_path: Path | None = None
    record: dict | None = None
    policy: str | None = None


def prepare_units(
    repository: str,
    ref: str,
    record: dict,
    policy_text: str | None,
    fork_account: str,
    records: Records,
    agent_units: frozenset[str] | None = None,
    max_agent_units: int = MAX_AGENT_UNITS,
    trial_checks: verify_policy.VerifyPolicy | None = None,
    follow_minutes: int | None = None,
) -> preparing.Run:
    """Build the integration from the units the scan selected, adding each unit's entry to
    `records.units` and giving each pass's integration to `records`, and return the run. With
    `follow_minutes`, follow it that long. Each step is reported on standard error and in the
    run directory's `progress.log`."""
    run = preparing.Run(
        scan=record,
        policy=policy_text,
        fork=deliver.fork_for(repository, fork_account),
        base=ref,
        machine_token=os.environ[MACHINE_TOKEN_ENV].strip(),
        read_token=os.environ[READ_TOKEN_ENV].strip(),
        claude_token=os.environ[CLAUDE_TOKEN_ENV].strip(),
        agent_units=agent_units,
        max_agent_units=max_agent_units,
    )
    run.directory = records.record_path.parent
    run.progress = Progress.of_run(run.directory, run.tokens())
    revision = Revision(repository, ref, record["subject"]["commit"])
    with checkout(revision, history=True) as path:
        # Strictly, from the scanned commit or the trial file, before anything is applied.
        run.verification_policy = trial_checks or verify_policy.load_at(path, revision.commit)
        if follow_minutes is None:
            records(run, preparing.prepare_units(path, run, entries=records.units))
            return run
        follow(
            path,
            run,
            records.units,
            timeout=follow_minutes * 60,
            clock=time.monotonic,
            sleep=time.sleep,
            keep=records,
        )
    return run


def run_scan(
    repository: str, ref: str, trial_policy: Path | None, out: Path, on: date | None = None
) -> Scanned:
    """Scan the subject and select its units, as on `on` when given, else on the scan's date;
    return the scan's exit code, and the record's path and content when it was written."""
    try:
        revision = resolve(repository, ref)
        print(f"{repository}@{ref} is {revision.commit}")
        looked_up_at = datetime.now(UTC).isoformat(timespec="seconds")
        token = os.environ.get("SDLC_GITHUB_TOKEN")
        with checkout(revision) as path:
            subject_policy = policy.load(path, trial_policy, validate=renovate.validate)
            print(f"policy: {describe(subject_policy)}")
            report, baseline = run_renovate(path, subject_policy, token)
            # The inventory comes from the run without the policy's holds, so a dependency
            # the policy disables still shows what its lookup found.
            inventory = renovate.normalize(baseline, looked_up_at=looked_up_at, checkout=path)
            fields = renovate.match_fields(baseline)
            # A lookup that failed in only one of the runs makes that dependency unknown.
            inventory, with_policy = policy.reconcile(
                inventory,
                renovate.normalize(report, looked_up_at=looked_up_at),
                fields,
                subject_policy,
            )
            candidates = policy.classify(inventory.candidates, with_policy, fields, subject_policy)
            gaps = coverage.gaps(path, baseline)
            native_updates = []
            for query, label in (
                (native.dotnet_updates, native.LABELS["dotnet"]),
                (native.go_updates, native.LABELS["go"]),
            ):
                try:
                    native_updates += query(path)
                except native.NativeError as error:
                    gaps.append(
                        {"kind": "unavailable_source", "subject": label, "reason": str(error)}
                    )
            disagreements = native.cross_check(native_updates, inventory.dependencies, candidates)
            drifted, drift_candidates = native.lock_drift(
                native_updates, inventory.dependencies, looked_up_at=looked_up_at, checkout=path
            )
            # Renovate never sees lock-file drift, so only the policy's rules classify it.
            drift_candidates = policy.classify(
                drift_candidates,
                None,
                {
                    d["id"]: {
                        "depName": d["name"],
                        "packageName": d["name"],
                        "datasource": "nuget",
                        "manager": "nuget",
                    }
                    for d in drifted
                },
                subject_policy,
            )
            inventory = renovate.Inventory(
                inventory.dependencies + drifted, candidates + drift_candidates
            )
            found, inventory = find_vulnerabilities(
                path, inventory, renovate.indirect(baseline), subject_policy, gaps
            )
            runs = govulncheck.scan(path)
            reached = govulncheck.apply(
                runs,
                found.vulnerabilities if found else [],
                inventory.dependencies,
                inventory.candidates,
                toolchains=renovate.go_toolchains(baseline),
                indirect=renovate.indirect(baseline),
                classify=lambda candidates, fields: policy.classify(
                    candidates, None, fields, subject_policy
                ),
                checkout=path,
            )
            gaps += reached.gaps
            updated = {d["id"]: d for d in reached.updated}
            inventory = renovate.Inventory(
                [updated.get(d["id"], d) for d in inventory.dependencies] + reached.dependencies,
                inventory.candidates + reached.candidates,
            )
            alerts, vulnerabilities = read_alerts(
                revision, token, reached.vulnerabilities, inventory.dependencies, gaps
            )
            declared = consistency.check(baseline, inventory.dependencies)
            gaps += declared.gaps
            lifecycles = lifecycle.check(
                baseline, inventory.dependencies, scanned_at=datetime.fromisoformat(looked_up_at)
            )
            gaps += lifecycles.gaps
    except (SubjectError, renovate.RenovateError, policy.PolicyError) as error:
        print(f"error: {error}; no record written", file=sys.stderr)
        return Scanned(1)

    record = {
        "schema_version": SCHEMA_VERSION,
        "subject": {"repository": repository, "ref": ref, "commit": revision.commit},
        "scanned_at": looked_up_at,
        "tools": [
            renovate.tool_entry(),
            *native.tool_entries(),
            osv.tool_entry(),
            *(govulncheck.tool_entries(runs) if runs else []),
            *lifecycles.tools,
        ],
        "policy": subject_policy.source,
        "inventory": inventory.dependencies,
        "candidates": inventory.candidates,
        "vulnerabilities": vulnerabilities,
        # Absent when they weren't read: a gap says why, and the record claims nothing.
        **({"dependabot_alerts": alerts} if alerts is not None else {}),
        "lifecycle": lifecycles.lifecycle,
        "consistency": [
            {"dependency": name, "compared": ids} for name, ids in declared.compared.items()
        ],
        "inconsistencies": declared.inconsistencies,
        "cross_checks": disagreements,
        "gaps": gaps,
    }
    directory = outputs.run_directory(out, repository, revision.commit, looked_up_at)
    # The selection is only made from a record that holds together; if making it fails, the
    # record is kept without one, with the reason, like any record that fails validation.
    problems = assembled_problems(record)
    if not problems:
        try:
            scan_day = datetime.fromisoformat(looked_up_at).astimezone(UTC).date()
            record["selection"] = selection.select(
                record, subject_policy, on or scan_day, scanned=scan_day if on else None
            )
            if on is not None:
                record["selection"]["date_source"] = "option"
        except Exception as error:  # a bug in the selection must not lose the scan
            problems = [f"$.selection: it couldn't be made: {error!r}"]
    try:
        if problems:
            outputs.reject(record, directory, problems)
        record_path, report_path = outputs.write(record, directory)
    except outputs.InvalidRecord as error:
        print("error: the record fails its schema, so no report was written:", file=sys.stderr)
        for problem in error.problems:
            print(f"  {problem}", file=sys.stderr)
        print_kept(error, "invalid")
        return Scanned(1)
    except outputs.Unrendered as error:
        print(f"error: {error}; no report was written", file=sys.stderr)
        traceback.print_exception(error.error, file=sys.stderr)
        print_kept(error, "valid")
        return Scanned(1)
    except OSError as error:
        print(f"error: {error}; no record written", file=sys.stderr)
        return Scanned(1)
    print(f"record: {record_path}")
    print(f"report: {report_path}")
    for line in summary(record):
        print(line)
    return Scanned(0, record_path, record, subject_policy.baseline)


def print_kept(error: outputs.Unwritten, what: str) -> None:
    if error.kept:
        print(f"the {what} record is kept as {error.kept}", file=sys.stderr)
    else:
        print(f"the {what} record couldn't be kept either: {error.not_kept}", file=sys.stderr)


def summary(record: dict) -> list[str]:
    """A few lines on the terminal; the report has the rest."""
    unread = {g["subject"] for g in record["gaps"] if g["kind"] == "unavailable_source"}
    states = Counter(d["lookup"]["state"] for d in record["inventory"])
    held = sum(c["classification"] == "held_by_policy" for c in record["candidates"])
    lines = [
        f"{len(record['inventory'])} dependencies "
        f"({', '.join(f'{n} {s}' for s, n in sorted(states.items()))}), "
        f"{len(record['candidates'])} update candidates "
        f"({len(record['candidates']) - held} in scope, {held} held by policy), "
        f"{len(record['gaps'])} coverage gaps"
    ]
    lifecycle = Counter(e["state"] for e in record["lifecycle"])
    lines.append(
        f"lifecycle: {lifecycle['end_of_life']} end of life, "
        f"{lifecycle['nearing_end_of_life']} nearing it, {lifecycle['unknown']} unknown"
    )
    vulnerabilities = record["vulnerabilities"]
    reach = Counter(v["reachability"] for v in vulnerabilities)
    found = (
        "unknown, OSV-Scanner didn't run"
        if "osv-scanner" in unread
        else f"{len(vulnerabilities)} advisories"
    )
    lines.append(
        f"vulnerabilities: {found}; {reach['reachable']} reachable, "
        f"{reach['unknown']} with reachability unknown"
    )
    lines.append(f"inconsistent declarations: {len(record['inconsistencies'])}")
    units = record["selection"]["units"]
    lines.append(
        f"would prepare: {count(len(units), 'unit')} "
        f"({sum(u['breaking'] for u in units)} breaking), "
        f"{count(len(record['selection']['not_prepared']), 'reason')} not prepared"
    )
    return lines


def find_vulnerabilities(
    path: Path,
    inventory: renovate.Inventory,
    indirect: set[str],
    subject_policy: policy.Policy,
    gaps: list[dict],
) -> tuple[osv.Findings | None, renovate.Inventory]:
    """OSV-Scanner's findings, and the inventory with the locked entries they add.

    No findings when OSV-Scanner fails: the failure is a gap, and the scan carries on
    without claiming anything about vulnerabilities.
    """
    files = osv.lock_files(path)
    try:
        output = osv.run(path, files)
    except osv.OsvError as error:
        gaps.append({"kind": "unavailable_source", "subject": "osv-scanner", "reason": str(error)})
        return None, inventory
    found = osv.findings(
        output,
        inventory.dependencies,
        inventory.candidates,
        indirect=indirect,
        scanned=files,
        classify=lambda candidates, fields: policy.classify(
            candidates, None, fields, subject_policy
        ),
        checkout=path,
    )
    gaps += found.gaps
    updated = {d["id"]: d for d in found.updated}
    return found, renovate.Inventory(
        [updated.get(d["id"], d) for d in inventory.dependencies] + found.dependencies,
        inventory.candidates + found.candidates,
    )


def read_alerts(
    revision: Revision,
    token: str | None,
    vulnerabilities: list[dict],
    dependencies: list[dict],
    gaps: list[dict],
) -> tuple[dict | None, list[dict]]:
    """The Dependabot alerts section, and the vulnerabilities with the alerts that match them.

    No section when the alerts can't be read: a gap says why, and nothing is claimed about them.
    """
    try:
        alerts = dependabot.read(revision.repository, token)
    except dependabot.Unavailable as error:
        gaps.append(
            {"kind": "unavailable_source", "subject": dependabot.SUBJECT, "reason": str(error)}
        )
        return None, vulnerabilities
    return dependabot.compare(alerts, vulnerabilities, dependencies, revision.commit)


def describe(subject_policy: policy.Policy) -> str:
    source = subject_policy.source
    if source["source"] == "none":
        return "none found, so every candidate is in scope"
    where = "trial file" if source["source"] == "trial" else "the subject's"
    return f"{where} {source['path']}"


def run_renovate(path: Path, subject_policy: policy.Policy, token: str | None) -> tuple[dict, dict]:
    """Renovate's reports with the whole policy and without its holds, run side by side."""
    if subject_policy.baseline == subject_policy.content:
        report = renovate.run(path, policy=subject_policy.content, token=token)
        return report, report
    with ThreadPoolExecutor(max_workers=2) as pool:
        main, baseline = (
            pool.submit(renovate.run, path, policy=text, token=token)
            for text in (subject_policy.content, subject_policy.baseline)
        )
        return main.result(), baseline.result()
