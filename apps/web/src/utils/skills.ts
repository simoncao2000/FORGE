import type { MasteryLabel, SkillEdge, SkillSummary } from "../types";

export const MASTERY_ORDER: readonly MasteryLabel[] = [
  "independently_demonstrated",
  "review_due",
  "practicing",
  "emerging",
  "unassessed",
];

/** Direct prerequisite map: skill id -> ids it depends on (from skills and edges). */
export function prerequisiteMap(
  skills: readonly SkillSummary[],
  edges: readonly SkillEdge[],
): Map<string, string[]> {
  const known = new Set(skills.map((s) => s.skill_id));
  const map = new Map<string, Set<string>>();
  for (const s of skills) {
    map.set(s.skill_id, new Set(s.prerequisite_ids.filter((id) => known.has(id))));
  }
  for (const e of edges) {
    if (known.has(e.from_skill_id) && known.has(e.to_skill_id)) {
      map.get(e.to_skill_id)?.add(e.from_skill_id);
    }
  }
  return new Map([...map].map(([k, v]) => [k, [...v]]));
}

/** Number of skills that transitively depend on each skill. */
export function blockedCounts(
  skills: readonly SkillSummary[],
  edges: readonly SkillEdge[],
): Map<string, number> {
  const prereqs = prerequisiteMap(skills, edges);
  const dependents = new Map<string, string[]>();
  for (const [id, deps] of prereqs) {
    for (const dep of deps) dependents.set(dep, [...(dependents.get(dep) ?? []), id]);
  }
  const counts = new Map<string, number>();
  for (const s of skills) {
    const seen = new Set<string>();
    const stack = [...(dependents.get(s.skill_id) ?? [])];
    while (stack.length > 0) {
      const next = stack.pop() as string;
      if (seen.has(next)) continue;
      seen.add(next);
      stack.push(...(dependents.get(next) ?? []));
    }
    counts.set(s.skill_id, seen.size);
  }
  return counts;
}

/** Ancestors and descendants of a skill, used for focus-and-context dimming. */
export function relatedSkillIds(
  skillId: string,
  skills: readonly SkillSummary[],
  edges: readonly SkillEdge[],
): Set<string> {
  const prereqs = prerequisiteMap(skills, edges);
  const dependents = new Map<string, string[]>();
  for (const [id, deps] of prereqs) {
    for (const dep of deps) dependents.set(dep, [...(dependents.get(dep) ?? []), id]);
  }
  const walk = (start: string, graph: Map<string, string[]>) => {
    const seen = new Set<string>();
    const stack = [...(graph.get(start) ?? [])];
    while (stack.length > 0) {
      const next = stack.pop() as string;
      if (seen.has(next)) continue;
      seen.add(next);
      stack.push(...(graph.get(next) ?? []));
    }
    return seen;
  };
  return new Set([skillId, ...walk(skillId, prereqs), ...walk(skillId, dependents)]);
}

export function countByLabel(skills: readonly SkillSummary[]): Record<MasteryLabel, number> {
  const out: Record<MasteryLabel, number> = {
    independently_demonstrated: 0,
    review_due: 0,
    practicing: 0,
    emerging: 0,
    unassessed: 0,
  };
  for (const s of skills) out[s.status_label] += 1;
  return out;
}

export interface Gap {
  skill: SkillSummary;
  blocks: number;
}

/** Assessed-but-weak skills ranked by how many skills they block. Unassessed are not gaps. */
export function rankGaps(
  skills: readonly SkillSummary[],
  edges: readonly SkillEdge[],
): Gap[] {
  const blocked = blockedCounts(skills, edges);
  return skills
    .filter((s) => s.status_label === "emerging" || s.status_label === "review_due")
    .map((skill) => ({ skill, blocks: blocked.get(skill.skill_id) ?? 0 }))
    .sort((a, b) => b.blocks - a.blocks || a.skill.title.localeCompare(b.skill.title));
}
