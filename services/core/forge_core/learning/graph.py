"""Load versioned curriculum manifests and validate their cross-pack references."""

import hashlib
import json
from collections.abc import Iterable, Mapping
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError as SchemaError

from forge_core.domain import ExerciseKind, ExerciseVersion, Skill, SkillVersion, Source, VerificationKind
from forge_core.errors import ValidationError


def _hash(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _is_unsafe_path(path: str) -> bool:
    if not path or not path.strip() or "\\" in path:
        return True
    posix = PurePosixPath(path)
    win = PureWindowsPath(path)
    return posix.is_absolute() or bool(win.anchor) or bool(win.drive) or ".." in posix.parts


class CurriculumSkill(Skill):
    prerequisite_ids: list[str] = Field(default_factory=list)


class CurriculumExercise(ExerciseVersion):
    file_allowlist: list[str] = Field(default_factory=list)
    entry_command_template: str | None = None
    limits: dict[str, int] = Field(default_factory=dict)
    public_tests: list[str | dict] = Field(default_factory=list)
    protected_tests: list[str | dict] = Field(default_factory=list)
    negative_solution_ref: str | None = None


class _Pack(BaseModel):
    pack_id: str = Field(min_length=1)
    version: int = Field(gt=0)
    title: str = Field(min_length=1)
    track: str = Field(min_length=1)
    skills: list[dict]
    exercises: list[dict]
    sources: list[dict] = Field(default_factory=list)


class CurriculumGraph(BaseModel):
    skills: dict[str, CurriculumSkill] = Field(default_factory=dict)
    skill_versions: dict[str, SkillVersion] = Field(default_factory=dict)
    exercises: dict[str, CurriculumExercise] = Field(default_factory=dict)
    sources: dict[str, Source] = Field(default_factory=dict)
    topological_order: list[str] = Field(default_factory=list)

    @property
    def versions(self) -> dict[str, dict[str, int]]:
        return {
            "skills": {s.skill_id: s.current_version for s in self.skills.values()},
            "exercises": {e.exercise_id: e.version for e in self.exercises.values()},
        }


def _add_source(graph: CurriculumGraph, raw: dict, pack: _Pack) -> str:
    origin = raw["origin"]
    defaults = dict(source_id=origin, source_kind="pack_doc", title=origin, version_or_commit=str(pack.version),
                    content_hash=_hash(raw.get("content", "")), retrieved_at="", retrieval_status="unavailable")
    source = Source.model_validate(defaults | raw)
    previous = graph.sources.setdefault(source.source_id, source)
    if previous != source:
        raise ValidationError(f"Conflicting definitions for source {source.source_id!r}.")
    return source.source_id


def _add_pack(graph: CurriculumGraph, pack: _Pack, exercise_ids: set[str]) -> None:
    for source in pack.sources:
        _add_source(graph, source, pack)
    for row in pack.skills:
        skill_id, version = row["skill_id"], row["version"]
        if skill_id in graph.skills:
            raise ValidationError(f"Duplicate skill ID {skill_id!r}.")
        sources = [_add_source(graph, source, pack) if isinstance(source, dict) else source
                   for source in row.get("sources", [])]
        prereqs = row.get("prerequisites") if "prerequisites" in row else row.get("prerequisite_ids", [])
        if prereqs is None:
            prereqs = []
        skill = CurriculumSkill.model_validate(row | dict(pack_id=pack.pack_id, track=pack.track,
            current_version=version, prerequisite_ids=prereqs))
        if not skill.skill_id.strip() or skill.current_version < 1:
            raise ValidationError("Skill ID and positive version are required.")
        skill_version = SkillVersion.model_validate(row | dict(skill_version_id=f"{skill_id}@{version}",
            prerequisite_ids=skill.prerequisite_ids, sources=sources, content_hash=_hash(row)))
        graph.skills[skill.skill_id] = skill
        graph.skill_versions[skill_version.skill_version_id] = skill_version
    for row in pack.exercises:
        exercise_id, version = row["exercise_id"], row["version"]
        if exercise_id in exercise_ids:
            raise ValidationError(f"Duplicate exercise ID {exercise_id!r}.")
        exercise_ids.add(exercise_id)
        fixture = {key: row.get(key) for key in ("starter_code", "file_allowlist", "entry_command_template", "limits")}
        tests = [row.get("public_tests", []), row.get("protected_tests", [])]
        exercise = CurriculumExercise.model_validate(dict(fixture_hash=_hash(fixture), test_hash=_hash(tests),
            rubric_hash=_hash(row.get("rubric", {}))) | row | dict(exercise_version_id=f"{exercise_id}@{version}"))
        if not exercise.exercise_id.strip() or exercise.version < 1:
            raise ValidationError("Exercise ID and positive version are required.")
        exercise = exercise.model_copy(update={
            "is_diagnostic": exercise.is_diagnostic or exercise.kind == ExerciseKind.DIAGNOSTIC,
            "is_transfer": exercise.is_transfer or exercise.kind == ExerciseKind.TRANSFER,
            "is_recall": exercise.is_recall or exercise.kind == ExerciseKind.RECALL,
        })
        if (
            exercise.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
            and not (exercise.simulation_label and exercise.simulation_label.strip())
        ):
            raise ValidationError(f"Simulated exercise {exercise_id!r} requires a non-empty simulation_label.")
        if exercise.entry_command_template is not None and not exercise.entry_command_template.strip():
            raise ValidationError(f"Exercise {exercise_id!r} entry_command_template must not be blank.")
        for path in [*exercise.file_allowlist, exercise.solution_ref, exercise.negative_solution_ref]:
            if path is not None and _is_unsafe_path(path):
                raise ValidationError(f"Exercise {exercise_id!r} contains unsafe pack path {path!r}.")
        for test_entry in [*exercise.public_tests, *exercise.protected_tests]:
            if isinstance(test_entry, str) and _is_unsafe_path(test_entry):
                raise ValidationError(f"Exercise {exercise_id!r} contains unsafe test path {test_entry!r}.")
        graph.exercises[exercise.exercise_version_id] = exercise


def load_curriculum(packs: str | Path | Iterable[dict]) -> CurriculumGraph:
    """Read a pack directory, a directory of packs, or already decoded pack mappings."""
    graph = CurriculumGraph()
    pack_ids: set[str] = set()
    exercise_ids: set[str] = set()
    try:
        if isinstance(packs, (Path, str)):
            root = Path(packs)
            files = [root] if root.is_file() else sorted(root.rglob("pack.yaml"))
            if not files:
                raise ValidationError(f"No pack.yaml found in {root}.")
            packs = (yaml.safe_load(path.read_text(encoding="utf-8")) for path in files)
        for raw in packs:
            pack = _Pack.model_validate(raw)
            if pack.pack_id in pack_ids:
                raise ValidationError(f"Duplicate pack ID {pack.pack_id!r}.")
            pack_ids.add(pack.pack_id)
            _add_pack(graph, pack, exercise_ids)
        for skill in graph.skills.values():
            for parent in skill.prerequisite_ids:
                if parent not in graph.skills:
                    raise ValidationError(f"Missing prerequisite {parent!r} of {skill.skill_id!r}.")
        for exercise in graph.exercises.values():
            if f"{exercise.skill_id}@{exercise.skill_version}" not in graph.skill_versions:
                raise ValidationError(f"Unknown skill version for exercise {exercise.exercise_id!r}.")
        graph.topological_order = list(TopologicalSorter(
            {sid: sorted(graph.skills[sid].prerequisite_ids) for sid in sorted(graph.skills)}
        ).static_order())
    except CycleError as exc:
        raise ValidationError(f"Prerequisite cycle: {' -> '.join(exc.args[1])}") from exc
    except (KeyError, ValueError, TypeError, OSError, yaml.YAMLError, SchemaError) as exc:
        raise ValidationError(f"Invalid curriculum pack: {exc}") from exc
    return graph


def check_content_migration(old_versions: Mapping[str, Mapping[str, int]],
                            new_graph: CurriculumGraph) -> set[str]:
    """Compare stable IDs in a previous graph.versions snapshot against current versions."""
    old_skills = old_versions.get("skills", {})
    old_exercises = old_versions.get("exercises", {})
    affected = {s.skill_id for s in new_graph.skills.values()
                if s.skill_id in old_skills and s.current_version > old_skills[s.skill_id]}
    affected.update(e.skill_id for e in new_graph.exercises.values()
                    if e.exercise_id in old_exercises and e.version > old_exercises[e.exercise_id])
    return affected
