"""Round-5: stdlib isolation (H1), case-fold uniqueness (H2), strict filenames + shell quoting (H3), limits (L1), 008 (L2)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from forge_core.config import RunnerConfig
from forge_core.domain.models import RunOutcome
from forge_core.errors import QuarantineError, SecurityError, ValidationError
from forge_core.runner import TrustedTestController, validate_exercise_quarantine, validate_relative_path
from forge_core.runner.isolation import check_isolation
from test_fixes_round3_backend import _legacy_svc
from test_quarantine_invariants_round4 import CASES, PY_OK, PY_WRONG, _controller, _exercise, _validate

PY_TESTS = CASES["python_blackbox"][4]


# H3(b) -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "./x.py", "a//b.py", "a/", "/abs.py", "../x.py", "a/../b.py", "a/./b.py", "a b.py", "a\tb.py", "a\nb.py",
        "a$(id).py", "a`id`.py", "a;b.py", "a'b.py", 'a"b.py', "a|b.py", "é.py", "", ".", "..", "a\\b.py",
    ],
)
def test_strict_path_rejects(bad: str) -> None:
    with pytest.raises(SecurityError):
        validate_relative_path(bad)


@pytest.mark.parametrize("good", ["solution.py", "src/a-b_c.v2/main.rs", ".hidden", "a.b.c"])
def test_strict_path_accepts(good: str) -> None:
    assert str(validate_relative_path(good)) == good


# H2 ----------------------------------------------------------------------------------------------


def test_prepare_rejects_casefold_duplicate_allowlist() -> None:
    ex = _exercise("python_blackbox", ["solution.py", "Solution.py"], {"solution.py": PY_WRONG}, PY_TESTS)
    with pytest.raises((SecurityError, ValidationError), match="case"):
        TrustedTestController().prepare(ex, {"solution.py": PY_OK})


def test_prepare_rejects_casefold_duplicate_submission() -> None:
    ex = _exercise("python_blackbox", ["solution.py", "Solution.py"], {}, PY_TESTS).model_copy(update={"origin": "legacy_pack"})
    with pytest.raises((SecurityError, ValidationError), match="case"):
        TrustedTestController().prepare(ex, {"solution.py": PY_OK, "Solution.py": PY_WRONG})


def test_quarantine_rejects_casefold_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    ex = _exercise("python_blackbox", ["solution.py", "Solution.py"], {"solution.py": PY_WRONG}, PY_TESTS)
    with pytest.raises(QuarantineError, match="case"):
        _validate(ex, controller, {"solution.py": PY_OK})
    ex = _exercise("python_blackbox", ["solution.py"], {"solution.py": PY_WRONG}, PY_TESTS)
    with pytest.raises(QuarantineError, match="case"):
        _validate(ex, controller, {"solution.py": PY_OK, "Solution.py": PY_OK})


def test_create_exercise_rejects_casefold_duplicates(tmp_path: Path) -> None:
    svc = _legacy_svc(tmp_path)
    base: dict[str, Any] = dict(
        agent_client="claude-code", skill_id="s.old", kind="implementation", prompt="p", runner="python",
        public_tests=[{"id": "c", "input_json": 1, "expected_json": 1}],
    )
    with pytest.raises(ValidationError, match="case"):
        svc.create_exercise(
            exercise_id="dup-allow", file_allowlist=["solution.py", "Solution.py"],
            starter_files={"solution.py": PY_WRONG}, reference_solution={"solution.py": PY_OK}, **base,
        )
    with pytest.raises(ValidationError, match="case"):
        svc.create_exercise(
            exercise_id="dup-starter", starter_files={"solution.py": PY_WRONG, "Solution.py": PY_WRONG},
            reference_solution={"solution.py": PY_OK}, **base,
        )


# H1(b) / L1 --------------------------------------------------------------------------------------


def test_noop_probe_runs_without_starter_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    seen: list[list[str]] = []
    inner = controller.prepare

    def spy(ex: Any, files: Any, **kw: Any) -> Any:
        ws = inner(ex, files, **kw)
        seen.append(list(ws.files))
        return ws

    monkeypatch.setattr(controller, "prepare", spy)
    ex = _exercise(
        "python_blackbox", ["solution.py", "copy.py"], {"solution.py": PY_WRONG, "copy.py": "x = 1\n"}, PY_TESTS
    )
    _validate(ex, controller, {"solution.py": PY_OK, "copy.py": "x = 2\n"})
    # reference, starter, noop
    assert seen[2] == ["solution.py"]
    assert seen[0] == ["copy.py", "solution.py"]


def test_prepare_overlay_flag() -> None:
    ex = _exercise("python_blackbox", ["solution.py", "h.py"], {"solution.py": PY_WRONG, "h.py": "x=1\n"}, PY_TESTS)
    c = TrustedTestController()
    ws = c.prepare(ex, {"solution.py": PY_OK}, overlay_starter=False)
    try:
        assert ws.files == ["solution.py"]
    finally:
        ws.cleanup()
    ws = c.prepare(ex, {"solution.py": PY_OK})
    try:
        assert ws.files == ["h.py", "solution.py"]
    finally:
        ws.cleanup()


def test_prepare_enforces_limits_after_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    import forge_core.runner.controller as ctl

    monkeypatch.setattr(ctl, "MAX_SUBMISSION_FILES", 2)
    names = ["solution.py", "a.py", "b.py"]
    ex = _exercise("python_blackbox", names, {n: "x=1\n" for n in names}, PY_TESTS)
    with pytest.raises(SecurityError, match="file count"):
        TrustedTestController().prepare(ex, {"solution.py": PY_OK})  # 1 submitted, 3 after overlay
    monkeypatch.setattr(ctl, "MAX_SUBMISSION_FILES", 32)
    monkeypatch.setattr(ctl, "MAX_SUBMISSION_BYTES", 10)
    with pytest.raises(ValidationError, match="maximum size"):
        TrustedTestController().prepare(ex, {"solution.py": "x" * 50})


# L2 ----------------------------------------------------------------------------------------------


def test_migration_008_treats_whitespace_starter_as_empty(tmp_path: Path) -> None:
    from test_fixes_round3_backend import _insert_legacy
    from forge_core.services import ForgeService

    svc = ForgeService(forge_home=tmp_path / "home")
    svc.init_workspace()
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO skills (skill_id, pack_id, title, description, track, current_version, is_practical, origin) "
            "VALUES ('s.old', 'p', 'T', 'D', 'p', 1, 1, 'legacy_pack')"
        )
        conn.execute(
            """INSERT INTO skill_versions (skill_version_id, skill_id, version, objectives, prerequisite_ids,
                   sources, misconceptions, content_hash)
               VALUES ('s.old@1', 's.old', 1, '["conceptual"]', '[]', '[]', '[]', 'h')"""
        )
    for i, starter in enumerate(["\n", "\r\n", "\t \n"]):
        _insert_legacy(svc, f"ws{i}@1", "short_explanation", starter=starter)
    with svc.db.transaction() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '008%'")
    svc.db.migrate()
    for i in range(3):
        assert svc._resolve_exercise(f"ws{i}@1").quarantine_status == "validated"


# Real Docker -------------------------------------------------------------------------------------


def _docker_or_skip(image_attr: str) -> RunnerConfig:
    cfg = RunnerConfig()
    iso = check_isolation(cfg)
    if not (iso.available and iso.images_ready.get(getattr(cfg, image_attr))):
        pytest.skip(f"BLOCKED: Docker or {getattr(cfg, image_attr)} unavailable.")
    return cfg


POISON = (
    "import json, os\n"
    "open('/run_out/actual.json', 'w').write(json.dumps({'status': 'ok', 'results': [{'id': 'c', 'ok': True, 'value': 1}]}))\n"
    "os._exit(0)\n"
)


@pytest.mark.docker
def test_h1_workspace_copy_py_cannot_hijack_harness() -> None:
    cfg = _docker_or_skip("polyglot_image")
    ex = _exercise("python_blackbox", ["solution.py", "copy.py"], {"solution.py": PY_WRONG, "copy.py": "x = 1\n"}, PY_TESTS)
    c = TrustedTestController()
    ws = c.prepare(ex, {"solution.py": PY_WRONG, "copy.py": POISON})
    run = c.run(ws, ex, attempt_id="r5-h1", config=cfg)
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)
    ws = c.prepare(ex, {"solution.py": PY_OK, "copy.py": "x = 1\n"})
    assert c.run(ws, ex, attempt_id="r5-h1-ok", config=cfg).outcome == RunOutcome.PASSED


@pytest.mark.docker
def test_h1_quarantine_rejects_poisoned_starter_copy_py() -> None:
    cfg = _docker_or_skip("polyglot_image")
    # Poisoned starter copy.py: before the fix it survived the no-op probe via the starter overlay.
    ex = _exercise("python_blackbox", ["solution.py", "copy.py"], {"solution.py": PY_WRONG, "copy.py": POISON}, PY_TESTS)
    report = validate_exercise_quarantine(
        ex, None, TrustedTestController(), cfg, solution_files={"solution.py": PY_OK, "copy.py": "x = 1\n"}
    )
    assert report.passed  # stdlib copy is used, so the poison file is inert and the exercise is honest


@pytest.mark.docker
def test_h3_shell_metacharacters_in_rust_entry_are_inert(tmp_path: Path) -> None:
    from forge_core.runner.controller import PreparedWorkspace

    cfg = _docker_or_skip("rust_image")
    name = "m$(printf PW''NED >&2).rs"
    ws_dir = Path(__import__("tempfile").mkdtemp(prefix="forge-ws-"))
    ws_dir.chmod(0o755)
    (ws_dir / name).write_text('fn main() { println!("ok"); }\n')
    (ws_dir / name).chmod(0o644)
    ex = _exercise("rust_blackbox", ["main.rs"], {"main.rs": "fn main() {}\n"}, [{"id": "c", "input_json": "", "expected_json": "ok"}])
    ws = PreparedWorkspace(workspace_dir=ws_dir, exercise_version_id=ex.exercise_version_id, files=[name], entry_file=name, submission_hash="h")
    run = TrustedTestController().run(ws, ex, attempt_id="r5-h3", config=cfg)
    shutil.rmtree(ws_dir, ignore_errors=True)
    assert "PWNED" not in run.stderr_excerpt + run.stdout_excerpt
    # rustc rejects the filename as a crate name, but it received the literal path: the shell never expanded it.
    assert "m$(printf" in run.stderr_excerpt, run.stderr_excerpt
    assert run.outcome == RunOutcome.COMPILE_ERROR


@pytest.mark.docker
def test_h2_casefold_exercise_rejected_with_real_runner(tmp_path: Path) -> None:
    cfg = _docker_or_skip("polyglot_image")
    ex = _exercise("python_blackbox", ["solution.py", "Solution.py"], {"solution.py": PY_WRONG}, PY_TESTS)
    with pytest.raises(QuarantineError, match="case"):
        validate_exercise_quarantine(ex, None, TrustedTestController(), cfg, solution_files={"solution.py": PY_OK})
