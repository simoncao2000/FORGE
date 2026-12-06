import type { AttemptRecord, GradeRecord, RunRecord, VerificationKind } from "../types";

const codeUnitCompare = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

function byCreated<T extends { created_at: string }>(a: T, b: T, idA: string, idB: string): number {
  const ta = Date.parse(a.created_at);
  const tb = Date.parse(b.created_at);
  const byTime = Number.isNaN(ta) || Number.isNaN(tb) ? codeUnitCompare(a.created_at, b.created_at) : ta - tb;
  return byTime || codeUnitCompare(idA, idB);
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
  if (!grade) return null;
  return grade.evidence_source ?? run?.verification_kind ?? null;
}

export function attemptTime(a: AttemptRecord): string {
  return a.submitted_at ?? a.created_at;
}
