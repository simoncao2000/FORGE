import { forgeApi } from "../api/client";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine, Section } from "../components/Layout";
import { MasteryIndicator } from "../components/Mastery";
import { useAsync } from "../hooks/useAsync";
import type { MasteryLabel, SectionId, SkillSummary } from "../types";
import { formatMasteryLabel } from "../utils/format";
import { countByLabel, MASTERY_ORDER, rankGaps } from "../utils/skills";

const SEG: Record<MasteryLabel, string> = {
  independently_demonstrated: "demonstrated",
  review_due: "review_due",
  practicing: "practicing",
  emerging: "emerging",
  unassessed: "unassessed",
};

function StackBar({ skills }: { skills: SkillSummary[] }) {
  const counts = countByLabel(skills);
  return (
    <div className="stack-bar" aria-hidden="true">
      {MASTERY_ORDER.filter((l) => counts[l] > 0).map((l) => (
        <span key={l} className={`stack-bar__seg stack-bar__seg--${SEG[l]}`} style={{ flex: counts[l] }} />
      ))}
    </div>
  );
}

function countsText(skills: SkillSummary[]): string {
  const c = countByLabel(skills);
  return MASTERY_ORDER.filter((l) => c[l] > 0)
    .map((l) => `${c[l]} ${formatMasteryLabel(l).toLowerCase()}`)
    .join(" · ");
}

export function Mastery({ navigate }: { navigate: (s: SectionId, id?: string | null) => void }) {
  const { data, error, reload } = useAsync(() => forgeApi.getSkills(), "skills-mastery");
  if (error) return <><PageHeader title="Mastery & gaps" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Mastery & gaps" /><Loading /></>;
  if (data.skills.length === 0) {
    return (
      <>
        <PageHeader title="Mastery & gaps" />
        <EmptyLedger
          title="Needs at least one skill."
          description="Once skills exist, this view shows where you stand per track and which weak skills hold others back."
          prompt="Use FORGE to assess where I am with Rust."
        />
      </>
    );
  }
  const tracks = [...new Set(data.skills.map((s) => s.track))].sort();
  const gaps = rankGaps(data.skills, data.edges);
  const unassessed = data.skills.filter((s) => s.status_label === "unassessed");

  return (
    <>
      <PageHeader title="Mastery & gaps" lead="Counts per track, then the weak skills that block the most others. Unassessed skills are listed apart, never counted as zero." />
      <Section title="By track">
        {tracks.map((track) => {
          const inTrack = data.skills.filter((s) => s.track === track);
          return (
            <div className="track-row" key={track}>
              <div className="track-row__top">
                <span className="track-row__name">{track}</span>
                <span className="track-row__counts">{countsText(inTrack)}</span>
              </div>
              <StackBar skills={inTrack} />
            </div>
          );
        })}
      </Section>
      <Section title="Gaps" meta={gaps.length > 0 ? `${gaps.length}` : undefined}>
        {gaps.length === 0 ? (
          <p className="muted">No emerging or review-due skills.</p>
        ) : (
          <ol className="ledger-list">
            {gaps.map(({ skill, blocks }) => (
              <li className="ledger-row" key={skill.skill_id}>
                <button className="row-link" onClick={() => navigate("skills", skill.skill_id)}>{skill.title}</button>
                <span className="ledger-row__aside">
                  <MasteryIndicator label={skill.status_label} />
                  {blocks > 0 ? <span>blocks {blocks} skill{blocks === 1 ? "" : "s"}</span> : null}
                </span>
              </li>
            ))}
          </ol>
        )}
      </Section>
      <Section title="Not assessed yet" meta={`${unassessed.length}`}>
        {unassessed.length === 0 ? (
          <p className="muted">Every skill has at least one assessment.</p>
        ) : (
          <ul className="ledger-list">
            {unassessed.map((s) => (
              <li className="ledger-row" key={s.skill_id}>
                <button className="row-link" onClick={() => navigate("skills", s.skill_id)}>{s.title}</button>
                <MasteryIndicator label="unassessed" />
              </li>
            ))}
          </ul>
        )}
      </Section>
      <PromptLine lead="Close a gap:" prompt="Use FORGE to give me a diagnostic for my weakest skill." />
    </>
  );
}
