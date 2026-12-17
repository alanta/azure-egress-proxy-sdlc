"""The release PR: one PR from `sdlc/release` on the fork into the subject's base branch, which
holds the integration's last releasable tip (integrated-release, design decision 10).

Its title and body are rendered from the prepare record and the scan record it came from, never
from agent text. Every name, version and path comes from upstream or the subject, so the body
escapes it as the reports do, and the title keeps only a safe set of characters. The body holds
nothing that changes from run to run for the same tip, such as a time or a release's age, so an
unchanged tip leaves the PR unchanged.
"""

import re
from typing import Any

from sdlc import deliver, integration_branch, prepare_report, report
from sdlc.report import count, text

NEEDS_REVIEW = deliver.NEEDS_REVIEW
# A title's names and versions keep only these characters, each cut to NAME_LIMIT.
_UNSAFE = re.compile(r"[^A-Za-z0-9._/@:+-]")
NAME_LIMIT = 80
TITLE_LIMIT = 200
# The scan names a declaration `<manager>:<file>:<name>`; a second one of a name in a file is
# `<name>#<n>`.
_REPEAT = re.compile(r"#[0-9]+$")
# A go.mod's `go` directive.
_GO_DIRECTIVE = re.compile(r"^gomod:[^:]+:go$")


def released(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The units on the integration's tip, in their order."""
    return sorted(
        (u for u in record["units"] if u["outcome"] == "integrated"), key=lambda u: u["position"]
    )


def _repaired(record: dict[str, Any]) -> bool:
    """Whether the integration's repair, an agent's change, is on the tip."""
    return record["integration"].get("repair", {}).get("state") == "passed"


def needs_review(record: dict[str, Any]) -> bool:
    """Whether any unit or change on the tip needs review (decision 10)."""
    return _repaired(record) or any(u.get("review") for u in released(record))


def package(dependency: str, entries: dict[str, dict[str, Any]]) -> str:
    """A target's package as a title names it: its scan name without the file, the Go
    directive as `Go`."""
    if _GO_DIRECTIVE.match(dependency):
        return "Go"
    entry = entries.get(dependency)
    name = entry["name"] if entry else dependency.split(":", 2)[-1]
    return _REPEAT.sub("", name)


def _safe(value: str) -> str:
    return _UNSAFE.sub("_", value)[:NAME_LIMIT]


def title(record: dict[str, Any], scan: dict[str, Any]) -> str:
    """`[needs review] ` where it applies, then `Update <package> to <version>`, naming the
    first package of the units' targets by name, with `and <n> more` for the other distinct
    packages. Derived targets don't count."""
    entries = {d["id"]: d for d in scan["inventory"]}
    moves = sorted(
        (package(t["dependency"], entries), t["version"], t["dependency"])
        for u in released(record)
        for t in u["targets"]
    )
    mark = NEEDS_REVIEW if needs_review(record) else ""
    if not moves:
        return f"{mark}Update dependencies"[:TITLE_LIMIT]
    name, version, _ = moves[0]
    others = len({m[0] for m in moves}) - 1
    more = f" and {others} more" if others else ""
    return f"{mark}Update {_safe(name)} to {_safe(version)}{more}"[:TITLE_LIMIT]


def _secured(selected: dict[str, Any] | None) -> set[str]:
    """The dependencies a unit's advisories are against: its security targets."""
    if selected is None:
        return set()
    return {a["dependency"] for a in selected.get("evidence", {}).get("advisories", [])}


def review_text(reason: dict[str, Any], secured: set[str]) -> str:
    """A "needs review" reason as the body says it. A pseudo-version pins a commit; for a
    security target, it is chosen only when no tagged release reaches the fix (decision 2)."""
    kind = reason["kind"]
    if kind == "pseudo_version":
        dependency = reason["dependency"]
        why = (
            "no tagged release reaches the fix, so it pins a commit"
            if dependency in secured
            else "it pins a commit"
        )
        return f"pseudo-version target {text(dependency)}: {why}"
    if kind == "transitive_modules":
        return f"adds {count(len(reason['modules']), 'module')} transitively (supply chain)"
    if kind == "path":
        return f"changes {text(reason['path'])}"
    return {
        "breaking": "a breaking update",
        "agent": "the agent made part of the change",
        "directive_raise": "raises a Go directive, so CI, the Go images and developers' "
        "machines need that Go",
    }[kind]


def _made_by(unit: dict[str, Any]) -> str:
    roles = [s.get("role", "apply") for s in unit["steps"] if s["kind"] == "agent"]
    by = "the agent" if "apply" in roles else "the deterministic applier"
    if "repair" in roles:
        by += ", repaired by the agent"
    return by


def _verified(unit: dict[str, Any]) -> str:
    if unit.get("joined") == "kept":
        return "passed in the run that built it on the same scanned commit"
    v = unit.get("verification")
    if v is None:
        return "not recorded"
    go = ", ".join(
        f"{text(g['version'])} in {text(g['module'])}" for g in v["go"] if "version" in g
    )
    commands = count(len(v["commands"]), "command")
    return f"{v['result']}, {commands}" + (f", {go}" if go else "")


def _derived(unit: dict[str, Any]) -> list[dict[str, Any]]:
    if "derived_targets" in unit:
        return unit["derived_targets"]
    return (unit.get("check") or {}).get("derived_targets", [])


def body(record: dict[str, Any], scan: dict[str, Any]) -> str:
    """The release PR's body (decision 10): the units with their reasons, evidence, targets and
    derived targets, who made each change and why it needs review; the modules added
    transitively; the validation; what was left out; and what is held."""
    integration = record["integration"]
    units = released(record)
    selected = {u["name"]: u for u in scan["selection"]["units"]}
    view = report._View(scan)
    subject = scan["subject"]
    lines = [
        f"Prepared by the SDLC system from a scan of {text(subject['repository'])} at "
        f"{text(subject['commit'])}. This is the integration's releasable commit "
        f"{text(integration['tip'])}: each unit below passed its check and local verification, "
        "and the subject's CI and the release dry run passed on the system's fork. The "
        "maintainer decides whether to merge it; the system never merges or approves it.",
        "",
    ]
    reviews = [
        (u["name"], [review_text(r, _secured(selected.get(u["name"]))) for r in u["review"]])
        for u in units
        if u.get("review")
    ]
    if _repaired(record):
        reviews.append((integration_branch.NAME, ["the agent repaired the integration's CI"]))
    if reviews:
        lines += ["**Needs review:**", ""]
        lines += [f"- {text(name)}: {'; '.join(why)}" for name, why in reviews]
        lines.append("")

    lines += ["## Units", ""]
    for unit in units:
        chosen = selected.get(unit["name"])
        if chosen is not None:
            lines += report._unit(view, chosen, ages=False)
        else:
            lines += [f"### {text(unit['name'])}"]
        while lines[-1] == "":
            lines.pop()
        lines += ["", f"- **Made by:** {_made_by(unit)}"]
        for d in _derived(unit):
            lines.append(
                f"- **Derived target:** {text(d['dependency'])} {text(d['current'])} to "
                f"{text(d['version'])}, after go in {text(d['raise']['file'])} went to "
                f"{text(d['raise']['to'])}"
            )
        lines.append(f"- **Local verification:** {_verified(unit)}")
        lines.append("")
    if _repaired(record):
        lines += [
            "### Integration repair",
            "",
            "- **Made by:** the agent, after the subject's CI failed on the integration; checked "
            "to change no dependency, and verified",
            "",
        ]

    supply = [
        (u["name"], r["modules"])
        for u in units
        for r in u.get("review", [])
        if r["kind"] == "transitive_modules"
    ]
    if supply:
        lines += ["## Review: supply chain", ""]
        lines += [
            f"- {text(name)}: adds {count(len(modules), 'module')} transitively: "
            + ", ".join(text(m) for m in modules)
            for name, modules in supply
        ]
        lines.append("")

    lines += ["## Validation", ""]
    ci = integration.get("ci") or {}
    fork_pr = integration.get("fork_pr", {}).get("pr")
    # The record's links are GitHub URLs its schema checks, so they are given as links.
    where = f", in [the PR inside the fork]({fork_pr['url']})" if fork_pr else ""
    lines.append(
        f"- **CI on the fork:** {ci.get('state', 'unknown')} on {text(ci.get('head', ''))}{where}"
    )
    dry = integration["dry_run"]
    built = " and ".join(dry.get("outputs", []))
    run = f" ([run]({dry['run']}))" if "run" in dry else ""
    lines.append(
        f"- **Release dry run:** {dry['state']}{run}" + (f", built {built}" if built else "")
    )
    lines.append("- **Local verification:** per unit, above")
    lines.append("")

    left = [u for u in record["units"] if u["outcome"] != "integrated"]
    if left:
        lines += ["## Left out", ""]
        lines += [
            f"- {text(u['name'])}: {prepare_report.OUTCOMES_V2[u['outcome']]}"
            for u in sorted(left, key=lambda u: u["position"])
        ]
        lines.append("")

    held = [e for e in record["escalations"] if e["holds"] == "unit"]
    if held:
        lines += ["## Held for the maintainer", ""]
        # By category and unit only: a refused host in the evidence is what the agent or the
        # build asked for, which the run's report shows and a PR body doesn't.
        lines += [
            f"- {e['category'].replace('_', ' ')}: {text(e['concerns']['unit'])}" for e in held
        ]
        lines += [
            "",
            "The run's prepare report lists why, under \"Needs the maintainer\".",
            "",
        ]
    return deliver.cut("\n".join(lines).rstrip("\n") + "\n")
