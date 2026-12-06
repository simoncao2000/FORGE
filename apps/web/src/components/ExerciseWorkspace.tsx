import { useEffect, useState } from "react";
import { createIdempotencyKey, forgeApi } from "../api/client";
import { getLocaleCopy, pickExercisePrompt } from "../i18n";
import type {
  AssistanceMode,
  AttemptRecord,
  ExerciseVersion,
  ExplanationLocale,
  HintLevel,
  SelfAttestation,
  SessionRecord,
  SessionStage,
  SubmitAttemptResponse,
  TutorAskResponse,
} from "../types";
import { MasteryBadge, StatusBadge, VerificationBadge } from "./StatusBadge";

const STAGES: SessionStage[] = [
  "diagnose",
  "teach",
  "predict",
  "practice",
  "feedback",
  "transfer",
  "schedule",
];

interface ExerciseWorkspaceProps {
  exercise: ExerciseVersion | null;
  session: SessionRecord | null;
  locale: ExplanationLocale;
  offlineMode: boolean;
  projectId?: string;
  onSessionChange: (session: SessionRecord) => void;
  onCompleted?: () => void;
}

export function ExerciseWorkspace({
  exercise,
  session,
  locale,
  offlineMode,
  projectId,
  onSessionChange,
  onCompleted,
}: ExerciseWorkspaceProps) {
  const copy = getLocaleCopy(locale);

  const [selectedMode, setSelectedMode] = useState<AssistanceMode>("practice");
  const [docsPolicy, setDocsPolicy] = useState<string>("none");
  const [assessmentKind, setAssessmentKind] = useState<string>("practice");

  const [attempt, setAttempt] = useState<AttemptRecord | null>(null);
  const [editorText, setEditorText] = useState<string>("");
  const [selfAttestation, setSelfAttestation] = useState<SelfAttestation>("independent");
  const [selectedHintLevel, setSelectedHintLevel] = useState<HintLevel>("H1");
  const [hints, setHints] = useState<Array<{ level: HintLevel; text: string }>>([]);
  const [pendingConversionHint, setPendingConversionHint] = useState<HintLevel | null>(null);

  const [submitResult, setSubmitResult] = useState<SubmitAttemptResponse | null>(null);
  const [tutorQuestion, setTutorQuestion] = useState("");
  const [tutorReply, setTutorReply] = useState<TutorAskResponse | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    setAttempt(null);
    setEditorText(exercise?.starter_code ?? "");
    setHints([]);
    setPendingConversionHint(null);
    setSubmitResult(null);
    setTutorReply(null);
    setStatusMessage(null);
    setErrorMessage(null);
    if (exercise?.is_diagnostic) {
      setAssessmentKind("diagnostic");
    } else if (exercise?.is_recall) {
      setAssessmentKind("delayed_review");
    } else {
      setAssessmentKind("practice");
    }
  }, [exercise?.exercise_version_id]);

  const handleStartSession = async () => {
    setBusyAction("session");
    setErrorMessage(null);
    try {
      const created = await forgeApi.createSession({
        budget_minutes: 60,
        project_id: projectId,
      });
      onSessionChange(created);
      setStatusMessage(`Session ${created.session_id} started at stage '${created.stage}'.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to start learning session.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleStageSelect = async (stage: SessionStage) => {
    if (!session) return;
    setBusyAction(`stage-${stage}`);
    setErrorMessage(null);
    try {
      const updated = await forgeApi.advanceSessionStage(session.session_id, {
        stage,
        allow_skip: true,
      });
      onSessionChange(updated);
      setStatusMessage(`Moved session to stage '${updated.stage}'.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Unable to update session stage.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleStartAttempt = async () => {
    if (!exercise) return;
    setBusyAction("start-attempt");
    setErrorMessage(null);
    setStatusMessage(null);
    setSubmitResult(null);
    setHints([]);
    setPendingConversionHint(null);
    try {
      const res = await forgeApi.createAttempt({
        exercise_version_id: exercise.exercise_version_id,
        mode: selectedMode,
        session_id: session?.session_id,
        assessment_kind: assessmentKind,
        docs_policy: docsPolicy,
      });
      const created = "attempt" in res ? res.attempt : res;
      setAttempt(created);
      setEditorText(created.draft_content || exercise.starter_code || "");
      setStatusMessage(`Attempt ${created.attempt_id} active in '${created.mode}' mode.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to start attempt.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveDraft = async () => {
    if (!attempt) return;
    setBusyAction("save-draft");
    setErrorMessage(null);
    try {
      const updated = await forgeApi.saveDraft(attempt.attempt_id, editorText);
      setAttempt(updated);
      setStatusMessage("Draft saved locally.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to save draft.");
    } finally {
      setBusyAction(null);
    }
  };

  const performHintRequest = async (level: HintLevel, convertToAssisted: boolean) => {
    if (!attempt) return;
    setBusyAction("hint");
    setErrorMessage(null);
    try {
      const res = await forgeApi.requestHint(attempt.attempt_id, {
        level,
        convert_to_assisted: convertToAssisted,
      });
      if (res.conversion_required && !convertToAssisted) {
        setPendingConversionHint(level);
        return;
      }
      setPendingConversionHint(null);
      setAttempt(res.attempt);
      setHints((prev) => [...prev, { level: res.hint_level, text: res.hint_text }]);
      setStatusMessage(
        res.attempt.is_assisted
          ? `Hint ${res.hint_level} revealed (attempt marked assisted).`
          : `Hint ${res.hint_level} revealed.`,
      );
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to request hint.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRequestHintClick = () => {
    if (!attempt) return;
    if (attempt.mode === "independent" && !attempt.is_assisted) {
      setPendingConversionHint(selectedHintLevel);
      return;
    }
    void performHintRequest(selectedHintLevel, false);
  };

  const handleSubmitAttempt = async () => {
    if (!attempt) return;
    setBusyAction("submit");
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await forgeApi.submitAttempt(attempt.attempt_id, {
        submission_content: editorText,
        self_attestation: selfAttestation,
        idempotency_key: createIdempotencyKey(),
      });
      setAttempt(res.attempt);
      setSubmitResult(res);
      setActiveRunId(res.run?.run_id ?? null);
      setStatusMessage("Attempt submitted and evaluated.");
      onCompleted?.();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Submission failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelRun = async () => {
    const targetRunId = activeRunId || submitResult?.run?.run_id;
    if (!targetRunId) return;
    setBusyAction("cancel-run");
    setErrorMessage(null);
    try {
      await forgeApi.cancelRun(targetRunId);
      setStatusMessage(`Cancellation requested for run ${targetRunId}.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to cancel run.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRegrade = async () => {
    if (!attempt) return;
    setBusyAction("regrade");
    setErrorMessage(null);
    try {
      const res = await forgeApi.regradeAttempt(attempt.attempt_id, "Learner requested regrade");
      setAttempt(res.attempt);
      setSubmitResult(res);
      setStatusMessage("Regrade completed and mastery state replayed.");
      onCompleted?.();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Regrade failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleAskTutor = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!tutorQuestion.trim()) return;
    setBusyAction("tutor");
    setErrorMessage(null);
    try {
      const res = await forgeApi.askTutor({
        attempt_id: attempt?.attempt_id,
        skill_id: exercise?.skill_id,
        question: tutorQuestion.trim(),
      });
      setTutorReply(res);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Tutor request failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const promptInfo = exercise ? pickExercisePrompt(exercise, locale) : null;

  return (
    <section className="panel" aria-labelledby="exercise-workspace-heading">
      <div className="panel__header">
        <div>
          <h3 id="exercise-workspace-heading">{copy.project.loopTitle}</h3>
          <p className="muted-text">
            {session ? `Active session: ${session.session_id} (${session.stage})` : "Start a learning session to track loop stages."}
          </p>
          {session?.agent_client && (
            <p className="muted-text">
              Last agent: <span className="mono">{session.agent_client}</span>
              {session.context_summary ? <> — handoff note (agent-written): {session.context_summary}</> : null}
            </p>
          )}
        </div>
        {!session && (
          <button
            type="button"
            className="btn btn--secondary"
            onClick={handleStartSession}
            disabled={busyAction === "session"}
          >
            {busyAction === "session" ? "Starting..." : "Start Learning Session"}
          </button>
        )}
      </div>

      <div className="stage-stepper" role="group" aria-label="Learning loop stages">
        {STAGES.map((stage, idx) => {
          const isCurrent = session?.stage === stage;
          return (
            <button
              key={stage}
              type="button"
              className={`stage-pill ${isCurrent ? "stage-pill--active" : ""}`}
              aria-pressed={isCurrent}
              disabled={!session || busyAction !== null}
              onClick={() => void handleStageSelect(stage)}
              title={copy.stageDescriptions[stage]}
            >
              <span className="mono">{idx + 1}.</span> {stage}
            </button>
          );
        })}
      </div>
      {session && (
        <p className="stage-description">{copy.stageDescriptions[session.stage]}</p>
      )}

      {!exercise ? (
        <div className="empty-state">
          Select a recommended task from Mission Home, an exercise from Skill Atlas, or a transfer exercise from Project Lab to begin.
        </div>
      ) : (
        <div className="workspace-body">
          <div className="exercise-meta-bar">
            <span className="mono">{exercise.exercise_version_id}</span>
            <span className="tag">{exercise.skill_id}</span>
            <span className="tag">{exercise.kind}</span>
            <span className="tag">{exercise.expected_minutes} min</span>
            <span className="tag">runner: {exercise.runner}</span>
            <VerificationBadge
              kind={exercise.verification_kind}
              simulationLabel={exercise.simulation_label}
            />
          </div>

          <div className="prompt-card">
            <div className="prompt-card__header">
              <strong>
                {promptInfo?.usingVi
                  ? "Conceptual Prompt (VI — technical terms kept in English)"
                  : "Exercise Prompt"}
              </strong>
              {locale === "vi" && !promptInfo?.usingVi && (
                <span className="muted-text">No Vietnamese translation provided; showing English prompt.</span>
              )}
            </div>
            <p className="prompt-card__text">{promptInfo?.text}</p>
          </div>

          {!attempt ? (
            <div className="attempt-setup-grid">
              <div className="field">
                <label htmlFor="attempt-mode-select">Assistance Mode (immutable after start)</label>
                <select
                  id="attempt-mode-select"
                  value={selectedMode}
                  onChange={(e) => setSelectedMode(e.target.value as AssistanceMode)}
                >
                  <option value="independent">independent — No hints/tutor; counts toward mastery</option>
                  <option value="practice">practice — Progressive hints allowed; assisted if revealed</option>
                  <option value="tutor">tutor — Guided exploration; no independent credit</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="docs-policy-select">Documentation Lookup Policy</label>
                <select
                  id="docs-policy-select"
                  value={docsPolicy}
                  onChange={(e) => setDocsPolicy(e.target.value)}
                >
                  <option value="none">Closed notes / none</option>
                  <option value="official_docs">Official documentation allowed</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="assessment-kind-select">Assessment Kind</label>
                <select
                  id="assessment-kind-select"
                  value={assessmentKind}
                  onChange={(e) => setAssessmentKind(e.target.value)}
                >
                  <option value="diagnostic">diagnostic (BKT T=0)</option>
                  <option value="practice">practice (standard BKT update)</option>
                  <option value="delayed_review">delayed_review (BKT T=0)</option>
                </select>
              </div>
              <div className="field field--align-end">
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => void handleStartAttempt()}
                  disabled={busyAction !== null}
                >
                  {busyAction === "start-attempt" ? "Starting..." : "Start Attempt"}
                </button>
              </div>
            </div>
          ) : (
            <div className="attempt-active">
              <div className="attempt-status-strip">
                <StatusBadge
                  symbol={attempt.is_assisted ? "⚑" : "●"}
                  label={
                    attempt.is_assisted
                      ? `Assisted (${attempt.mode}, ${attempt.highest_hint_level})`
                      : `Mode: ${attempt.mode} (${attempt.highest_hint_level})`
                  }
                  tone={attempt.is_assisted ? "warning" : "info"}
                />
                <span className="mono">state: {attempt.state}</span>
                <span className="mono">attempt: {attempt.attempt_id}</span>
              </div>

              <div className="field">
                <label htmlFor="attempt-editor">Submission Editor (Code / SQL / Explanation)</label>
                <textarea
                  id="attempt-editor"
                  className="code-editor"
                  rows={10}
                  value={editorText}
                  onChange={(e) => setEditorText(e.target.value)}
                  disabled={attempt.state !== "active"}
                />
              </div>

              <div className="attempt-actions-row">
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={() => void handleSaveDraft()}
                  disabled={attempt.state !== "active" || busyAction !== null}
                >
                  Save Draft
                </button>

                <div className="hint-controls">
                  <label htmlFor="hint-level-select" className="sr-only">
                    Hint level
                  </label>
                  <select
                    id="hint-level-select"
                    aria-label="Hint level"
                    value={selectedHintLevel}
                    onChange={(e) => setSelectedHintLevel(e.target.value as HintLevel)}
                    disabled={attempt.state !== "active"}
                  >
                    <option value="H1">H1 — Conceptual question</option>
                    <option value="H2">H2 — Direction</option>
                    <option value="H3">H3 — Pseudocode</option>
                    <option value="H4">H4 — Complete solution</option>
                  </select>
                  <button
                    type="button"
                    className="btn btn--secondary"
                    onClick={handleRequestHintClick}
                    disabled={attempt.state !== "active" || busyAction !== null}
                  >
                    Request Hint
                  </button>
                </div>

                <div className="submit-controls">
                  <label htmlFor="self-attestation-select">Self-attestation</label>
                  <select
                    id="self-attestation-select"
                    value={selfAttestation}
                    onChange={(e) => setSelfAttestation(e.target.value as SelfAttestation)}
                    disabled={attempt.state !== "active"}
                  >
                    <option value="independent">Independent (no AI/solution)</option>
                    <option value="docs_only">Docs only</option>
                    <option value="ai_assisted">AI assisted</option>
                    <option value="prefer_not_to_say">Prefer not to say</option>
                  </select>
                  <button
                    type="button"
                    className="btn btn--primary"
                    onClick={() => void handleSubmitAttempt()}
                    disabled={attempt.state !== "active" || busyAction !== null}
                  >
                    {busyAction === "submit" ? "Submitting..." : "Submit Attempt"}
                  </button>
                </div>
              </div>

              {pendingConversionHint && (
                <div className="callout callout--warning" role="region" aria-label="Independent hint conversion warning">
                  <p>
                    <strong>Convert to Assisted?</strong> Requesting hint <code>{pendingConversionHint}</code> on an{" "}
                    <code>independent</code> attempt will permanently reclassify this attempt as <strong>Assisted</strong>{" "}
                    and exclude it from independent mastery gates.
                  </p>
                  <div className="button-group">
                    <button
                      type="button"
                      className="btn btn--warning"
                      onClick={() => void performHintRequest(pendingConversionHint, true)}
                    >
                      Confirm Convert &amp; Reveal Hint
                    </button>
                    <button
                      type="button"
                      className="btn btn--ghost"
                      onClick={() => setPendingConversionHint(null)}
                    >
                      Keep Independent
                    </button>
                  </div>
                </div>
              )}

              {hints.length > 0 && (
                <div className="hints-list" aria-label="Revealed hints">
                  {hints.map((h, i) => (
                    <div key={`${h.level}-${i}`} className="hint-item">
                      <strong>{h.level}:</strong> {h.text}
                    </div>
                  ))}
                </div>
              )}

              {(activeRunId || attempt.state === "graded" || attempt.state === "evaluation_failed") && (
                <div className="button-group">
                  {activeRunId && (
                    <button
                      type="button"
                      className="btn btn--ghost"
                      onClick={() => void handleCancelRun()}
                      disabled={busyAction !== null}
                    >
                      Cancel Run ({activeRunId})
                    </button>
                  )}
                  {(attempt.state === "graded" || attempt.state === "evaluation_failed") && (
                    <button
                      type="button"
                      className="btn btn--secondary"
                      onClick={() => void handleRegrade()}
                      disabled={busyAction !== null}
                    >
                      Regrade Attempt
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => {
                      setAttempt(null);
                      setSubmitResult(null);
                      setEditorText(exercise.starter_code ?? "");
                    }}
                  >
                    New Attempt
                  </button>
                </div>
              )}
            </div>
          )}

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

          {submitResult && (
            <div className="feedback-split" aria-label="Assessment breakdown">
              <div className="feedback-pane feedback-pane--observed">
                <h4>{copy.project.observedTitle}</h4>
                {submitResult.run && (
                  <div className="run-summary">
                    <VerificationBadge
                      kind={submitResult.run.verification_kind}
                      simulationLabel={submitResult.run.simulation_label}
                    />
                    <span className="mono">
                      outcome: {submitResult.run.outcome} ({submitResult.run.passed_tests}/
                      {submitResult.run.total_tests} tests)
                    </span>
                    <span className="muted-text">{submitResult.run.exit_reason}</span>
                    {submitResult.run.stdout_excerpt && (
                      <pre className="code-output">{submitResult.run.stdout_excerpt}</pre>
                    )}
                    {submitResult.run.stderr_excerpt && (
                      <pre className="code-output code-output--err">{submitResult.run.stderr_excerpt}</pre>
                    )}
                  </div>
                )}
                {submitResult.grade?.observed_facts && submitResult.grade.observed_facts.length > 0 && (
                  <ul>
                    {submitResult.grade.observed_facts.map((fact, idx) => (
                      <li key={idx}>{fact}</li>
                    ))}
                  </ul>
                )}
                {submitResult.grade?.evidence && submitResult.grade.evidence.length > 0 && (
                  <ul className="rubric-list">
                    {submitResult.grade.evidence.map((item) => (
                      <li key={item.criterion_id}>
                        <StatusBadge
                          symbol={item.passed ? "✓" : "✕"}
                          label={item.passed ? "Criterion Passed" : "Criterion Failed"}
                          tone={item.passed ? "success" : "danger"}
                        />{" "}
                        <span className="mono">{item.criterion_id}</span>: {item.rationale}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="feedback-pane feedback-pane--opinion">
                <h4>{copy.project.opinionTitle}</h4>
                {submitResult.grade && (
                  <div className="opinion-meta">
                    <StatusBadge
                      symbol={submitResult.grade.provisional ? "⚑" : "▤"}
                      label={`Result: ${submitResult.grade.result}${
                        submitResult.grade.provisional ? " (Provisional)" : ""
                      }`}
                      tone={submitResult.grade.provisional ? "warning" : "info"}
                    />
                    {submitResult.grade.evidence_source && (
                      <VerificationBadge kind={submitResult.grade.evidence_source} />
                    )}
                    {submitResult.grade.disagreement_flag && (
                      <StatusBadge symbol="⚠" label="Grader Disagreement Flagged" tone="warning" />
                    )}
                    <span className="mono">uncertainty: {submitResult.grade.uncertainty}</span>
                  </div>
                )}
                <p>{submitResult.grade?.model_opinion || submitResult.grade?.feedback || "No advisory model opinion generated."}</p>
                {submitResult.mastery && (
                  <div className="mastery-update-box">
                    <strong>Deterministic Mastery State:</strong>{" "}
                    <MasteryBadge label={submitResult.mastery.policy_state} />
                    {submitResult.mastery.last_explanation && (
                      <p className="muted-text">{submitResult.mastery.last_explanation}</p>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {offlineMode ? (
            <div className="tutor-box" role="note">
              <h4>{copy.project.tutorTitle}</h4>
              <p className="muted-text">{copy.tutorOptionalNote}</p>
            </div>
          ) : (
          <form className="tutor-box" onSubmit={(e) => void handleAskTutor(e)}>
            <div className="tutor-box__header">
              <h4>{copy.project.tutorTitle}</h4>
            </div>
            <div className="inline-form">
              <label htmlFor="tutor-question" className="sr-only">
                Ask tutor a question
              </label>
              <input
                id="tutor-question"
                type="text"
                value={tutorQuestion}
                onChange={(e) => setTutorQuestion(e.target.value)}
                placeholder="Ask a conceptual question about this skill or error..."
              />
              <button type="submit" className="btn btn--secondary" disabled={busyAction === "tutor"}>
                {busyAction === "tutor" ? "Asking..." : "Ask Tutor"}
              </button>
            </div>
            {tutorReply && (
              <div className="tutor-reply" aria-live="polite">
                <div className="tutor-reply__badges">
                  <StatusBadge
                    symbol={tutorReply.blocked ? "⊘" : tutorReply.offline ? "◈" : "▤"}
                    label={
                      tutorReply.blocked
                        ? "Blocked by Mode Policy"
                        : tutorReply.offline
                          ? "Offline Local Fallback"
                          : tutorReply.action_kind
                    }
                    tone={tutorReply.blocked || tutorReply.offline ? "warning" : "info"}
                  />
                </div>
                <p>{tutorReply.message}</p>
                {tutorReply.observed_facts.length > 0 && (
                  <div>
                    <strong>Observed facts:</strong>
                    <ul>
                      {tutorReply.observed_facts.map((fact, idx) => (
                        <li key={idx}>{fact}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {tutorReply.model_opinion && (
                  <p>
                    <strong>Model opinion:</strong> {tutorReply.model_opinion}
                  </p>
                )}
                {tutorReply.citations.length > 0 && (
                  <p className="muted-text">
                    Citations: {tutorReply.citations.map((c) => c.ref).join(", ")}
                  </p>
                )}
              </div>
            )}
          </form>
          )}
        </div>
      )}
    </section>
  );
}
