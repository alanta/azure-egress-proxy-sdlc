#!/usr/bin/env python3
"""Fail when a file under a directory holds the value of a named environment variable.

Usage: check-no-secrets.py <dir> <VARIABLE>...

Run before publishing <dir>: every regular file under it is searched, as bytes, for the
value of each named variable. Links are not followed, so a link to a file elsewhere is
neither searched nor a hit. Each hit is printed as the file's path relative to <dir> and
the variable's name, never the value.

Exits 1 on a hit, and when a named variable is unset or empty: that token was not
searched for, which is unknown, not absent. A file that can't be read fails the same way.
A missing <dir> has nothing to search and passes when every variable is set.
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
        value = os.environ.get(name, "")
        if value:
            values[name] = value.encode()
        else:
            print(f"{name}: unset or empty, not searched")
            failed = True

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            rel = path.relative_to(root).as_posix()
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    continue  # a link or a special file: not followed
                # Whole files, not chunks: run directories are small, and a whole read
                # can't miss a value that spans a chunk boundary.
                content = path.read_bytes()
            except OSError as error:
                print(f"{rel}: could not be read ({error.strerror}), not searched")
                failed = True
                continue
            for name, value in values.items():
                if value in content:
                    print(f"{rel}: holds the value of {name}")
                    failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: check-no-secrets.py <dir> <VARIABLE>...", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
