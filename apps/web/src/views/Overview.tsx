import { forgeApi } from "../api/client";
import { MasteryIndicator } from "../components/Mastery";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine, Section } from "../components/Layout";
import { EventGlyph } from "../components/NavIcons";
import { useAsync } from "../hooks/useAsync";
import type { SectionId } from "../types";
import { humanizeSummary, formatClockTime, formatDayHeading, formatDueDelta, formatRelativeTime } from "../utils/format";
import { countByLabel, rankGaps } from "../utils/skills";

interface Props {
  navigate: (section: SectionId, itemId?: string | null) => void;
}

export const EMPTY_PROMPT = "Use FORGE to teach me Rust.";

async function loadOverview() {
  const [skills, reviews, activity, mission] = await Promise.all([
    forgeApi.getSkills(),
    forgeApi.getDueReviews(),
    forgeApi.getActivity({ limit: 5 }),
    forgeApi.getMission().catch(() => null),
  ]);
  return { skills, reviews, activity, mission };
}

export function Overview({ navigate }: Props) {
  const { data, error, loading, reload } = useAsync(loadOverview, "overview");

  if (error) return <><PageHeader title="Overview" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Overview" /><Loading /></>;

  const { skills, reviews, activity, mission } = data;
  if (skills.skills.length === 0) {
    return (
      <>
        <PageHeader title="Overview" />
        <EmptyLedger
          title="Nothing learned yet. FORGE fills in as your agent teaches you."
          description="Your agent plans skills, runs exercises and grades them through FORGE. Progress, reviews and evidence show up here as they happen."
          prompt={EMPTY_PROMPT}
        />
      </>
    );
  }

  const counts = countByLabel(skills.skills);
  const gaps = rankGaps(skills.skills, skills.edges).slice(0, 5);
  const overdue = reviews.due.length;
  const assessed = skills.skills.length - counts.unassessed;
  const titleOf = new Map(skills.skills.map((s) => [s.skill_id, s.title]));
  const tasks = (mission?.tasks ?? []).slice(0, 3);

  const sentence = [
    `${skills.skills.length} skill${skills.skills.length === 1 ? "" : "s"} planned`,
    assessed === 0
      ? "none assessed yet"
      : `${counts.independently_demonstrated} demonstrated independently, ${assessed - counts.independently_demonstrated} in progress`,
    overdue > 0 ? `${overdue} review${overdue === 1 ? "" : "s"} due` : "no reviews due",
  ].map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(". ") + ".";

  return (
    <>
      <PageHeader title="Overview" lead={sentence} />
      {loading ? <Loading /> : null}

      <Section title="Due now" meta={overdue > 0 ? `${overdue}` : undefined}>
        {overdue === 0 ? (
          <p className="muted">Nothing is due. Reviews are scheduled after a skill is demonstrated.</p>
        ) : (
          <ul className="ledger-list">
            {reviews.due.slice(0, 5).map((r) => {
              const delta = formatDueDelta(r.due_local_date, reviews.today_local);
              return (
                <li className="ledger-row" key={`${r.skill_id}-${r.due_local_date}`}>
                  <button className="row-link" onClick={() => navigate("skills", r.skill_id)}>
                    {r.skill_title ?? titleOf.get(r.skill_id) ?? r.skill_id}
                  </button>
                  <span className={delta.isOverdue ? "overdue-text" : "due-text"}>
                    {delta.isOverdue ? "! " : ""}
                    {delta.label}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </Section>

      {tasks.length > 0 ? (
        <Section title="Next up" meta={`${mission?.budget_minutes ?? 0} min budget`}>
          <ul className="ledger-list">
            {tasks.map((t) => (
              <li className="ledger-row" key={t.exercise_version_id}>
                <div className="ledger-row__body">
                  <button className="row-link" onClick={() => navigate("skills", t.skill_id)}>
                    {t.title ?? titleOf.get(t.skill_id) ?? t.skill_id}
                  </button>
                  {t.top_factors.length > 0 ? (
                    <div className="ledger-row__sub">{t.top_factors.join(" · ")}</div>
                  ) : null}
                </div>
                <span className="ledger-row__aside mono">{t.expected_minutes} min</span>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      <Section title="Gaps blocking progress">
        {gaps.length === 0 ? (
          <p className="muted">No assessed skill is holding others back.</p>
        ) : (
          <ul className="ledger-list">
            {gaps.map(({ skill, blocks }) => (
              <li className="ledger-row" key={skill.skill_id}>
                <button className="row-link" onClick={() => navigate("skills", skill.skill_id)}>
                  {skill.title}
                </button>
                <span className="ledger-row__aside">
                  <MasteryIndicator label={skill.status_label} />
                  {blocks > 0 ? <span>blocks {blocks}</span> : null}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Recent activity" meta={<button className="row-link" onClick={() => navigate("activity")}>All activity</button>}>
        {activity.items.length === 0 ? (
          <p className="muted">No activity recorded yet.</p>
        ) : (
          <ul className="ledger-list">
            {activity.items.map((item) => (
              <li className="ledger-row" key={item.event_id}>
                <div className="ledger-row__main">
                  <span className="activity-glyph"><EventGlyph type={item.type} /></span>
                  <span className="ledger-row__body">{humanizeSummary(item.summary)}</span>
                </div>
                <span className="activity-time" title={`${formatDayHeading(item.timestamp)} ${formatClockTime(item.timestamp)}`}>
                  {formatRelativeTime(item.timestamp)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <PromptLine lead="Stuck? Ask your agent:" prompt="Use FORGE to pick my next exercise and explain why." />
    </>
  );
}
