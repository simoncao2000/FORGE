import { useCallback, useEffect, useRef, useState } from "react";
import { forgeApi } from "./api/client";
import {
  ActivityIcon,
  EvidenceIcon,
  MasteryIcon,
  MenuIcon,
  MoonIcon,
  OverviewIcon,
  ProjectsIcon,
  ReviewsIcon,
  SettingsIcon,
  SkillMapIcon,
  SunIcon,
} from "./components/NavIcons";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ShortcutSheet } from "./components/ShortcutSheet";
import { buildHash, useHashRoute } from "./hooks/useHashRoute";
import { errorMessage } from "./hooks/useAsync";
import { useShortcuts } from "./hooks/useShortcuts";
import { useThemeMode } from "./hooks/useThemeMode";
import type { AgentStatusResponse, SectionId } from "./types";
import { Banner, Button, StatusDot, Theme, neutralTheme } from "./ui";
import { formatRelativeTime } from "./utils/format";
import { Activity } from "./views/Activity";
import { Evidence } from "./views/Evidence";
import { Mastery } from "./views/Mastery";
import { Overview } from "./views/Overview";
import { Projects } from "./views/Projects";
import { Reviews } from "./views/Reviews";
import { Settings } from "./views/Settings";
import { SkillMap } from "./views/SkillMap";

const NAV: Array<{ id: SectionId; label: string; Icon: typeof OverviewIcon }> = [
  { id: "overview", label: "Overview", Icon: OverviewIcon },
  { id: "activity", label: "Activity", Icon: ActivityIcon },
  { id: "skills", label: "Skill map", Icon: SkillMapIcon },
  { id: "mastery", label: "Mastery & gaps", Icon: MasteryIcon },
  { id: "reviews", label: "Reviews", Icon: ReviewsIcon },
  { id: "projects", label: "Projects", Icon: ProjectsIcon },
  { id: "evidence", label: "Evidence", Icon: EvidenceIcon },
];

const AGENT_POLL_MS = 15000;

function useAgentStatus(): AgentStatusResponse | null {
  const [status, setStatus] = useState<AgentStatusResponse | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => {
      if (document.visibilityState !== "visible") return;
      forgeApi
        .getAgentStatus()
        .then((s) => alive && setStatus(s))
        .catch(() => undefined);
    };
    load();
    const id = window.setInterval(load, AGENT_POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, []);
  return status;
}

function AgentLine({ status }: { status: AgentStatusResponse | null }) {
  if (!status) return <span>Checking agent…</span>;
  if (!status.agent_client) return <span>No agent has connected yet</span>;
  return (
    <>
      <StatusDot variant={status.active ? "success" : "neutral"} label={status.active ? "Agent active" : "Agent idle"} />
      <span className="ledger-sidebar__agent-text">
        {status.agent_client} · {status.active ? "active" : "idle"} {formatRelativeTime(status.last_activity_at)}
      </span>
    </>
  );
}

function AppShell() {
  const { route, navigate } = useHashRoute();
  const theme = useThemeMode();
  const agent = useAgentStatus();
  const [menuOpen, setMenuOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [ready, setReady] = useState(false);
  const [bootError, setBootError] = useState<string | null>(null);

  const startSession = useCallback(() => {
    forgeApi
      .bootstrap()
      .then(() => setBootError(null))
      .catch((e: unknown) => setBootError(errorMessage(e)))
      .finally(() => setReady(true));
  }, []);

  useEffect(() => {
    startSession();
  }, [startSession]);

  const firstRoute = useRef(true);
  useEffect(() => {
    setMenuOpen(false);
    if (firstRoute.current) {
      firstRoute.current = false;
      return;
    }
    document.getElementById("page-title")?.focus({ preventScroll: true });
  }, [route.section]);

  const go = useCallback((s: SectionId) => navigate(s), [navigate]);
  const toggleHelp = useCallback(() => setHelpOpen((o) => !o), []);
  useShortcuts(go, toggleHelp);

  const nav = (
    <nav className="ledger-nav" aria-label="Sections">
      {[...NAV, { id: "settings" as SectionId, label: "Settings", Icon: SettingsIcon }].map(({ id, label, Icon }) => (
        <a
          key={id}
          className="ledger-nav__item"
          href={buildHash(id)}
          aria-current={route.section === id ? "page" : undefined}
        >
          <Icon />
          {label}
        </a>
      ))}
    </nav>
  );

  const themeButton = (
    <Button
      label={theme.resolved === "dark" ? "Switch to light theme" : "Switch to dark theme"}
      variant="ghost"
      size="sm"
      isIconOnly
      icon={theme.resolved === "dark" ? <SunIcon /> : <MoonIcon />}
      onClick={theme.toggleTheme}
    />
  );

  const wide = route.section === "skills";
  const view = route.params.get("view");

  return (
    <Theme theme={neutralTheme} mode={theme.resolved}>
      <a className="skip-link" href="#main">Skip to content</a>
      <div className="ledger-shell">
        <aside className="ledger-sidebar" aria-label="FORGE">
          <div className="ledger-brand">
            <a className="ledger-brand__name" href={buildHash("overview")}>FORGE</a>
          </div>
          {nav}
          <div className="ledger-sidebar__footer">
            <div className="ledger-sidebar__agent"><AgentLine status={agent} /></div>
            <div className="ledger-sidebar__utilities">
              {themeButton}
              <Button label="Keyboard shortcuts" variant="ghost" size="sm" onClick={toggleHelp} />
            </div>
          </div>
        </aside>

        <div className="ledger-main">
          <div className="ledger-mobile-bar">
            <div className="ledger-mobile-bar__left">
              <Button
                label={menuOpen ? "Close menu" : "Open menu"}
                variant="ghost"
                size="sm"
                isIconOnly
                icon={<MenuIcon />}
                aria-expanded={menuOpen}
                aria-controls="mobile-menu"
                onClick={() => setMenuOpen((o) => !o)}
              />
              <strong>FORGE</strong>
            </div>
            <div className="ledger-mobile-bar__right">{themeButton}</div>
          </div>
          {menuOpen ? (
            <div id="mobile-menu" className="ledger-mobile-menu">
              {nav}
              <div className="ledger-sidebar__agent"><AgentLine status={agent} /></div>
            </div>
          ) : null}

          <main id="main" className={`ledger-content${wide ? " ledger-content--wide" : ""}`}>
            {bootError ? (
              <div className="notice-stack">
                <Banner
                  status="error"
                  role="alert"
                  title="Could not start a FORGE session"
                  description={`${bootError} Changes will be retried when you act.`}
                  endContent={<Button label="Retry" variant="ghost" onClick={startSession} />}
                />
              </div>
            ) : null}
            {!ready ? null : (
              <>
                {route.section === "overview" && <Overview navigate={navigate} />}
                {route.section === "activity" && <Activity />}
                {route.section === "skills" && <SkillMap selectedId={route.itemId} view={view} navigate={navigate} />}
                {route.section === "mastery" && <Mastery navigate={navigate} />}
                {route.section === "reviews" && <Reviews navigate={navigate} />}
                {route.section === "projects" && <Projects selectedId={route.itemId} navigate={navigate} />}
                {route.section === "evidence" && <Evidence />}
                {route.section === "settings" && <Settings themePreference={theme.preference} onThemeChange={theme.setPreference} />}
              </>
            )}
          </main>
        </div>
      </div>
      <ShortcutSheet isOpen={helpOpen} onClose={() => setHelpOpen(false)} />
    </Theme>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <AppShell />
    </ErrorBoundary>
  );
}
