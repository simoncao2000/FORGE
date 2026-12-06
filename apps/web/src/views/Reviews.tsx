import { useMemo, useState } from "react";
import { forgeApi } from "../api/client";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine, Section } from "../components/Layout";
import { useAsync } from "../hooks/useAsync";
import type { ReviewItem, SectionId } from "../types";
import { formatDueDelta } from "../utils/format";
import { Button } from "../ui";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const pad = (n: number) => String(n).padStart(2, "0");
const key = (y: number, m: number, d: number) => `${y}-${pad(m + 1)}-${pad(d)}`;

/** Cells for a Monday-first month grid; null pads the leading blanks. */
export function monthCells(year: number, month: number): Array<string | null> {
  const lead = (new Date(Date.UTC(year, month, 1)).getUTCDay() + 6) % 7;
  const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return [
    ...Array.from({ length: lead }, () => null),
    ...Array.from({ length: days }, (_, i) => key(year, month, i + 1)),
  ];
}

function ReviewRow({ r, today, titleOf, navigate }: { r: ReviewItem; today: string; titleOf: Map<string, string>; navigate: Props["navigate"] }) {
  const delta = formatDueDelta(r.due_local_date, today);
  return (
    <li className="ledger-row">
      <button className="row-link" onClick={() => navigate("skills", r.skill_id)}>
        {r.skill_title ?? titleOf.get(r.skill_id) ?? r.skill_id}
      </button>
      <span className={delta.isOverdue ? "overdue-text" : "due-text"}>
        {delta.isOverdue ? "! " : ""}
        {delta.label} <span className="mono muted">{r.due_local_date}</span>
      </span>
    </li>
  );
}

interface Props {
  navigate: (section: SectionId, itemId?: string | null) => void;
}

export function Reviews({ navigate }: Props) {
  const { data, error, reload } = useAsync(
    async () => ({ reviews: await forgeApi.getDueReviews(), skills: await forgeApi.getSkills() }),
    "reviews",
  );
  const [cursor, setCursor] = useState<{ y: number; m: number } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const byDay = useMemo(() => {
    const map = new Map<string, ReviewItem[]>();
    for (const r of [...(data?.reviews.due ?? []), ...(data?.reviews.upcoming ?? [])]) {
      map.set(r.due_local_date, [...(map.get(r.due_local_date) ?? []), r]);
    }
    return map;
  }, [data]);

  if (error) return <><PageHeader title="Reviews" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Reviews" /><Loading /></>;
  const { reviews, skills } = data;
  const titleOf = new Map(skills.skills.map((s) => [s.skill_id, s.title]));

  if (reviews.due.length === 0 && reviews.upcoming.length === 0) {
    return (
      <>
        <PageHeader title="Reviews" />
        <EmptyLedger
          title="Nothing to review."
          description="Reviews are scheduled after you demonstrate a skill, at growing intervals."
          prompt="Use FORGE to quiz me on what I learned this week."
        />
      </>
    );
  }

  const today = reviews.today_local;
  const [ty, tm] = today.split("-").map(Number);
  const view = cursor ?? { y: ty, m: tm - 1 };
  const shift = (delta: number) => {
    const d = new Date(Date.UTC(view.y, view.m + delta, 1));
    setCursor({ y: d.getUTCFullYear(), m: d.getUTCMonth() });
  };
  const monthLabel = new Date(Date.UTC(view.y, view.m, 1)).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
  const agendaEnd = new Date(Date.UTC(ty, tm - 1, Number(today.slice(8)) + 14)).toISOString().slice(0, 10);
  const agenda = reviews.upcoming.filter((r) => r.due_local_date <= agendaEnd);
  const detail = selected ? byDay.get(selected) ?? [] : null;

  return (
    <>
      <PageHeader title="Reviews" lead={`Spaced repetition. Dates use your timezone, ${reviews.timezone}.`} />
      {reviews.due.length > 0 ? (
        <Section title="Due now" meta={`${reviews.due.length}`}>
          <ul className="ledger-list">
            {reviews.due.map((r) => (
              <ReviewRow key={`${r.skill_id}-${r.due_local_date}`} r={r} today={today} titleOf={titleOf} navigate={navigate} />
            ))}
          </ul>
        </Section>
      ) : null}

      <Section title="Calendar">
        <div className="cal-header">
          <h3 className="cal-month-label" aria-live="polite">{monthLabel}</h3>
          <div className="inline-actions">
            <Button label="Previous month" size="sm" variant="ghost" onClick={() => shift(-1)} />
            <Button label="Next month" size="sm" variant="ghost" onClick={() => shift(1)} />
          </div>
        </div>
        <div className="cal-grid" role="group" aria-label={`${monthLabel} review calendar`}>
          {WEEKDAYS.map((w) => (
            <div className="cal-weekday" aria-hidden="true" key={w}>{w}</div>
          ))}
          {monthCells(view.y, view.m).map((cell, i) => {
            if (!cell) return <div key={`b${i}`} />;
            const items = byDay.get(cell) ?? [];
            const overdue = cell < today && items.length > 0;
            const cls = ["cal-day", cell === today ? "cal-day--today" : "", cell === selected ? "cal-day--selected" : ""].join(" ").trim();
            return (
              <button
                key={cell}
                className={cls}
                aria-pressed={cell === selected}
                aria-label={`${cell}${items.length ? `, ${items.length} review${items.length === 1 ? "" : "s"}` : ""}${cell === today ? ", today" : ""}`}
                onClick={() => setSelected(cell === selected ? null : cell)}
              >
                <span>{Number(cell.slice(8))}</span>
                {items.length > 0 ? (
                  <span className={`cal-day__count${overdue ? " cal-day__count--overdue" : ""}`}>{overdue ? "! " : ""}{items.length} due</span>
                ) : null}
              </button>
            );
          })}
        </div>
        {detail ? (
          <div className="cal-day-detail">
            <h3 className="detail-block__heading mono">{selected}</h3>
            {detail.length === 0 ? (
              <p className="muted text-sm">No reviews on this day.</p>
            ) : (
              <ul className="ledger-list">
                {detail.map((r) => (
                  <ReviewRow key={`${r.skill_id}-${r.due_local_date}`} r={r} today={today} titleOf={titleOf} navigate={navigate} />
                ))}
              </ul>
            )}
          </div>
        ) : null}
      </Section>

      <Section title="Next 14 days" meta={`${agenda.length}`}>
        {agenda.length === 0 ? (
          <p className="muted">Nothing scheduled in the next two weeks.</p>
        ) : (
          <ul className="ledger-list">
            {agenda.map((r) => (
              <ReviewRow key={`${r.skill_id}-${r.due_local_date}`} r={r} today={today} titleOf={titleOf} navigate={navigate} />
            ))}
          </ul>
        )}
      </Section>
      <PromptLine lead="Ready to review?" prompt="Use FORGE to run my due reviews." />
    </>
  );
}
