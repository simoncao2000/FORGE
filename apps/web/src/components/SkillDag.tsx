import { useMemo } from "react";
import type { SkillEdge, SkillSummary } from "../types";
import { computeDagLayout } from "../utils/dagLayout";
import { formatMasteryLabel } from "../utils/format";
import { relatedSkillIds } from "../utils/skills";

interface Props {
  skills: SkillSummary[];
  edges: SkillEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

function truncate(s: string, n: number): string {
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

export function SkillDag({ skills, edges, selectedId, onSelect }: Props) {
  const layout = useMemo(() => computeDagLayout(skills, edges), [skills, edges]);
  const related = useMemo(
    () => (selectedId ? relatedSkillIds(selectedId, skills, edges) : null),
    [selectedId, skills, edges],
  );

  return (
    <div className="dag-frame">
      <svg
        className="dag-svg"
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        role="group"
        aria-label="Skill prerequisite map. Use the outline view for a linear list."
      >
        {layout.edges.map((e) => {
          const x1 = e.from.x + e.from.width;
          const y1 = e.from.y + e.from.height / 2;
          const x2 = e.to.x;
          const y2 = e.to.y + e.to.height / 2;
          const mid = (x1 + x2) / 2;
          const active = related && related.has(e.from.skill.skill_id) && related.has(e.to.skill.skill_id);
          const cls = related ? (active ? "dag-edge dag-edge--active" : "dag-edge dag-edge--dim") : "dag-edge";
          return (
            <path
              key={`${e.from.skill.skill_id}-${e.to.skill.skill_id}`}
              className={cls}
              d={`M ${x1} ${y1} H ${mid} V ${y2} H ${x2}`}
            />
          );
        })}
        {layout.nodes.map((n) => {
          const s = n.skill;
          const dim = related ? !related.has(s.skill_id) : false;
          const selected = s.skill_id === selectedId;
          return (
            <g
              key={s.skill_id}
              className={`dag-node${dim ? " dag-node--dim" : ""}`}
              role="button"
              tabIndex={0}
              aria-pressed={selected}
              aria-label={`${s.title}, ${formatMasteryLabel(s.status_label)}`}
              onClick={() => onSelect(s.skill_id)}
              onKeyDown={(ev) => {
                if (ev.key === "Enter" || ev.key === " ") {
                  ev.preventDefault();
                  onSelect(s.skill_id);
                }
              }}
            >
              <rect
                x={n.x}
                y={n.y}
                width={n.width}
                height={n.height}
                rx={8}
                fill={selected ? "var(--accent-soft)" : "var(--surface)"}
                stroke={selected ? "var(--accent)" : "var(--line)"}
                strokeWidth={selected ? 2 : 1}
              />
              <text x={n.x + 12} y={n.y + 26} fontSize={13} fontWeight={600} fill="var(--text)">
                {truncate(s.title, 24)}
              </text>
              <text x={n.x + 12} y={n.y + 46} fontSize={11} fill="var(--muted)">
                {formatMasteryLabel(s.status_label)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
