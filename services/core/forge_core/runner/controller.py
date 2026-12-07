"""Trusted black-box test controller and isolated Docker execution runner (SPEC Section 9, A17-A21, A24-A25)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml
from pydantic import BaseModel

from forge_core.config import RunnerConfig, resolve_fixtures_dir, resolve_repo_root
from forge_core.domain.models import ContentOrigin, Run, RunOutcome, VerificationKind
from forge_core.errors import SecurityError, ValidationError
from forge_core.learning.graph import CurriculumExercise
from forge_core.runner.isolation import require_isolation
from forge_core.runner.postgres_runner import PostgresRLSRunner

TRUSTED_TEMPLATES: frozenset[str] = frozenset(
    {
        "python_blackbox",
        "ts_blackbox",
        "rust_blackbox",
        "postgres_rls",
        "aws_sim",
        "pdfium_sim",
        "pdfium_real",
        "manual",
    }
)

_RUNNER_ALIASES: dict[str, str] = {
    "python_blackbox": "python_blackbox",
    "python": "python_blackbox",
    "ts_blackbox": "ts_blackbox",
    "ts": "ts_blackbox",
    "typescript": "ts_blackbox",
    "rust_blackbox": "rust_blackbox",
    "rust": "rust_blackbox",
    "postgres_rls": "postgres_rls",
    "postgres-rls": "postgres_rls",
    "postgres-local": "postgres_rls",
    "postgres": "postgres_rls",
    "aws_sim": "aws_sim",
    "aws-sim": "aws_sim",
    "pdfium_sim": "pdfium_sim",
    "pdfium-sim": "pdfium_sim",
    "pdfium_real": "pdfium_real",
    "pdfium-real": "pdfium_real",
    "manual": "manual",
}

MAX_SUBMISSION_FILES = 32
MAX_SUBMISSION_BYTES = 1024 * 1024
MAX_ACTUAL_JSON_BYTES = 4 * 1024 * 1024

_PYTHON_HARNESS_TEMPLATE = """\
import copy
import importlib.util
import json
import os
import subprocess
import sys
import traceback

ENTRY_FILE = __ENTRY_FILE__
CASES_PATH = "/controller/cases.json"
OUT_PATH = "/run_out/actual.json"
ROOT_PID = os.getpid()


def _write_result(payload: dict) -> None:
    if os.getpid() != ROOT_PID:
        return
    if os.path.islink(OUT_PATH):
        os.unlink(OUT_PATH)
    fd = os.open(OUT_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, allow_nan=False)


_CLI_BOOTSTRAP = (
    "import runpy, sys\\n"
    "entry = sys.argv[1]\\n"
    "for p in sys.argv[2:]:\\n"
    "    if p and p not in sys.path:\\n"
    "        sys.path.append(p)\\n"
    "sys.argv = [entry]\\n"
    "runpy.run_path(entry, run_name='__main__')\\n"
)


def _run_cli_case(entry_abs: str, input_val: object) -> object:
    stdin_text = input_val if isinstance(input_val, str) else json.dumps(input_val, allow_nan=False)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    # Isolated mode (-I) with /controller, entry_dir, and /workspace appended after stdlib, matching main(),
    # so workspace files (e.g. sitecustomize.py, json.py, aws_sim.py) can never hijack startup or shadow stdlib/controller.
    proc = subprocess.run(
        [sys.executable, "-I", "-c", _CLI_BOOTSTRAP, entry_abs, "/controller", os.path.dirname(entry_abs), "/workspace"],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.stderr:
        sys.stderr.write(proc.stderr)
        sys.stderr.flush()
    if proc.returncode != 0:
        raise RuntimeError(f"Script exited with code {proc.returncode}: {proc.stderr.strip()}")
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"Submission '{ENTRY_FILE}' must define solve(input_data) or print JSON output.")
    return json.loads(lines[-1])


