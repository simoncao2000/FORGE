"""Curriculum prerequisite DAG validation and DB-backed graph construction."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter
from typing import Any

from pydantic import BaseModel, Field

from forge_core.domain import (
    ExerciseKind,
    ExerciseVersion,
    Skill,
    SkillPrerequisite,
    SkillVersion,
    Source,
    VerificationKind,
)
from forge_core.errors import ValidationError


def compute_content_hash(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class CurriculumSkill(Skill):
    prerequisite_ids: list[str] = Field(default_factory=list)


class CurriculumExercise(ExerciseVersion):
    negative_solution_ref: str | None = None


class CurriculumGraph(BaseModel):
    skills: dict[str, CurriculumSkill] = Field(default_factory=dict)
    skill_versions: dict[str, SkillVersion] = Field(default_factory=dict)
    exercises: dict[str, ExerciseVersion] = Field(default_factory=dict)
    sources: dict[str, Source] = Field(default_factory=dict)
    topological_order: list[str] = Field(default_factory=list)


def validate_prerequisite_edge(
    skill_ids: Iterable[str],
    existing_edges: Iterable[tuple[str, str]],
    skill_id: str,
    prerequisite_id: str,
) -> list[str]:
    """Validate adding prerequisite_id -> skill_id against unknown skills, self-edges, and cycles."""
    known = set(skill_ids)
    if skill_id not in known:
        raise ValidationError(f"Unknown skill '{skill_id}'.")
    if prerequisite_id not in known:
        raise ValidationError(f"Unknown prerequisite skill '{prerequisite_id}'.")
    if skill_id == prerequisite_id:
        raise ValidationError(f"Skill '{skill_id}' cannot depend on itself.")

    deps: dict[str, set[str]] = {sid: set() for sid in known}
    for child, parent in existing_edges:
        if child in deps and parent in known:
            deps[child].add(parent)
    deps[skill_id].add(prerequisite_id)

    try:
        return list(
            TopologicalSorter({sid: sorted(deps[sid]) for sid in sorted(deps)}).static_order()
        )
    except CycleError as exc:
        raise ValidationError(f"Prerequisite cycle: {' -> '.join(exc.args[1])}") from exc


def build_curriculum_graph(
    skills: Iterable[Skill],
    skill_versions: Iterable[SkillVersion],
    exercises: Iterable[ExerciseVersion],
    *,
    prerequisites: Iterable[SkillPrerequisite | tuple[str, str]] | None = None,
    sources: Iterable[Source] = (),
    latest_exercises_only: bool = True,
) -> CurriculumGraph:
    """Build a topologically ordered CurriculumGraph from persisted DB records."""
    graph = CurriculumGraph()
    for src in sources:
        graph.sources[src.source_id] = src

    versions_by_key: dict[str, SkillVersion] = {}
    for sv in skill_versions:
        versions_by_key[sv.skill_version_id] = sv
        graph.skill_versions[sv.skill_version_id] = sv

    prereq_map: dict[str, list[str]] = {}
    if prerequisites is not None:
        for edge in prerequisites:
            if isinstance(edge, SkillPrerequisite):
                child, parent = edge.skill_id, edge.prerequisite_id
            else:
                child, parent = edge
            prereq_map.setdefault(child, []).append(parent)

    skill_list = list(skills)
    known_skill_ids = {s.skill_id for s in skill_list}

    for skill in skill_list:
        if prerequisites is not None:
            prereqs = sorted(dict.fromkeys(prereq_map.get(skill.skill_id, [])))
        else:
            sv = versions_by_key.get(f"{skill.skill_id}@{skill.current_version}")
            raw_prereqs = getattr(skill, "prerequisite_ids", None)
            if raw_prereqs is not None:
                prereqs = list(raw_prereqs)
            elif sv is not None:
                prereqs = list(sv.prerequisite_ids)
            else:
                prereqs = []

        for parent in prereqs:
            if parent == skill.skill_id:
                raise ValidationError(f"Skill '{skill.skill_id}' cannot depend on itself.")
            if parent not in known_skill_ids:
                raise ValidationError(f"Missing prerequisite {parent!r} of {skill.skill_id!r}.")

        graph.skills[skill.skill_id] = CurriculumSkill(
            **skill.model_dump(exclude={"prerequisite_ids"}),
            prerequisite_ids=prereqs,
        )

    try:
        graph.topological_order = list(
            TopologicalSorter(
                {sid: sorted(graph.skills[sid].prerequisite_ids) for sid in sorted(graph.skills)}
            ).static_order()
        )
    except CycleError as exc:
        raise ValidationError(f"Prerequisite cycle: {' -> '.join(exc.args[1])}") from exc

    selected_exercises: dict[str, ExerciseVersion] = {}
    for ex in exercises:
        if (
            ex.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
            and not (ex.simulation_label and ex.simulation_label.strip())
        ):
            raise ValidationError(f"Simulated exercise {ex.exercise_id!r} requires a non-empty simulation_label.")
        normalized = ex.model_copy(
            update={
                "is_diagnostic": ex.is_diagnostic or ex.kind == ExerciseKind.DIAGNOSTIC,
                "is_transfer": ex.is_transfer or ex.kind == ExerciseKind.TRANSFER,
                "is_recall": ex.is_recall or ex.kind == ExerciseKind.RECALL,
            }
        )
        if latest_exercises_only:
            prev = selected_exercises.get(normalized.exercise_id)
            if prev is None or normalized.version > prev.version:
                selected_exercises[normalized.exercise_id] = normalized
        else:
            graph.exercises[normalized.exercise_version_id] = normalized

    if latest_exercises_only:
        for ex in sorted(selected_exercises.values(), key=lambda item: item.exercise_version_id):
            graph.exercises[ex.exercise_version_id] = ex

    return graph
