"""Ask the package managers themselves what is outdated, to catch what Renovate misses.

`dotnet list package --outdated` and `go list -m -u` run in pinned containers on the scan's
throwaway checkout. Where they report a newer version of a direct dependency that the scan
has no candidate for, the record says so (design decision 3).
"""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

from sdlc.subject import child_env

DOTNET_IMAGE = (
    "mcr.microsoft.com/dotnet/sdk:10.0"
    "@sha256:8c6edfb26c85153f236d26efebd9ad349aec403583f343f201ee67838b23658d"
)
GO_IMAGE = (
    "docker.io/library/golang:1.27-alpine"
    "@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280"
)


# Scratch space inside the container, not on the host.
CONTAINER_TMP = "/tmp"  # noqa: S108
# The gap subject of each query when it couldn't run, per ecosystem.
LABELS = {"dotnet": "dotnet list package", "go": "go list -m -u"}


class NativeError(Exception):
    """A package manager query couldn't run."""


@dataclass(frozen=True)
class NativeUpdate:
    source: str  # "dotnet" or "go"
    name: str
    current: str
    latest: str
    direct: bool
    location: str  # project file or go.mod


def tool_entries() -> list[dict[str, str]]:
    return [
        {"name": "dotnet", "version": "10.0", "image": DOTNET_IMAGE},
        {"name": "go", "version": "1.27", "image": GO_IMAGE},
    ]


def container_runtime() -> tuple[str, bool]:
    """The configured container runtime, and whether it is podman, also behind a docker shim."""
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    version = subprocess.run(  # noqa: S603 - the configured container runtime
        [runtime, "--version"], env=child_env(), capture_output=True, text=True, check=False
    ).stdout
    return runtime, "podman" in version.lower()


