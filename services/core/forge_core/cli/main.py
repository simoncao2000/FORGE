"""FORGE CLI implementing all SPEC Section 10.2 commands and A01-A32 verification."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import typing
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args, get_origin

from forge_core import __version__
from forge_core.agent_setup import (
    SKILL_AGENT_PATHS,
    SUPPORTED_AGENTS,
    atomic_write_text as _atomic_write_text,
    install_skill,
    plan_uninstall,
    run_uninstall,
    setup_agents,
    uninstall_skill,
)
from forge_core.config import resolve_docker_dir, resolve_repo_root, resolve_skill_path
from forge_core.errors import ForgeError
from forge_core.runner.isolation import check_isolation
from forge_core.services import ForgeService

_LOOPBACK_BIND_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_GATE_TEST_MAP: list[tuple[str, str, tuple[str, ...]]] = [
    ("A01", "Local operation with no model provider", ("test_a01_local_operation_without_model_provider",)),
    ("A02", "External agent drives a loop through the tool contract", ("test_a02_external_agent_drives_loop_through_tool_contract",)),
    ("A03", "Malformed agent proposal leaves no phantom state", ("test_a03_malformed_agent_proposal_leaves_no_phantom_state",)),
    ("A04", "Read-only repo import excluding symlinks & secrets", ("test_a04_readonly_repo_import_excludes_symlinks_and_secrets",)),
    ("A05", "Prompt injection treated strictly as untrusted data", ("test_a05_prompt_injection_data_only",)),
    ("A06", "Curriculum rejects cyclic & missing prerequisites", ("test_a06_curriculum_rejects_cyclic_and_missing_prerequisites",)),
    ("A07", "Independent mode blocks hints without explicit conversion", ("test_a07_independent_attempt_blocks_hint_unless_explicitly_converted",)),
    ("A08", "Revealed task recorded assisted without BKT/gate credit", ("test_a08_passed_revealed_task_recorded_assisted_no_bkt_or_gate",)),
    ("A09", "BKT correct practice update from default p0=0.25 -> 0.648", ("test_a09_bkt_correct_independent_practice_from_default",)),
    ("A10", "BKT incorrect practice update from default p0=0.25 -> 0.1552", ("test_a10_bkt_incorrect_independent_practice_from_default",)),
    ("A11", "BKT pure diagnostic update uses T=0 -> 0.60", ("test_a11_bkt_diagnostic_t_zero",)),
    ("A12", "Idempotent retry & regrade without double counting", ("test_a12_retry_and_regrade_no_double_count_deterministic_replay",)),
    ("A13", "High p without delayed evidence not independently demonstrated", ("test_a13_high_p_without_delayed_independent_evidence_not_demonstrated",)),
    ("A14", "Two distinct passes + delayed practical -> demonstrated & reset", ("test_a14_two_distinct_passes_delayed_practical_and_subsequent_failure_reset",)),
    ("A15", "Spaced review advancement, reset, overdue, DST & timezone", ("test_a15_spaced_review_advancement_reset_assisted_overdue_dst_and_timezone_change",)),
    ("A16", "Budgeted daily plan, override & 1,000-skill latency", ("test_a16_daily_plan_within_budget_override_and_1000_skill_latency",)),
    ("A17", "Isolated container blocks host reads, net, fork storm, floods", ("test_a17_isolation_and_limits",)),
    ("A18", "Missing isolation fails closed with manual unverified fallback", ("test_a18_missing_isolation_fails_closed",)),
    ("A19", "Lab quarantine rejects defective & malicious manifests", ("test_a19_quarantine_rejects_defective_and_malicious_labs",)),
    ("A20", "Forged stdout cannot pass black-box controller", ("test_a20_forged_stdout_cannot_pass",)),
    ("A21", "Infrastructure error keeps attempt retryable with zero penalty", ("test_a21_infra_error_preserves_retryable_state",)),
    ("A22", "Agent judgment cannot claim or override verification", ("test_a22_agent_judgment_cannot_claim_or_override_verification",)),
    ("A23", "Postgres RLS two-user isolation lab", ("test_a23_postgres_rls_pack_fixture_and_two_user_contract", "test_a23_postgres_rls_owner_and_cross_user")),
    ("A24", "Simulated AWS/PDFium labels vs real pypdfium2 execution", ("test_a24_simulated_labels_vs_real_pypdfium2_execution", "test_a24_simulated_and_real_pdfium_labels")),
    ("A25", "Rust compilation & isolated execution", ("test_a25_rust_solutions_compile_and_verify_negative_mutations", "test_ts_and_a25_rust_blackbox_execution")),
    ("A26", "Learning handoff export & read-only diff import", ("test_a26_handoff_and_diff_import_workflow",)),
    ("A27", "Portfolio evidence export citations & secret redaction", ("test_a27_portfolio_export_citations_and_redaction",)),
    ("A28", "Mid-session restart recovery & backup/restore", ("test_a28_restart_mid_session_and_backup_restore",)),
    ("A29", "Scoped deletion removes data & rebuilds derived views", ("test_a29_scoped_deletion_rebuilds_views",)),
    ("A30", "ML learning lab reproducibility & synthetic labeling", ("test_a30_ml_learning_lab_reproducibility_and_leak_free_metrics",)),
    ("A31", "Performance budgets (<10s cold start, <1s plan, <1 GiB RAM)", ("test_a31_performance_budgets",)),
]


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def _run_web_accessibility_check(repo_root: Path) -> tuple[str, str]:
    web_dir = repo_root / "apps" / "web"
    pkg_json = web_dir / "package.json"
    if not pkg_json.is_file():
        return "BLOCKED", "apps/web/package.json not present yet."
    pnpm_exe = shutil.which("pnpm")
    if pnpm_exe is None:
        return "BLOCKED", "pnpm executable not found on PATH."
    try:
        pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return "FAILED", f"Invalid apps/web/package.json: {exc}"
    scripts = pkg.get("scripts", {})
    if "test" not in scripts:
        return "BLOCKED", "apps/web/package.json defines no 'test' script."

    env = dict(os.environ)
    env["CI"] = "true"
    test_script = str(scripts["test"])
    cmd = [pnpm_exe, "exec", "vitest", "run"] if "vitest" in test_script and "run" not in test_script else [pnpm_exe, "test"]
    proc = subprocess.run(cmd, cwd=web_dir, capture_output=True, text=True, env=env, check=False)
    if proc.returncode == 0:
        return "PASSED", "apps/web accessibility & UI test suite passed."
    tail = (proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}")[-400:]
    return "FAILED", f"apps/web test suite failed: {tail}"


def _run_verify(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root()
    svc = ForgeService(forge_home=args.home, repo_root=repo_root)
    iso = check_isolation(svc.config.runner)

    env = dict(os.environ)
    core_path = str(repo_root / "services" / "core")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{core_path}{os.pathsep}{existing_pp}" if existing_pp else core_path
    env["FORGE_REPO_ROOT"] = str(repo_root)

    with tempfile.TemporaryDirectory(prefix="forge-verify-") as tmpdir:
        junit_path = Path(tmpdir) / "conformance.xml"
        cmd = [sys.executable, "-m", "pytest", "tests/conformance", f"--junitxml={junit_path}", "-q"]
        if not iso.available:
            cmd.extend(["-m", "not docker and not postgres"])

        proc = subprocess.run(cmd, cwd=repo_root, env=env, capture_output=True, text=True, check=False)
        test_outcomes: dict[str, tuple[str, str]] = {}
        if junit_path.is_file():
            tree = ET.parse(junit_path)
            for tc in tree.findall(".//testcase"):
                raw_name = tc.attrib.get("name", "")
                base_name = raw_name.split("[", 1)[0]
                failure = tc.find("failure")
                error = tc.find("error")
                skipped = tc.find("skipped")
                if failure is not None:
                    status = "FAILED"
                    msg = (failure.attrib.get("message") or failure.text or "").strip()
                elif error is not None:
                    status = "FAILED"
                    msg = (error.attrib.get("message") or error.text or "").strip()
                elif skipped is not None:
                    status = "BLOCKED"
                    msg = (skipped.attrib.get("message") or skipped.text or "skipped").strip()
                else:
                    status = "PASSED"
                    msg = "ok"
                prev = test_outcomes.get(base_name)
                if prev is None or status == "FAILED" or (prev[0] == "PASSED" and status == "BLOCKED"):
                    test_outcomes[base_name] = (status, msg)

    gates: list[dict[str, Any]] = []
    for gate_id, description, test_names in _GATE_TEST_MAP:
        statuses: list[str] = []
        details: list[str] = []
        for tname in test_names:
            st, msg = test_outcomes.get(
                tname,
                ("BLOCKED", "Blocked: required runtime/isolation unavailable" if not iso.available else "Test not executed"),
            )
            statuses.append(st)
            if st != "PASSED":
                details.append(f"{tname}: {msg}")

        if "FAILED" in statuses:
            gate_status = "FAILED"
        elif "BLOCKED" in statuses:
            gate_status = "BLOCKED"
        else:
            gate_status = "PASSED"

        gates.append(
            {
                "gate_id": gate_id,
                "description": description,
                "status": gate_status,
                "tests": list(test_names),
                "detail": "; ".join(details) if details else "All mapped tests passed.",
            }
        )

    a32_status, a32_detail = _run_web_accessibility_check(repo_root)
    gates.append(
        {
            "gate_id": "A32",
            "description": "Web UI keyboard & screen-reader accessibility workflow",
            "status": a32_status,
            "tests": ["apps/web"],
            "detail": a32_detail,
        }
    )

    counts = {
        "passed": sum(1 for g in gates if g["status"] == "PASSED"),
        "failed": sum(1 for g in gates if g["status"] == "FAILED"),
        "blocked": sum(1 for g in gates if g["status"] == "BLOCKED"),
        "total": len(gates),
    }
    report = {
        "gates": gates,
        "summary": counts,
        "docker_available": iso.available,
        "pytest_returncode": proc.returncode,
    }

    if args.json:
        _print_json(report)
    else:
        for g in gates:
            line = f"{g['gate_id']}  {g['status']:<7}  {g['description']}"
            if g["status"] != "PASSED":
                line += f"  [{g['detail']}]"
            print(line)
        print(
            f"\nSummary: {counts['passed']} PASSED, {counts['failed']} FAILED, "
            f"{counts['blocked']} BLOCKED (total {counts['total']})"
        )

    if counts["failed"] > 0 or (proc.returncode not in (0, 5) and counts["passed"] == 0):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forge", description="FORGE — Adaptive Engineering Mentor CLI")
    parser.add_argument("--version", action="version", version=f"forge {__version__}")
    parser.add_argument("--home", type=Path, default=None, help="Override FORGE_HOME data directory.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="Initialize an empty local FORGE workspace, DB, and config.")

    serve_p = subparsers.add_parser("serve", help="Start local loopback FORGE API & web UI server.")
    serve_p.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=8420, help="Bind port (default: 8420).")

    doc_p = subparsers.add_parser("doctor", help="Inspect toolchains, Docker isolation, and DB status.")
    doc_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    proj_p = subparsers.add_parser("project", help="Import or refresh local Git repositories read-only.")
    proj_sub = proj_p.add_subparsers(dest="project_cmd", required=True)
    proj_add = proj_sub.add_parser("add", help="Import a local repository read-only.")
    proj_add.add_argument("path", type=Path, help="Local repository directory.")
    proj_add.add_argument("--alias", default=None, help="Optional project alias.")
    proj_add.add_argument("--ticket", default=None, help="Optional problem statement for initial skill mapping.")
    proj_ref = proj_sub.add_parser("refresh", help="Refresh an existing repository snapshot.")
    proj_ref.add_argument("project_id", help="Project ID to refresh.")

    learn_p = subparsers.add_parser("learn", help="Start a focused learning session on a skill topic.")
    learn_p.add_argument("--topic", required=True, help="Skill ID to study.")
    learn_p.add_argument("--minutes", type=int, default=30, help="Session time budget in minutes.")

    mission_p = subparsers.add_parser("mission", help="Compute daily learning mission plan.")
    mission_p.add_argument("--minutes", type=int, default=60, help="Available study minutes.")
    mission_p.add_argument("--project", default=None, help="Optional project ID filter.")
    mission_p.add_argument("--override-blocked", action="store_true", help="Include prerequisite-blocked tasks.")
    mission_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    rev_p = subparsers.add_parser("review", help="List scheduled and due spaced reviews.")
    rev_p.add_argument("--due", action="store_true", help="Show due reviews prominently.")
    rev_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    iv_p = subparsers.add_parser("interview", help="Start an independent interview session.")
    iv_p.add_argument("--project", default=None, help="Optional project ID context.")
    iv_p.add_argument("--minutes", type=int, default=20, help="Interview budget in minutes.")
    iv_p.add_argument("--scenario", default=None, help="Optional scenario ID.")

    handoff_p = subparsers.add_parser("handoff", help="Export Markdown implementation handoff contract.")
    handoff_p.add_argument("project_id", help="Project ID for the handoff.")
    handoff_p.add_argument("--ticket", default="Implementation Handoff", help="Ticket title / problem text.")
    handoff_p.add_argument("--out", required=True, type=Path, help="Output Markdown path.")

    diff_p = subparsers.add_parser("import-diff", help="Import an external commit diff read-only.")
    diff_p.add_argument("project_id", help="Project ID.")
    diff_p.add_argument("--commit", required=True, help="Git commit SHA or ref.")
    diff_p.add_argument("--report", default=None, help="Optional external agent test report text.")

    ev_p = subparsers.add_parser("evidence", help="Evidence journal operations.")
    ev_sub = ev_p.add_subparsers(dest="evidence_cmd", required=True)
    ev_exp = ev_sub.add_parser("export", help="Export redacted, cited portfolio evidence.")
    ev_exp.add_argument("--project", default=None, help="Optional project ID filter.")
    ev_exp.add_argument("--out", required=True, type=Path, help="Output file path.")
    ev_exp.add_argument("--format", choices=("md", "json"), default=None, help="Export format.")
    ev_exp.add_argument("--include-unverified", action="store_true", help="Include assisted/unverified items.")

    bkp_p = subparsers.add_parser("backup", help="Create an atomic SQLite backup.")
    bkp_p.add_argument("--out", required=True, type=Path, help="Destination backup file path.")

    rst_p = subparsers.add_parser("restore", help="Restore local database from an atomic backup.")
    rst_p.add_argument("--in", dest="in_path", required=True, type=Path, help="Source backup file path.")
    rst_p.add_argument("--yes", action="store_true", help="Confirm overwriting active local database.")

    del_p = subparsers.add_parser("delete", help="Delete scoped learner/project/skill evidence.")
    del_p.add_argument("--project", default=None, help="Project ID scope to delete.")
    del_p.add_argument("--skill", default=None, help="Skill ID scope to delete.")
    del_p.add_argument("--all", action="store_true", help="Delete entire learner record and all evidence.")
    del_p.add_argument("--yes", action="store_true", help="Confirm destructive deletion.")

    ver_p = subparsers.add_parser("verify", help="Run conformance suite and report A01-A32 gates.")
    ver_p.add_argument("--json", action="store_true", help="Emit JSON report.")

    content_p = subparsers.add_parser("content", help="Manage persisted curriculum content and migrations.")
    content_sub = content_p.add_subparsers(dest="content_cmd", required=True)
    purge_p = content_sub.add_parser(
        "purge-preloaded",
        help="Safely remove untouched preloaded pack content while keeping items with learner history.",
    )
    purge_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview counts of items that would be deleted or kept (default when --yes is not passed).",
    )
    purge_p.add_argument(
        "--yes",
        action="store_true",
        help="Create a backup via backup_data and apply the purge.",
    )
    purge_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    subparsers.add_parser("mcp", help="Serve FORGE agent tools over stdio (Model Context Protocol).")
    tool_p = subparsers.add_parser("tool", help="Call one agent tool directly; JSON output. Omit name to list.")
    tool_p.add_argument("name", nargs="?", default=None, help="Tool name, e.g. forge_get_mission.")
    tool_p.add_argument("args", nargs="*", metavar="key=value", help="Tool arguments; values parse as JSON if valid.")

    skill_p = subparsers.add_parser("skill", help="Print, install, or remove the portable FORGE agent skill (SKILL.md).")
    skill_target = skill_p.add_mutually_exclusive_group()
    skill_target.add_argument(
        "--install",
        choices=SUPPORTED_AGENTS,
        default=None,
        help="Install SKILL.md into the given agent's local skills directory.",
    )
    skill_target.add_argument(
        "--uninstall",
        choices=SUPPORTED_AGENTS,
        default=None,
        help="Remove SKILL.md from the given agent's local skills directory.",
    )
    skill_target.add_argument("--out", type=Path, default=None, help="Write SKILL.md to a custom destination path.")

    setup_p = subparsers.add_parser("setup", help="Auto-detect coding agents and configure FORGE MCP + SKILL.md.")
    setup_p.add_argument(
        "--agent",
        action="append",
        choices=(*SUPPORTED_AGENTS, "all"),
        default=None,
        help="Target agent(s) to configure (repeatable). Defaults to auto-detected installed agents.",
    )
    setup_p.add_argument("--forge-bin", default=None, help="Explicit path to the forge executable for MCP config.")
    setup_p.add_argument("--skip-mcp", action="store_true", help="Skip MCP server registration.")
    setup_p.add_argument("--skip-skill", action="store_true", help="Skip SKILL.md installation.")
    setup_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    uninstall_p = subparsers.add_parser(
        "uninstall",
        help="Disconnect FORGE from coding agents and optionally purge learner data and runner images.",
    )
    uninstall_p.add_argument(
        "--agent",
        action="append",
        choices=(*SUPPORTED_AGENTS, "all"),
        default=None,
        help="Target agent(s) to disconnect (repeatable). Defaults to all supported agents.",
    )
    uninstall_p.add_argument("--yes", action="store_true", help="Apply uninstall actions (defaults to dry-run preview).")
    uninstall_p.add_argument("--dry-run", action="store_true", help="Preview uninstall actions without changing files.")
    uninstall_p.add_argument(
        "--agents-only",
        action="store_true",
        help="Disconnect agent MCP configs and SKILL.md only (used when package removal is handled externally).",
    )
    uninstall_p.add_argument(
        "--purge-data",
        action="store_true",
        help="Also delete forge.db and config.yaml inside FORGE_HOME.",
    )
    uninstall_p.add_argument(
        "--remove-runners",
        action="store_true",
        help="Also remove built FORGE Docker runner images (keeps shared postgres:16).",
    )
    uninstall_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    runners_p = subparsers.add_parser("runners", help="Manage isolated Docker runner images.")
    runners_sub = runners_p.add_subparsers(dest="runners_cmd", required=True)
    runners_build = runners_sub.add_parser("build", help="Build pinned Python/Node and Rust runner images.")
    runners_build.add_argument("--no-cache", action="store_true", help="Pass --no-cache to docker build.")
    runners_build.add_argument("--with-postgres", action="store_true", help="Also pull postgres:16 for RLS labs.")
    runners_build.add_argument("--manifest", type=Path, default=None, help="Optional JSON path to record image digests.")

    return parser


def _run_skill(args: argparse.Namespace) -> int:
    if args.uninstall is not None:
        res = uninstall_skill(args.uninstall)
        _print_json({"uninstalled": res["path"], "agent": args.uninstall, "status": res["status"]})
        return 0
    if args.install is not None:
        try:
            dest = install_skill(args.install)
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        _print_json({"installed": str(dest), "agent": args.install})
        return 0
    skill_path = resolve_skill_path()
    if skill_path is None:
        print("FORGE SKILL.md could not be located in this checkout or installed package.", file=sys.stderr)
        return 1
    content = skill_path.read_text(encoding="utf-8")
    if args.out is not None:
        dest = args.out.expanduser().resolve()
        _atomic_write_text(dest, content)
        _print_json({"installed": str(dest), "agent": None})
        return 0
    sys.stdout.write(content)
    if not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def _run_setup(args: argparse.Namespace) -> int:
    report = setup_agents(
        args.agent,
        forge_bin=args.forge_bin,
        install_mcp=not args.skip_mcp,
        install_skills=not args.skip_skill,
    )
    if args.json:
        _print_json(report)
    else:
        targets = report["target_agents"]
        if not targets:
            print("No supported coding agents detected automatically.")
            print("Specify one explicitly with: forge setup --agent claude-code|codex|opencode|antigravity")
        else:
            print(f"FORGE agent setup (binary: {report['forge_bin']}):")
            for agent, entry in report["agents"].items():
                mcp_info = entry["mcp"]
                skill_info = entry["skill"]
                print(f"  - {agent}: mcp={mcp_info['status']}, skill={skill_info['status']}")
                if mcp_info.get("hint"):
                    print(f"      hint: {mcp_info['hint']}")
                if mcp_info.get("detail"):
                    print(f"      detail: {mcp_info['detail']}")
    has_error = any(
        entry[part].get("status") == "error"
        for entry in report["agents"].values()
        for part in ("mcp", "skill")
    )
    return 1 if has_error else 0


def _run_uninstall(args: argparse.Namespace) -> int:
    dry_run = bool(args.dry_run or not args.yes)
    kwargs: dict[str, Any] = {
        "agents": args.agent,
        "forge_home": args.home,
        "purge_data": args.purge_data,
        "remove_runners": args.remove_runners,
        "agents_only": args.agents_only,
    }
    report = plan_uninstall(**kwargs) if dry_run else run_uninstall(**kwargs)
    if args.json:
        _print_json(report)
    else:
        mode = "DRY RUN (pass --yes to apply)" if dry_run else "APPLIED"
        print(f"FORGE uninstall ({mode})")
        for agent, entry in report["agents"].items():
            print(f"  - {agent}: mcp={entry['mcp']['status']}, skill={entry['skill']['status']}")
            if entry["mcp"].get("detail"):
                print(f"      detail: {entry['mcp']['detail']}")
        data_info = report["data"]
        print(f"  Data ({data_info['forge_home']}): {data_info['action']}")
        if data_info["action"] in {"preserve", "preserved"} and data_info.get("files", data_info.get("preserved_files")):
            print("    (pass --purge-data to delete forge.db and config.yaml)")
        run_info = report["runners"]
        print(f"  Docker runners: {run_info['action']}")
        for tag, state in run_info.get("images", {}).items():
            print(f"    - {tag}: {state}")
        if run_info.get("note"):
            print(f"    ({run_info['note']})")
    has_error = any(entry["mcp"].get("status") == "error" for entry in report["agents"].values())
    return 1 if has_error else 0


def _inspect_docker_image(tag: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["docker", "image", "inspect", tag, "--format", "{{json .}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to inspect built image {tag}: {proc.stderr.strip() or proc.stdout.strip()}")
    data = json.loads(proc.stdout)
    repo_digests = data.get("RepoDigests") or []
    image_id = str(data.get("Id", ""))
    return {
        "tag": tag,
        "id": image_id,
        "repo_digests": repo_digests,
        "digest": repo_digests[0] if repo_digests else image_id,
        "architecture": data.get("Architecture", ""),
        "os": data.get("Os", ""),
        "created": data.get("Created", ""),
    }


def _run_runners_build(args: argparse.Namespace) -> int:
    docker_dir = resolve_docker_dir()
    if docker_dir is None:
        print("Runner Dockerfiles could not be located in this checkout or installed package.", file=sys.stderr)
        return 1
    if shutil.which("docker") is None:
        print("Docker CLI not found on PATH.", file=sys.stderr)
        return 1
    info_proc = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True)
    if info_proc.returncode != 0:
        detail = info_proc.stderr.strip() or info_proc.stdout.strip()
        print(f"Docker daemon is unreachable: {detail}", file=sys.stderr)
        return 1

    images = (
        ("forge-runner-polyglot:v1", docker_dir / "Dockerfile.polyglot"),
        ("forge-runner-rust:v1", docker_dir / "Dockerfile.rust"),
    )
    records: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="forge-docker-ctx-") as empty_ctx:
        for tag, dockerfile in images:
            if not dockerfile.is_file():
                print(f"Missing Dockerfile: {dockerfile}", file=sys.stderr)
                return 1
            cmd = ["docker", "build", "-f", str(dockerfile), "-t", tag]
            if args.no_cache:
                cmd.append("--no-cache")
            cmd.append(empty_ctx)
            print(f"[forge runners] Building {tag} from {dockerfile.name}...", file=sys.stderr, flush=True)
            proc = subprocess.run(cmd, stdout=sys.stderr, check=False)
            if proc.returncode != 0:
                print(f"docker build failed for {tag} (exit code {proc.returncode}).", file=sys.stderr)
                return 1
            records[tag] = _inspect_docker_image(tag)

    if args.with_postgres:
        print("[forge runners] Pulling postgres:16...", file=sys.stderr, flush=True)
        pull_proc = subprocess.run(["docker", "pull", "postgres:16"], stdout=sys.stderr, check=False)
        if pull_proc.returncode != 0:
            print(f"docker pull postgres:16 failed (exit code {pull_proc.returncode}).", file=sys.stderr)
            return 1

    pg_proc = subprocess.run(
        ["docker", "image", "inspect", "postgres:16", "--format", "{{json .}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if pg_proc.returncode == 0:
        records["postgres:16"] = _inspect_docker_image("postgres:16")

    manifest = {
        "built_at": datetime.now(UTC).isoformat(),
        "docker_version": info_proc.stdout.strip(),
        "images": records,
    }
    if args.manifest is not None:
        _atomic_write_text(args.manifest.expanduser().resolve(), json.dumps(manifest, indent=2) + "\n")
    _print_json(manifest)
    return 0


def _is_string_param(annotation: object) -> bool:
    if annotation is str:
        return True
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        args = get_args(annotation)
        return bool(args) and _is_string_param(args[0])
    if origin in (typing.Union, getattr(typing, "UnionType", type(int | str))):
        non_none = [arg for arg in get_args(annotation) if arg is not type(None)]
        return bool(non_none) and all(_is_string_param(arg) for arg in non_none)
    return False


def _parse_tool_args(pairs: list[str], fn: Any | None = None) -> dict[str, Any]:
    hints: dict[str, Any] = {}
    if fn is not None:
        try:
            hints = typing.get_type_hints(fn, include_extras=False)
        except Exception:
            hints = {}
    parsed: dict[str, Any] = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep or not key:
            raise ValueError(f"Expected key=value, got '{pair}'.")
        if key in hints and _is_string_param(hints[key]):
            parsed[key] = raw
            continue
        try:
            parsed[key] = json.loads(raw)
        except json.JSONDecodeError:
            parsed[key] = raw
    return parsed


def _run_tool(args: argparse.Namespace) -> int:
    from pydantic import ValidationError as ArgumentError

    from forge_core.mcp.server import bind_tool
    from forge_core.mcp.tools import TOOLS

    if args.name is None:
        _print_json({name: (fn.__doc__ or "").splitlines()[0] for name, fn in TOOLS.items()})
        return 0
    fn = TOOLS.get(args.name)
    if fn is None:
        print(f"Unknown tool '{args.name}'. Run 'forge tool' to list tools.", file=sys.stderr)
        return 2
    try:
        kwargs = _parse_tool_args(args.args, fn)
        _print_json(bind_tool(fn, ForgeService(forge_home=args.home))(**kwargs))
    except (ValueError, ArgumentError) as exc:
        print(f"Invalid arguments: {exc}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "verify":
            return _run_verify(args)
        if args.command == "mcp":
            from forge_core.mcp.server import run_stdio

            run_stdio(args.home)
            return 0
        if args.command == "tool":
            return _run_tool(args)
        if args.command == "skill":
            return _run_skill(args)
        if args.command == "setup":
            return _run_setup(args)
        if args.command == "uninstall":
            return _run_uninstall(args)
        if args.command == "runners" and args.runners_cmd == "build":
            return _run_runners_build(args)

        svc = ForgeService(forge_home=args.home)

        if args.command == "init":
            _print_json(svc.init_workspace())
            return 0

        if args.command == "serve":
            import uvicorn

            from forge_core.api.app import create_app

            host_norm = args.host.strip().lower().strip("[]")
            if host_norm not in _LOOPBACK_BIND_HOSTS:
                print(
                    f"Refusing non-loopback bind host '{args.host}'. FORGE v1 only binds to loopback (127.0.0.1 / localhost / ::1).",
                    file=sys.stderr,
                )
                return 2
            app = create_app(svc)
            uvicorn.run(app, host=args.host, port=args.port)
            return 0

        if args.command == "doctor":
            report = svc.doctor()
            if args.json:
                _print_json(report)
            else:
                print(f"FORGE Doctor Status: {report['status'].upper()}")
                print(f"Python: {report['python']['version']} ({report['python']['executable']})")
                print(f"SQLite: {report['sqlite']['version']} (FTS5={report['sqlite']['fts5']})")
                print(f"Data Dir: {report['data_dir']['path']} (writable={report['data_dir']['writable']})")
                iso = report["runner_isolation"]
                print(f"Runner Isolation: available={iso['available']} runtime={iso['runtime']}")
                for img, ready in iso["images_ready"].items():
                    digest = iso["image_digests"].get(img, "missing")
                    print(f"  - {img}: ready={ready} digest={digest}")
                if report["remediation"]:
                    print("Remediation:")
                    for hint in report["remediation"]:
                        print(f"  * {hint}")
            return 0

        if args.command == "project":
            if args.project_cmd == "add":
                _print_json(svc.add_project(args.path, alias=args.alias, ticket_text=args.ticket))
                return 0
            if args.project_cmd == "refresh":
                _print_json(svc.refresh_project(args.project_id))
                return 0

        if args.command == "learn":
            _print_json(svc.start_session(budget_minutes=args.minutes, topic=args.topic))
            return 0

        if args.command == "mission":
            mission = svc.get_mission(
                minutes=args.minutes,
                project_id=args.project,
                override_blocked=args.override_blocked,
            )
            if args.json:
                _print_json(mission)
            else:
                print(f"Daily Mission ({mission['available_minutes']} min)")
                rec = mission.get("recommended_next")
                if rec:
                    print(
                        f"Recommended Next: {rec['skill_id']} ({rec['exercise_version_id']}, "
                        f"{rec['expected_minutes']}m) — {rec['reason']}"
                    )
                else:
                    print("Recommended Next: none")
                print(f"Plan tasks: {len(mission['plan']['tasks'])} ({mission['plan']['total_minutes']}m)")
                for task in mission["plan"]["tasks"]:
                    print(f"  - {task['skill_id']} [{task['expected_minutes']}m] ({task['reason']})")
            return 0

        if args.command == "review":
            reviews = svc.list_due_reviews()
            if args.json:
                _print_json(reviews)
            else:
                items = reviews["due"] if args.due else [*reviews["due"], *reviews["upcoming"]]
                print(f"Reviews ({reviews['timezone']}, today={reviews['today_local']}): {len(reviews['due'])} due")
                for item in items:
                    print(
                        f"  - {item['skill_id']}: due={item['due_local_date']} state={item['state']} "
                        f"(overdue={item['overdue_days']}d)"
                    )
            return 0

        if args.command == "interview":
            _print_json(
                svc.start_interview(
                    project_id=args.project,
                    minutes=args.minutes,
                    scenario_id=args.scenario,
                )
            )
            return 0

        if args.command == "handoff":
            res = svc.export_handoff(
                args.project_id,
                ticket_title=args.ticket,
                problem_statement=args.ticket,
            )
            _atomic_write_text(args.out, res["markdown"])
            _print_json({"project_id": res["project_id"], "snapshot_id": res["snapshot_id"], "out": str(args.out)})
            return 0

        if args.command == "import-diff":
            _print_json(
                svc.import_diff(
                    args.project_id,
                    args.commit,
                    reported_test_output=args.report,
                )
            )
            return 0

        if args.command == "evidence" and args.evidence_cmd == "export":
            res = svc.export_portfolio(
                project_id=args.project,
                include_unverified=args.include_unverified,
            )
            fmt = args.format or ("json" if args.out.suffix.lower() == ".json" else "md")
            content = json.dumps(res["json_data"], indent=2) + "\n" if fmt == "json" else res["markdown"]
            _atomic_write_text(args.out, content)
            _print_json({"out": str(args.out), "format": fmt, "claims_count": len(res["claims"])})
            return 0

        if args.command == "backup":
            _print_json(svc.backup_data(args.out))
            return 0

        if args.command == "restore":
            if not args.yes:
                print("Refusing destructive restore without --yes confirmation.", file=sys.stderr)
                return 2
            _print_json(svc.restore_data(args.in_path))
            return 0

        if args.command == "content" and args.content_cmd == "purge-preloaded":
            dry_run = True if args.dry_run or not args.yes else False
            report = svc.purge_preloaded_content(dry_run=dry_run)
            if args.json:
                _print_json(report)
            else:
                mode = "DRY RUN" if dry_run else "APPLIED"
                counts_key = "would_delete" if dry_run else "deleted"
                del_counts = report[counts_key]
                kept_counts = report["kept_legacy_pack"]
                print(f"FORGE purge-preloaded ({mode})")
                if report.get("backup_path"):
                    print(f"Backup written: {report['backup_path']}")
                print(
                    f"  {'Would delete' if dry_run else 'Deleted'}: "
                    f"{del_counts['skills']} skills, {del_counts['exercises']} exercises, {del_counts['sources']} pack sources"
                )
                print(
                    f"  Kept (legacy_pack with history): "
                    f"{kept_counts['skills']} skills, {kept_counts['exercises']} exercises"
                )
                if dry_run:
                    print("Run with --yes to back up the database and apply this purge.")
            return 0

        if args.command == "delete":
            if not args.yes:
                print("Refusing destructive deletion without --yes confirmation.", file=sys.stderr)
                return 2
            _print_json(
                svc.delete_data(
                    project_id=args.project,
                    skill_id=args.skill,
                    delete_learner=args.all,
                    confirm=True,
                )
            )
            return 0

    except ForgeError as exc:
        print(f"Error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
