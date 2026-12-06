import { useEffect, useState } from "react";
import { forgeApi } from "../api/client";
import { MasteryBadge, StatusBadge, VerificationBadge } from "../components/StatusBadge";
import { getLocaleCopy } from "../i18n";
import type { ExplanationLocale, MissionResponse, ProjectRecord } from "../types";

const BUDGET_OPTIONS = [15, 30, 60, 90] as const;

interface MissionHomeProps {
  locale: ExplanationLocale;
  projects: ProjectRecord[];
  activeProjectId: string;
  refreshNonce?: number;
  onSelectProject: (projectId: string) => void;
  onLaunchExercise: (skillId: string, exerciseVersionId?: string) => void;
}

export function MissionHome({
  locale,
  projects,
  activeProjectId,
  refreshNonce = 0,
  onSelectProject,
  onLaunchExercise,
}: MissionHomeProps) {
  const copy = getLocaleCopy(locale);
  const [budgetMinutes, setBudgetMinutes] = useState<number>(60);
  const [overrideBlocked, setOverrideBlocked] = useState<boolean>(false);
  const [mission, setMission] = useState<MissionResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadMission = async (minutes: number, projectId: string, override: boolean) => {
    setLoading(true);
    setError(null);
    try {
      const data = await forgeApi.getMission({
        minutes,
        projectId: projectId || undefined,
        overrideBlocked: override,
      });
      setMission(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load daily mission.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadMission(budgetMinutes, activeProjectId, overrideBlocked);
  }, [budgetMinutes, activeProjectId, overrideBlocked, refreshNonce]);

  const activeProject = projects.find((p) => p.project_id === activeProjectId) ?? null;
  const projTotal = mission?.project_progress.total_mapped ?? 0;
  const projApproved = mission?.project_progress.approved_skills ?? 0;
  const learnTotal = mission?.learning_progress.total_skills ?? 0;
  const learnDemo = mission?.learning_progress.demonstrated_skills ?? 0;

  return (
    <div className="surface-stack" aria-labelledby="mission-heading">
      <section className="panel">
        <div className="panel__header">
          <div>
            <h2 id="mission-heading">{copy.mission.title}</h2>
            <p className="muted-text">{copy.mission.intro}</p>
          </div>
          <div className="inline-controls">
            <div className="field field--compact">
              <label htmlFor="mission-project-select">Current Project</label>
              <select
                id="mission-project-select"
                value={activeProjectId}
                onChange={(e) => onSelectProject(e.target.value)}
              >
                <option value="">All Curriculum &amp; Projects</option>
                {projects.map((proj) => (
                  <option key={proj.project_id} value={proj.project_id}>
                    {proj.root_alias} ({proj.project_id})
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={() => void loadMission(budgetMinutes, activeProjectId, overrideBlocked)}
              disabled={loading}
            >
              Refresh Plan
            </button>
          </div>
        </div>

        <div className="mission-toolbar">
          <div className="budget-group" role="group" aria-label={copy.mission.budgetLabel}>
            <span className="field-label">{copy.mission.budgetLabel}:</span>
            {BUDGET_OPTIONS.map((mins) => (
              <button
                key={mins}
                type="button"
                className={`btn btn--chip ${budgetMinutes === mins ? "btn--chip-active" : ""}`}
                aria-pressed={budgetMinutes === mins}
                onClick={() => setBudgetMinutes(mins)}
              >
                {mins} min
              </button>
            ))}
          </div>

          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={overrideBlocked}
              onChange={(e) => setOverrideBlocked(e.target.checked)}
            />
            <span>Override blocked prerequisites</span>
          </label>
        </div>

        <p className="muted-text">
          Active scope:{" "}
          <strong>{activeProject ? `${activeProject.root_alias} (${activeProject.root_path})` : "All tracks"}</strong>
        </p>

        {error && (
          <div className="status-banner status-banner--danger" role="alert">
            {error}
          </div>
        )}

        <div className="meters-grid" aria-label="Separate project and mastery progress indicators">
          <div className="meter-card">
            <div className="meter-card__top">
              <strong>{copy.mission.projectCompletion}</strong>
              <span className="mono">
                {projTotal > 0 ? `${projApproved} / ${projTotal} mapped skills` : "No mapped skills yet"}
              </span>
            </div>
            {projTotal > 0 && (
              <div
                className="progress-track"
                role="progressbar"
                aria-label={copy.mission.projectCompletion}
                aria-valuemin={0}
                aria-valuemax={projTotal}
                aria-valuenow={projApproved}
              >
                <div
                  className="progress-fill progress-fill--project"
                  style={{ width: `${Math.min(100, Math.round((projApproved / projTotal) * 100))}%` }}
                />
              </div>
            )}
            <span className="muted-text">
              Completed project tasks: {mission?.project_progress.completed_tasks ?? 0}
            </span>
          </div>

          <div className="meter-card">
            <div className="meter-card__top">
              <strong>{copy.mission.learningMastery}</strong>
              <span className="mono">
                {learnTotal > 0 ? `${learnDemo} / ${learnTotal} demonstrated` : "No skills yet"}
              </span>
            </div>
            {learnTotal > 0 && (
              <div
                className="progress-track"
                role="progressbar"
                aria-label={copy.mission.learningMastery}
                aria-valuemin={0}
                aria-valuemax={learnTotal}
                aria-valuenow={learnDemo}
              >
                <div
                  className="progress-fill progress-fill--mastery"
                  style={{ width: `${Math.min(100, Math.round((learnDemo / learnTotal) * 100))}%` }}
                />
              </div>
            )}
            <span className="muted-text">
              Practiced skills: {mission?.learning_progress.practiced_skills ?? 0}
            </span>
          </div>
        </div>
        <p className="muted-text">{copy.mission.metersNote}</p>
      </section>

      <div className="two-col-grid">
        <section className="panel" aria-labelledby="recommended-tasks-heading">
          <h3 id="recommended-tasks-heading">{copy.mission.recommendedTasks}</h3>
          {loading && !mission ? (
            <p className="muted-text">Computing deterministic plan...</p>
          ) : !mission || mission.tasks.length === 0 ? (
            <div className="empty-state">
              {learnTotal === 0
                ? "No skills or exercises yet. Ask your coding agent to author skills for your learning goal."
                : `No tasks fit inside ${budgetMinutes} minutes without overriding prerequisites. Try 60–90 minutes or enable prerequisite override.`}
            </div>
          ) : (
            <ul className="card-list">
              {mission.tasks.map((task) => (
                <li key={`${task.skill_id}-${task.exercise_version_id}`} className="task-card">
                  <div className="task-card__header">
                    <div>
                      <strong>{task.title || task.skill_id}</strong>
                      <div className="mono muted-text">
                        {task.skill_id} · {task.exercise_version_id}
                      </div>
                    </div>
                    <div className="badge-row">
                      {task.due && <StatusBadge symbol="⏰" label="Review Due" tone="warning" />}
                      {task.blocked && <StatusBadge symbol="⊘" label="Prereq Overridden" tone="warning" />}
                      <StatusBadge symbol="◷" label={`${task.expected_minutes} min`} tone="neutral" />
                    </div>
                  </div>
                  <div className="task-card__factors">
                    <span className="muted-text">Ranking factors (priority {task.priority.toFixed(2)}):</span>
                    <ul className="inline-tag-list">
                      {task.top_factors.map((factor, idx) => (
                        <li key={idx} className="tag">
                          {factor}
                        </li>
                      ))}
                    </ul>
                  </div>
                  <div className="task-card__actions">
                    <button
                      type="button"
                      className="btn btn--primary"
                      onClick={() => onLaunchExercise(task.skill_id, task.exercise_version_id)}
                    >
                      Start Lesson / Practice
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="surface-stack">
          <section className="panel" aria-labelledby="due-reviews-heading">
            <h3 id="due-reviews-heading">{copy.mission.dueReviews}</h3>
            {!mission || mission.due_reviews.length === 0 ? (
              <p className="muted-text">No spaced reviews due today.</p>
            ) : (
              <ul className="compact-list">
                {mission.due_reviews.map((rev) => (
                  <li key={rev.review_id || rev.skill_id} className="compact-list__row">
                    <div>
                      <span className="mono">{rev.skill_id}</span>
                      <div className="muted-text">
                        Due {rev.due_local_date} {rev.timezone ? `(${rev.timezone})` : ""}
                      </div>
                    </div>
                    <div className="button-group">
                      <StatusBadge symbol="⏰" label="Review Due" tone="warning" />
                      <button
                        type="button"
                        className="btn btn--secondary"
                        onClick={() => onLaunchExercise(rev.skill_id)}
                      >
                        Review
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel" aria-labelledby="needs-practice-heading">
            <h3 id="needs-practice-heading">{copy.mission.needsPractice}</h3>
            {!mission || mission.skills_needing_practice.length === 0 ? (
              <p className="muted-text">No unassessed or weak skills flagged right now.</p>
            ) : (
              <ul className="compact-list">
                {mission.skills_needing_practice.map((item) => (
                  <li key={item.skill_id} className="compact-list__row">
                    <div>
                      <strong>{item.title || item.skill_id}</strong>
                      <div className="muted-text">{item.reason || item.skill_id}</div>
                    </div>
                    <div className="button-group">
                      {item.status_label && <MasteryBadge label={item.status_label} />}
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => onLaunchExercise(item.skill_id)}
                      >
                        Practice
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel" aria-labelledby="recent-evidence-heading">
            <h3 id="recent-evidence-heading">{copy.mission.recentEvidence}</h3>
            {!mission || mission.recent_evidence.length === 0 ? (
              <p className="muted-text">No independent evidence recorded yet.</p>
            ) : (
              <ul className="compact-list">
                {mission.recent_evidence.map((ev, idx) => (
                  <li key={ev.event_id || `${ev.skill_id}-${idx}`} className="compact-list__row">
                    <div>
                      <strong>{ev.title || ev.skill_id || "Evidence"}</strong>
                      <div className="muted-text">{ev.summary || ev.occurred_at || ""}</div>
                    </div>
                    {ev.verification_kind && (
                      <VerificationBadge
                        kind={ev.verification_kind}
                        simulationLabel={ev.simulation_label}
                      />
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
