"""Cited, redacted portfolio evidence exporter in Markdown and JSON (SPEC Section 2.5, A27)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from forge_core.domain.models import (
    AssistanceMode,
    Attempt,
    Decision,
    ExerciseVersion,
    Grade,
    HintLevel,
    Learner,
    LearningEvent,
    MasteryLabel,
    MasteryView,
    Project,
    Review,
    Run,
    RunOutcome,
    SelfAttestation,
    VerificationKind,
)
from forge_core.projects.indexer import redact_secrets as redact_secret_text

_INTEGRITY_NOTICE = (
    "Every factual claim cites recorded FORGE evidence IDs. Simulated environments are explicitly "
    "labeled and are not live-service/library verifications. Assisted or unverified tasks are "
    "separated from independent verified execution. No synthetic benchmarks or unverified authorship claims."
)


class PortfolioClaim(BaseModel):
    """Single factual portfolio claim strictly anchored to recorded evidence IDs."""

    claim_id: str
    category: Literal[
        "verified_execution",
        "simulated_environment",
        "rubric_assessment",
        "architecture_decision",
        "assisted_or_unverified",
    ]
    skill_id: str | None = None
    statement: str
    evidence_ids: list[str] = Field(min_length=1)
    simulation_label: str | None = None
    test_author: str | None = None
    verified: bool = False


class PortfolioExport(BaseModel):
    """Editable, redacted portfolio evidence export in both Markdown and JSON."""

    learner_id: str
    project_id: str | None = None
    generated_at: str
    editable: bool = True
    redacted: bool = True
    redaction_count: int = 0
    claims: list[PortfolioClaim] = Field(default_factory=list)
    verified_execution: list[PortfolioClaim] = Field(default_factory=list)
    simulated_environment: list[PortfolioClaim] = Field(default_factory=list)
    assisted_unverified: list[PortfolioClaim] = Field(default_factory=list)
    markdown: str
    json_data: dict[str, Any] = Field(default_factory=dict)

    def with_edits(
        self,
        *,
        markdown: str | None = None,
        json_data: dict[str, Any] | None = None,
        redact_secrets: bool = True,
    ) -> PortfolioExport:
        """Return an editable preview copy with optional secret redaction re-applied."""
        updated_md = self.markdown if markdown is None else markdown
        updated_json = copy.deepcopy(self.json_data if json_data is None else json_data)
        redactions = self.redaction_count
        if redact_secrets:
            updated_md, md_hits = redact_secret_text(updated_md)
            updated_json, json_hits = _redact_structure(updated_json)
            redactions += md_hits + json_hits
        return self.model_copy(
            update={
                "markdown": updated_md,
                "json_data": updated_json,
                "redacted": redact_secrets,
                "redaction_count": redactions,
            }
        )


def _redact_structure(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        return redact_secret_text(value)
    if isinstance(value, list):
        total = 0
        out: list[Any] = []
        for item in value:
            cleaned, hits = _redact_structure(item)
            out.append(cleaned)
            total += hits
        return out, total
    if isinstance(value, dict):
        total = 0
        out_dict: dict[Any, Any] = {}
        for k, v in value.items():
            cleaned, hits = _redact_structure(v)
            out_dict[k] = cleaned
            total += hits
        return out_dict, total
    return value, 0


def _effective_grades(grades: list[Grade]) -> dict[str, Grade]:
    superseded = {g.supersedes_grade_id for g in grades if g.supersedes_grade_id}
    effective: dict[str, Grade] = {}
    for grade in sorted(grades, key=lambda g: (g.created_at, g.grade_id)):
        if grade.grade_id in superseded:
            continue
        effective[grade.attempt_id] = grade
    return effective


def _is_assisted_attempt(attempt: Attempt) -> bool:
    return (
        attempt.is_assisted
        or attempt.solution_revealed
        or attempt.highest_hint_level != HintLevel.H0
        or attempt.mode in (AssistanceMode.TUTOR, AssistanceMode.BUILD)
        or attempt.self_attestation not in (SelfAttestation.INDEPENDENT, SelfAttestation.DOCS_ONLY)
    )


def _select_run(attempt_runs: list[Run]) -> Run | None:
    if not attempt_runs:
        return None
    passing = [r for r in attempt_runs if r.outcome == RunOutcome.PASSED]
    return passing[-1] if passing else attempt_runs[-1]


def _render_markdown(
    *,
    learner: Learner,
    project: Project | None,
    generated_at: str,
    verified_claims: list[PortfolioClaim],
    simulated_claims: list[PortfolioClaim],
    rubric_claims: list[PortfolioClaim],
    decision_claims: list[PortfolioClaim],
    assisted_claims: list[PortfolioClaim],
    skill_summaries: list[dict[str, Any]],
    decisions: list[Decision],
    reviews: list[Review],
    include_unverified: bool,
    excluded_unverified_count: int,
) -> str:
    lines: list[str] = [
        f"# FORGE Evidence Portfolio — `{learner.learner_id}`",
        "",
        f"- Generated At: `{generated_at}`",
        f"- Project: `{project.project_id}` (`{project.root_alias}`)" if project else "- Project: none",
        f"- Integrity Notice: {_INTEGRITY_NOTICE}",
        "",
        "## Verified Independent Execution",
    ]
    if verified_claims:
        for c in verified_claims:
            author_note = f" [test author: {c.test_author}]" if c.test_author else ""
            lines.append(
                f"- [{c.claim_id}] ({c.skill_id}){author_note} {c.statement} [evidence: {', '.join(c.evidence_ids)}]"
            )
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Simulated Environment Evidence"])
    if simulated_claims:
        for c in simulated_claims:
            sim = c.simulation_label or "simulated_environment"
            author_note = f" [test author: {c.test_author}]" if c.test_author else ""
            lines.append(
                f"- [{c.claim_id}] ({c.skill_id}) [SIMULATED: {sim}]{author_note} {c.statement} "
                f"[evidence: {', '.join(c.evidence_ids)}]"
            )
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Rubric Assessments (Non-Runner)"])
    if rubric_claims:
        for c in rubric_claims:
            lines.append(f"- [{c.claim_id}] ({c.skill_id}) {c.statement} [evidence: {', '.join(c.evidence_ids)}]")
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Skill Mastery Summary (Evidence-Backed Only)"])
    if skill_summaries:
        for s in skill_summaries:
            sim_suffix = (
                f" [SIMULATED: {', '.join(s['simulation_labels'])}]"
                if s.get("simulation_labels")
                else ""
            )
            lines.append(
                f"- `{s['skill_id']}`: state={s['policy_state']}, p={s['p']:.3f}{sim_suffix}, "
                f"evidence=[{', '.join(s['evidence_ids'])}]"
            )
    else:
        lines.append("- No evidence-backed skill masteries recorded.")

    lines.extend(["", "## Architecture Decisions"])
    if decisions:
        dec_map = {c.evidence_ids[0]: c for c in decision_claims if c.evidence_ids}
        for d in decisions:
            claim = dec_map.get(d.decision_id)
            ev_list = claim.evidence_ids if claim else [d.decision_id]
            lines.append(
                f"- `{d.decision_id}`: {d.question} -> **{d.chosen_option}** "
                f"(Rationale: {d.learner_rationale}) [evidence: {', '.join(ev_list)}]"
            )
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Assisted / Unverified Work"])
    if include_unverified:
        if assisted_claims:
            for c in assisted_claims:
                sim_note = f" [SIMULATED: {c.simulation_label}]" if c.simulation_label else ""
                lines.append(
                    f"- [{c.claim_id}] ({c.skill_id}){sim_note} [ASSISTED/UNVERIFIED] {c.statement} "
                    f"[evidence: {', '.join(c.evidence_ids)}]"
                )
        else:
            lines.append("- None recorded.")
    else:
        lines.append(
            f"- Excluded from achievement export ({excluded_unverified_count} assisted/unverified item(s) omitted)."
        )

    lines.extend(["", "## Review Schedule"])
    if reviews:
        for rev in sorted(reviews, key=lambda r: (r.due_local_date, r.skill_id)):
            lines.append(
                f"- `{rev.skill_id}`: due `{rev.due_local_date}` ({rev.timezone}), state={rev.state.value}"
            )
    else:
        lines.append("- None scheduled.")

    lines.append("")
    return "\n".join(lines)


def export_portfolio_evidence(
    learner: Learner,
    *,
    project: Project | None = None,
    masteries: list[MasteryView],
    attempts: list[Attempt],
    runs: list[Run],
    grades: list[Grade],
    decisions: list[Decision],
    reviews: list[Review],
    events: list[LearningEvent],
    exercises: Mapping[str, ExerciseVersion] | None = None,
    redact_secrets: bool = True,
    include_unverified: bool = False,
) -> PortfolioExport:
    """Export cited, redacted portfolio evidence as Markdown and JSON without inventing claims."""
    generated_at = datetime.now(UTC).isoformat()
    effective_grades = _effective_grades(grades)
    runs_by_attempt: dict[str, list[Run]] = {}
    for run in sorted(runs, key=lambda r: (r.created_at, r.run_id)):
        runs_by_attempt.setdefault(run.attempt_id, []).append(run)

    known_evidence_ids: set[str] = (
        {a.attempt_id for a in attempts}
        | {r.run_id for r in runs}
        | {g.grade_id for g in effective_grades.values()}
        | {d.decision_id for d in decisions}
        | {e.event_id for e in events}
    )

    verified_claims: list[PortfolioClaim] = []
    simulated_claims: list[PortfolioClaim] = []
    rubric_claims: list[PortfolioClaim] = []
    decision_claims: list[PortfolioClaim] = []
    assisted_claims: list[PortfolioClaim] = []
    excluded_unverified_count = 0
    verified_run_or_grade_ids: set[str] = set()
    simulated_labels_by_id: dict[str, str] = {}

    for idx, attempt in enumerate(sorted(attempts, key=lambda a: (a.created_at, a.attempt_id)), start=1):
        grade = effective_grades.get(attempt.attempt_id)
        run = _select_run(runs_by_attempt.get(attempt.attempt_id, []))
        assisted = _is_assisted_attempt(attempt)
        grade_passed = (
            grade is not None
            and grade.result == "pass"
            and grade.correct is True
            and not grade.provisional
            and not grade.disagreement_flag
        )

        ev_ids = [attempt.attempt_id]
        if run is not None:
            ev_ids.append(run.run_id)
        if grade is not None:
            ev_ids.append(grade.grade_id)
        ex_obj = exercises.get(attempt.exercise_version_id) if exercises else None
        test_author = (run.test_author if run and run.test_author else None) or (
            ex_obj.author if ex_obj is not None else None
        )

        if run is not None and run.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT:
            sim_label = run.simulation_label or "simulated_environment"
            for eid in ev_ids:
                simulated_labels_by_id[eid] = sim_label
            if not assisted and grade_passed and run.outcome == RunOutcome.PASSED:
                simulated_claims.append(
                    PortfolioClaim(
                        claim_id=f"claim-sim-{idx}",
                        category="simulated_environment",
                        skill_id=attempt.skill_id,
                        statement=(
                            f"Passed simulated task for '{attempt.skill_id}' ({sim_label}; "
                            f"{run.passed_tests}/{run.total_tests} checks, not live service/library verification)."
                        ),
                        evidence_ids=ev_ids,
                        simulation_label=sim_label,
                        test_author=test_author,
                        verified=False,
                    )
                )
            else:
                excluded_unverified_count += 1
                if include_unverified:
                    assisted_claims.append(
                        PortfolioClaim(
                            claim_id=f"claim-unv-{idx}",
                            category="assisted_or_unverified",
                            skill_id=attempt.skill_id,
                            statement=(
                                f"Assisted or unverified simulated attempt for '{attempt.skill_id}' "
                                f"(mode={attempt.mode.value}, outcome={run.outcome.value})."
                            ),
                            evidence_ids=ev_ids,
                            simulation_label=sim_label,
                            test_author=test_author,
                            verified=False,
                        )
                    )
            continue

        if (
            run is not None
            and run.verification_kind in (VerificationKind.VERIFIED_EXECUTION, VerificationKind.REAL_LIBRARY_EXECUTION)
            and run.outcome == RunOutcome.PASSED
            and not assisted
            and grade_passed
        ):
            verified_run_or_grade_ids.update(ev_ids)
            verified_claims.append(
                PortfolioClaim(
                    claim_id=f"claim-ver-{idx}",
                    category="verified_execution",
                    skill_id=attempt.skill_id,
                    statement=(
                        f"Independently passed isolated execution for '{attempt.skill_id}' "
                        f"({run.passed_tests}/{run.total_tests} tests via {run.runner_identity})."
                    ),
                    evidence_ids=ev_ids,
                    test_author=test_author,
                    verified=True,
                )
            )
            continue

        if (
            run is None
            and not assisted
            and grade_passed
        ):
            rubric_claims.append(
                PortfolioClaim(
                    claim_id=f"claim-rub-{idx}",
                    category="rubric_assessment",
                    skill_id=attempt.skill_id,
                    statement=(
                        f"Independently passed rubric assessment for '{attempt.skill_id}' "
                        f"(no container execution run attached)."
                    ),
                    evidence_ids=ev_ids,
                    verified=False,
                )
            )
            continue

        excluded_unverified_count += 1
        if include_unverified:
            reason_parts = [f"mode={attempt.mode.value}"]
            if assisted:
                reason_parts.append("assisted")
            if run is not None:
                reason_parts.append(f"run={run.outcome.value}/{run.verification_kind.value}")
            if grade is not None:
                reason_parts.append(f"grade={grade.result}")
            else:
                reason_parts.append("grade=none")
            assisted_claims.append(
                PortfolioClaim(
                    claim_id=f"claim-unv-{idx}",
                    category="assisted_or_unverified",
                    skill_id=attempt.skill_id,
                    statement=(
                        f"Assisted or unverified work on '{attempt.skill_id}' ({', '.join(reason_parts)})."
                    ),
                    evidence_ids=ev_ids,
                    verified=False,
                )
            )

    sorted_decisions = sorted(decisions, key=lambda d: (d.created_at, d.decision_id))
    for idx, dec in enumerate(sorted_decisions, start=1):
        valid_links = [link for link in dec.verification_links if link in known_evidence_ids]
        ev_ids = [dec.decision_id, *dict.fromkeys(valid_links)]
        decision_claims.append(
            PortfolioClaim(
                claim_id=f"claim-dec-{idx}",
                category="architecture_decision",
                statement=(
                    f"Architecture decision '{dec.question}': chose '{dec.chosen_option}' "
                    f"(rationale: {dec.learner_rationale})."
                ),
                evidence_ids=ev_ids,
                verified=any(link in verified_run_or_grade_ids for link in valid_links),
            )
        )

    skill_summaries: list[dict[str, Any]] = []
    skipped_unbacked_masteries = 0
    for m in sorted(masteries, key=lambda item: item.skill_id):
        cited = [eid for eid in m.evidence_ids if eid in known_evidence_ids]
        if not cited or m.policy_state == MasteryLabel.UNASSESSED:
            skipped_unbacked_masteries += 1
            continue
        sim_labels = sorted({simulated_labels_by_id[eid] for eid in cited if eid in simulated_labels_by_id})
        has_verified = any(eid in verified_run_or_grade_ids for eid in cited)
        skill_summaries.append(
            {
                "skill_id": m.skill_id,
                "policy_state": m.policy_state.value,
                "p": round(m.p, 4),
                "independent_pass_count": m.independent_pass_count,
                "practical_verified": m.practical_verified and not (sim_labels and not has_verified),
                "simulated_only": bool(sim_labels and not has_verified),
                "simulation_labels": sim_labels,
                "evidence_ids": cited,
                "updated_at": m.updated_at,
            }
        )

    all_claims = [*verified_claims, *simulated_claims, *rubric_claims, *decision_claims, *assisted_claims]

    timeline = [
        {
            "event_id": ev.event_id,
            "event_type": ev.event_type,
            "occurred_at": ev.occurred_at,
            "payload": ev.payload,
        }
        for ev in sorted(events, key=lambda e: (e.sequence or 0, e.occurred_at, e.event_id))
    ]

    raw_json_data: dict[str, Any] = {
        "schema_version": 1,
        "learner_id": learner.learner_id,
        "project": (
            {"project_id": project.project_id, "root_alias": project.root_alias} if project else None
        ),
        "generated_at": generated_at,
        "integrity_notice": _INTEGRITY_NOTICE,
        "include_unverified": include_unverified,
        "excluded_unverified_count": excluded_unverified_count,
        "skipped_unbacked_masteries": skipped_unbacked_masteries,
        "claims": [c.model_dump(mode="json") for c in all_claims],
        "verified_execution": [c.model_dump(mode="json") for c in verified_claims],
        "simulated_environment": [c.model_dump(mode="json") for c in simulated_claims],
        "rubric_assessments": [c.model_dump(mode="json") for c in rubric_claims],
        "architecture_decisions": [
            {
                "decision_id": d.decision_id,
                "question": d.question,
                "chosen_option": d.chosen_option,
                "alternatives": d.alternatives,
                "learner_rationale": d.learner_rationale,
                "verification_links": [lnk for lnk in d.verification_links if lnk in known_evidence_ids],
                "created_at": d.created_at,
            }
            for d in sorted_decisions
        ],
        "assisted_unverified": [c.model_dump(mode="json") for c in assisted_claims],
        "skills": skill_summaries,
        "reviews": [r.model_dump(mode="json") for r in sorted(reviews, key=lambda r: (r.due_local_date, r.skill_id))],
        "evidence_timeline": timeline,
    }

    raw_markdown = _render_markdown(
        learner=learner,
        project=project,
        generated_at=generated_at,
        verified_claims=verified_claims,
        simulated_claims=simulated_claims,
        rubric_claims=rubric_claims,
        decision_claims=decision_claims,
        assisted_claims=assisted_claims,
        skill_summaries=skill_summaries,
        decisions=sorted_decisions,
        reviews=reviews,
        include_unverified=include_unverified,
        excluded_unverified_count=excluded_unverified_count,
    )

    redaction_count = 0
    if redact_secrets:
        markdown, md_hits = redact_secret_text(raw_markdown)
        json_data, json_hits = _redact_structure(raw_json_data)
        cleaned_claims = [
            c.model_copy(
                update={
                    "statement": redact_secret_text(c.statement)[0],
                    "simulation_label": redact_secret_text(c.simulation_label)[0]
                    if c.simulation_label is not None
                    else None,
                }
            )
            for c in all_claims
        ]
        redaction_count = md_hits + json_hits
    else:
        markdown = raw_markdown
        json_data = raw_json_data
        cleaned_claims = all_claims

    return PortfolioExport(
        learner_id=learner.learner_id,
        project_id=project.project_id if project else None,
        generated_at=generated_at,
        editable=True,
        redacted=redact_secrets,
        redaction_count=redaction_count,
        claims=cleaned_claims,
        verified_execution=[c for c in cleaned_claims if c.category == "verified_execution"],
        simulated_environment=[c for c in cleaned_claims if c.category == "simulated_environment"],
        assisted_unverified=[c for c in cleaned_claims if c.category == "assisted_or_unverified"],
        markdown=markdown,
        json_data=json_data,
    )
