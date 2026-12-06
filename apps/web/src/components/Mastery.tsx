import type { MasteryLabel } from "../types";
import { formatMasteryLabel } from "../utils/format";

const R = 5;
const C = 2 * Math.PI * R;
const FILL: Record<MasteryLabel, number> = {
  unassessed: 0,
  emerging: 0.25,
  practicing: 0.5,
  independently_demonstrated: 1,
  review_due: 1,
};

/** 12px pip: shape encodes the label, so color is never the only signal. */
export function MasteryPip({ label }: { label: MasteryLabel }) {
  const fill = FILL[label];
  return (
    <svg className="mastery-pip" width={12} height={12} viewBox="0 0 12 12" aria-hidden="true">
      <circle
        cx={6}
        cy={6}
        r={R}
        fill="none"
        stroke="var(--mastery-ring)"
        strokeWidth={1.4}
        strokeDasharray={label === "unassessed" ? "2 2" : undefined}
      />
      {fill > 0 && fill < 1 && (
        <circle
          cx={6}
          cy={6}
          r={R / 2}
          fill="none"
          stroke="var(--mastery-ring)"
          strokeWidth={R}
          strokeDasharray={`${(C / 2) * fill} ${C}`}
          transform="rotate(-90 6 6)"
        />
      )}
      {fill === 1 && <circle cx={6} cy={6} r={3.6} fill="var(--mastery-ring)" />}
      {label === "review_due" && <circle cx={10} cy={2} r={2} fill="var(--due)" />}
    </svg>
  );
}

export function MasteryIndicator({ label }: { label: MasteryLabel }) {
  return (
    <span className="mastery-indicator">
      <MasteryPip label={label} />
      {formatMasteryLabel(label)}
    </span>
  );
}
