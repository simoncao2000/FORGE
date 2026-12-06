import type { MasteryLabel, VerificationKind } from "../types";

export type BadgeTone = "neutral" | "info" | "progress" | "success" | "warning" | "danger";

interface StatusBadgeProps {
  symbol: string;
  label: string;
  tone?: BadgeTone;
  className?: string;
}

export function StatusBadge({ symbol, label, tone = "neutral", className = "" }: StatusBadgeProps) {
  return (
    <span className={`status-badge status-badge--${tone} ${className}`.trim()}>
      <span aria-hidden="true" className="status-badge__symbol">
        {symbol}
      </span>
      <span>{label}</span>
    </span>
  );
}

export function masteryLabelDisplay(label: MasteryLabel | string): {
  symbol: string;
  text: string;
  tone: BadgeTone;
} {
  switch (label) {
    case "unassessed":
      return { symbol: "○", text: "Unassessed", tone: "neutral" };
    case "emerging":
      return { symbol: "◔", text: "Emerging", tone: "info" };
    case "practicing":
      return { symbol: "◑", text: "Practicing", tone: "progress" };
    case "independently_demonstrated":
      return { symbol: "●", text: "Independently Demonstrated", tone: "success" };
    case "review_due":
      return { symbol: "⏰", text: "Review Due", tone: "warning" };
    default:
      return { symbol: "○", text: String(label || "Unassessed"), tone: "neutral" };
  }
}

export function MasteryBadge({ label }: { label: MasteryLabel | string }) {
  const { symbol, text, tone } = masteryLabelDisplay(label);
  return <StatusBadge symbol={symbol} label={text} tone={tone} />;
}

export function verificationDisplay(
  kind: VerificationKind | string | undefined,
  simulationLabel?: string | null,
): { symbol: string; text: string; tone: BadgeTone } {
  switch (kind) {
    case "verified_execution":
      return { symbol: "✓", text: "Verified Execution", tone: "success" };
    case "simulated_environment":
      return {
        symbol: "◈",
        text: simulationLabel ? `Simulated (${simulationLabel})` : "Simulated",
        tone: "warning",
      };
    case "real_library_execution":
      return { symbol: "◆", text: "Real Library", tone: "success" };
    case "rubric_only":
      return { symbol: "▤", text: "Rubric Only", tone: "info" };
    case "manual_unverified":
      return { symbol: "⊘", text: "Manual Unverified", tone: "neutral" };
    case "model_judgment":
      return { symbol: "◇", text: "Model Judgment", tone: "info" };
    case "learner_self_attestation":
      return { symbol: "✎", text: "Self-Attestation", tone: "neutral" };
    default:
      return { symbol: "⊘", text: String(kind || "Unverified"), tone: "neutral" };
  }
}

export function VerificationBadge({
  kind,
  simulationLabel,
}: {
  kind: VerificationKind | string | undefined;
  simulationLabel?: string | null;
}) {
  const { symbol, text, tone } = verificationDisplay(kind, simulationLabel);
  return <StatusBadge symbol={symbol} label={text} tone={tone} />;
}

export function CheckStatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  if (normalized === "pass" || normalized === "ok" || normalized === "ready") {
    return <StatusBadge symbol="✓" label="Pass" tone="success" />;
  }
  if (normalized === "warn" || normalized === "warning") {
    return <StatusBadge symbol="⚠" label="Warning" tone="warning" />;
  }
  if (normalized === "blocked") {
    return <StatusBadge symbol="⊘" label="Blocked" tone="warning" />;
  }
  return <StatusBadge symbol="✕" label="Failed" tone="danger" />;
}
