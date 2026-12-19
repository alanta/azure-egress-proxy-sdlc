# Proposal

## Why

Claude Code's Pyright runs with the main checkout as its root, so a file in `.claude/worktrees/<name>/` resolves `import sdlc` to the main checkout's editable install and reports false errors. One execution environment per worktree fixes that, and worktree names vary, so the config has to be generated.

## What Changes

- `scripts/dev/pyright-worktrees.py` generates a gitignored `pyrightconfig.json` from `git worktree list`.
- AGENTS.md says to run it after creating or removing a worktree.

## Capabilities

None: dev tooling, no spec changes (`skip_specs`).
