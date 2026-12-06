"""Lab quarantine validator rejecting defective, untrusted, or path-unsafe exercises (SPEC Section 5.2, A19)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, Field

from forge_core.config import RunnerConfig
from forge_core.domain.models import ContentOrigin, ExerciseVersion, Run, RunOutcome, VerificationKind
from forge_core.errors import QuarantineError, SecurityError, ValidationError
from forge_core.runner.controller import (
    TRUSTED_TEMPLATES,
    TrustedTestController,
    load_blackbox_cases,
    reject_casefold_duplicates,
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


_PYTHON_NOOP = "def solve(_x):\n    return None\n"
_NOOP_ENTRY: dict[str, str] = {
    "python_blackbox": _PYTHON_NOOP,
    "aws_sim": _PYTHON_NOOP,
    "pdfium_sim": _PYTHON_NOOP,
    "pdfium_real": _PYTHON_NOOP,
    "ts_blackbox": "export function solve(_x: unknown) { return null; }\n",
    "postgres_rls": "-- noop\nSELECT 1;\n",
    # Verified on the real rust runner: an empty main reports FAILED_ASSERTIONS.
    "rust_blackbox": "fn main() {}",
}


def normalize_text(text: str) -> str:
    """Normalize line endings and trailing whitespace so cosmetic edits do not count as changes."""
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).rstrip("\n")


def _reject(exercise: ExerciseVersion, message: str, **details: str) -> QuarantineError:
    return QuarantineError(
        f"Quarantine rejected '{exercise.exercise_version_id}': {message}",
        details={"exercise_version_id": exercise.exercise_version_id, **details},
    )


def _check_agent_shape(
    exercise: ExerciseVersion, reference: Mapping[str, str], starter: Mapping[str, str], allowlist: list[str]
) -> None:
    """Shape invariants for agent-authored executable exercises, checked before any run (normalized keys)."""
    if not allowlist:
        raise _reject(exercise, "file_allowlist is empty.")
    entry = allowlist[0]
    if not starter:
        raise _reject(exercise, "executable agent exercises require starter_files.")
    if entry not in starter:
        raise _reject(exercise, f"starter_files must include the entry file {entry!r}.")
    if entry not in reference:
        raise _reject(exercise, f"the reference solution must include the entry file {entry!r}.")
    blank = sorted(path for path, content in starter.items() if not content.strip())
    if blank:
        raise _reject(exercise, f"starter files are blank: {blank}.")
    dropped = sorted(set(starter) - set(reference))
    if dropped:
        raise _reject(exercise, f"the reference solution drops starter files: {dropped}.")
    if all(normalize_text(starter[path]) == normalize_text(reference[path]) for path in starter):
        raise _reject(exercise, "starter files equal the reference solution.")


def _normalize_files(exercise: ExerciseVersion, files: Mapping[str, str], label: str) -> dict[str, str]:
    """Validate and normalize a file map's keys; reject unsafe paths and case-insensitive collisions."""
    out: dict[str, str] = {}
    for rel, content in files.items():
        try:
            out[str(validate_relative_path(rel))] = content
        except SecurityError as exc:
            raise QuarantineError(
                f"Quarantine rejected unsafe {label} path {rel!r}: {exc}",
                details={"exercise_version_id": exercise.exercise_version_id},
            ) from exc
    _reject_collisions(exercise, out, label)
    return out


def _reject_collisions(exercise: ExerciseVersion, paths: Mapping[str, str] | list[str], label: str) -> None:
    try:
        reject_casefold_duplicates(paths, label)
    except ValidationError as exc:
        raise QuarantineError(
            f"Quarantine rejected {label}: {exc}",
            details={"exercise_version_id": exercise.exercise_version_id},
        ) from exc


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