def container(
    image: str,
    workdir: str,
    checkout: Path,
    env: dict[str, str],
    *command: str,
    read_only: bool = False,
) -> str:
    """Run a command in the image on the checkout and return its output; NativeError if it fails.

    The checkout's `.git` is mounted read-only even when the rest is writable: no tool needs to
    write it, and git config or hooks written there would run on the host."""
    runtime, podman = container_runtime()
    # Files the tool writes (obj/, caches) must stay owned by us, so the throwaway
    # checkout can be deleted afterwards.
    if podman:
        user = ["--userns=keep-id"]
    else:
        user = ["--user", f"{os.getuid()}:{os.getgid()}"]
    args = [runtime, "run", "--rm", *user, "--env", f"HOME={CONTAINER_TMP}"]
    for key, value in env.items():
        args += ["--env", f"{key}={value}"]
    mount = f"{checkout}:/src:ro,Z" if read_only else f"{checkout}:/src:Z"
    args += ["--volume", mount]
    if not read_only and (checkout / ".git").exists():
        args += ["--volume", f"{checkout / '.git'}:/src/.git:ro,Z"]
    args += ["--workdir", workdir, image, *command]
    result = subprocess.run(  # noqa: S603 - fixed command; values are data
        args, env=child_env(), capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise NativeError(failure(result.returncode, result.stderr, result.stdout))
    return result.stdout


def failure(returncode: int, stderr: str, stdout: str) -> str:
    """Why a container run failed, from what it printed.

    Podman's Docker emulation announces itself on stderr on every call, so that line alone
    says nothing: without it, stdout is the next place to look. The exit code stays in the
    message, because a container that was killed prints nothing at all.
    """
    lines = [line for line in stderr.splitlines() if not line.startswith("Emulate Docker CLI")]
    output = "\n".join(lines).strip() or stdout.strip()
    return f"exit {returncode}: {output[-1500:]}" if output else f"exit {returncode}, no output"


def dotnet_updates(checkout: Path) -> list[NativeUpdate]:
    solutions = sorted(checkout.glob("*.slnx")) + sorted(checkout.glob("*.sln"))
    if not solutions:
        return []
    solution = solutions[0].name
    output = container(
        DOTNET_IMAGE,
        "/src",
        checkout,
        {
            "DOTNET_CLI_HOME": CONTAINER_TMP,
            "NUGET_PACKAGES": f"{CONTAINER_TMP}/nuget",
            "DOTNET_NOLOGO": "1",
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        },
        "sh",
        "-c",
        # Restore exactly what the lock files pin, then ask what is newer.
        f'dotnet restore "{solution}" --locked-mode >/tmp/restore.log 2>&1 '
        "|| { tail -20 /tmp/restore.log >&2; exit 1; }; "
        f'dotnet list "{solution}" package --outdated --include-transitive '
        "--format json --output-version 1",
    )
    return parse_dotnet(json.loads(output), checkout)


def parse_dotnet(listing: dict[str, Any], checkout: Path) -> list[NativeUpdate]:
    updates = []
    for project in listing.get("projects") or []:
        path = project["path"].removeprefix("/src/")
        if path.startswith(str(checkout)):
            path = str(Path(path).relative_to(checkout))
        for framework in project.get("frameworks") or []:
            for direct, key in ((True, "topLevelPackages"), (False, "transitivePackages")):
                for package in framework.get(key) or []:
                    updates.append(
                        NativeUpdate(
                            "dotnet",
                            package["id"],
                            package["resolvedVersion"],
                            package["latestVersion"],
                            direct,
                            path,
                        )
                    )
    return updates


def go_mods(checkout: Path) -> list[str]:
    """The go.mod files of the checkout, relative to it, that the go command treats as modules.

    Like `./...`, it ignores `testdata` and `vendor` directories, and those whose names start
    with `_` or `.`.
    """
    found = []
    for go_mod in checkout.glob("**/go.mod"):
        parts = go_mod.parent.relative_to(checkout).parts
        if any(p in ("testdata", "vendor") or p.startswith(("_", ".")) for p in parts):
            continue
        found.append(str(go_mod.relative_to(checkout)))
    return sorted(found)


def go_updates(checkout: Path) -> list[NativeUpdate]:
    updates = []
    for go_mod in go_mods(checkout):
        module_dir = Path(go_mod).parent
        output = container(
            GO_IMAGE,
            f"/src/{module_dir}",
            checkout,
            {
                "GOPATH": f"{CONTAINER_TMP}/go",
                "GOCACHE": f"{CONTAINER_TMP}/gocache",
                "GOTOOLCHAIN": "local",
                # Read-only intent: report, never rewrite go.mod or go.sum.
                "GOFLAGS": "-mod=readonly",
            },
            "go",
            "list",
            "-m",
            "-u",
            "-json",
            "all",
        )
        updates += parse_go(output, str(module_dir / "go.mod"))
    return updates


def parse_go(output: str, location: str) -> list[NativeUpdate]:
    decoder = json.JSONDecoder()
    updates, index = [], 0
    while index < len(output):
        if output[index].isspace():
            index += 1
            continue
        module, index = decoder.raw_decode(output, index)
        if module.get("Main") or not module.get("Update"):
            continue
        updates.append(
            NativeUpdate(
                "go",
                module["Path"],
                module["Version"],
                module["Update"]["Version"],
                not module.get("Indirect", False),
                location,
            )
        )
    return updates


def cross_check(
    native: list[NativeUpdate],
    dependencies: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Direct dependencies the package manager says are outdated, but the scan doesn't agree."""
    ecosystem = {"dotnet": "nuget", "go": "go"}
    by_dep: dict[str, set[str]] = {}
    for candidate in candidates:
        by_dep.setdefault(candidate["dependency"], set()).add(candidate["version"].lstrip("v"))

    disagreements = []
    seen = set()
    for update in native:
        if not update.direct or (update.source, update.name) in seen:
            continue
        seen.add((update.source, update.name))
        matching = [
            d
            for d in dependencies
            if d["name"] == update.name and d["ecosystem"] == ecosystem[update.source]
        ]
        scan_versions = sorted({v for d in matching for v in by_dep.get(d["id"], set())})
        if update.latest.lstrip("v") in scan_versions:
            continue
        disagreements.append(
            {
                "source": update.source,
                "name": update.name,
                "location": update.location,
                "current": update.current,
                "native_latest": update.latest,
                "scan_candidates": scan_versions,
            }
        )
    return disagreements


def lock_drift(
    native: list[NativeUpdate],
    dependencies: list[dict[str, Any]],
    *,
    looked_up_at: str,
    checkout: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Locked entries older than the version the repository declares (design decision 3a).

    Returns inventory entries and their candidates. The candidate is the declared version:
    the drift is fixed by resolving what the repository already declares.
    """
    declared: dict[str, Version] = {}
    for dep in dependencies:
        if dep["ecosystem"] != "nuget" or dep["origin"] != "declared" or not dep["current"]:
            continue
        try:
            version = Version(dep["current"])
        except InvalidVersion:
            continue
        declared[dep["name"]] = max(version, declared.get(dep["name"], version))

    entries: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    seen = set()
    for update in native:
        if update.source != "dotnet" or update.direct or update.name not in declared:
            continue
        try:
            locked = Version(update.current)
        except InvalidVersion:
            continue
        target = declared[update.name]
        lock_file = str(Path(update.location).parent / "packages.lock.json")
        if locked >= target or (lock_file, update.name) in seen:
            continue
        seen.add((lock_file, update.name))

        dep_id = f"locked:{lock_file}:{update.name}"
        location: dict[str, Any] = {"file": lock_file}
        line = line_naming(checkout, lock_file, update.name)
        if line:
            location["line"] = line
        entries.append(
            {
                "id": dep_id,
                "ecosystem": "nuget",
                "name": update.name,
                "current": update.current,
                "origin": "locked",
                "locked_because": "drift",
                "location": location,
                "lookup": {
                    "state": "outdated",
                    "datasource": "nuget",
                    "looked_up_at": looked_up_at,
                },
            }
        )
        candidates.append(
            {
                "dependency": dep_id,
                "update_type": update_type(locked, target),
                "version": str(target),
                "classification": "in_scope",
            }
        )
    return entries, candidates


def update_type(current: Version, target: Version) -> str:
    if target.major != current.major:
        return "major"
    if target.minor != current.minor:
        return "minor"
    return "patch"


def go_require_line(checkout: Path | None, file: str, name: str) -> int | None:
    """The go.mod line requiring the module: `require name v1.2.3`, or a line of a `require (`
    block, also written `require(`. A module path may be quoted. A `replace` or `exclude`
    block can name the same module, so its lines don't count."""
    if checkout is None or not (checkout / file).exists():
        return None
    block = None
    for number, line in enumerate((checkout / file).read_text().splitlines(), 1):
        words = [w.strip('"`') for w in line.split("//", 1)[0].split()]
        if not words:
            continue
        if block is not None:
            if words[0] == ")":
                block = None
            elif block == "require" and words[0] == name:
                return number
        elif words[0].endswith("(") or words[-1] == "(":
            block = words[0].removesuffix("(")
        elif words[0] == "require" and words[1:2] == [name]:
            return number
    return None


def line_naming(checkout: Path | None, file: str, name: str) -> int | None:
    """The line a `packages.lock.json` entry for the package starts on."""
    if checkout is None or not (checkout / file).exists():
        return None
    for number, line in enumerate((checkout / file).read_text().splitlines(), 1):
        if f'"{name}": {{' in line:
            return number
    return None
