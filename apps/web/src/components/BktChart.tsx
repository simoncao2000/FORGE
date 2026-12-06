import type { BktHistoryEntry } from "../types";

const W = 320;
const H = 120;
const PAD = { l: 28, r: 8, t: 8, b: 18 };

/** Step line of p_after over history. Each update is a step, not a smooth curve. */
export function BktChart({ history }: { history: readonly BktHistoryEntry[] }) {
  const points = history.filter((h) => typeof h.p_after === "number");
  if (points.length === 0) return null;
  const iw = W - PAD.l - PAD.r;
  const ih = H - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (points.length === 1 ? iw / 2 : (i / (points.length - 1)) * iw);
  const y = (p: number) => PAD.t + (1 - p) * ih;

  let d = `M ${PAD.l} ${y(points[0].p_before ?? points[0].p_after ?? 0)}`;
  points.forEach((pt, i) => {
    d += ` H ${x(i)} V ${y(pt.p_after as number)}`;
  });
  d += ` H ${W - PAD.r}`;

  return (
    <div className="bkt-chart">
      <svg
        width={W}
        height={H}
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Mastery estimate over ${points.length} update${points.length === 1 ? "" : "s"}, latest ${(points[points.length - 1].p_after as number).toFixed(2)} of 1`}
      >
        {[0, 0.5, 1].map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} stroke="var(--line)" strokeWidth={1} />
            <text x={PAD.l - 6} y={y(t) + 4} textAnchor="end" fontSize={10} fill="var(--muted)" fontFamily="var(--font-mono)">
              {t}
            </text>
          </g>
        ))}
        <path d={d} fill="none" stroke="var(--accent)" strokeWidth={2} />
        {points.map((pt, i) => {
          const self = pt.evidence_source === "learner_self_attestation" || pt.evidence_source === "manual_unverified";
          return (
            <circle
              key={pt.event_id ?? i}
              cx={x(i)}
              cy={y(pt.p_after as number)}
              r={3.5}
              fill={self ? "var(--body)" : "var(--accent)"}
              stroke="var(--accent)"
              strokeWidth={1.5}
            />
          );
        })}
      </svg>
    </div>
  );
}