def _run_case(
    exercise: ExerciseVersion,
    controller: TrustedTestController,
    cfg: RunnerConfig,
    pack_dir: Path | None,
    label: str,
    files: Mapping[str, str],
    *,
    overlay_starter: bool = True,
) -> Run:
    """Prepare and run one quarantine case, always cleaning up the workspace."""
    try:
        ws = controller.prepare(exercise, files, overlay_starter=overlay_starter)
    except (SecurityError, ValidationError) as exc:
        raise QuarantineError(
            f"Quarantine rejected {label} workspace for '{exercise.exercise_version_id}': {exc}",
            details={"exercise_version_id": exercise.exercise_version_id},
        ) from exc
    try:
        return controller.run(
            ws,
            exercise,
            attempt_id=f"quarantine-{label}-{exercise.exercise_id}",
            config=cfg,
            pack_dir=pack_dir,
        )
    finally:
        _cleanup_workspace(ws)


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
    _reject_collisions(exercise, validated_allowlist, "file_allowlist")
    allowed_set = set(validated_allowlist)
    norm_starter = _normalize_files(exercise, exercise.starter_files, "starter_files")
    for norm in norm_starter:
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

    resolved_solution = _normalize_files(exercise, resolved_solution, "reference solution")
    is_agent = exercise.origin == ContentOrigin.AGENT
    if is_agent:
        _check_agent_shape(exercise, resolved_solution, norm_starter, validated_allowlist)
        checks.append("agent_shape_valid")

    sol_run = _run_case(exercise, controller, cfg, pack_dir, "reference", resolved_solution)
    if sol_run.outcome != RunOutcome.PASSED:
        raise _reject(
            exercise,
            f"reference solution did not pass (outcome={sol_run.outcome.value}, reason={sol_run.exit_reason}).",
            outcome=sol_run.outcome.value,
        )
    checks.append("reference_solution_passed")

    # Agent suites must prove they evaluate: the starter and a no-op must reach the assertions and fail them.
    # The no-op runs WITHOUT the starter overlay: only the no-op entry file exists, so no starter file can help it.
    must_fail_assertions: list[tuple[str, dict[str, str], bool]] = []
    if is_agent:
        must_fail_assertions = [
            ("starter", norm_starter, True),
            ("noop", {validated_allowlist[0]: _NOOP_ENTRY[template]}, False),
        ]
    neg_outcome: RunOutcome | None = None
    for label, files, overlay in must_fail_assertions:
        run = _run_case(exercise, controller, cfg, pack_dir, label, files, overlay_starter=overlay)
        if run.outcome != RunOutcome.FAILED_ASSERTIONS:
            raise _reject(
                exercise,
                f"the {label} case must fail assertions, got '{run.outcome.value}' (a crash or compile error "
                "means the tests were never evaluated).",
                outcome=run.outcome.value,
            )
        neg_outcome = run.outcome
        checks.append(f"{label}_fails_assertions")

    # An explicit negative solution is an extra check; it never replaces the starter or no-op probes.
    neg_ref = getattr(exercise, "negative_solution_ref", None)
    negative: dict[str, str] | None = None
    if negative_solution_files is not None:
        negative = _normalize_files(exercise, negative_solution_files, "negative solution")
    elif neg_ref is not None and pack_dir is not None:
        negative = _load_solution_files(exercise, pack_dir, neg_ref, "negative_solution_ref")
    if negative is not None:
        run = _run_case(exercise, controller, cfg, pack_dir, "negative_solution", negative)
        # Pack-authored negatives may be compile-failing mutations; agent negatives must run.
        accepted = {RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR}
        if not is_agent:
            accepted.add(RunOutcome.COMPILE_ERROR)
        if run.outcome not in accepted:
            raise _reject(
                exercise,
                f"the negative_solution case (negative_solution_ref or negative_solution) must fail, "
                f"got '{run.outcome.value}'.",
                outcome=run.outcome.value,
            )
        neg_outcome = run.outcome
        checks.append("negative_solution_rejected")

    return QuarantineReport(
        exercise_version_id=exercise.exercise_version_id,
        passed=True,
        template=template,
        solution_run_outcome=sol_run.outcome,
        negative_run_outcome=neg_outcome,
        checks=checks,
    )
