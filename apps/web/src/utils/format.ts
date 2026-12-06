import type { MasteryLabel, MetricRate } from "../types";

export function formatMasteryLabel(label: MasteryLabel): string {
  switch (label) {
    case "independently_demonstrated":
      return "Demonstrated";
    case "practicing":
      return "Practicing";
    case "emerging":
      return "Emerging";
    case "review_due":
      return "Review due";
    case "unassessed":
    default:
      return "Unassessed";
  }
}

export function formatRelativeTime(iso: string | null | undefined, nowMs = Date.now()): string {
  if (!iso) return "No activity yet";
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso;
  const diffSec = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (diffSec < 90) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} min ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr} h ago`;
  const diffDays = Math.floor(diffHr / 24);
  if (diffDays < 30) return `${diffDays} d ago`;
  return new Date(parsed).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

export function formatClockTime(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso;
  return new Date(parsed).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function formatDayHeading(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso;
  const date = new Date(parsed);
  const today = new Date();
  const sameDay = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate();

  if (sameDay(date, today)) return "Today";
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (sameDay(date, yesterday)) return "Yesterday";
  return date.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
  });
}

export function localDayKey(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso.slice(0, 10);
  const d = new Date(parsed);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function formatDueDelta(dueLocalDate: string, todayLocal: string): {
  label: string;
  isOverdue: boolean;
  isDueToday: boolean;
} {
  const parse = (s: string) => {
    const [y, m, d] = s.split("-").map(Number);
    return Date.UTC(y || 2026, (m || 1) - 1, d || 1);
  };
  const diffDays = Math.round((parse(dueLocalDate) - parse(todayLocal)) / 86_400_000);
  if (diffDays < 0) {
    return {
      label: `${Math.abs(diffDays)} d overdue`,
      isOverdue: true,
      isDueToday: false,
    };
  }
  if (diffDays === 0) {
    return { label: "due today", isOverdue: false, isDueToday: true };
  }
  return { label: `in ${diffDays} d`, isOverdue: false, isDueToday: false };
}

export function formatHonestRate(metric: MetricRate | undefined): string {
  if (!metric || metric.sample_size <= 0 || metric.rate === null) {
    return "Not observed";
  }
  const pct = Math.round(metric.rate * 100);
  return `${pct}% (${metric.numerator}/${metric.sample_size})`;
}

/** "GradeAccepted" -> "Grade accepted" for event names the API returns verbatim. */
export function humanizeEventName(name: string): string {
  const spaced = name.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1).toLowerCase();
}

/** Activity summaries for event types without a template start with the raw CamelCase type. */
export function humanizeSummary(summary: string): string {
  summary = summary.replace(/\s*\((verified_execution|real_library_execution|simulated_environment|rubric_only|model_judgment|learner_self_attestation|manual_unverified)\)$/, "");
  const match = /^([A-Z][a-z]+(?:[A-Z][a-z]+)+)(\s.*)?$/.exec(summary);
  return match ? `${humanizeEventName(match[1])}${match[2] ?? ""}` : summary;
}
