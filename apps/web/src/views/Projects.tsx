import { forgeApi } from "../api/client";
import { EmptyLedger, ErrorNotice, Loading, PageHeader, PromptLine, Section } from "../components/Layout";
import { useAsync } from "../hooks/useAsync";
import type { SectionId, SessionSummary } from "../types";
import { formatDayHeading, formatRelativeTime } from "../utils/format";

interface Props {
  selectedId: string | null;
  navigate: (section: SectionId, itemId?: string | null) => void;
}

function SessionList({ sessions }: { sessions: SessionSummary[] }) {
  if (sessions.length === 0) return <p className="muted">No sessions recorded yet.</p>;
  return (
    <ul className="ledger-list">
      {sessions.map((s) => (
        <li className="ledger-row" key={s.id}>
          <div className="ledger-row__body">
            <div>{s.context_summary || `Session ${s.session_id.slice(0, 8)}`}</div>
            <div className="ledger-row__sub mono">
              {[s.project_alias, s.stage, s.agent_client].filter(Boolean).join(" · ")}
              {" · "}{s.attempts_count} attempt{s.attempts_count === 1 ? "" : "s"}
            </div>
          </div>
          <span className="activity-time" title={formatDayHeading(s.started_at)}>{formatRelativeTime(s.started_at)}</span>
        </li>
      ))}
    </ul>
  );
}

function ProjectDetail({ projectId, navigate }: { projectId: string; navigate: Props["navigate"] }) {
  const { data, error, reload } = useAsync(
    async () => ({
      detail: await forgeApi.getProject(projectId),
      sessions: await forgeApi.getSessions({ projectId, limit: 20 }),
    }),
    `project-${projectId}`,
  );
  if (error) return <ErrorNotice message={error} onRetry={reload} />;
  if (!data) return <Loading />;
  const { detail, sessions } = data;
  const approved = detail.project_skills.filter((p) => p.approval_status === "approved");
  return (
    <div>
      <h2 className="section-title">{detail.project.root_alias}</h2>
      <p className="muted mono text-xs">{detail.project.root_path}</p>
      {detail.snapshot ? (
        <p className="text-sm">
          Snapshot <span className="mono">{detail.snapshot.snapshot_id.slice(0, 8)}</span>
          {detail.snapshot.commit_sha ? <> at <span className="mono">{detail.snapshot.commit_sha.slice(0, 8)}</span></> : null}
          {" · "}{detail.snapshot.file_count} files read, {detail.snapshot.excluded_count} excluded.
        </p>
      ) : (
        <p className="muted text-sm">No snapshot yet.</p>
      )}

      <Section title="Skills this project needs" meta={detail.project_skills.length > 0 ? `${approved.length} of ${detail.project_skills.length} approved` : undefined}>
        {detail.project_skills.length === 0 ? (
          <p className="muted">No skills mapped to this project yet.</p>
        ) : (
          <ul className="ledger-list">
            {detail.project_skills.map((p) => (
              <li className="ledger-row" key={p.project_skill_id}>
                <div className="ledger-row__body">
                  <button className="row-link" onClick={() => navigate("skills", p.skill_id)}>{p.skill_id}</button>
                  {p.hypothesis ? <div className="ledger-row__sub">{p.hypothesis}</div> : null}
                </div>
                <span className="ledger-row__aside">{p.approval_status}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Decisions" meta={`${detail.decisions.length}`}>
        {detail.decisions.length === 0 ? (
          <p className="muted">No decisions recorded.</p>
        ) : (
          <ul className="ledger-list">
            {detail.decisions.map((d) => (
              <li className="ledger-row" key={d.decision_id}>
                <div className="ledger-row__body">
                  <div>{d.question}</div>
                  <div className="ledger-row__sub">Chose: {d.chosen_option}. {d.learner_rationale}</div>
                </div>
                <span className="activity-time">{formatRelativeTime(d.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Learning sessions" meta={`${sessions.sessions.length}`}>
        <SessionList sessions={sessions.sessions} />
      </Section>
    </div>
  );
}

export function Projects({ selectedId, navigate }: Props) {
  const { data, error, reload } = useAsync(
    async () => ({ projects: await forgeApi.listProjects(), sessions: await forgeApi.getSessions({ limit: 20 }) }),
    "projects",
  );
  if (error) return <><PageHeader title="Projects" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Projects" /><Loading /></>;
  const { projects, sessions } = data;

  if (projects.length === 0 && sessions.sessions.length === 0) {
    return (
      <>
        <PageHeader title="Projects" />
        <EmptyLedger
          title="No projects. Point your agent at a repo."
          description="Projects tie the skills you learn to real code, and keep a history of the sessions you spent on them."
          prompt="Use FORGE to import ~/code/my-app and map the skills it needs."
        />
      </>
    );
  }

  return (
    <>
      <PageHeader title="Projects" lead="Repos your agent imported, the skills each needs, and the sessions spent on them." />
      <div className="projects-layout">
        <nav className="project-list-col" aria-label="Projects">
          {projects.length === 0 ? <p className="muted text-sm">No projects imported.</p> : null}
          {projects.map((p) => (
            <button
              key={p.project_id}
              className="project-item"
              aria-current={p.project_id === selectedId ? "true" : undefined}
              onClick={() => navigate("projects", p.project_id)}
            >
              <span className="row-link">{p.root_alias}</span>
              <span className="muted mono text-xs">{p.root_path}</span>
            </button>
          ))}
        </nav>
        <div>
          {selectedId ? (
            <ProjectDetail projectId={selectedId} navigate={navigate} />
          ) : (
            <Section title="Recent learning sessions" meta={`${sessions.sessions.length}`}>
              <SessionList sessions={sessions.sessions} />
            </Section>
          )}
        </div>
      </div>
      <PromptLine lead="Add a repo:" prompt="Use FORGE to import ~/code/my-app and map the skills it needs." />
    </>
  );
}
