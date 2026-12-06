import { useEffect, useState } from "react";
import { forgeApi } from "../api/client";
import { BktChart } from "../components/BktChart";
import { EvidenceTag } from "../components/Evidence";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine } from "../components/Layout";
import { MasteryIndicator } from "../components/Mastery";
import { SkillDag } from "../components/SkillDag";
import { useAsync } from "../hooks/useAsync";
import type { SectionId, SkillSummary } from "../types";
import { formatDayHeading, humanizeEventName } from "../utils/format";
import { SegmentedControl, SegmentedControlItem } from "../ui";

interface Props {
  selectedId: string | null;
  view: string | null;
  navigate: (section: SectionId, itemId?: string | null, params?: Record<string, string | undefined>) => void;
}

const WIDE = "(min-width: 800px)";

function useIsWide(): boolean {
  const [wide, setWide] = useState(() => typeof window.matchMedia === "function" && window.matchMedia(WIDE).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(WIDE);
    const on = () => setWide(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return wide;
}

function SkillDetail({ skillId, titleOf, onOpen }: { skillId: string; titleOf: Map<string, string>; onOpen: (id: string) => void }) {
  const { data, error, loading } = useAsync(() => forgeApi.getSkillDetail(skillId), `skill-${skillId}`);
  if (error) return <ErrorNotice message={error} />;
  if (!data || loading) return <Loading />;
  const { skill } = data;
  return (
    <aside className="skill-detail-pane" aria-label={`${skill.title} details`}>
      <h2 className="skill-detail-pane__title">{skill.title}</h2>
      <div className="skill-detail-pane__id">{skill.skill_id}</div>
      {skill.description ? <p className="skill-detail-pane__desc">{skill.description}</p> : null}
      <MasteryIndicator label={data.status_label} />
      {data.p !== null ? (
        <p className="bkt-disclaimer">
          Estimate {data.p.toFixed(2)} of 1. {data.calibrated_disclaimer || "Uncalibrated estimate, not a measured score."}
        </p>
      ) : (
        <p className="bkt-disclaimer">Not assessed yet. No estimate exists.</p>
      )}
      {data.next_review_date ? <p className="text-sm">Next review: <span className="mono">{data.next_review_date}</span></p> : null}

      {data.prerequisite_gaps.length > 0 ? (
        <div className="detail-block">
          <h3 className="detail-block__heading">Prerequisites not yet demonstrated</h3>
          <ul className="ledger-list">
            {data.prerequisite_gaps.map((id) => (
              <li className="ledger-row" key={id}>
                <button className="row-link" onClick={() => onOpen(id)}>{titleOf.get(id) ?? id}</button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {data.history.length > 0 ? (
        <div className="detail-block">
          <h3 className="detail-block__heading">Mastery history</h3>
          <BktChart history={data.history} />
          <ul className="ledger-list">
            {[...data.history].reverse().map((h, i) => (
              <li className="ledger-row" key={h.event_id ?? i}>
                <div className="ledger-row__body">
                  <div className="text-sm">{humanizeEventName(h.explanation)}</div>
                  <div className="ledger-row__sub mono">{formatDayHeading(h.occurred_at)}</div>
                </div>
                <EvidenceTag kind={h.evidence_source} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {data.exercises.length > 0 ? (
        <div className="detail-block">
          <h3 className="detail-block__heading">Exercises</h3>
          <ul className="ledger-list">
            {data.exercises.map((ex) => (
              <li className="ledger-row" key={ex.exercise_version_id}>
                <div className="ledger-row__body">
                  <div className="text-sm">{ex.prompt.split("\n")[0].slice(0, 120)}</div>
                  <div className="ledger-row__sub mono">{ex.kind} · {ex.expected_minutes} min</div>
                </div>
                <EvidenceTag kind={ex.verification_kind} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {data.project_locations.length > 0 ? (
        <div className="detail-block">
          <h3 className="detail-block__heading">Where it shows up in your code</h3>
          <ul className="ledger-list">
            {data.project_locations.map((loc) => (
              <li className="ledger-row mono text-xs" key={`${loc.path}:${loc.line_start}`}>
                {loc.path}:{loc.line_start}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </aside>
  );
}

function Outline({ skills, selectedId, onSelect }: { skills: SkillSummary[]; selectedId: string | null; onSelect: (id: string) => void }) {
  const tracks = [...new Set(skills.map((s) => s.track))].sort();
  return (
    <div>
      {tracks.map((track) => (
        <section key={track} className="day-group" aria-label={track}>
          <h2 className="day-group__heading">{track}</h2>
          <ul className="ledger-list">
            {skills
              .filter((s) => s.track === track)
              .map((s) => (
                <li className="ledger-row" key={s.skill_id}>
                  <button className="row-link" aria-current={s.skill_id === selectedId ? "true" : undefined} onClick={() => onSelect(s.skill_id)}>
                    {s.title}
                  </button>
                  <MasteryIndicator label={s.status_label} />
                </li>
              ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

export function SkillMap({ selectedId, view, navigate }: Props) {
  const { data, error, reload } = useAsync(() => forgeApi.getSkills(), "skills");
  const wide = useIsWide();
  if (error) return <><PageHeader title="Skill map" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Skill map" /><Loading /></>;
  if (data.skills.length === 0) {
    return (
      <>
        <PageHeader title="Skill map" />
        <EmptyLedger
          title="No skills yet. Your agent draws the map as it plans your path."
          description="Each skill is a node; arrows point from a prerequisite to what it unlocks."
          prompt="Use FORGE to plan what I need to learn for building a REST API in Go, with prerequisites."
        />
      </>
    );
  }

  const mode = view === "outline" || view === "map" ? view : wide ? "map" : "outline";
  const select = (id: string) => navigate("skills", id, { view: mode });
  const titleOf = new Map(data.skills.map((s) => [s.skill_id, s.title]));
  const known = selectedId !== null && titleOf.has(selectedId);

  return (
    <>
      <PageHeader
        title="Skill map"
        lead={`${data.skills.length} skills. Select one to see its prerequisites, dependents and history.`}
        controls={
          <SegmentedControl
            label="Skill view"
            value={mode}
            onChange={(v: string) => navigate("skills", selectedId, { view: v })}
          >
            <SegmentedControlItem value="map" label="Map" />
            <SegmentedControlItem value="outline" label="Outline" />
          </SegmentedControl>
        }
      />
      <div className={`skill-map-layout${known ? "" : " skill-map-layout--single"}`}>
        <div>
          {mode === "map" ? (
            <SkillDag skills={data.skills} edges={data.edges} selectedId={known ? selectedId : null} onSelect={select} />
          ) : (
            <Outline skills={data.skills} selectedId={selectedId} onSelect={select} />
          )}
        </div>
        {known && selectedId ? <SkillDetail skillId={selectedId} titleOf={titleOf} onOpen={select} /> : null}
      </div>
      <PromptLine lead="Stuck on a skill?" prompt="Use FORGE to explain this again with a new example." />
    </>
  );
}
