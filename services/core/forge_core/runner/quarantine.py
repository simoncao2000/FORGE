"""Lab quarantine validator rejecting defective, untrusted, or path-unsafe exercises (SPEC Section 5.2, A19)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, Field

from forge_core.config import RunnerConfig
from forge_core.domain.models import ContentOrigin, ExerciseVersion, RunOutcome, VerificationKind
from forge_core.errors import QuarantineError, SecurityError, ValidationError
from forge_core.runner.controller import (
    TRUSTED_TEMPLATES,
    TrustedTestController,
    load_blackbox_cases,
    resolve_trusted_template,
    validate_relative_path,
)
from forge_core.runner.postgres_runner import load_rls_spec


class QuarantineReport(BaseModel):
    """Structured result of lab quarantine validation."""

    exercise_version_id: str
    passed: bool
    template: str
    solution_run_outcome: RunOutcome | None = None
    negative_run_outcome: RunOutcome | None = None
    checks: list[str] = Field(default_factory=list)


def _cleanup_workspace(ws: object) -> None:
    cleanup = getattr(ws, "cleanup", None)
    if callable(cleanup):
        cleanup()


def _resolve_pack_target(pack_dir: Path, rel_path: str, label: str) -> Path:
    try:
        posix = validate_relative_path(rel_path)
    except SecurityError as exc:
        raise QuarantineError(
            f"Quarantine rejected unsafe {label} path {rel_path!r}: {exc}",
            details={"field": label, "path": rel_path},
        ) from exc

    cur = pack_dir
    for part in posix.parts:
        cur = cur / part
        if cur.is_symlink():
            raise QuarantineError(
                f"Quarantine rejected symlink in {label}: {rel_path!r}",
                details={"field": label, "path": rel_path},
            )
    target = (pack_dir / posix).resolve()
    if not target.is_relative_to(pack_dir.resolve()):
        raise QuarantineError(
            f"Quarantine rejected path escaping pack_dir in {label}: {rel_path!r}",
            details={"field": label, "path": rel_path},
        )
    if not target.exists():
        raise QuarantineError(
            f"Quarantine rejected missing {label}: {rel_path!r}",
            details={"field": label, "path": rel_path},
        )
    return target


def _load_solution_files(
    exercise: ExerciseVersion,
    pack_dir: Path,
    ref_path: str,
    label: str,
) -> dict[str, str]:
    target = _resolve_pack_target(pack_dir, ref_path, label)
    if target.is_file():
        return {exercise.file_allowlist[0]: target.read_text(encoding="utf-8")}
    if target.is_dir():
        files: dict[str, str] = {}
        for rel in exercise.file_allowlist:
            candidate = target / rel
            if candidate.is_symlink() or not candidate.resolve().is_relative_to(target.resolve()):
                raise QuarantineError(
                    f"Quarantine rejected symlink/escape inside {label} directory: {rel!r}",
                    details={"field": label, "path": rel},
                )
            if candidate.is_file():
                files[rel] = candidate.read_text(encoding="utf-8")
        if not files:
            raise QuarantineError(
                f"Quarantine found no allowlisted files inside {label} directory: {ref_path!r}",
                details={"field": label, "path": ref_path},
            )
        return files
    raise QuarantineError(f"Quarantine rejected non-file/non-dir {label}: {ref_path!r}")


def validate_exercise_quarantine(
    exercise: ExerciseVersion,
    pack_dir: Path | None,
    controller: TrustedTestController,
    config: RunnerConfig | None = None,
    *,
    solution_files: Mapping[str, str] | None = None,
    negative_solution_files: Mapping[str, str] | None = None,
) -> QuarantineReport:
    """Validate schema, paths, trusted templates, reference pass, and negative failure (A19)."""
    cfg = config or RunnerConfig()
    checks: list[str] = []

    if exercise.entry_command_template is not None and exercise.entry_command_template not in TRUSTED_TEMPLATES:
        raise QuarantineError(
            f"Quarantine rejected untrusted entry_command_template {exercise.entry_command_template!r}.",
            details={"exercise_version_id": exercise.exercise_version_id},
        )
    try:
        template = resolve_trusted_template(exercise)
    except SecurityError as exc:
        raise QuarantineError(
            str(exc),
            details={"exercise_version_id": exercise.exercise_version_id},
        ) from exc
    checks.append(f"trusted_template:{template}")

    if (
        exercise.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
        and not (exercise.simulation_label and exercise.simulation_label.strip())
    ):
        raise QuarantineError(
            f"Simulated exercise '{exercise.exercise_version_id}' requires non-empty simulation_label."
        )

    validated_allowlist: list[str] = []
    for rel in exercise.file_allowlist:
        try:
            validated_allowlist.append(str(validate_relative_path(rel)))
        except SecurityError as exc:
            raise QuarantineError(
                f"Quarantine rejected unsafe file_allowlist entry {rel!r}: {exc}",
                details={"exercise_version_id": exercise.exercise_version_id},
            ) from exc
    if template != "manual" and not validated_allowlist:
        raise QuarantineError(
            f"Executable exercise '{exercise.exercise_version_id}' requires non-empty file_allowlist."
        )
    allowed_set = set(validated_allowlist)
    for rel in exercise.starter_files:
        try:
            norm = str(validate_relative_path(rel))
        except SecurityError as exc:
            raise QuarantineError(
                f"Quarantine rejected unsafe starter_files path {rel!r}: {exc}",
                details={"exercise_version_id": exercise.exercise_version_id},
            ) from exc
        if allowed_set and norm not in allowed_set:
            raise QuarantineError(
                f"Quarantine rejected starter file {norm!r} outside file_allowlist.",
                details={"exercise_version_id": exercise.exercise_version_id},
            )
    checks.append("allowlist_paths_safe")

    for test_entry in [*exercise.public_tests, *exercise.protected_tests]:
        if isinstance(test_entry, str):
            if pack_dir is None:
                raise QuarantineError(
                    f"Quarantine rejected external test file path {test_entry!r}; inline test cases are required.",
                    details={"exercise_version_id": exercise.exercise_version_id},
                )
            _resolve_pack_target(pack_dir, test_entry, "test_manifest")

    if template == "manual":
        return QuarantineReport(
            exercise_version_id=exercise.exercise_version_id,
            passed=True,
            template=template,
            checks=checks,
        )

    try:
        if template == "postgres_rls":
            load_rls_spec(exercise, pack_dir)
        else:
            load_blackbox_cases(exercise, pack_dir=pack_dir, template=template)
    except (SecurityError, ValidationError) as exc:
        raise QuarantineError(
            f"Quarantine rejected invalid test manifest for '{exercise.exercise_version_id}': {exc}",
            details={"exercise_version_id": exercise.exercise_version_id},
        ) from exc
    checks.append("test_manifest_valid")

    resolved_solution: dict[str, str] | None = None
    if solution_files is not None:
        resolved_solution = dict(solution_files)
    elif exercise.reference_solution is not None:
        resolved_solution = dict(exercise.reference_solution)
    elif exercise.solution_ref:
        if pack_dir is None:
            raise QuarantineError(
                f"Quarantine rejected solution_ref {exercise.solution_ref!r} without pack_dir."
            )
        resolved_solution = _load_solution_files(exercise, pack_dir, exercise.solution_ref, "solution_ref")
    if not resolved_solution:
        raise QuarantineError(
            f"Quarantine rejected executable exercise '{exercise.exercise_version_id}' without reference_solution or solution_ref."
        )

    try:
        ws_sol = controller.prepare(exercise, resolved_solution)
    except (SecurityError, ValidationError) as exc:
        raise QuarantineError(
            f"Quarantine rejected solution workspace for '{exercise.exercise_version_id}': {exc}",
            details={"exercise_version_id": exercise.exercise_version_id},
        ) from exc

    try:
        sol_run = controller.run(
            ws_sol,
            exercise,
            attempt_id=f"quarantine-sol-{exercise.exercise_id}",
            config=cfg,
            pack_dir=pack_dir,
        )
        if sol_run.outcome != RunOutcome.PASSED:
            raise QuarantineError(
                f"Quarantine rejected '{exercise.exercise_version_id}': reference solution did not pass "
                f"(outcome={sol_run.outcome.value}, reason={sol_run.exit_reason}).",
                details={"exercise_version_id": exercise.exercise_version_id, "outcome": sol_run.outcome.value},
            )
        checks.append("reference_solution_passed")
        sol_entry = getattr(ws_sol, "entry_file", None)
    finally:
        _cleanup_workspace(ws_sol)

    # Negative cases: an explicit negative solution is an extra check, never a substitute for the starter check.
    negative_cases: list[tuple[str, dict[str, str]]] = []
    neg_ref = getattr(exercise, "negative_solution_ref", None)
    if negative_solution_files is not None:
        negative_cases.append(("negative_solution", dict(negative_solution_files)))
    elif neg_ref is not None and pack_dir is not None:
        negative_cases.append(
            ("negative_solution", _load_solution_files(exercise, pack_dir, neg_ref, "negative_solution_ref"))
        )
    if exercise.origin == ContentOrigin.AGENT:
        # Agent-authored suites must prove they can fail: the unsolved starter is a mandatory negative case.
        if not exercise.starter_files:
            raise QuarantineError(
                f"Quarantine rejected '{exercise.exercise_version_id}': executable agent exercises require "
                "starter_files so the suite is shown to fail an unsolved attempt (negative_solution is extra, not a substitute).",
                details={"exercise_version_id": exercise.exercise_version_id},
            )
        if dict(exercise.starter_files) == dict(resolved_solution):
            raise QuarantineError(
                f"Quarantine rejected '{exercise.exercise_version_id}': starter files equal the reference solution.",
                details={"exercise_version_id": exercise.exercise_version_id},
            )
        negative_cases.append(("starter", dict(exercise.starter_files)))

    neg_outcome: RunOutcome | None = None
    for label, resolved_negative in negative_cases:
        try:
            ws_neg = controller.prepare(exercise, resolved_negative)
        except (SecurityError, ValidationError) as exc:
            raise QuarantineError(
                f"Quarantine rejected {label} workspace: {exc}",
                details={"exercise_version_id": exercise.exercise_version_id},
            ) from exc

        try:
            neg_entry = getattr(ws_neg, "entry_file", None)
            if sol_entry is not None and neg_entry is not None and neg_entry != sol_entry:
                raise QuarantineError(
                    f"Quarantine rejected '{exercise.exercise_version_id}': the {label} case runs entry file "
                    f"{neg_entry!r} but the reference runs {sol_entry!r}.",
                    details={"exercise_version_id": exercise.exercise_version_id},
                )
            neg_run = controller.run(
                ws_neg,
                exercise,
                attempt_id=f"quarantine-neg-{label}-{exercise.exercise_id}",
                config=cfg,
                pack_dir=pack_dir,
            )
        finally:
            _cleanup_workspace(ws_neg)
        neg_outcome = neg_run.outcome
        if neg_run.outcome not in (
            RunOutcome.FAILED_ASSERTIONS,
            RunOutcome.COMPILE_ERROR,
            RunOutcome.RUNTIME_ERROR,
        ):
            raise QuarantineError(
                f"Quarantine rejected '{exercise.exercise_version_id}': the {label} case (negative_solution_ref, "
                f"negative_solution, or unsolved starter) must fail assertions, compile, or runtime, got '{neg_run.outcome.value}'.",
                details={"exercise_version_id": exercise.exercise_version_id, "outcome": neg_run.outcome.value},
            )
    if negative_cases:
        checks.append("negative_solution_rejected")

    return QuarantineReport(
        exercise_version_id=exercise.exercise_version_id,
        passed=True,
        template=template,
        solution_run_outcome=sol_run.outcome,
        negative_run_outcome=neg_outcome,
        checks=checks,
    )