def main() -> int:
    entry_abs = os.path.join("/workspace", ENTRY_FILE)
    entry_dir = os.path.dirname(entry_abs)
    # Appended, never prepended: the harness runs under `python3 -I` and has already imported its stdlib modules,
    # so a workspace file such as copy.py can never shadow a stdlib or controller module.
    for p in ("/controller", entry_dir, "/workspace"):
        if p and p not in sys.path:
            sys.path.append(p)

    try:
        spec = importlib.util.spec_from_file_location("forge_submission", entry_abs)
        if spec is None or spec.loader is None:
            _write_result({"status": "runtime_error", "error": f"Cannot load {ENTRY_FILE}", "results": []})
            return 1
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except SyntaxError as exc:
        if os.getpid() != ROOT_PID:
            os._exit(0)
        traceback.print_exc(file=sys.stderr)
        _write_result({"status": "compile_error", "error": f"{type(exc).__name__}: {exc}", "results": []})
        return 2
    except (MemoryError, BlockingIOError) as exc:
        if os.getpid() != ROOT_PID:
            os._exit(0)
        traceback.print_exc(file=sys.stderr)
        _write_result({"status": "resource_limit", "error": f"{type(exc).__name__}: {exc}", "results": []})
        return 3
    except Exception as exc:
        if os.getpid() != ROOT_PID:
            os._exit(0)
        traceback.print_exc(file=sys.stderr)
        _write_result({"status": "runtime_error", "error": f"{type(exc).__name__}: {exc}", "results": []})
        return 1

    if os.getpid() != ROOT_PID:
        os._exit(0)

    solve = getattr(mod, "solve", None)
    use_cli = not callable(solve)

    with open(CASES_PATH, encoding="utf-8") as fh:
        cases = json.load(fh)

    results = []
    status = "ok"
    for case in cases:
        try:
            if use_cli:
                val = _run_cli_case(entry_abs, case["input_json"])
            else:
                val = solve(copy.deepcopy(case["input_json"]))
            if os.getpid() != ROOT_PID:
                os._exit(0)
            json.dumps(val, allow_nan=False)
            results.append({"id": case["id"], "ok": True, "value": val})
        except (MemoryError, BlockingIOError) as exc:
            if os.getpid() != ROOT_PID:
                os._exit(0)
            traceback.print_exc(file=sys.stderr)
            results.append({"id": case["id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            status = "resource_limit"
        except Exception as exc:
            if os.getpid() != ROOT_PID:
                os._exit(0)
            traceback.print_exc(file=sys.stderr)
            results.append({"id": case["id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            if status == "ok":
                status = "runtime_error"

    _write_result({"status": status, "results": results})
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
"""

_TS_HARNESS_TEMPLATE = """\
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const ENTRY_FILE = __ENTRY_FILE__;
const CASES_PATH = "/controller/cases.json";
const OUT_PATH = "/run_out/actual.json";

function writeResult(payload: unknown): void {
  try {
    const stat = fs.lstatSync(OUT_PATH);
    if (stat.isSymbolicLink()) {
      fs.unlinkSync(OUT_PATH);
    }
  } catch {
    // file does not exist yet
  }
  const fd = fs.openSync(
    OUT_PATH,
    fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_TRUNC | fs.constants.O_NOFOLLOW,
    0o644
  );
  try {
    fs.writeFileSync(fd, JSON.stringify(payload), "utf-8");
  } finally {
    fs.closeSync(fd);
  }
}

async function main(): Promise<void> {
  const entryAbs = path.join("/workspace", ENTRY_FILE);
  let mod: Record<string, unknown>;
  try {
    mod = await import(pathToFileURL(entryAbs).href);
  } catch (err) {
    const msg = String(err);
    const isSyntax = err instanceof SyntaxError || msg.includes("Transform failed") || msg.includes("SyntaxError");
    console.error(err);
    writeResult({ status: isSyntax ? "compile_error" : "runtime_error", error: msg, results: [] });
    process.exit(isSyntax ? 2 : 1);
  }

  const defaultObj = mod.default as Record<string, unknown> | undefined;
  const solve = (typeof mod.solve === "function" ? mod.solve : defaultObj?.solve) as
    | ((x: unknown) => unknown)
    | undefined;
  if (typeof solve !== "function") {
    const msg = `Submission '${ENTRY_FILE}' must export function solve(input).`;
    console.error(msg);
    writeResult({ status: "runtime_error", error: msg, results: [] });
    process.exit(1);
  }

  const cases = JSON.parse(fs.readFileSync(CASES_PATH, "utf-8")) as Array<{ id: string; input_json: unknown }>;
  const results: Array<Record<string, unknown>> = [];
  let status = "ok";

  for (const item of cases) {
    try {
      const cloned = item.input_json === undefined ? undefined : structuredClone(item.input_json);
      const val = await solve(cloned);
      const encoded = JSON.stringify(val === undefined ? null : val);
      if (encoded === undefined) {
        throw new Error("solve() returned a non-JSON-serializable value");
      }
      results.push({ id: item.id, ok: true, value: JSON.parse(encoded) });
    } catch (err) {
      console.error(err);
      results.push({ id: item.id, ok: FalseValue, error: String(err) });
      if (status === "ok") {
        status = "runtime_error";
      }
    }
  }

  writeResult({ status, results });
  process.exit(status === "ok" ? 0 : 1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
""".replace("FalseValue", "false")

_RUST_SCRIPT_TEMPLATE = """\
#!/bin/sh
set -u
MAX_BYTES=__MAX_BYTES__
ENTRY=__ENTRY_ABS__

if ! rustc --edition 2021 "$ENTRY" -O -o /build/app 2>/tmp/compile.err; then
  head -c "$MAX_BYTES" /tmp/compile.err >&2
  printf "compile_error\\n" > /run_out/status.txt
  exit 2
fi

printf "ok\\n" > /run_out/status.txt
i=0
while [ "$i" -lt __CASE_COUNT__ ]; do
  /build/app < "/controller/case_${i}.in" > "/tmp/case_${i}.out" 2> "/tmp/case_${i}.err"
  rc=$?
  printf "%d\\n" "$rc" > "/run_out/case_${i}.rc"
  head -c "$MAX_BYTES" "/tmp/case_${i}.out" > "/run_out/case_${i}.out"
  head -c "$MAX_BYTES" "/tmp/case_${i}.err" > "/run_out/case_${i}.err"
  if [ -s "/tmp/case_${i}.out" ]; then
    head -c "$MAX_BYTES" "/tmp/case_${i}.out"
  fi
  if [ -s "/tmp/case_${i}.err" ]; then
    head -c "$MAX_BYTES" "/tmp/case_${i}.err" >&2
  fi
  i=$((i + 1))
done
exit 0
"""

_AWS_SIM_MODULE = """\
\"\"\"Deterministic local AWS simulator helper (never accesses real AWS services).\"\"\"

from fnmatch import fnmatch

SIMULATION_LABEL = "local-aws-simulator-v1"


class SimS3:
    def __init__(self) -> None:
        self._buckets: dict[str, dict[str, bytes]] = {}

    def put_object(self, bucket: str, key: str, body: bytes | str) -> dict[str, object]:
        data = body.encode("utf-8") if isinstance(body, str) else bytes(body)
        self._buckets.setdefault(bucket, {})[key] = data
        return {"Bucket": bucket, "Key": key, "ContentLength": len(data)}

    def get_object(self, bucket: str, key: str) -> bytes:
        if bucket not in self._buckets or key not in self._buckets[bucket]:
            raise KeyError(f"NoSuchKey: s3://{bucket}/{key}")
        return self._buckets[bucket][key]

    def list_objects_v2(self, bucket: str, prefix: str = "") -> list[str]:
        return sorted(k for k in self._buckets.get(bucket, {}) if k.startswith(prefix))

    def delete_object(self, bucket: str, key: str) -> bool:
        return self._buckets.get(bucket, {}).pop(key, None) is not None


class SimSQS:
    def __init__(self) -> None:
        self._queues: dict[str, list[dict[str, str]]] = {}
        self._seq = 0

    def send_message(self, queue: str, body: str) -> str:
        self._seq += 1
        msg_id = f"sim-msg-{self._seq}"
        self._queues.setdefault(queue, []).append({"MessageId": msg_id, "Body": body})
        return msg_id

    def receive_messages(self, queue: str, max_messages: int = 1) -> list[dict[str, str]]:
        items = self._queues.get(queue, [])
        batch = items[:max_messages]
        self._queues[queue] = items[max_messages:]
        return batch


class SimIAM:
    @staticmethod
    def evaluate_policy(statements: list[dict[str, object]], action: str, resource: str) -> bool:
        allowed = False
        for stmt in statements:
            actions = stmt.get("Action", [])
            if isinstance(actions, str):
                actions = [actions]
            resources = stmt.get("Resource", [])
            if isinstance(resources, str):
                resources = [resources]
            if any(fnmatch(action, pat) for pat in actions) and any(fnmatch(resource, pat) for pat in resources):
                if stmt.get("Effect") == "Deny":
                    return False
                if stmt.get("Effect") == "Allow":
                    allowed = True
        return allowed
"""

_PDFIUM_SIM_MODULE = """\
\"\"\"Deterministic local PDFium simulator helper (not real PDFium execution).\"\"\"

from dataclasses import dataclass

SIMULATION_LABEL = "local-pdfium-simulator-v1"


@dataclass(frozen=True)
class SimPdfPage:
    index: int
    width: float
    height: float
    text: str


class SimPdfDocument:
    def __init__(self, pages: list[dict[str, object]] | list[SimPdfPage]) -> None:
        self._pages = [
            p if isinstance(p, SimPdfPage) else SimPdfPage(
                index=int(p.get("index", idx)),
                width=float(p.get("width", 612.0)),
                height=float(p.get("height", 792.0)),
                text=str(p.get("text", "")),
            )
            for idx, p in enumerate(pages)
        ]

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def get_page(self, index: int) -> SimPdfPage:
        return self._pages[index]

    def extract_text(self, index: int) -> str:
        return self._pages[index].text
"""


@dataclass(frozen=True)
class BlackBoxCase:
    case_id: str
    input_json: Any
    expected_json: Any


class PreparedWorkspace(BaseModel):
    """Temporary learner workspace prepared strictly from allowlisted files."""

    workspace_dir: Path
    exercise_version_id: str
    files: list[str]
    entry_file: str
    submission_hash: str

    def cleanup(self) -> None:
        shutil.rmtree(self.workspace_dir, ignore_errors=True)


_PATH_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")


def validate_relative_path(raw_path: str) -> PurePosixPath:
    """Accept only canonical repo-relative POSIX paths: segments of [A-Za-z0-9._-] joined by '/'.

    Non-canonical forms ('./x', 'a//b', trailing '/') are rejected rather than normalized, so the validated
    string is the exact string used on disk, in scripts and in the database.
    """
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise SecurityError(f"Invalid relative path: {raw_path!r}")
    segments = raw_path.split("/")
    if any(seg in ("", ".", "..") or seg.endswith(".") or not _PATH_SEGMENT.fullmatch(seg) for seg in segments):
        raise SecurityError(
            "Path must be canonical segments of [A-Za-z0-9._-] with no empty segment and no segment that is '.' "
            f"or ends in '.' (Windows strips trailing dots): {raw_path!r}"
        )
    return PurePosixPath(raw_path)


def reject_casefold_duplicates(paths: Iterable[str], label: str) -> None:
    """Reject case-insensitive duplicate files/directories and file-vs-directory prefix collisions."""
    seen_files: dict[str, str] = {}
    seen_dirs: dict[str, str] = {}
    for path in paths:
        folded = path.casefold()
        if folded in seen_files and seen_files[folded] != path:
            raise ValidationError(f"{label} has case-insensitive duplicate paths: {seen_files[folded]!r} and {path!r}.")
        if folded in seen_dirs:
            raise ValidationError(
                f"{label} has conflicting file and directory paths: {path!r} and {seen_dirs[folded]!r}."
            )
        seen_files.setdefault(folded, path)
        parts = path.split("/")
        for idx in range(1, len(parts)):
            dir_path = "/".join(parts[:idx])
            folded_dir = dir_path.casefold()
            if folded_dir in seen_files:
                raise ValidationError(
                    f"{label} has conflicting file and directory paths: {seen_files[folded_dir]!r} and {path!r}."
                )
            if folded_dir in seen_dirs and seen_dirs[folded_dir] != dir_path:
                raise ValidationError(
                    f"{label} has case-insensitive duplicate directory paths: {seen_dirs[folded_dir]!r} and {dir_path!r}."
                )
            seen_dirs.setdefault(folded_dir, dir_path)


def resolve_trusted_template(exercise: CurriculumExercise) -> str:
    """Resolve and validate the exercise command template against TRUSTED_TEMPLATES."""
    if exercise.entry_command_template is not None:
        tpl = exercise.entry_command_template
        if tpl not in TRUSTED_TEMPLATES:
            raise SecurityError(
                f"Rejected untrusted entry_command_template {tpl!r} for exercise '{exercise.exercise_version_id}'."
            )
        return tpl
    mapped = _RUNNER_ALIASES.get(exercise.runner)
    if mapped is None or mapped not in TRUSTED_TEMPLATES:
        raise SecurityError(f"Rejected untrusted runner {exercise.runner!r} for exercise '{exercise.exercise_version_id}'.")
    return mapped


def json_equal(actual: Any, expected: Any) -> bool:
    """Compare JSON values accurately without Python's bool==int trap."""
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(actual, dict) and isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return False
        return all(json_equal(actual[k], expected[k]) for k in expected)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(json_equal(a, b) for a, b in zip(actual, expected, strict=True))
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        if isinstance(actual, int) and isinstance(expected, int):
            return actual == expected
        if not (math.isfinite(actual) and math.isfinite(expected)):
            return False
        return math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-9)
    return actual == expected


def _safe_pack_file(pack_dir: Path, rel_path: str) -> Path:
    posix = validate_relative_path(rel_path)
    cur = pack_dir
    for part in posix.parts:
        cur = cur / part
        if cur.is_symlink():
            raise SecurityError(f"Symlink path not permitted inside pack: {rel_path!r}")
    resolved = (pack_dir / posix).resolve()
    if not resolved.is_relative_to(pack_dir.resolve()):
        raise SecurityError(f"Path escapes pack directory: {rel_path!r}")
    if not resolved.is_file():
        raise ValidationError(f"Referenced test file does not exist: {rel_path!r}")
    return resolved


def _decode_json_container(val: Any) -> Any:
    if isinstance(val, str) and val.lstrip().startswith(("{", "[")):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val
    return val


def load_blackbox_cases(
    exercise: CurriculumExercise,
    *,
    pack_dir: Path | None = None,
    template: str = "python_blackbox",
) -> list[BlackBoxCase]:
    """Load public and protected test cases on the host without exposing expected outputs to workspaces."""
    cases: list[BlackBoxCase] = []

    def _append_item(item: Any, idx: int) -> None:
        if not isinstance(item, Mapping):
            raise ValidationError(f"Invalid test case definition in '{exercise.exercise_version_id}'.")
        if "cases" in item and isinstance(item["cases"], list):
            for sub_idx, sub in enumerate(item["cases"]):
                _append_item(sub, sub_idx)
            return
        has_input = "input_json" in item or "input" in item
        has_expected = "expected_json" in item or "expected" in item
        if not has_expected:
            raise ValidationError(f"Test case {idx} in '{exercise.exercise_version_id}' is missing expected_json.")
        input_val = item["input_json"] if "input_json" in item else item.get("input")
        if template != "rust_blackbox":
            input_val = _decode_json_container(input_val)
        if template == "pdfium_real":
            if not has_input:
                input_val = {"pdf_path": "/controller/sample.pdf"}
            elif isinstance(input_val, dict) and input_val.get("pdf_path") == "content/fixtures/sample.pdf":
                input_val = {**input_val, "pdf_path": "/controller/sample.pdf"}
        expected_val = item["expected_json"] if "expected_json" in item else item["expected"]
        expected_val = _decode_json_container(expected_val)
        case_id = str(item.get("name") or item.get("id") or f"case-{len(cases)}")
        cases.append(BlackBoxCase(case_id=case_id, input_json=input_val, expected_json=expected_val))

    for idx, entry in enumerate([*exercise.public_tests, *exercise.protected_tests]):
        if isinstance(entry, dict):
            _append_item(entry, idx)
        elif isinstance(entry, str):
            if pack_dir is None:
                raise ValidationError(
                    f"Exercise '{exercise.exercise_version_id}' references test file '{entry}' without pack_dir."
                )
            test_path = _safe_pack_file(pack_dir, entry)
            raw_text = test_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text) if test_path.suffix == ".json" else yaml.safe_load(raw_text)
            if isinstance(parsed, list):
                for sub_idx, item in enumerate(parsed):
                    _append_item(item, sub_idx)
            else:
                _append_item(parsed, idx)
        else:
            raise ValidationError(f"Unsupported test entry type in '{exercise.exercise_version_id}'.")

    if not cases:
        raise ValidationError(f"Executable exercise '{exercise.exercise_version_id}' must define at least one test case.")
    return cases


def _truncate_utf8(raw_bytes: bytes, max_bytes: int) -> str:
    if len(raw_bytes) <= max_bytes:
        return raw_bytes.decode("utf-8", errors="replace")
    return raw_bytes[:max_bytes].decode("utf-8", errors="ignore")


def _drain_pipe(stream: Any, max_bytes: int, sink: bytearray, overflow_flag: list[bool]) -> None:
    try:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                break
            remaining = max_bytes - len(sink)
            if remaining > 0:
                sink.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    overflow_flag[0] = True
            else:
                overflow_flag[0] = True
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _is_infra_failure(returncode: int, stderr_text: str) -> bool:
    if returncode in (125, 126, 127):
        return True
    lower = stderr_text.lower()
    return (
        "docker: error response from daemon" in lower
        or "cannot connect to the docker daemon" in lower
        or "is the docker daemon running" in lower
        or "unable to find image" in lower
    )


def _read_regular_file(path: Path, root: Path, *, max_bytes: int) -> str | None:
    if path.is_symlink() or not path.exists() or not path.is_file():
        return None
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        return None
    if resolved.stat().st_size > max_bytes:
        raise ValidationError(f"Runner output file '{path.name}' exceeded maximum size ({max_bytes} bytes).")
    return resolved.read_text(encoding="utf-8", errors="replace")


def _parse_rust_output(raw_stdout: str, expected: Any) -> tuple[bool, Any]:
    stripped = raw_stdout.strip()
    if not stripped:
        return False, None
    try:
        return True, json.loads(stripped)
    except json.JSONDecodeError:
        if isinstance(expected, str):
            return True, stripped
        return False, stripped


class TrustedTestController:
    """Host-side controller that isolates learner code and grades black-box results."""

    def __init__(
        self,
        *,
        pack_dir: Path | None = None,
        fixtures_dir: Path | None = None,
        postgres_runner: PostgresRLSRunner | None = None,
    ) -> None:
        self.pack_dir = pack_dir
        self.fixtures_dir = fixtures_dir
        self.postgres_runner = postgres_runner or PostgresRLSRunner()

    def prepare(
        self,
        exercise: CurriculumExercise,
        submission_files: Mapping[str, str],
        *,
        overlay_starter: bool = True,
    ) -> PreparedWorkspace:
        """Validate allowlist/paths and materialize a disposable workspace without protected tests."""
        template = resolve_trusted_template(exercise)
        if not submission_files:
            raise ValidationError("Submission must include at least one file.")
        if len(submission_files) > MAX_SUBMISSION_FILES:
            raise SecurityError(f"Submission file count ({len(submission_files)}) exceeds limit ({MAX_SUBMISSION_FILES}).")

        if overlay_starter and template != "manual" and exercise.origin == ContentOrigin.AGENT and exercise.starter_files:
            # The learner always runs on the starter overlay: a submission changes or adds files, never deletes one.
            submission_files = {**exercise.starter_files, **submission_files}

        allowlist = list(exercise.file_allowlist)
        if not allowlist:
            if template == "manual":
                allowlist = list(submission_files.keys())
            else:
                raise ValidationError(f"Exercise '{exercise.exercise_version_id}' has an empty file_allowlist.")

        validated_allowlist = [str(validate_relative_path(path)) for path in allowlist]
        reject_casefold_duplicates(validated_allowlist, "file_allowlist")
        allowed_set = set(validated_allowlist)

        total_bytes = 0
        normalized_files: dict[str, str] = {}
        for rel_path, content in submission_files.items():
            if not isinstance(content, str):
                raise ValidationError(f"Submission file {rel_path!r} content must be text.")
            posix = validate_relative_path(rel_path)
            norm = str(posix)
            if norm not in allowed_set:
                raise SecurityError(
                    f"Submitted file '{norm}' is outside exercise file_allowlist {validated_allowlist}."
                )
            total_bytes += len(content.encode("utf-8"))
            if total_bytes > MAX_SUBMISSION_BYTES:
                raise ValidationError(f"Submission exceeds maximum size ({MAX_SUBMISSION_BYTES} bytes).")
            normalized_files[norm] = content
        reject_casefold_duplicates(normalized_files, "Submission")
        if len(normalized_files) > MAX_SUBMISSION_FILES:
            raise SecurityError(
                f"Submission file count ({len(normalized_files)}) exceeds limit ({MAX_SUBMISSION_FILES})."
            )

        workspace_dir = Path(tempfile.mkdtemp(prefix="forge-ws-"))
        try:
            os.chmod(workspace_dir, 0o755)
            ws_root = workspace_dir.resolve()
            for norm, content in normalized_files.items():
                rel = PurePosixPath(norm)
                cur = workspace_dir
                for part in rel.parts[:-1]:
                    cur = cur / part
                    if cur.is_symlink():
                        raise SecurityError(f"Symlink detected in workspace path: {norm!r}")
                    cur.mkdir(exist_ok=True)
                    os.chmod(cur, 0o755)
                target = workspace_dir / rel
                if target.is_symlink():
                    raise SecurityError(f"Symlink target rejected in workspace: {norm!r}")
                if not target.resolve().is_relative_to(ws_root):
                    raise SecurityError(f"Workspace path escaped temporary root: {norm!r}")
                target.write_text(content, encoding="utf-8")
                os.chmod(target, 0o644)
        except Exception:
            shutil.rmtree(workspace_dir, ignore_errors=True)
            raise

        if validated_allowlist[0] in normalized_files:
            entry_file = validated_allowlist[0]
        elif template != "manual" and exercise.file_allowlist:
            # Executable runs always start at allowlist[0]; a workspace without it could run a different file.
            shutil.rmtree(workspace_dir, ignore_errors=True)
            raise ValidationError(
                f"Submission must include the entry file '{validated_allowlist[0]}' (first file_allowlist entry)."
            )
        else:
            entry_file = sorted(normalized_files)[0]
        digest_payload = json.dumps(sorted(normalized_files.items()), separators=(",", ":"), ensure_ascii=False)
        submission_hash = hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()

        return PreparedWorkspace(
            workspace_dir=workspace_dir,
            exercise_version_id=exercise.exercise_version_id,
            files=sorted(normalized_files),
            entry_file=entry_file,
            submission_hash=submission_hash,
        )

    def record_manual_fallback(
        self,
        exercise: CurriculumExercise,
        *,
        attempt_id: str,
        reason: str = "Execution runtime unavailable; recorded as unverified manual submission.",
        outcome: RunOutcome = RunOutcome.PASSED,
    ) -> Run:
        """Record a manual fallback run without falsely claiming isolated verification (A18)."""
        return Run(
            run_id=f"run-{uuid.uuid4().hex[:12]}",
            attempt_id=attempt_id,
            runner_identity="manual",
            image_digest=None,
            fixture_version=exercise.fixture_hash,
            suite_version=exercise.test_hash,
            verification_kind=VerificationKind.MANUAL_UNVERIFIED,
            simulation_label=None,
            outcome=outcome,
            exit_reason=reason,
            passed_tests=0,
            total_tests=0,
            stdout_excerpt="",
            stderr_excerpt="",
            elapsed_ms=0,
            created_at=datetime.now(UTC).isoformat(),
        )

    def _resolve_fixture_pdf(self, pack_dir: Path | None) -> Path | None:
        candidates: list[Path] = []
        if pack_dir is not None:
            candidates.append(pack_dir / "fixtures" / "sample.pdf")
        if self.fixtures_dir is not None:
            candidates.append(self.fixtures_dir / "sample.pdf")
        candidates.append(resolve_repo_root() / "content" / "fixtures" / "sample.pdf")
        candidates.append(resolve_fixtures_dir() / "sample.pdf")
        for candidate in candidates:
            if candidate.is_file() and not candidate.is_symlink():
                return candidate.resolve()
        return None

    def _exec_container(
        self,
        *,
        cmd: list[str],
        container_name: str,
        wall_seconds: int,
        max_output_bytes: int,
        cancel_event: threading.Event | None,
    ) -> tuple[int, str, str, bool, bool, bool]:
        """Run Docker command with bounded stdout/stderr pipes, timeout, and cancellation."""
        if cancel_event is not None and cancel_event.is_set():
            return -1, "", "", False, True, False

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            return 125, "", f"Failed to execute docker CLI: {exc}", False, False, True

        stdout_buf = bytearray()
        stderr_buf = bytearray()
        stdout_overflow = [False]
        stderr_overflow = [False]

        t_out = threading.Thread(
            target=_drain_pipe, args=(proc.stdout, max_output_bytes, stdout_buf, stdout_overflow), daemon=True
        )
        t_err = threading.Thread(
            target=_drain_pipe, args=(proc.stderr, max_output_bytes, stderr_buf, stderr_overflow), daemon=True
        )
        t_out.start()
        t_err.start()

        timed_out = False
        cancelled = False
        deadline = time.monotonic() + wall_seconds

        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                if cancel_event is not None:
                    cancel_event.wait(0.05)
                else:
                    time.sleep(0.05)

            if timed_out or cancelled:
                subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, timeout=15, check=False)
                if proc.poll() is None:
                    proc.kill()
            rc = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, timeout=15, check=False)
            proc.kill()
            rc = proc.wait(timeout=5)
        finally:
            t_out.join(timeout=2)
            t_err.join(timeout=2)

        stdout_text = _truncate_utf8(bytes(stdout_buf), max_output_bytes)
        stderr_text = _truncate_utf8(bytes(stderr_buf), max_output_bytes)
        return rc, stdout_text, stderr_text, timed_out, cancelled, False

    def run(
        self,
        workspace: PreparedWorkspace,
        exercise: CurriculumExercise,
        *,
        attempt_id: str,
        config: RunnerConfig | None = None,
        cancel_event: threading.Event | None = None,
        pack_dir: Path | None = None,
        cleanup_workspace: bool = True,
    ) -> Run:
        """Execute submission inside an isolated container and evaluate black-box test results on host."""
        cfg = config or RunnerConfig()
        effective_pack_dir = pack_dir or self.pack_dir
        template = resolve_trusted_template(exercise)

        if template == "manual":
            try:
                return self.record_manual_fallback(
                    exercise,
                    attempt_id=attempt_id,
                    reason="Manual exercise recorded without automated execution.",
                )
            finally:
                if cleanup_workspace:
                    workspace.cleanup()

        if template == "postgres_rls":
            return self.postgres_runner.run(
                workspace,
                exercise,
                attempt_id=attempt_id,
                config=cfg,
                cancel_event=cancel_event,
                pack_dir=effective_pack_dir,
                cleanup_workspace=cleanup_workspace,
            )

        is_rust = template == "rust_blackbox"
        image = cfg.rust_image if is_rust else cfg.polyglot_image
        default_wall = cfg.rust_wall_seconds if is_rust else cfg.wall_seconds
        default_mem = cfg.rust_memory_mib if is_rust else cfg.memory_mib
        wall_seconds = max(1, min(int(exercise.limits.get("wall_seconds", default_wall)), default_wall))
        memory_mib = max(64, min(int(exercise.limits.get("memory_mib", default_mem)), default_mem))
        pids_limit = max(8, min(int(exercise.limits.get("pids_limit", cfg.pids_limit)), cfg.pids_limit))
        max_output_bytes = cfg.max_output_kib * 1024

        status = require_isolation(cfg, image)
        image_digest = status.image_digests.get(image)
        cases = load_blackbox_cases(exercise, pack_dir=effective_pack_dir, template=template)

        verification_kind = exercise.verification_kind
        simulation_label = exercise.simulation_label
        if template in ("aws_sim", "pdfium_sim"):
            verification_kind = VerificationKind.SIMULATED_ENVIRONMENT
            if not simulation_label:
                simulation_label = "Local AWS simulator" if template == "aws_sim" else "Local PDFium simulator"
        elif template == "pdfium_real":
            verification_kind = VerificationKind.REAL_LIBRARY_EXECUTION
            simulation_label = None

        run_id = f"run-{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(UTC).isoformat()
        started = time.monotonic()

        def _make_run(
            outcome: RunOutcome,
            exit_reason: str,
            *,
            passed_tests: int = 0,
            stdout_excerpt: str = "",
            stderr_excerpt: str = "",
        ) -> Run:
            elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
            return Run(
                run_id=run_id,
                attempt_id=attempt_id,
                runner_identity=image,
                image_digest=image_digest,
                fixture_version=exercise.fixture_hash,
                suite_version=exercise.test_hash,
                verification_kind=verification_kind,
                simulation_label=simulation_label,
                outcome=outcome,
                exit_reason=exit_reason,
                passed_tests=passed_tests,
                total_tests=len(cases),
                stdout_excerpt=_truncate_utf8(stdout_excerpt.encode("utf-8", errors="replace"), max_output_bytes),
                stderr_excerpt=_truncate_utf8(stderr_excerpt.encode("utf-8", errors="replace"), max_output_bytes),
                elapsed_ms=elapsed_ms,
                created_at=created_at,
            )

        controller_dir = Path(tempfile.mkdtemp(prefix="forge-ctrl-"))
        out_dir = Path(tempfile.mkdtemp(prefix="forge-out-"))
        safe_attempt = re.sub(r"[^a-zA-Z0-9_.-]", "-", attempt_id)[:28].strip("-.") or "run"
        container_name = f"forge-run-{safe_attempt}-{uuid.uuid4().hex[:8]}"

        try:
            os.chmod(controller_dir, 0o755)
            os.chmod(out_dir, 0o777)

            env_args = ["-e", "HOME=/tmp", "-e", "TMPDIR=/tmp"]
            extra_mounts: list[str] = []

            if is_rust:
                for idx, case in enumerate(cases):
                    in_file = controller_dir / f"case_{idx}.in"
                    if isinstance(case.input_json, str):
                        payload_str = case.input_json
                    else:
                        payload_str = json.dumps(case.input_json, separators=(",", ":"), allow_nan=False)
                    in_file.write_text(payload_str, encoding="utf-8")
                    os.chmod(in_file, 0o644)

                entry_abs = f"/workspace/{workspace.entry_file}"
                rust_script = (
                    _RUST_SCRIPT_TEMPLATE.replace("__MAX_BYTES__", str(max_output_bytes))
                    .replace("__ENTRY_ABS__", shlex.quote(entry_abs))
                    .replace("__CASE_COUNT__", str(len(cases)))
                )
                script_path = controller_dir / "run_rust.sh"
                script_path.write_text(rust_script, encoding="utf-8")
                os.chmod(script_path, 0o755)

                extra_mounts.extend(["--tmpfs", "/build:rw,exec,nosuid,size=256m,uid=10001,gid=10001"])
                inner_cmd = ["/bin/sh", "/controller/run_rust.sh"]
            else:
                # Only input_json is placed into /controller/cases.json — NEVER expected_json.
                cases_payload = [{"id": c.case_id, "input_json": c.input_json} for c in cases]
                cases_path = controller_dir / "cases.json"
                cases_path.write_text(json.dumps(cases_payload, allow_nan=False), encoding="utf-8")
                os.chmod(cases_path, 0o644)

                if template == "aws_sim":
                    sim_path = controller_dir / "aws_sim.py"
                    sim_path.write_text(_AWS_SIM_MODULE, encoding="utf-8")
                    os.chmod(sim_path, 0o644)
                elif template == "pdfium_sim":
                    sim_path = controller_dir / "pdfium_sim.py"
                    sim_path.write_text(_PDFIUM_SIM_MODULE, encoding="utf-8")
                    os.chmod(sim_path, 0o644)
                elif template == "pdfium_real":
                    pdf_src = self._resolve_fixture_pdf(effective_pack_dir)
                    if pdf_src is None:
                        return _make_run(
                            RunOutcome.INFRA_ERROR,
                            "Missing required PDF fixture content/fixtures/sample.pdf for pdfium_real.",
                        )
                    pdf_dst = controller_dir / "sample.pdf"
                    shutil.copyfile(pdf_src, pdf_dst)
                    os.chmod(pdf_dst, 0o644)

                if template == "ts_blackbox":
                    harness_src = _TS_HARNESS_TEMPLATE.replace("__ENTRY_FILE__", json.dumps(workspace.entry_file))
                    harness_path = controller_dir / "harness.ts"
                    harness_path.write_text(harness_src, encoding="utf-8")
                    os.chmod(harness_path, 0o644)
                    inner_cmd = ["tsx", "/controller/harness.ts"]
                else:
                    harness_src = _PYTHON_HARNESS_TEMPLATE.replace("__ENTRY_FILE__", json.dumps(workspace.entry_file))
                    harness_path = controller_dir / "harness.py"
                    harness_path.write_text(harness_src, encoding="utf-8")
                    os.chmod(harness_path, 0o644)
                    inner_cmd = ["python3", "-I", "/controller/harness.py"]

            docker_cmd = [
                "docker",
                "run",
                "--rm",
                "--name",
                container_name,
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--user",
                "10001:10001",
                "--pids-limit",
                str(pids_limit),
                "--memory",
                f"{memory_mib}m",
                "--memory-swap",
                f"{memory_mib}m",
                "--cpus",
                "1.0",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                *extra_mounts,
                *env_args,
                "-v",
                f"{workspace.workspace_dir}:/workspace:ro",
                "-v",
                f"{controller_dir}:/controller:ro",
                "-v",
                f"{out_dir}:/run_out:rw",
                image,
                *inner_cmd,
            ]

            rc, stdout_text, stderr_text, timed_out, cancelled, spawn_failed = self._exec_container(
                cmd=docker_cmd,
                container_name=container_name,
                wall_seconds=wall_seconds,
                max_output_bytes=max_output_bytes,
                cancel_event=cancel_event,
            )

            if cancelled:
                return _make_run(
                    RunOutcome.CANCELLED,
                    "Run cancelled by caller.",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )
            if timed_out:
                return _make_run(
                    RunOutcome.TIMEOUT,
                    f"Run exceeded wall-clock limit ({wall_seconds}s).",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )
            if spawn_failed or _is_infra_failure(rc, stderr_text):
                return _make_run(
                    RunOutcome.INFRA_ERROR,
                    f"Container infrastructure error (exit {rc}).",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )
            if rc == 137:
                return _make_run(
                    RunOutcome.RESOURCE_LIMIT,
                    "Container terminated by resource limit (SIGKILL/OOM).",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )

            if is_rust:
                return self._grade_rust_outputs(
                    cases=cases,
                    out_dir=out_dir,
                    rc=rc,
                    stdout_text=stdout_text,
                    stderr_text=stderr_text,
                    make_run=_make_run,
                )
            return self._grade_blackbox_json(
                cases=cases,
                out_dir=out_dir,
                rc=rc,
                stdout_text=stdout_text,
                stderr_text=stderr_text,
                make_run=_make_run,
            )
        finally:
            subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, timeout=15, check=False)
            shutil.rmtree(controller_dir, ignore_errors=True)
            shutil.rmtree(out_dir, ignore_errors=True)
            if cleanup_workspace:
                workspace.cleanup()

    @staticmethod
    def _grade_blackbox_json(
        *,
        cases: list[BlackBoxCase],
        out_dir: Path,
        rc: int,
        stdout_text: str,
        stderr_text: str,
        make_run: Any,
    ) -> Run:
        raw_actual = _read_regular_file(out_dir / "actual.json", out_dir, max_bytes=MAX_ACTUAL_JSON_BYTES)
        if raw_actual is None:
            if "SyntaxError" in stderr_text or "Transform failed" in stderr_text:
                return make_run(
                    RunOutcome.COMPILE_ERROR,
                    f"Submission failed syntax/compile check (exit {rc}).",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )
            if "BlockingIOError" in stderr_text or "MemoryError" in stderr_text or "Resource temporarily unavailable" in stderr_text:
                return make_run(
                    RunOutcome.RESOURCE_LIMIT,
                    f"Submission hit resource limit (exit {rc}).",
                    stdout_excerpt=stdout_text,
                    stderr_excerpt=stderr_text,
                )
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                f"Harness produced no structured output (exit {rc}).",
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )

        try:
            payload = json.loads(raw_actual)
        except json.JSONDecodeError as exc:
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                f"Harness output was not valid JSON: {exc}",
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )

        status_tag = str(payload.get("status", "runtime_error"))
        if status_tag == "compile_error":
            return make_run(
                RunOutcome.COMPILE_ERROR,
                str(payload.get("error") or "Submission failed compilation/syntax check."),
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        if status_tag == "resource_limit":
            return make_run(
                RunOutcome.RESOURCE_LIMIT,
                str(payload.get("error") or "Submission exhausted process or memory limits."),
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )

        results = payload.get("results")
        if not isinstance(results, list) or len(results) != len(cases):
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                str(payload.get("error") or f"Incomplete test results ({len(results) if isinstance(results, list) else 0}/{len(cases)})."),
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )

        passed_count = 0
        had_runtime_err = False
        for case, item in zip(cases, results, strict=True):
            if not isinstance(item, Mapping) or not item.get("ok"):
                had_runtime_err = True
                continue
            if json_equal(item.get("value"), case.expected_json):
                passed_count += 1

        if had_runtime_err:
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                "Submission raised an unhandled runtime exception during test execution.",
                passed_tests=passed_count,
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        if passed_count == len(cases):
            return make_run(
                RunOutcome.PASSED,
                f"All {len(cases)} black-box tests passed.",
                passed_tests=passed_count,
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        return make_run(
            RunOutcome.FAILED_ASSERTIONS,
            f"Passed {passed_count}/{len(cases)} black-box tests.",
            passed_tests=passed_count,
            stdout_excerpt=stdout_text,
            stderr_excerpt=stderr_text,
        )

    @staticmethod
    def _grade_rust_outputs(
        *,
        cases: list[BlackBoxCase],
        out_dir: Path,
        rc: int,
        stdout_text: str,
        stderr_text: str,
        make_run: Any,
    ) -> Run:
        status_raw = _read_regular_file(out_dir / "status.txt", out_dir, max_bytes=1024)
        if status_raw is not None and status_raw.strip() == "compile_error":
            return make_run(
                RunOutcome.COMPILE_ERROR,
                "Rust compilation failed (rustc).",
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        if status_raw is None:
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                f"Rust runner exited without status (exit {rc}).",
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )

        passed_count = 0
        had_runtime_err = False
        had_resource_limit = False

        for idx, case in enumerate(cases):
            rc_raw = _read_regular_file(out_dir / f"case_{idx}.rc", out_dir, max_bytes=64)
            out_raw = _read_regular_file(out_dir / f"case_{idx}.out", out_dir, max_bytes=MAX_ACTUAL_JSON_BYTES)
            if rc_raw is None or out_raw is None:
                had_runtime_err = True
                continue
            try:
                case_rc = int(rc_raw.strip())
            except ValueError:
                had_runtime_err = True
                continue
            if case_rc == 137:
                had_resource_limit = True
                continue
            if case_rc != 0:
                had_runtime_err = True
                continue
            ok, parsed = _parse_rust_output(out_raw, case.expected_json)
            if ok and json_equal(parsed, case.expected_json):
                passed_count += 1

        if had_resource_limit:
            return make_run(
                RunOutcome.RESOURCE_LIMIT,
                "Compiled Rust binary hit container resource limit.",
                passed_tests=passed_count,
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        if had_runtime_err:
            return make_run(
                RunOutcome.RUNTIME_ERROR,
                "Compiled Rust binary exited with non-zero runtime status.",
                passed_tests=passed_count,
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        if passed_count == len(cases):
            return make_run(
                RunOutcome.PASSED,
                f"All {len(cases)} Rust black-box tests passed.",
                passed_tests=passed_count,
                stdout_excerpt=stdout_text,
                stderr_excerpt=stderr_text,
            )
        return make_run(
            RunOutcome.FAILED_ASSERTIONS,
            f"Passed {passed_count}/{len(cases)} Rust black-box tests.",
            passed_tests=passed_count,
            stdout_excerpt=stdout_text,
            stderr_excerpt=stderr_text,
        )
