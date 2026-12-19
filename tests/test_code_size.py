"""The code-size check: new exceeders fail, listed ones may only shrink."""

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "check_code_size", Path(__file__).parents[1] / "scripts" / "ci" / "check-code-size.py"
)
assert _SPEC and _SPEC.loader
size = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(size)


def _func(name: str, lines: int) -> str:
    return f"def {name}():\n" + "    pass\n" * (lines - 1)


def _repo(tmp_path: Path, source: str, baseline: dict[str, int]) -> Path:
    (tmp_path / "src" / "sdlc").mkdir(parents=True)
    (tmp_path / "src" / "sdlc" / "mod.py").write_text(source)
    (tmp_path / "scripts" / "ci").mkdir(parents=True)
    entries = {k: {"size": v, "why": "reads as one sequence"} for k, v in baseline.items()}
    (tmp_path / size.BASELINE).write_text(json.dumps(entries))
    return tmp_path


def _run(root: Path, capsys) -> tuple[int, str]:
    code = size.main(root)
    return code, capsys.readouterr().out


def test_within_budget_passes(tmp_path, capsys):
    root = _repo(tmp_path, _func("small", 60), {})
    assert _run(root, capsys)[0] == 0


def test_new_function_over_budget_fails(tmp_path, capsys):
    root = _repo(tmp_path, _func("big", 61), {})
    code, out = _run(root, capsys)
    assert code == 1
    assert "src/sdlc/mod.py::big: 61 lines" in out and "with a why" in out


def test_new_module_over_budget_fails(tmp_path, capsys):
    root = _repo(tmp_path, "x = 1\n" * 601, {})
    code, out = _run(root, capsys)
    assert code == 1
    assert "src/sdlc/mod.py: 601 lines" in out


def test_method_is_named_by_class(tmp_path, capsys):
    root = _repo(
        tmp_path,
        "class A:\n" + "".join("    " + line + "\n" for line in _func("m", 61).splitlines()),
        {},
    )
    assert "mod.py::A.m:" in _run(root, capsys)[1]


def test_baseline_item_may_shrink_but_not_grow(tmp_path, capsys):
    key = "src/sdlc/mod.py::big"
    assert _run(_repo(tmp_path / "a", _func("big", 70), {key: 70}), capsys)[0] == 0
    assert _run(_repo(tmp_path / "b", _func("big", 65), {key: 70}), capsys)[0] == 0
    code, out = _run(_repo(tmp_path / "c", _func("big", 71), {key: 70}), capsys)
    assert code == 1
    assert "grew from 70 to 71" in out


def test_stale_baseline_entry_fails(tmp_path, capsys):
    root = _repo(tmp_path, _func("small", 10), {"src/sdlc/mod.py::small": 70})
    code, out = _run(root, capsys)
    assert code == 1
    assert "gone or within budget" in out and "remove it" in out


def test_repository_baseline_matches_source(capsys):
    assert _run(size.ROOT, capsys)[0] == 0


def test_nested_def_counts_for_outer_and_itself(tmp_path, capsys):
    inner = "    def inner():\n" + "        pass\n" * 60
    root = _repo(tmp_path, "def outer():\n" + inner, {})
    out = _run(root, capsys)[1]
    assert "mod.py::outer:" in out and "mod.py::outer.inner:" in out


def test_decorator_counts_toward_size(tmp_path, capsys):
    root = _repo(tmp_path, "@deco\n" + _func("f", 60), {})
    assert "mod.py::f: 61 lines" in _run(root, capsys)[1]


def test_baseline_entry_without_why_fails(tmp_path, capsys):
    root = _repo(tmp_path, _func("big", 70), {"src/sdlc/mod.py::big": 70})
    path = root / size.BASELINE
    for bad in ({"size": 70}, {"size": 70, "why": "  "}):
        path.write_text(json.dumps({"src/sdlc/mod.py::big": bad}))
        code, out = _run(root, capsys)
        assert code == 1 and "needs a non-empty why" in out


def test_new_exceeder_passes_once_listed_with_why(tmp_path, capsys):
    assert _run(_repo(tmp_path, _func("big", 70), {"src/sdlc/mod.py::big": 70}), capsys)[0] == 0
