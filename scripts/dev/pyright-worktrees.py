#!/usr/bin/env python3
"""Generate pyrightconfig.json so Pyright resolves each worktree's own code.

Pyright runs with the main checkout as its root, so a file under
`.claude/worktrees/<name>/` would resolve `import sdlc` to the main checkout's
editable install. This writes one execution environment per worktree (root = the
worktree, extraPaths = its `src`) plus a last catch-all for the main checkout.

The file is fully generated and per machine (gitignored): it is overwritten, never
merged, and JSON has no comments, so this docstring is its documentation. Run it
after creating or removing a worktree. Safe to run from any worktree: it always
writes to the main checkout, the first entry of `git worktree list`.
"""

import json
import subprocess
from pathlib import Path

WORKTREES_DIR = ".claude/worktrees"


def parse_worktrees(porcelain: str) -> list[Path]:
    """Worktree paths from `git worktree list --porcelain`, main checkout first."""
    prefix = "worktree "
    return [Path(line[len(prefix) :]) for line in porcelain.splitlines() if line.startswith(prefix)]


def build_config(worktrees: list[Path]) -> dict:
    main = worktrees[0]
    envs = []
    for path in sorted(worktrees[1:]):
        if path.parent != main / WORKTREES_DIR:
            continue
        rel = path.relative_to(main).as_posix()
        envs.append({"root": rel, "extraPaths": [f"{rel}/src"]})
    envs.append({"root": ".", "extraPaths": ["src"]})
    return {"executionEnvironments": envs}


def main() -> int:
    out = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    worktrees = parse_worktrees(out)
    target = worktrees[0] / "pyrightconfig.json"
    text = json.dumps(build_config(worktrees), indent=2) + "\n"
    target.write_text(text)
    print(f"wrote {target}\n{text}", end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
