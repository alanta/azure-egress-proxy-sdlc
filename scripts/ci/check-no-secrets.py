#!/usr/bin/env python3
"""Fail when a file under a directory holds the value of a named environment variable.

Usage: check-no-secrets.py <dir> <VARIABLE>...

Run before publishing <dir>: every regular file under it is searched, as bytes, for the
value of each named variable, stripped of surrounding whitespace. Each hit is printed as
the file's path relative to <dir> and the variable's name, never the value.

Exits 1 on a hit, and on anything that leaves a token unsearched, since that is unknown,
not absent: a named variable that is unset or empty, a file or directory that can't be
read, and a link or other entry that isn't a regular file or directory. Links fail rather
than being skipped because the upload may follow them, and nothing a run writes is a
link. A <dir> that exists but isn't a directory fails too. A missing <dir> has nothing to
search and passes when every variable is set.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path


def main(root: Path, names: list[str]) -> int:
    failed = False
    values: dict[str, bytes] = {}
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            values[name] = value.encode()
        else:
            print(f"{name}: unset or empty, not searched")
            failed = True

    if not os.path.lexists(root):
        return 1 if failed else 0
    if root.is_symlink() or not root.is_dir():
        print(f"{root}: not a directory, not searched")
        return 1

    unwalked: list[OSError] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=unwalked.append):
        here = Path(dirpath)
        # os.walk lists a link to a directory among the directories, and doesn't enter it.
        dir_links = [d for d in dirnames if (here / d).is_symlink()]
        dirnames[:] = sorted(set(dirnames) - set(dir_links))
        for name in sorted(filenames + dir_links):
            path = here / name
            rel = path.relative_to(root).as_posix()
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    print(f"{rel}: a link or special file, not searched")
                    failed = True
                    continue
                # Whole files, not chunks: run directories are small, and a whole read
                # can't miss a value that spans a chunk boundary.
                content = path.read_bytes()
            except OSError as error:
                print(f"{rel}: could not be read ({error.strerror}), not searched")
                failed = True
                continue
            for var, value in values.items():
                if value in content:
                    print(f"{rel}: holds the value of {var}")
                    failed = True

    for error in unwalked:
        rel = Path(str(error.filename)).relative_to(root).as_posix()
        print(f"{rel}: could not be read ({error.strerror}), not searched")
        failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: check-no-secrets.py <dir> <VARIABLE>...", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
