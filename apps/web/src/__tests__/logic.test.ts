import { describe, expect, it } from "vitest";
import { humanizeSummary, formatHonestRate } from "../utils/format";
import { blockedCounts, rankGaps } from "../utils/skills";
import { monthCells } from "../views/Reviews";
import { groupByDay } from "../views/Activity";
import type { ActivityItem, SkillSummary } from "../types";

const s = (id: string, label: SkillSummary["status_label"], pre: string[] = []) =>
  ({ skill_id: id, title: id, status_label: label, prerequisite_ids: pre, track: "t" }) as SkillSummary;

describe("skill derivations", () => {
  const skills = [s("a", "emerging"), s("b", "unassessed", ["a"]), s("c", "unassessed", ["b"]), s("d", "review_due")];
  const edges = [{ from_skill_id: "a", to_skill_id: "b" }];

  it("counts transitive dependents", () => {
    const counts = blockedCounts(skills, edges);
    expect(counts.get("a")).toBe(2);
    expect(counts.get("c")).toBe(0);
  });

  it("ranks only assessed-weak skills by what they block", () => {
    expect(rankGaps(skills, edges).map((g) => g.skill.skill_id)).toEqual(["a", "d"]);
  });
});

describe("formatting", () => {
  it("never renders a rate without a sample", () => {
    expect(formatHonestRate({ rate: null, numerator: 0, sample_size: 0 })).toBe("Not observed");
    expect(formatHonestRate({ rate: 0.5, numerator: 1, sample_size: 2 })).toBe("50% (1/2)");
  });

  it("humanizes raw event names and drops the evidence suffix", () => {
    expect(humanizeSummary("GradeSuperseded rust.ownership")).toBe("Grade superseded rust.ownership");
    expect(humanizeSummary("Grade pass on x (verified_execution)")).toBe("Grade pass on x");
  });

  it("lays out December 2026 starting on a Tuesday", () => {
    const cells = monthCells(2026, 11);
    expect(cells.slice(0, 2)).toEqual([null, "2026-12-01"]);
    expect(cells.filter(Boolean)).toHaveLength(31);
  });

  it("groups activity by local day preserving order", () => {
    const item = (id: string, timestamp: string) => ({ event_id: id, timestamp }) as ActivityItem;
    const groups = groupByDay([item("1", "2026-12-06T12:00:00"), item("2", "2026-12-06T09:00:00"), item("3", "2026-12-05T09:00:00")]);
    expect(groups.map((g) => g.items.length)).toEqual([2, 1]);
  });
});
