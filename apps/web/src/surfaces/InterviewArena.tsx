import { useEffect, useState } from "react";
import { createIdempotencyKey, forgeApi } from "../api/client";
import { StatusBadge, VerificationBadge } from "../components/StatusBadge";
import { getLocaleCopy, pickExercisePrompt } from "../i18n";
import type {
  AttemptRecord,
  ExerciseVersion,
  ExplanationLocale,
  InterviewScenario,
  ProjectRecord,
  SelfAttestation,
  SubmitAttemptResponse,
} from "../types";

interface InterviewArenaProps {
  locale: ExplanationLocale;
  projects: ProjectRecord[];
  activeProjectId: string;
  onProgressUpdated: () => void;
}

export function InterviewArena({
  locale,
  projects,
  activeProjectId,
  onProgressUpdated,
}: InterviewArenaProps) {
  const copy = getLocaleCopy(locale);

  const [scenarios, setScenarios] = useState<InterviewScenario[]>([]);
  const [selectedScenarioId, setSelectedScenarioId] = useState("");
  const [projectId, setProjectId] = useState(activeProjectId);
  const [durationMinutes, setDurationMinutes] = useState(20);
  const [timed, setTimed] = useState(true);

  const [attempt, setAttempt] = useState<AttemptRecord | null>(null);
  const [exercise, setExercise] = useState<ExerciseVersion | null>(null);
  const [responseText, setResponseText] = useState("");
  const [selfAttestation, setSelfAttestation] = useState<SelfAttestation>("independent");
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const [submitResult, setSubmitResult] = useState<SubmitAttemptResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setProjectId(activeProjectId);
  }, [activeProjectId]);

  useEffect(() => {
    let cancelled = false;
    const loadScenarios = async () => {
      try {
        const res = await forgeApi.getInterviewScenarios();
        if (cancelled) return;
        setScenarios(res.scenarios);
        if (res.scenarios.length > 0 && !selectedScenarioId) {
          setSelectedScenarioId(res.scenarios[0].scenario_id);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load interview scenarios.");
        }
      }
    };
    void loadScenarios();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!timed || secondsLeft === null || secondsLeft <= 0 || attempt?.state !== "active") {
      return;
    }
    const timer = window.setInterval(() => {
      setSecondsLeft((prev) => (prev !== null && prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [timed, secondsLeft, attempt?.state]);

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setSubmitResult(null);
    try {
      const res = await forgeApi.startInterview({
        scenario_id: selectedScenarioId || undefined,
        project_id: projectId || undefined,
        duration_minutes: durationMinutes,
        timed,
      });
      setAttempt(res.attempt);
      setExercise(res.exercise);
      setResponseText(res.exercise.starter_code || "");
      setSecondsLeft(timed ? durationMinutes * 60 : null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start mock interview.");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = async () => {
    if (!attempt) return;
    setBusy(true);
    setError(null);
    try {
      const res = await forgeApi.submitAttempt(attempt.attempt_id, {
        submission_content: responseText,
        self_attestation: selfAttestation,
        idempotency_key: createIdempotencyKey(),
      });
      setAttempt(res.attempt);
      setSubmitResult(res);
      onProgressUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit interview response.");
    } finally {
      setBusy(false);
    }
  };

  const formatTimer = (sec: number) => {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  };

  const promptInfo = exercise ? pickExercisePrompt(exercise, locale) : null;

  return (
    <div className="surface-stack" aria-labelledby="interview-heading">
      <section className="panel">
        <div className="panel__header">
          <div>
            <h2 id="interview-heading">{copy.interview.title}</h2>
            <p className="muted-text">{copy.interview.intro}</p>
          </div>
          <StatusBadge symbol="⊘" label="Hints Disabled (Independent Mode)" tone="warning" />
        </div>

        <div className="callout callout--info" role="note">
          <strong>{copy.interview.independentBanner}</strong>
          <div className="muted-text">{copy.interview.boundaryNotice}</div>
        </div>

        <form className="attempt-setup-grid" onSubmit={(e) => void handleStart(e)}>
          <div className="field">
            <label htmlFor="interview-scenario-select">Interview Scenario</label>
            <select
              id="interview-scenario-select"
              value={selectedScenarioId}
              onChange={(e) => setSelectedScenarioId(e.target.value)}
            >
              {scenarios.map((sc) => (
                <option key={sc.scenario_id} value={sc.scenario_id}>
                  [{sc.category}] {sc.title}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="interview-project-select">Project Context (optional)</label>
            <select
              id="interview-project-select"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
            >
              <option value="">General curriculum scenario</option>
              {projects.map((p) => (
                <option key={p.project_id} value={p.project_id}>
                  {p.root_alias}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="interview-duration-select">Duration (minutes)</label>
            <select
              id="interview-duration-select"
              value={durationMinutes}
              onChange={(e) => setDurationMinutes(Number(e.target.value))}
            >
              <option value={15}>15 minutes</option>
              <option value={20}>20 minutes</option>
              <option value={30}>30 minutes</option>
              <option value={45}>45 minutes</option>
            </select>
          </div>
          <div className="field field--align-end">
            <label className="checkbox-label">
              <input type="checkbox" checked={timed} onChange={(e) => setTimed(e.target.checked)} />
              <span>Timed countdown</span>
            </label>
            <button type="submit" className="btn btn--primary" disabled={busy}>
              {busy ? "Starting..." : "Start Interview"}
            </button>
          </div>
        </form>

        {error && (
          <div className="status-banner status-banner--danger" role="alert">
            {error}
          </div>
        )}
      </section>

      {exercise && attempt && (
        <section className="panel" aria-labelledby="active-interview-heading">
          <div className="panel__header">
            <div>
              <h3 id="active-interview-heading">{exercise.skill_id}</h3>
              <span className="mono muted-text">{exercise.exercise_version_id}</span>
            </div>
            <div className="badge-row">
              <VerificationBadge
                kind={exercise.verification_kind}
                simulationLabel={exercise.simulation_label}
              />
              {timed && secondsLeft !== null && (
                <StatusBadge
                  symbol="◷"
                  label={`Timer: ${formatTimer(secondsLeft)}`}
                  tone={secondsLeft < 60 ? "warning" : "info"}
                />
              )}
              {!timed && <StatusBadge symbol="∞" label="Untimed" tone="neutral" />}
            </div>
          </div>

          <div className="prompt-card">
            <p className="prompt-card__text">{promptInfo?.text}</p>
          </div>

          <div className="field">
            <label htmlFor="interview-editor">Interview Response (No AI Hints Available)</label>
            <textarea
              id="interview-editor"
              className="code-editor"
              rows={10}
              value={responseText}
              onChange={(e) => setResponseText(e.target.value)}
              disabled={attempt.state !== "active"}
            />
          </div>

          <div className="attempt-actions-row">
            <div className="submit-controls">
              <label htmlFor="interview-attestation">Learner Declaration</label>
              <select
                id="interview-attestation"
                value={selfAttestation}
                onChange={(e) => setSelfAttestation(e.target.value as SelfAttestation)}
                disabled={attempt.state !== "active"}
              >
                <option value="independent">Independent (no external AI/solution)</option>
                <option value="docs_only">Official docs only</option>
                <option value="ai_assisted">Used external AI</option>
                <option value="prefer_not_to_say">Prefer not to say</option>
              </select>
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => void handleSubmit()}
                disabled={attempt.state !== "active" || busy}
              >
                {busy ? "Evaluating..." : "Submit Interview"}
              </button>
            </div>
          </div>

          {submitResult && (
            <div className="three-col-grid" aria-label="Interview results breakdown">
              <div className="feedback-pane">
                <h4>1. Verified Execution</h4>
                {submitResult.run ? (
                  <>
                    <VerificationBadge
                      kind={submitResult.run.verification_kind}
                      simulationLabel={submitResult.run.simulation_label}
                    />
                    <p className="mono">
                      {submitResult.run.outcome} ({submitResult.run.passed_tests}/{submitResult.run.total_tests})
                    </p>
                    <p className="muted-text">{submitResult.run.exit_reason}</p>
                  </>
                ) : (
                  <p className="muted-text">No code runner executed (conceptual/rubric scenario).</p>
                )}
              </div>

              <div className="feedback-pane">
                <h4>2. Rubric Judgments</h4>
                {submitResult.grade ? (
                  <>
                    <StatusBadge
                      symbol={submitResult.grade.result === "pass" ? "✓" : "⚑"}
                      label={`${submitResult.grade.result}${submitResult.grade.provisional ? " (Provisional)" : ""}`}
                      tone={submitResult.grade.result === "pass" ? "success" : "warning"}
                    />
                    <p>{submitResult.grade.feedback || submitResult.grade.model_opinion}</p>
                    <ul>
                      {submitResult.grade.evidence.map((ev) => (
                        <li key={ev.criterion_id}>
                          <span className="mono">{ev.criterion_id}</span>: {ev.passed ? "Pass" : "Fail"} — {ev.rationale}
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <p className="muted-text">Pending rubric evaluation.</p>
                )}
              </div>

              <div className="feedback-pane">
                <h4>3. Learner Declarations</h4>
                <dl className="kv-grid">
                  <dt>Self-attestation</dt>
                  <dd className="mono">{submitResult.attempt.self_attestation}</dd>
                  <dt>Docs policy</dt>
                  <dd className="mono">{submitResult.attempt.docs_policy}</dd>
                  <dt>Mode</dt>
                  <dd className="mono">{submitResult.attempt.mode}</dd>
                </dl>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
