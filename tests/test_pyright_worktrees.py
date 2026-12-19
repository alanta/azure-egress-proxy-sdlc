"""The pyrightconfig generator: one environment per Claude worktree, main last."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "pyright_worktrees", Path(__file__).parents[1] / "scripts" / "dev" / "pyright-worktrees.py"
)
assert _SPEC and _SPEC.loader
pw = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pw)

PORCELAIN = """worktree /r/main
HEAD abc
detached

worktree /r/main/.claude/worktrees/zeta
HEAD def
branch refs/heads/zeta

worktree /r/main/.claude/worktrees/alpha
HEAD 123
branch refs/heads/alpha

worktree /elsewhere/other
HEAD 456
branch refs/heads/other
"""


def test_one_env_per_claude_worktree_then_main():
    config = pw.build_config(pw.parse_worktrees(PORCELAIN))
    assert config == {
        "executionEnvironments": [
            {"root": ".claude/worktrees/alpha", "extraPaths": [".claude/worktrees/alpha/src"]},
            {"root": ".claude/worktrees/zeta", "extraPaths": [".claude/worktrees/zeta/src"]},
            {"root": ".", "extraPaths": ["src"]},
        ]
    }


def test_no_worktrees_gives_only_main():
    config = pw.build_config(pw.parse_worktrees("worktree /r/main\nHEAD abc\n"))
    assert config == {"executionEnvironments": [{"root": ".", "extraPaths": ["src"]}]}
