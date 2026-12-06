import { useEffect, useState } from "react";
import { forgeApi } from "../api/client";
import { ExerciseWorkspace } from "../components/ExerciseWorkspace";
import { StatusBadge } from "../components/StatusBadge";
import { getLocaleCopy } from "../i18n";
import type {
  ExerciseVersion,
  ExplanationLocale,
  ImportDiffResponse,
  ProjectDetailResponse,
  ProjectRecord,
  SessionRecord,
} from "../types";

interface ProjectLabProps {
  locale: ExplanationLocale;
  offlineMode: boolean;
  projects: ProjectRecord[];
  activeProjectId: string;
  activeSession: SessionRecord | null;
  launchRequest: { skillId: string; exerciseVersionId?: string; nonce: number } | null;
  onProjectsUpdated: () => void;
  onSelectProject: (projectId: string) => void;
  onSessionChange: (session: SessionRecord) => void;
  onProgressUpdated: () => void;
}

export function ProjectLab({
  locale,
  offlineMode,
  projects,
  activeProjectId,
  activeSession,
  launchRequest,
  onProjectsUpdated,
  onSelectProject,
  onSessionChange,
  onProgressUpdated,
}: ProjectLabProps) {
  const copy = getLocaleCopy(locale);

  const [repoPath, setRepoPath] = useState("");
  const [repoAlias, setRepoAlias] = useState("");
  const [detail, setDetail] = useState<ProjectDetailResponse | null>(null);
  const [selectedExercise, setSelectedExercise] = useState<ExerciseVersion | null>(null);
  const [availableExercises, setAvailableExercises] = useState<ExerciseVersion[]>([]);

  const [decisionQuestion, setDecisionQuestion] = useState("");
  const [decisionChoice, setDecisionChoice] = useState("");
  const [decisionAlts, setDecisionAlts] = useState("");
  const [decisionRationale, setDecisionRationale] = useState("");
  const [decisionTicketId, setDecisionTicketId] = useState("");

  const [handoffTitle, setHandoffTitle] = useState("");
  const [handoffProblem, setHandoffProblem] = useState("");
  const [handoffPredictions, setHandoffPredictions] = useState("");
  const [handoffPaths, setHandoffPaths] = useState("");
  const [handoffCriteria, setHandoffCriteria] = useState("");
  const [handoffRisks, setHandoffRisks] = useState("");
  const [handoffMarkdown, setHandoffMarkdown] = useState("");

  const [commitRef, setCommitRef] = useState("HEAD");
  const [reportedTestOutput, setReportedTestOutput] = useState("");
  const [diffResult, setDiffResult] = useState<ImportDiffResponse | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const loadProjectDetail = async (projectId: string) => {
    if (!projectId) {
      setDetail(null);
      return;
    }
    try {
      const data = await forgeApi.getProject(projectId);
      setDetail(data);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to load project details.");
    }
  };

  useEffect(() => {
    void loadProjectDetail(activeProjectId);
  }, [activeProjectId]);

  useEffect(() => {
    if (!launchRequest) return;
    let cancelled = false;
    const loadSkillExercise = async () => {
      try {
        const res = await forgeApi.getSkillDetail(launchRequest.skillId);
        if (cancelled) return;
        setAvailableExercises(res.exercises);
        const match =
          res.exercises.find((e) => e.exercise_version_id === launchRequest.exerciseVersionId) ||
          res.exercises[0] ||
          null;
        setSelectedExercise(match);
      } catch (err) {
        if (!cancelled) {
          setErrorMessage(err instanceof Error ? err.message : "Failed to load exercise for skill.");
        }
      }
    };
    void loadSkillExercise();
    return () => {
      cancelled = true;
    };
  }, [launchRequest]);

  const handleLoadSkillExercises = async (skillId: string) => {
    setErrorMessage(null);
    try {
      const res = await forgeApi.getSkillDetail(skillId);
      setAvailableExercises(res.exercises);
      if (res.exercises.length > 0) {
        setSelectedExercise(res.exercises[0]);
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to load skill exercises.");
    }
  };

  const handleImportProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!repoPath.trim()) return;
    setBusyAction("import-project");
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const created = await forgeApi.createProject({
        path: repoPath.trim(),
        alias: repoAlias.trim() || undefined,
      });
      const projId = "project" in created ? created.project.project_id : created.project_id;
      setRepoPath("");
      setRepoAlias("");
      onProjectsUpdated();
      onSelectProject(projId);
      await loadProjectDetail(projId);
      setStatusMessage(`Imported local repository read-only (${projId}). Original tree untouched.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to import repository.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRefreshProject = async () => {
    if (!activeProjectId) return;
    setBusyAction("refresh-project");
    setErrorMessage(null);
    try {
      const updated = await forgeApi.refreshProject(activeProjectId);
      setDetail(updated);
      setStatusMessage("Snapshot refreshed read-only.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to refresh project.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproval = async (projectSkillId: string, approved: boolean) => {
    if (!activeProjectId) return;
    setBusyAction(`approve-${projectSkillId}`);
    setErrorMessage(null);
    try {
      await forgeApi.approveProjectSkill(activeProjectId, projectSkillId, approved);
      await loadProjectDetail(activeProjectId);
      onProgressUpdated();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to update skill approval.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRecordDecision = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeProjectId || !decisionQuestion.trim() || !decisionChoice.trim()) return;
    setBusyAction("decision");
    setErrorMessage(null);
    try {
      await forgeApi.createDecision(activeProjectId, {
        question: decisionQuestion.trim(),
        chosen_option: decisionChoice.trim(),
        alternatives: decisionAlts
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        learner_rationale: decisionRationale.trim(),
        ticket_id: decisionTicketId.trim() || undefined,
      });
      setDecisionQuestion("");
      setDecisionChoice("");
      setDecisionAlts("");
      setDecisionRationale("");
      setDecisionTicketId("");
      await loadProjectDetail(activeProjectId);
      setStatusMessage("Architecture decision recorded.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to record decision.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleGenerateHandoff = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeProjectId || !handoffTitle.trim()) return;
    setBusyAction("handoff");
    setErrorMessage(null);
    try {
      const res = await forgeApi.exportHandoff(activeProjectId, {
        ticket_title: handoffTitle.trim(),
        problem_statement: handoffProblem.trim(),
        predictions: handoffPredictions
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        permitted_paths: handoffPaths
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        acceptance_criteria: handoffCriteria
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        risks: handoffRisks
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setHandoffMarkdown(res.markdown);
      setStatusMessage("Agent handoff contract generated.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to generate handoff.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleImportDiff = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeProjectId || !commitRef.trim()) return;
    setBusyAction("import-diff");
    setErrorMessage(null);
    try {
      const res = await forgeApi.importDiff(activeProjectId, {
        commit_ref: commitRef.trim(),
        reported_test_output: reportedTestOutput.trim() || undefined,
      });
      setDiffResult(res);
      setStatusMessage(`Imported commit ${res.commit_sha} for guided review.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to import commit diff.");
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="surface-stack" aria-labelledby="project-lab-heading">
      <section className="panel">
        <div className="panel__header">
          <div>
            <h2 id="project-lab-heading">{copy.project.title}</h2>
            <p className="muted-text">{copy.project.intro}</p>
          </div>
          <div className="inline-controls">
            <div className="field field--compact">
              <label htmlFor="lab-project-select">Selected Project</label>
              <select
                id="lab-project-select"
                value={activeProjectId}
                onChange={(e) => onSelectProject(e.target.value)}
              >
                <option value="">Select a project...</option>
                {projects.map((proj) => (
                  <option key={proj.project_id} value={proj.project_id}>
                    {proj.root_alias} ({proj.project_id})
                  </option>
                ))}
              </select>
            </div>
            {activeProjectId && (
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => void handleRefreshProject()}
                disabled={busyAction !== null}
              >
                Refresh Snapshot
              </button>
            )}
          </div>
        </div>

        <form className="inline-form-grid" onSubmit={(e) => void handleImportProject(e)}>
          <div className="field">
            <label htmlFor="repo-path-input">Local Git Repository Path (read-only snapshot)</label>
            <input
              id="repo-path-input"
              type="text"
              value={repoPath}
              onChange={(e) => setRepoPath(e.target.value)}
              placeholder="/path/to/local/repo"
            />
          </div>
          <div className="field">
            <label htmlFor="repo-alias-input">Alias (optional)</label>
            <input
              id="repo-alias-input"
              type="text"
              value={repoAlias}
              onChange={(e) => setRepoAlias(e.target.value)}
              placeholder="pdf-editor"
            />
          </div>
          <div className="field field--align-end">
            <button type="submit" className="btn btn--primary" disabled={busyAction !== null}>
              {busyAction === "import-project" ? "Importing..." : "Import Read-Only"}
            </button>
          </div>
        </form>

        {statusMessage && (
          <div className="status-banner status-banner--info" role="status">
            {statusMessage}
          </div>
        )}
        {errorMessage && (
          <div className="status-banner status-banner--danger" role="alert">
            {errorMessage}
          </div>
        )}
      </section>

      {availableExercises.length > 1 && (
        <div className="panel">
          <div className="field field--compact">
            <label htmlFor="lab-exercise-select">Choose Exercise Variant</label>
            <select
              id="lab-exercise-select"
              value={selectedExercise?.exercise_version_id || ""}
              onChange={(e) => {
                const found = availableExercises.find((ex) => ex.exercise_version_id === e.target.value);
                if (found) setSelectedExercise(found);
              }}
            >
              {availableExercises.map((ex) => (
                <option key={ex.exercise_version_id} value={ex.exercise_version_id}>
                  {ex.exercise_version_id} ({ex.kind}, {ex.expected_minutes} min)
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      <ExerciseWorkspace
        exercise={selectedExercise}
        session={activeSession}
        locale={locale}
        offlineMode={offlineMode}
        projectId={activeProjectId || undefined}
        onSessionChange={onSessionChange}
        onCompleted={onProgressUpdated}
      />

      {detail && (
        <div className="two-col-grid">
          <section className="panel" aria-labelledby="project-skills-heading">
            <h3 id="project-skills-heading">Proposed Skill Map</h3>
            <p className="muted-text">{copy.project.hypothesisNote}</p>
            {detail.snapshot && (
              <div className="mono muted-text">
                snapshot: {detail.snapshot.snapshot_id} · commit: {detail.snapshot.commit_sha || "working-tree"} ·{" "}
                {detail.snapshot.file_count} files ({detail.snapshot.excluded_count} excluded)
              </div>
            )}

            {detail.project_skills.length === 0 ? (
              <p className="muted-text">No skills mapped to this snapshot yet.</p>
            ) : (
              <ul className="card-list">
                {detail.project_skills.map((ps) => (
                  <li key={ps.project_skill_id} className="mini-card">
                    <div className="task-card__header">
                      <div>
                        <strong className="mono">{ps.skill_id}</strong>
                        <span className="tag">relevance: {Math.round(ps.relevance * 100)}%</span>
                      </div>
                      <StatusBadge
                        symbol={
                          ps.approval_status === "approved"
                            ? "✓"
                            : ps.approval_status === "rejected"
                              ? "✕"
                              : "?"
                        }
                        label={ps.approval_status}
                        tone={
                          ps.approval_status === "approved"
                            ? "success"
                            : ps.approval_status === "rejected"
                              ? "danger"
                              : "warning"
                        }
                      />
                    </div>
                    <p>{ps.hypothesis || "Hypothesis (unconfirmed): mapped from repository structure."}</p>
                    {ps.source_spans.length > 0 && (
                      <div className="mono muted-text">
                        {ps.source_spans.map((sp) => `${sp.path}:${sp.line_start}-${sp.line_end}`).join(", ")}
                      </div>
                    )}
                    <div className="button-group">
                      <button
                        type="button"
                        className="btn btn--secondary"
                        onClick={() => void handleApproval(ps.project_skill_id, true)}
                        disabled={busyAction !== null}
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => void handleApproval(ps.project_skill_id, false)}
                        disabled={busyAction !== null}
                      >
                        Reject
                      </button>
                      <button
                        type="button"
                        className="btn btn--primary"
                        onClick={() => void handleLoadSkillExercises(ps.skill_id)}
                      >
                        Practice Skill
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <h4>Indexed Repository Sources ({detail.sources.length})</h4>
            {detail.sources.length === 0 ? (
              <p className="muted-text">No indexed files recorded.</p>
            ) : (
              <ul className="mono-list">
                {detail.sources.slice(0, 20).map((src) => (
                  <li key={src.source_id}>
                    {src.origin} ({src.retrieval_status}, {src.content_hash.slice(0, 8)})
                  </li>
                ))}
              </ul>
            )}
          </section>

          <div className="surface-stack">
            <section className="panel" aria-labelledby="decision-form-heading">
              <h3 id="decision-form-heading">Architecture Decision</h3>
              <form className="form-stack" onSubmit={(e) => void handleRecordDecision(e)}>
                <div className="field">
                  <label htmlFor="decision-question">Architecture Question</label>
                  <input
                    id="decision-question"
                    type="text"
                    value={decisionQuestion}
                    onChange={(e) => setDecisionQuestion(e.target.value)}
                    placeholder="What should own document lifecycle?"
                  />
                </div>
                <div className="field">
                  <label htmlFor="decision-choice">Chosen Option</label>
                  <input
                    id="decision-choice"
                    type="text"
                    value={decisionChoice}
                    onChange={(e) => setDecisionChoice(e.target.value)}
                    placeholder="Explicit DocumentStore owner with ref-counted release"
                  />
                </div>
                <div className="field">
                  <label htmlFor="decision-alts">Alternatives Considered (comma-separated)</label>
                  <input
                    id="decision-alts"
                    type="text"
                    value={decisionAlts}
                    onChange={(e) => setDecisionAlts(e.target.value)}
                    placeholder="Component-local state, Global singleton without eviction"
                  />
                </div>
                <div className="field">
                  <label htmlFor="decision-rationale">Learner Rationale</label>
                  <textarea
                    id="decision-rationale"
                    rows={3}
                    value={decisionRationale}
                    onChange={(e) => setDecisionRationale(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="decision-ticket">Ticket ID (optional)</label>
                  <input
                    id="decision-ticket"
                    type="text"
                    value={decisionTicketId}
                    onChange={(e) => setDecisionTicketId(e.target.value)}
                    placeholder="TICKET-12"
                  />
                </div>
                <button type="submit" className="btn btn--primary" disabled={busyAction !== null}>
                  Record Decision
                </button>
              </form>

              {detail.decisions.length > 0 && (
                <ul className="compact-list">
                  {detail.decisions.map((d) => (
                    <li key={d.decision_id} className="mini-card">
                      <strong>{d.question}</strong>
                      <div>Choice: {d.chosen_option}</div>
                      <div className="muted-text">{d.learner_rationale}</div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="panel" aria-labelledby="handoff-heading">
              <h3 id="handoff-heading">Agent Handoff Markdown</h3>
              <form className="form-stack" onSubmit={(e) => void handleGenerateHandoff(e)}>
                <div className="field">
                  <label htmlFor="handoff-title">Ticket Title</label>
                  <input
                    id="handoff-title"
                    type="text"
                    value={handoffTitle}
                    onChange={(e) => setHandoffTitle(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="handoff-problem">Problem Statement</label>
                  <textarea
                    id="handoff-problem"
                    rows={2}
                    value={handoffProblem}
                    onChange={(e) => setHandoffProblem(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="handoff-predictions">Learner Predictions</label>
                  <textarea
                    id="handoff-predictions"
                    rows={2}
                    value={handoffPredictions}
                    onChange={(e) => setHandoffPredictions(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="handoff-paths">Permitted Paths (comma-separated)</label>
                  <input
                    id="handoff-paths"
                    type="text"
                    value={handoffPaths}
                    onChange={(e) => setHandoffPaths(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="handoff-criteria">Acceptance Criteria (one per line)</label>
                  <textarea
                    id="handoff-criteria"
                    rows={2}
                    value={handoffCriteria}
                    onChange={(e) => setHandoffCriteria(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="handoff-risks">Risks (one per line)</label>
                  <textarea
                    id="handoff-risks"
                    rows={2}
                    value={handoffRisks}
                    onChange={(e) => setHandoffRisks(e.target.value)}
                  />
                </div>
                <button type="submit" className="btn btn--secondary" disabled={busyAction !== null}>
                  Export Agent Handoff
                </button>
              </form>
              {handoffMarkdown && (
                <div className="field">
                  <label htmlFor="handoff-preview">Generated Handoff Contract</label>
                  <textarea id="handoff-preview" className="code-editor" rows={8} readOnly value={handoffMarkdown} />
                </div>
              )}
            </section>

            <section className="panel" aria-labelledby="import-diff-heading">
              <h3 id="import-diff-heading">Import Commit Diff &amp; Transfer Launcher</h3>
              <form className="form-stack" onSubmit={(e) => void handleImportDiff(e)}>
                <div className="field">
                  <label htmlFor="diff-commit-ref">Commit SHA or Ref</label>
                  <input
                    id="diff-commit-ref"
                    type="text"
                    value={commitRef}
                    onChange={(e) => setCommitRef(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="diff-reported-output">Reported Agent Test Output (optional)</label>
                  <textarea
                    id="diff-reported-output"
                    rows={2}
                    value={reportedTestOutput}
                    onChange={(e) => setReportedTestOutput(e.target.value)}
                  />
                </div>
                <button type="submit" className="btn btn--primary" disabled={busyAction !== null}>
                  Import Diff
                </button>
              </form>

              {diffResult && (
                <div className="detail-stack">
                  <div className="badge-row">
                    <span className="mono">commit: {diffResult.commit_sha}</span>
                    <StatusBadge
                      symbol="⊘"
                      label={diffResult.reported_evidence.label}
                      tone="warning"
                    />
                  </div>
                  <h4>Guided Review Prompts</h4>
                  <ul>
                    {diffResult.guided_review_prompts.map((p) => (
                      <li key={p.prompt_id}>
                        <span className="mono">{p.path}</span>: {p.question}
                      </li>
                    ))}
                  </ul>
                  <h4>Diff Hunks ({diffResult.hunks.length})</h4>
                  {diffResult.hunks.map((h, idx) => (
                    <div key={`${h.path}-${idx}`} className="mini-card">
                      <div className="mono">
                        {h.path} {h.header} (+{h.added_lines}/-{h.removed_lines})
                      </div>
                      {h.excerpt && <pre className="code-output">{h.excerpt}</pre>}
                    </div>
                  ))}
                  <button
                    type="button"
                    className="btn btn--primary"
                    onClick={() => setSelectedExercise(diffResult.transfer_exercise)}
                  >
                    Launch Post-Diff Transfer Exercise
                  </button>
                </div>
              )}
            </section>
          </div>
        </div>
      )}
    </div>
  );
}
