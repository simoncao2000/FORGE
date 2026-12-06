import { useEffect, useState } from "react";
import { forgeApi } from "../api/client";
import { StatusBadge, VerificationBadge } from "../components/StatusBadge";
import { getLocaleCopy } from "../i18n";
import type {
  EvidenceResponse,
  ExplanationLocale,
  MLLabResult,
  PortfolioExportResponse,
  ProjectRecord,
} from "../types";

type JournalTab = "ledger" | "ml_lab" | "export";

interface EvidenceJournalProps {
  locale: ExplanationLocale;
  projects: ProjectRecord[];
  activeProjectId: string;
}

export function EvidenceJournal({
  locale,
  projects,
  activeProjectId,
}: EvidenceJournalProps) {
  const copy = getLocaleCopy(locale);
  const [tab, setTab] = useState<JournalTab>("ledger");

  const [evidence, setEvidence] = useState<EvidenceResponse | null>(null);
  const [mlLab, setMlLab] = useState<MLLabResult | null>(null);
  const [exportResult, setExportResult] = useState<PortfolioExportResponse | null>(null);
  const [editedMarkdown, setEditedMarkdown] = useState("");

  const [exportProjectId, setExportProjectId] = useState(activeProjectId);
  const [includeUnverified, setIncludeUnverified] = useState(false);
  const [redactSecrets, setRedactSecrets] = useState(true);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setExportProjectId(activeProjectId);
  }, [activeProjectId]);

  useEffect(() => {
    let cancelled = false;
    const loadEvidence = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await forgeApi.getEvidence();
        if (!cancelled) setEvidence(res);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load evidence ledger.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void loadEvidence();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleLoadMlLab = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await forgeApi.runMlLab();
      setMlLab(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run ML Learning Lab.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (tab === "ml_lab" && !mlLab) {
      void handleLoadMlLab();
    }
  }, [tab]);

  const handleExport = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await forgeApi.exportEvidence({
        project_id: exportProjectId || undefined,
        include_unverified: includeUnverified,
        redact_secrets: redactSecrets,
      });
      setExportResult(res);
      setEditedMarkdown(res.markdown);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export portfolio evidence.");
    } finally {
      setLoading(false);
    }
  };

  const triggerDownload = (filename: string, content: string, mimeType: string) => {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const formatRate = (metric?: { rate: number | null; numerator: number; sample_size: number }) => {
    if (!metric || metric.sample_size === 0 || metric.rate === null) {
      return "— (n=0)";
    }
    return `${Math.round(metric.rate * 100)}% (${metric.numerator}/${metric.sample_size})`;
  };

  return (
    <div className="surface-stack" aria-labelledby="evidence-heading">
      <section className="panel">
        <div className="panel__header">
          <div>
            <h2 id="evidence-heading">{copy.evidence.title}</h2>
            <p className="muted-text">{copy.evidence.intro}</p>
          </div>
          <div role="tablist" aria-label="Evidence Journal sections" className="button-group">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "ledger"}
              className={`btn btn--chip ${tab === "ledger" ? "btn--chip-active" : ""}`}
              onClick={() => setTab("ledger")}
            >
              Ledger &amp; Evaluation
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "ml_lab"}
              className={`btn btn--chip ${tab === "ml_lab" ? "btn--chip-active" : ""}`}
              onClick={() => setTab("ml_lab")}
            >
              ML Learning Lab
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "export"}
              className={`btn btn--chip ${tab === "export" ? "btn--chip-active" : ""}`}
              onClick={() => setTab("export")}
            >
              Portfolio Export
            </button>
          </div>
        </div>
        {error && (
          <div className="status-banner status-banner--danger" role="alert">
            {error}
          </div>
        )}
      </section>

      {tab === "ledger" && (
        <div className="surface-stack" role="tabpanel" aria-label="Ledger and Evaluation">
          {evidence?.evaluation && (
            <section className="panel" aria-labelledby="eval-heading">
              <h3 id="eval-heading">Descriptive Evaluation Summary (Section 14)</h3>
              <p className="callout callout--info">{evidence.evaluation.limitations}</p>
              <dl className="metrics-grid">
                <div className="metric-box">
                  <dt>Total / Graded Attempts</dt>
                  <dd className="mono">
                    {evidence.evaluation.total_attempts} / {evidence.evaluation.graded_attempts}
                  </dd>
                </div>
                <div className="metric-box">
                  <dt>Independent Pass Rate</dt>
                  <dd className="mono">{formatRate(evidence.evaluation.independent_pass_rate)}</dd>
                </div>
                <div className="metric-box">
                  <dt>Hint Dependence</dt>
                  <dd className="mono">{formatRate(evidence.evaluation.hint_dependence)}</dd>
                </div>
                <div className="metric-box">
                  <dt>Delayed Recall</dt>
                  <dd className="mono">{formatRate(evidence.evaluation.delayed_recall)}</dd>
                </div>
                <div className="metric-box">
                  <dt>Novel Transfer</dt>
                  <dd className="mono">{formatRate(evidence.evaluation.novel_transfer_pass_rate)}</dd>
                </div>
                <div className="metric-box">
                  <dt>Median Debug Time</dt>
                  <dd className="mono">
                    {evidence.evaluation.median_time_to_correct_debug_seconds !== null
                      ? `${evidence.evaluation.median_time_to_correct_debug_seconds.toFixed(1)}s`
                      : "—"}
                  </dd>
                </div>
              </dl>
              {evidence.evaluation.missing_observations.length > 0 && (
                <p className="muted-text">
                  Missing observations: {evidence.evaluation.missing_observations.join(", ")}
                </p>
              )}
            </section>
          )}

          <section className="panel" aria-labelledby="ledger-table-heading">
            <h3 id="ledger-table-heading">Chronological Event Ledger</h3>
            {loading && !evidence ? (
              <p className="muted-text">Loading evidence...</p>
            ) : !evidence || evidence.events.length === 0 ? (
              <div className="empty-state">No learning events recorded yet.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Occurred At</th>
                      <th scope="col">Event Type</th>
                      <th scope="col">Event ID</th>
                      <th scope="col">Summary</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evidence.events.map((ev) => (
                      <tr key={ev.event_id}>
                        <td className="mono">{ev.occurred_at}</td>
                        <td>
                          <span className="tag">{ev.event_type}</span>
                        </td>
                        <td className="mono">{ev.event_id}</td>
                        <td className="mono">{JSON.stringify(ev.payload)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {evidence && evidence.runs.length > 0 && (
              <>
                <h4>Execution Runs</h4>
                <ul className="compact-list">
                  {evidence.runs.map((run) => (
                    <li key={run.run_id} className="compact-list__row">
                      <span className="mono">
                        {run.run_id} · {run.runner_identity} · {run.outcome} ({run.passed_tests}/{run.total_tests})
                      </span>
                      <VerificationBadge
                        kind={run.verification_kind}
                        simulationLabel={run.simulation_label}
                      />
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>
      )}

      {tab === "ml_lab" && (
        <section className="panel" role="tabpanel" aria-label="ML Learning Lab">
          <div className="panel__header">
            <div>
              <h3>{copy.evidence.mlLabTitle}</h3>
              <p className="muted-text">
                Inspect hand-computed BKT math vs code and chronological train/test classifier baselines.
              </p>
            </div>
            <div className="button-group">
              {mlLab && (
                <StatusBadge
                  symbol="◈"
                  label={mlLab.synthetic ? "Synthetic Toy Dataset (synthetic=true)" : "Real Data"}
                  tone="warning"
                />
              )}
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => void handleLoadMlLab()}
                disabled={loading}
              >
                Re-run ML Lab
              </button>
            </div>
          </div>

          {!mlLab ? (
            <p className="muted-text">Running ML Learning Lab...</p>
          ) : (
            <div className="detail-stack">
              <div className="callout callout--warning">{mlLab.disclaimer}</div>
              <p className="mono muted-text">
                Train rows: {mlLab.train_count} · Test rows: {mlLab.test_count} (chronological split)
              </p>

              <h4>1. Hand Math vs Code BKT Trace</h4>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Step</th>
                      <th scope="col">Scenario</th>
                      <th scope="col">Kind</th>
                      <th scope="col">p_before</th>
                      <th scope="col">Outcome</th>
                      <th scope="col">Manual p'</th>
                      <th scope="col">Code p'</th>
                      <th scope="col">Match</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mlLab.bkt_trace.map((row) => (
                      <tr key={row.step}>
                        <td className="mono">{row.step}</td>
                        <td>{row.label}</td>
                        <td className="mono">{row.assessment_kind}</td>
                        <td className="mono">{row.p_before.toFixed(4)}</td>
                        <td>{row.correct ? "Pass" : "Fail"}</td>
                        <td className="mono">{row.manual_updated_p.toFixed(4)}</td>
                        <td className="mono">{row.code_updated_p.toFixed(4)}</td>
                        <td>
                          <StatusBadge
                            symbol={row.matches_code ? "✓" : "✕"}
                            label={row.matches_code ? "Exact Match" : "Mismatch"}
                            tone={row.matches_code ? "success" : "danger"}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h4>2. Baselines &amp; Classifier Comparison</h4>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Model</th>
                      <th scope="col">Accuracy</th>
                      <th scope="col">Log Loss</th>
                      <th scope="col">Brier Score</th>
                      <th scope="col">Confusion Matrix [[TN, FP], [FN, TP]]</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.values(mlLab.models).map((m) => (
                      <tr key={m.model_name}>
                        <td className="mono">{m.model_name}</td>
                        <td className="mono">{m.accuracy.toFixed(3)}</td>
                        <td className="mono">{m.log_loss.toFixed(4)}</td>
                        <td className="mono">{m.brier_score.toFixed(4)}</td>
                        <td className="mono">{JSON.stringify(m.confusion_matrix)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h4>3. Why Model Predictions, Evidence Policy, and Performance Differ</h4>
              <ul>
                {mlLab.why_they_differ.map((note, idx) => (
                  <li key={idx}>{note}</li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {tab === "export" && (
        <section className="panel" role="tabpanel" aria-label="Portfolio Export">
          <h3>{copy.evidence.exportTitle}</h3>
          <form className="attempt-setup-grid" onSubmit={(e) => void handleExport(e)}>
            <div className="field">
              <label htmlFor="export-project-select">Scope Project</label>
              <select
                id="export-project-select"
                value={exportProjectId}
                onChange={(e) => setExportProjectId(e.target.value)}
              >
                <option value="">All Projects &amp; Curriculum</option>
                {projects.map((p) => (
                  <option key={p.project_id} value={p.project_id}>
                    {p.root_alias}
                  </option>
                ))}
              </select>
            </div>
            <div className="field field--align-end">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={includeUnverified}
                  onChange={(e) => setIncludeUnverified(e.target.checked)}
                />
                <span>Include assisted / unverified items</span>
              </label>
            </div>
            <div className="field field--align-end">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={redactSecrets}
                  onChange={(e) => setRedactSecrets(e.target.checked)}
                />
                <span>Redact potential secrets</span>
              </label>
            </div>
            <div className="field field--align-end">
              <button type="submit" className="btn btn--primary" disabled={loading}>
                {loading ? "Exporting..." : "Generate Portfolio Export"}
              </button>
            </div>
          </form>

          {exportResult && (
            <div className="detail-stack">
              <div className="badge-row">
                <StatusBadge symbol="✓" label={`${exportResult.claims.length} cited claims`} tone="success" />
                <StatusBadge
                  symbol="◈"
                  label={`${exportResult.redaction_count} secrets redacted`}
                  tone="info"
                />
              </div>

              <h4>Cited Claims</h4>
              <ul className="card-list">
                {exportResult.claims.map((c) => (
                  <li key={c.claim_id} className="mini-card">
                    <div className="badge-row">
                      <span className="mono">{c.claim_id}</span>
                      <StatusBadge
                        symbol={c.verified ? "✓" : "◈"}
                        label={c.simulation_label ? `Simulated (${c.simulation_label})` : c.category}
                        tone={c.verified && !c.simulation_label ? "success" : "warning"}
                      />
                    </div>
                    <p>{c.statement}</p>
                    <div className="mono muted-text">evidence: {c.evidence_ids.join(", ")}</div>
                  </li>
                ))}
              </ul>

              <div className="field">
                <label htmlFor="portfolio-markdown-editor">Editable Portfolio Markdown</label>
                <textarea
                  id="portfolio-markdown-editor"
                  className="code-editor"
                  rows={12}
                  value={editedMarkdown}
                  onChange={(e) => setEditedMarkdown(e.target.value)}
                />
              </div>

              <div className="button-group">
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => triggerDownload("forge-portfolio.md", editedMarkdown, "text/markdown")}
                >
                  Download Markdown
                </button>
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={() =>
                    triggerDownload(
                      "forge-portfolio.json",
                      JSON.stringify(exportResult.json_data, null, 2),
                      "application/json",
                    )
                  }
                >
                  Download JSON
                </button>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
