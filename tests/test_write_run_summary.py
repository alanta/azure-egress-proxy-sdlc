"""What a run shows on its page on GitHub: its reports, and its agent logs as inert text."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "ci" / "write-run-summary.py"
MIB = 1024 * 1024
LOG_CUT = "The start of this log was cut"
REPORT_CUT = "the rest of this report didn't fit"


@pytest.fixture
def run(tmp_path) -> Path:
    path = tmp_path / "runs" / "owner" / "repo" / "33eb4ad" / "20261222T114941Z"
    (path / "logs").mkdir(parents=True)
    return path


def _page(tmp_path: Path) -> str:
    """The page the script writes for `runs/`. It never prints, and stays under the limit."""
    summary = tmp_path / "summary.md"
    summary.touch()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(tmp_path / "runs")],
        env=os.environ | {"GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    page = summary.read_bytes()
    assert len(page) < MIB
    return page.decode()


def _blocks(page: str) -> tuple[list[str], str]:
    """The text in each code fence, and the page without them, read as GitHub's parser does:
    it counts a fence's length up to 255 only."""
    blocks: list[str] = []
    outside: list[str] = []
    fence, inside = 0, []
    for line in page.split("\n"):
        ticks = re.fullmatch(r" {0,3}(`{3,})(.*)", line)
        if fence and ticks and min(len(ticks[1]), 255) >= fence and not ticks[2].strip():
            blocks.append("\n".join(inside))
            fence, inside = 0, []
        elif fence:
            inside.append(line)
        elif ticks:
            fence = min(len(ticks[1]), 255)
        else:
            outside.append(line)
    assert not fence, "a code fence is left open"
    text = "\n".join(outside)
    assert text.count("<details>") == text.count("</details>")
    return blocks, text


def test_followed_run_shows_the_last_report_then_earlier_passes_and_logs_folded(run, tmp_path):
    for n in (1, 2, 3):
        (run / f"prepare.pass-{n}.md").write_text(f"# Prepare, pass {n}\n")
    (run / "prepare.md").write_text("# Prepare, pass 3\n")
    (run / "logs" / "go-apply.log").write_text("result: error\n")

    page = _page(tmp_path)

    assert page.startswith(
        "# Prepare, pass 3\n\n<details>\n<summary>Report of pass 1</summary>\n\n"
    )
    assert page.count("# Prepare, pass 3") == 1
    assert re.findall("<summary>(.*)</summary>", page) == [
        "Report of pass 1",
        "Report of pass 2",
        "Agent log <code>go-apply.log</code>",
    ]
    assert _blocks(page)[0] == ["result: error"]


def test_failed_prepare_shows_the_highest_pass_as_the_last_report(run, tmp_path):
    for n in range(1, 12):
        (run / f"prepare.pass-{n}.md").write_text(f"# Prepare, pass {n}\n")

    page = _page(tmp_path)

    assert re.findall("# Prepare, pass (.*)", page) == ["11", *map(str, range(1, 11))]
    assert page.startswith("# Prepare, pass 11\n")


def test_run_without_a_run_directory_shows_nothing(tmp_path):
    assert _page(tmp_path) == ""


def test_run_directory_with_only_the_progress_log_shows_nothing(run, tmp_path):
    (run / "logs").rmdir()
    (run / "progress.log").write_text("11:49:41Z scanning\n")

    assert _page(tmp_path) == ""


def test_log_cannot_end_its_block(run, tmp_path):
    hostile = "```\n" + "`" * 30 + "\n</details>\n<h1>x</h1>\n[link](https://example.com)\n~~~\n# x"
    (run / "logs" / "a-apply.log").write_text(hostile)

    blocks, outside = _blocks(_page(tmp_path))

    assert blocks == [hostile]
    assert "x" not in outside.replace("text", "")


def test_run_of_backticks_beyond_what_the_parser_counts_cannot_end_the_block(run, tmp_path):
    (run / "logs" / "a-apply.log").write_text("before\n" + "`" * 700 + "\n<h1>after</h1>")

    blocks, outside = _blocks(_page(tmp_path))

    assert blocks[0].count("`") == 700
    assert blocks[0].endswith("<h1>after</h1>")
    assert "after" not in outside


def test_workflow_command_in_a_log_is_on_the_page_and_not_in_the_jobs_log(run, tmp_path):
    (run / "logs" / "a-apply.log").write_text("::add-mask::x\n")

    assert _blocks(_page(tmp_path))[0] == ["::add-mask::x"]  # _page checks nothing was printed


def test_invalid_utf8_and_control_characters_in_a_log_are_replaced(run, tmp_path):
    (run / "logs" / "a-apply.log").write_bytes(b"a\xff\x00\x1b[31m\tb\r```\r\nc")

    assert _blocks(_page(tmp_path))[0] == ["a\ufffd\ufffd\ufffd[31m\tb\n```\nc"]


def test_log_name_is_text_in_the_folds_title(run, tmp_path):
    name = os.fsencode(run / "logs") + b"/<b>&\n\n# x\xff.log"
    with open(name, "w") as log:
        log.write("text")

    page = _page(tmp_path)

    assert (
        "<summary>Agent log <code>&lt;b&gt;&amp;\ufffd\ufffd# x\ufffd.log</code></summary>" in page
    )


def test_long_log_keeps_its_end_and_says_its_start_was_cut(run, tmp_path):
    (run / "prepare.md").write_text("# Prepare\n")
    (run / "logs" / "a-apply.log").write_text("first\n" + "é€😀\n" * 200_000 + "why it failed\n")

    page = _page(tmp_path)

    blocks, outside = _blocks(page)
    assert LOG_CUT in outside
    assert blocks[0].endswith("😀\nwhy it failed")
    assert "first" not in blocks[0]
    assert "\ufffd" not in page
    assert len(page.encode()) > 990_000


def test_many_logs_and_long_reports_each_keep_a_part(run, tmp_path):
    for n in range(1, 12):
        (run / f"prepare.pass-{n}.md").write_text(f"# Pass {n}\n" + "- a line of it\n" * 20_000)
    for n in range(60):
        (run / "logs" / f"u{n}-apply.log").write_text("`" * 300_000 + f"\nend of {n}\n")
    (run / "logs" / "short-apply.log").write_text("short\n")

    blocks, outside = _blocks(_page(tmp_path))

    assert len(re.findall("^# Pass", outside, re.M)) == 11
    assert outside.count(REPORT_CUT) == 11
    assert outside.count(LOG_CUT) == 60
    assert "short" in blocks
    assert sorted(b.rpartition("\n")[2] for b in blocks if b != "short") == sorted(
        f"end of {n}" for n in range(60)
    )


@pytest.mark.parametrize("line", ["a line in the fence\n", "</details> in the fence\n"])
def test_cut_report_leaves_no_fence_or_fold_open(run, tmp_path, line):
    opened = "# Pass 1\n<details>\n<summary>x</summary>\n\n~~~\nclosed\n~~~\n\n````\n```\n"
    (run / "prepare.pass-1.md").write_text(opened + line * 100_000)
    (run / "prepare.pass-2.md").write_text("# Pass 2\n")

    page = _page(tmp_path)

    assert page.endswith(
        f"\n{line}````\n\n</details>\n\n> **Cut here:** {REPORT_CUT}. "
        "The run's artifact has all of it.\n\n</details>\n\n"
    )
