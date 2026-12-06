import type { AttemptRecord, GradeRecord, RunRecord, VerificationKind } from "../types";

function byCreated<T extends { created_at: string }>(a: T, b: T, idA: string, idB: string): number {
  return a.created_at.localeCompare(b.created_at) || idA.localeCompare(idB);
}

/** Latest non-superseded grade per attempt. List order from the API is by UUID, so sort here. */
export function latestGrades(grades: readonly GradeRecord[]): Map<string, GradeRecord> {
  const superseded = new Set(grades.map((g) => g.supersedes_grade_id).filter(Boolean));
  const out = new Map<string, GradeRecord>();
  [...grades]
    .filter((g) => !superseded.has(g.grade_id))
    .sort((a, b) => byCreated(a, b, a.grade_id, b.grade_id))
    .forEach((g) => out.set(g.attempt_id, g));
  return out;
}

export function latestRuns(runs: readonly RunRecord[]): Map<string, RunRecord> {
  const out = new Map<string, RunRecord>();
  [...runs]
    .sort((a, b) => byCreated(a, b, a.run_id, b.run_id))
    .forEach((r) => out.set(r.attempt_id, r));
  return out;
}

/** The grade's own source wins, so a self-attested override never shows as "ran". Ungraded: no kind. */
export function evidenceKind(
  grade: GradeRecord | undefined,
  run: RunRecord | undefined,
): VerificationKind | null {
  return grade?.evidence_source ?? run?.verification_kind ?? null;
}

export function attemptTime(a: AttemptRecord): string {
  return a.submitted_at ?? a.created_at;
}
