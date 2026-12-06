import { useState } from "react";
import { forgeApi } from "../api/client";
import { EvidenceTag } from "../components/Evidence";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine, Section } from "../components/Layout";
import { errorMessage, useAsync } from "../hooks/useAsync";
import type { PortfolioExportResponse } from "../types";
import { formatHonestRate, formatRelativeTime } from "../utils/format";
import { Button } from "../ui";

export function Evidence() {
  const { data, error, reload } = useAsync(() => forgeApi.getEvidence(), "evidence");
  const [exported, setExported] = useState<PortfolioExportResponse | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  if (error) return <><PageHeader title="Evidence" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Evidence" /><Loading /></>;

  if (data.attempts.length === 0 && data.grades.length === 0) {
    return (
      <>
        <PageHeader title="Evidence" />
        <EmptyLedger
          title="No evidence yet. Each graded attempt lands here."
          description="Attempts, grades and runs are listed with how they were verified, so a portfolio claim can be traced back."
          prompt="Use FORGE to give me a Rust exercise and grade it."
        />
      </>
    );
  }

  const gradeFor = new Map(data.grades.map((g) => [g.attempt_id, g]));
  const runFor = new Map(data.runs.map((r) => [r.attempt_id, r]));
  const ev = data.evaluation;

  const runExport = async () => {
    try {
      setExportError(null);
      setExported(await forgeApi.exportEvidence({ include_unverified: false, redact_secrets: true }));
    } catch (e) {
      setExportError(errorMessage(e));
    }
  };

  return (
    <>
      <PageHeader title="Evidence" lead={`${ev.total_attempts} attempts, ${ev.graded_attempts} graded.`} />

      <Section title="Attempts">
        <div className="table-wrap">
          <table className="ledger-table">
            <caption className="sr-only">Attempts with grade and verification</caption>
            <thead>
              <tr>
                <th scope="col">Skill</th>
                <th scope="col">Mode</th>
                <th scope="col">Result</th>
                <th scope="col">Verified by</th>
                <th scope="col">When</th>
              </tr>
            </thead>
            <tbody>
              {data.attempts.map((a) => {
                const grade = gradeFor.get(a.attempt_id);
                const run = runFor.get(a.attempt_id);
                const kind = run?.verification_kind ?? grade?.evidence_source ?? (a.self_attestation !== "unknown" ? "learner_self_attestation" : null);
                return (
                  <tr key={a.attempt_id}>
                    <td className="mono">{a.skill_id}</td>
                    <td>{a.mode}{a.is_assisted ? " (assisted)" : ""}</td>
                    <td>
                      {grade ? (grade.provisional ? `${grade.result} (provisional)` : grade.result) : a.state}
                      {run ? <span className="muted mono"> {run.passed_tests}/{run.total_tests} tests</span> : null}
                    </td>
                    <td><EvidenceTag kind={kind} /></td>
                    <td className="muted">{formatRelativeTime(a.submitted_at ?? a.started_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Observed rates" meta="from recorded attempts only">
        <ul className="ledger-list">
          {([
            ["Independent pass rate", ev.independent_pass_rate],
            ["Hint dependence", ev.hint_dependence],
            ["Delayed recall", ev.delayed_recall],
            ["Novel transfer", ev.novel_transfer_pass_rate],
          ] as const).map(([label, metric]) => (
            <li className="ledger-row" key={label}>
              <span>{label}</span>
              <span className="mono">{formatHonestRate(metric)}</span>
            </li>
          ))}
        </ul>
        {ev.limitations ? <p className="bkt-disclaimer">{ev.limitations}</p> : null}
      </Section>

      <Section title="Portfolio export">
        <p className="muted text-sm prose">Builds Markdown from verified evidence only, with secrets redacted. Self-reported items are excluded.</p>
        <div className="inline-actions">
          <Button label="Generate portfolio Markdown" variant="primary" onClick={() => void runExport()} />
          {exported ? (
            <Button label="Copy Markdown" variant="secondary" onClick={() => void navigator.clipboard?.writeText(exported.markdown).catch(() => undefined)} />
          ) : null}
        </div>
        {exportError ? <ErrorNotice message={exportError} /> : null}
        {exported ? (
          <>
            <p className="section-meta">{exported.claims.length} claim{exported.claims.length === 1 ? "" : "s"}, {exported.redaction_count} redaction{exported.redaction_count === 1 ? "" : "s"}</p>
            <textarea className="ledger-textarea" readOnly rows={12} aria-label="Portfolio Markdown" value={exported.markdown} />
          </>
        ) : null}
      </Section>
      <PromptLine lead="Add proof:" prompt="Use FORGE to give me a transfer exercise for my strongest skill." />
    </>
  );
}
