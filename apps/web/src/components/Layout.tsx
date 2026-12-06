import type { ReactNode } from "react";
import { Banner, Button, CodeBlock } from "../ui";

export const SETUP_COMMAND = "forge mcp";

export function PageHeader({
  title,
  lead,
  controls,
}: {
  title: string;
  lead?: ReactNode;
  controls?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <h1 className="page-title" id="page-title" tabIndex={-1}>
          {title}
        </h1>
        {lead ? <p className="page-lead">{lead}</p> : null}
      </div>
      {controls ? <div className="page-controls">{controls}</div> : null}
    </header>
  );
}

export function Section({
  title,
  meta,
  children,
}: {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
}) {
  const id = `sec-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <section className="ledger-section" aria-labelledby={id}>
      <div className="section-header">
        <h2 className="section-title" id={id}>
          {title}
        </h2>
        {meta ? <span className="section-meta">{meta}</span> : null}
      </div>
      {children}
    </section>
  );
}

export function ErrorNotice({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="notice-stack">
      <Banner
        status="error"
        role="alert"
        title="Could not load this view"
        description={message}
        endContent={onRetry ? <Button label="Retry" variant="ghost" onClick={onRetry} /> : undefined}
      />
    </div>
  );
}

/** First-run state: what appears here, one prompt for the agent, one-time setup pointer. */
export function EmptyLedger({
  title,
  description,
  prompt,
}: {
  title: string;
  description: string;
  prompt: string;
}) {
  return (
    <div className="empty-ledger">
      <h2 className="empty-ledger__title">{title}</h2>
      <p className="empty-ledger__desc">{description}</p>
      <CodeBlock code={prompt} hasCopyButton hasLanguageLabel={false} isWrapped />
      <p className="empty-ledger__setup muted text-sm">
        Agent not connected yet? Run <code className="mono">{SETUP_COMMAND}</code> as an MCP
        server once. Setup steps are in <code className="mono">docs/agents/SETUP.md</code>.
      </p>
    </div>
  );
}

/** Contextual prompt line that closes populated views. */
export function PromptLine({ lead, prompt }: { lead: string; prompt: string }) {
  const copy = () => {
    void navigator.clipboard?.writeText(prompt).catch(() => undefined);
  };
  return (
    <div className="prompt-compact">
      <div className="prompt-compact__text">
        <span>{lead}</span>
        <code className="prompt-compact__code">{prompt}</code>
      </div>
      <Button label="Copy prompt" size="sm" variant="ghost" onClick={copy} />
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <p className="muted text-sm" role="status">
      {label}…
    </p>
  );
}
