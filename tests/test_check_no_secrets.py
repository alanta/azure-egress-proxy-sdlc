"""The search for token values before a run directory is published."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "ci" / "check-no-secrets.py"
FAKE = "fake-token-0123456789abcdef"
skip_as_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")


def _run(root: Path, env: dict[str, str], *names: str) -> tuple[int, str]:
    base = {k: v for k, v in os.environ.items() if k not in ("TOKEN_A", "TOKEN_B")}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(root), *names],
        env=base | env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def test_value_in_nested_file_is_named_without_the_value(tmp_path):
    (tmp_path / "run" / "logs").mkdir(parents=True)
    (tmp_path / "run" / "logs" / "agent.jsonl").write_text(f'{{"auth": "{FAKE}"}}\n')
    (tmp_path / "run" / "record.json").write_text("{}")

    code, out = _run(tmp_path / "run", {"TOKEN_A": FAKE, "TOKEN_B": "other"}, "TOKEN_A", "TOKEN_B")

    assert code == 1
    assert "logs/agent.jsonl: holds the value of TOKEN_A" in out
    assert FAKE not in out
    assert "record.json" not in out and "TOKEN_B" not in out


def test_value_in_binary_file_is_found(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\x00\xff\x89PNG" + FAKE.encode() + b"\x00\xfe")

    code, out = _run(tmp_path, {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "blob.bin: holds the value of TOKEN_A" in out


def test_value_set_with_trailing_newline_is_found(tmp_path):
    (tmp_path / "log.txt").write_text(f"token={FAKE}\n")

    code, out = _run(tmp_path, {"TOKEN_A": FAKE + "\n"}, "TOKEN_A")

    assert code == 1
    assert "log.txt: holds the value of TOKEN_A" in out


def test_link_to_file_outside_fails_as_not_searched(tmp_path):
    (tmp_path / "outside.txt").write_text(FAKE)
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "link.txt").symlink_to(tmp_path / "outside.txt")

    code, out = _run(tmp_path / "run", {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "link.txt: a link or special file, not searched" in out
    assert FAKE not in out


def test_link_to_directory_fails_as_not_searched(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "logs").symlink_to(tmp_path / "elsewhere")

    code, out = _run(tmp_path / "run", {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "logs: a link or special file, not searched" in out


def test_link_inside_to_file_holding_the_value_names_both(tmp_path):
    (tmp_path / "secret.txt").write_text(FAKE)
    (tmp_path / "link.txt").symlink_to(tmp_path / "secret.txt")

    code, out = _run(tmp_path, {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "link.txt: a link or special file, not searched" in out
    assert "secret.txt: holds the value of TOKEN_A" in out


@skip_as_root
def test_unreadable_file_fails_as_not_searched(tmp_path):
    (tmp_path / "locked.txt").write_text("x")
    (tmp_path / "locked.txt").chmod(0)

    code, out = _run(tmp_path, {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "locked.txt: could not be read" in out and "not searched" in out


@skip_as_root
def test_unreadable_subdirectory_fails_as_not_searched(tmp_path):
    (tmp_path / "sub" / "locked").mkdir(parents=True)
    (tmp_path / "sub" / "locked").chmod(0)
    try:
        code, out = _run(tmp_path, {"TOKEN_A": FAKE}, "TOKEN_A")
    finally:
        (tmp_path / "sub" / "locked").chmod(0o700)

    assert code == 1
    assert "sub/locked: could not be read" in out and "not searched" in out


def test_dir_that_is_a_file_fails_as_not_searched(tmp_path):
    (tmp_path / "runs").write_text("not a directory")

    code, out = _run(tmp_path / "runs", {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 1
    assert "not a directory, not searched" in out


def test_unset_variable_fails_as_not_searched(tmp_path):
    code, out = _run(tmp_path, {"TOKEN_A": FAKE}, "TOKEN_A", "TOKEN_B")

    assert code == 1
    assert "TOKEN_B: unset or empty, not searched" in out


def test_empty_variable_fails_as_not_searched(tmp_path):
    code, out = _run(tmp_path, {"TOKEN_A": ""}, "TOKEN_A")

    assert code == 1
    assert "TOKEN_A: unset or empty, not searched" in out


def test_clean_directory_passes(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "log.txt").write_text("nothing to see here\n")

    code, out = _run(tmp_path, {"TOKEN_A": FAKE, "TOKEN_B": "fake-other"}, "TOKEN_A", "TOKEN_B")

    assert code == 0, out
    assert out == ""


def test_missing_directory_passes(tmp_path):
    code, out = _run(tmp_path / "runs", {"TOKEN_A": FAKE}, "TOKEN_A")

    assert code == 0, out
    assert out == ""
