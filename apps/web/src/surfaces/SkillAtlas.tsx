import { useEffect, useMemo, useState } from "react";
import { forgeApi } from "../api/client";
import {
  MasteryBadge,
  masteryLabelDisplay,
  VerificationBadge,
} from "../components/StatusBadge";
import { getLocaleCopy, pickExercisePrompt } from "../i18n";
import type {
  ExplanationLocale,
  SkillDetailResponse,
  SkillEdge,
  SkillSummary,
} from "../types";
import { computeDagLayout } from "../utils/dagLayout";

const PACK_TRACK_FILTERS: Array<{ id: string; label: string; aliases: string[] }> = [
  { id: "", label: "All tracks", aliases: [] },
  { id: "fundamentals", label: "Fundamentals", aliases: ["fundamentals", "pack.fundamentals"] },
  { id: "backend_supabase", label: "Backend / Supabase", aliases: ["backend_supabase", "backend", "pack.backend_supabase"] },
  { id: "aws", label: "AWS", aliases: ["aws", "cloud", "pack.aws"] },
  { id: "rust", label: "Rust", aliases: ["rust", "systems", "pack.rust"] },
  { id: "pdfium_systems", label: "PDFium / Systems", aliases: ["pdfium_systems", "systems", "pack.pdfium_systems"] },
  { id: "ml_llm", label: "ML / LLM", aliases: ["ml_llm", "ai_ml", "pack.ml_llm"] },
  { id: "frontend_perf", label: "Frontend / Perf", aliases: ["frontend_perf", "frontend", "pack.frontend_perf"] },
  { id: "interviews_ownership", label: "Interviews / Ownership", aliases: ["interviews_ownership", "interviews", "pack.interviews_ownership"] },
];

interface SkillAtlasProps {
  locale: ExplanationLocale;
  initialSelectedSkillId?: string;
  refreshNonce?: number;
  onLaunchExercise: (skillId: string, exerciseVersionId?: string) => void;
}

export function SkillAtlas({
  locale,
  initialSelectedSkillId,
  refreshNonce = 0,
  onLaunchExercise,
}: SkillAtlasProps) {
  const copy = getLocaleCopy(locale);

  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [edges, setEdges] = useState<SkillEdge[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [trackFilter, setTrackFilter] = useState("");
  const [selectedSkillId, setSelectedSkillId] = useState<string>(initialSelectedSkillId || "");
  const [detail, setDetail] = useState<SkillDetailResponse | null>(null);
  const [showRawP, setShowRawP] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoadingList(true);
      setError(null);
      try {
        const res = await forgeApi.getSkills();
        if (cancelled) return;
        setSkills(res.skills);
        setEdges(res.edges);
        if (!selectedSkillId && res.skills.length > 0) {
          setSelectedSkillId(initialSelectedSkillId || res.skills[0].skill_id);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load skills.");
        }
      } finally {
        if (!cancelled) setLoadingList(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [refreshNonce]);

  useEffect(() => {
    if (initialSelectedSkillId) {
      setSelectedSkillId(initialSelectedSkillId);
    }
  }, [initialSelectedSkillId]);

  useEffect(() => {
    if (!selectedSkillId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    const loadDetail = async () => {
      setLoadingDetail(true);
      try {
        const res = await forgeApi.getSkillDetail(selectedSkillId);
        if (!cancelled) setDetail(res);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load skill details.");
        }
      } finally {
        if (!cancelled) setLoadingDetail(false);
      }
    };
    void loadDetail();
    return () => {
      cancelled = true;
    };
  }, [selectedSkillId, refreshNonce]);

  const filteredSkills = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filterEntry = PACK_TRACK_FILTERS.find((f) => f.id === trackFilter);
    return skills.filter((skill) => {
      if (trackFilter) {
        const aliases = filterEntry?.aliases ?? [trackFilter];
        const packMatches = aliases.some(
          (a) =>
            skill.track.toLowerCase() === a.toLowerCase() ||
            skill.pack_id.toLowerCase() === a.toLowerCase() ||
            skill.pack_id.toLowerCase().endsWith(`.${a.toLowerCase()}`),
        );
        if (!packMatches) return false;
      }
      if (q) {
        const haystack = `${skill.skill_id} ${skill.title} ${skill.description} ${skill.track}`.toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [skills, searchQuery, trackFilter]);

  const filteredSkillIds = useMemo(
    () => new Set(filteredSkills.map((s) => s.skill_id)),
    [filteredSkills],
  );
  const filteredEdges = useMemo(
    () => edges.filter((e) => filteredSkillIds.has(e.from_skill_id) && filteredSkillIds.has(e.to_skill_id)),
    [edges, filteredSkillIds],
  );

  const dag = useMemo(
    () => computeDagLayout(filteredSkills, filteredEdges),
    [filteredSkills, filteredEdges],
  );

  return (
    <div className="surface-stack" aria-labelledby="skills-heading">
      <section className="panel">
        <div className="panel__header">
          <div>
            <h2 id="skills-heading">{copy.skills.title}</h2>
            <p className="muted-text">{copy.skills.intro}</p>
          </div>
          <div className="field field--compact">
            <label htmlFor="skill-search-input">Search skills</label>
            <input
              id="skill-search-input"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter by ID, concept, or pack..."
            />
          </div>
        </div>

        <div className="track-filters" role="group" aria-label="Track filters">
          {PACK_TRACK_FILTERS.map((f) => (
            <button
              key={f.id || "all"}
              type="button"
              className={`btn btn--chip ${trackFilter === f.id ? "btn--chip-active" : ""}`}
              aria-pressed={trackFilter === f.id}
              onClick={() => setTrackFilter(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="status-banner status-banner--danger" role="alert">
            {error}
          </div>
        )}
      </section>

      <div className="atlas-grid">
        <div className="surface-stack">
          <section className="panel" aria-labelledby="dag-heading">
            <div className="panel__header">
              <h3 id="dag-heading">{copy.skills.dagTitle}</h3>
              <div className="button-group" role="group" aria-label="Graph zoom controls">
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.15).toFixed(2))))}
                >
                  Zoom Out
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => setZoom(1)}
                >
                  Reset ({Math.round(zoom * 100)}%)
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => setZoom((z) => Math.min(1.6, Number((z + 0.15).toFixed(2))))}
                >
                  Zoom In
                </button>
              </div>
            </div>

            {loadingList ? (
              <p className="muted-text">Loading curriculum DAG...</p>
            ) : dag.nodes.length === 0 ? (
              <div className="empty-state">No skills match the active search or track filter.</div>
            ) : (
              <div className="dag-scroll-container">
                <svg
                  role="img"
                  aria-label={`Skill prerequisite graph with ${dag.nodes.length} skills`}
                  width={Math.round(dag.width * zoom)}
                  height={Math.round(dag.height * zoom)}
                  viewBox={`0 0 ${dag.width} ${dag.height}`}
                  className="dag-svg"
                >
                  <defs>
                    <marker
                      id="dag-arrow"
                      viewBox="0 0 10 10"
                      refX="9"
                      refY="5"
                      markerWidth="6"
                      markerHeight="6"
                      orient="auto-start-reverse"
                    >
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="currentColor" />
                    </marker>
                  </defs>

                  {dag.edges.map((edge) => {
                    const x1 = edge.from.x + edge.from.width;
                    const y1 = edge.from.y + edge.from.height / 2;
                    const x2 = edge.to.x;
                    const y2 = edge.to.y + edge.to.height / 2;
                    const cx = (x1 + x2) / 2;
                    return (
                      <path
                        key={`${edge.from.skill.skill_id}->${edge.to.skill.skill_id}`}
                        d={`M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`}
                        fill="none"
                        className="dag-edge"
                        markerEnd="url(#dag-arrow)"
                      />
                    );
                  })}

                  {dag.nodes.map((node) => {
                    const isSelected = node.skill.skill_id === selectedSkillId;
                    const status = masteryLabelDisplay(node.skill.status_label);
                    return (
                      <g
                        key={node.skill.skill_id}
                        role="button"
                        tabIndex={0}
                        aria-label={`${node.skill.title} (${node.skill.skill_id}) — ${status.text}`}
                        aria-pressed={isSelected}
                        className={`dag-node dag-node--${status.tone} ${isSelected ? "dag-node--selected" : ""}`}
                        onClick={() => setSelectedSkillId(node.skill.skill_id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setSelectedSkillId(node.skill.skill_id);
                          }
                        }}
                      >
                        <rect
                          x={node.x}
                          y={node.y}
                          width={node.width}
                          height={node.height}
                          rx={8}
                          ry={8}
                          className="dag-node__rect"
                        />
                        <text x={node.x + 10} y={node.y + 22} className="dag-node__title">
                          {node.skill.title.length > 24
                            ? `${node.skill.title.slice(0, 23)}…`
                            : node.skill.title}
                        </text>
                        <text x={node.x + 10} y={node.y + 40} className="dag-node__id">
                          {node.skill.skill_id}
                        </text>
                        <text x={node.x + 10} y={node.y + 56} className="dag-node__status">
                          {status.symbol} {status.text}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>
            )}
          </section>

          <section className="panel" aria-labelledby="skill-list-heading">
            <h3 id="skill-list-heading">
              {copy.skills.listTitle} ({filteredSkills.length})
            </h3>
            <ul className="skill-directory-list">
              {filteredSkills.map((skill) => {
                const isSelected = skill.skill_id === selectedSkillId;
                return (
                  <li key={skill.skill_id}>
                    <button
                      type="button"
                      className={`skill-directory-btn ${isSelected ? "skill-directory-btn--active" : ""}`}
                      aria-current={isSelected ? "true" : undefined}
                      onClick={() => setSelectedSkillId(skill.skill_id)}
                    >
                      <div>
                        <strong>{skill.title}</strong>
                        <div className="mono muted-text">
                          {skill.skill_id} · {skill.track}
                        </div>
                      </div>
                      <MasteryBadge label={skill.status_label} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        </div>

        <aside className="panel" aria-labelledby="skill-detail-heading">
          <h3 id="skill-detail-heading">{copy.skills.detailTitle}</h3>
          {loadingDetail ? (
            <p className="muted-text">Loading skill evidence...</p>
          ) : !detail ? (
            <div className="empty-state">Select any skill node or list entry to inspect mastery evidence.</div>
          ) : (
            <div className="detail-stack">
              <div className="detail-header">
                <h4>{detail.skill.title}</h4>
                <span className="mono muted-text">{detail.skill.skill_id}</span>
                <p>{detail.skill.description}</p>
                <div className="badge-row">
                  <MasteryBadge label={detail.status_label} />
                  <span className="tag">{detail.skill.is_practical ? "Practical" : "Conceptual"}</span>
                  <span className="tag">track: {detail.skill.track}</span>
                </div>
              </div>

              <div className="detail-section">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={showRawP}
                    onChange={(e) => setShowRawP(e.target.checked)}
                  />
                  <span>{copy.skills.rawPToggle}</span>
                </label>
                {showRawP && (
                  <div className="callout callout--info">
                    <div className="mono">
                      Raw BKT p = {detail.p === null ? "unassessed" : detail.p.toFixed(4)}
                    </div>
                    <p className="muted-text">{detail.calibrated_disclaimer}</p>
                  </div>
                )}
              </div>

              <dl className="kv-grid">
                <dt>Evidence count</dt>
                <dd className="mono">{detail.evidence_count}</dd>
                <dt>Evidence types</dt>
                <dd>{detail.evidence_types.length ? detail.evidence_types.join(", ") : "None yet"}</dd>
                <dt>Next review date</dt>
                <dd className="mono">{detail.next_review_date || "Not scheduled"}</dd>
              </dl>

              <div className="detail-section">
                <h4>Prerequisite Gaps</h4>
                {detail.prerequisite_gaps.length === 0 ? (
                  <p className="muted-text">All prerequisites satisfied (or none required).</p>
                ) : (
                  <ul className="button-list">
                    {detail.prerequisite_gaps.map((gapId) => (
                      <li key={gapId}>
                        <button
                          type="button"
                          className="btn btn--chip"
                          onClick={() => setSelectedSkillId(gapId)}
                        >
                          ⊘ Missing prereq: {gapId}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="detail-section">
                <h4>Linked Project Locations</h4>
                {detail.project_locations.length === 0 ? (
                  <p className="muted-text">No repository locations mapped to this skill.</p>
                ) : (
                  <ul className="mono-list">
                    {detail.project_locations.map((loc, idx) => (
                      <li key={`${loc.path}-${idx}`}>
                        {loc.path}:{loc.line_start}-{loc.line_end}
                        {loc.symbol ? ` (${loc.symbol})` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="detail-section">
                <h4>BKT Explanation History</h4>
                {detail.history.length === 0 ? (
                  <p className="muted-text">No mastery transitions recorded yet.</p>
                ) : (
                  <ul className="history-list">
                    {detail.history.map((entry, idx) => (
                      <li key={entry.event_id || idx}>
                        <div className="mono muted-text">
                          {entry.occurred_at}
                          {entry.p_before != null && entry.p_after != null
                            ? ` · p: ${entry.p_before.toFixed(3)} -> ${entry.p_after.toFixed(3)}`
                            : ""}
                        </div>
                        <div>{entry.explanation}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="detail-section">
                <h4>Exercises ({detail.exercises.length})</h4>
                {detail.exercises.length === 0 ? (
                  <p className="muted-text">No exercises loaded for this skill.</p>
                ) : (
                  <ul className="card-list">
                    {detail.exercises.map((ex) => {
                      const promptPreview = pickExercisePrompt(ex, locale).text;
                      return (
                        <li key={ex.exercise_version_id} className="mini-card">
                          <div className="badge-row">
                            <span className="mono">{ex.exercise_version_id}</span>
                            <span className="tag">{ex.kind}</span>
                            <span className="tag">{ex.expected_minutes} min</span>
                            <VerificationBadge
                              kind={ex.verification_kind}
                              simulationLabel={ex.simulation_label}
                            />
                          </div>
                          <p className="muted-text">{promptPreview.slice(0, 140)}{promptPreview.length > 140 ? "…" : ""}</p>
                          <button
                            type="button"
                            className="btn btn--primary"
                            onClick={() => onLaunchExercise(detail.skill.skill_id, ex.exercise_version_id)}
                          >
                            Launch Exercise
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
