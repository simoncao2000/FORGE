import { useCallback, useEffect, useState } from "react";
import { forgeApi } from "./api/client";
import { StatusBadge } from "./components/StatusBadge";
import { SystemDrawer } from "./components/SystemDrawer";
import { getLocaleCopy } from "./i18n";
import { EvidenceJournal } from "./surfaces/EvidenceJournal";
import { InterviewArena } from "./surfaces/InterviewArena";
import { MissionHome } from "./surfaces/MissionHome";
import { ProjectLab } from "./surfaces/ProjectLab";
import { SkillAtlas } from "./surfaces/SkillAtlas";
import type {
  ExplanationLocale,
  HealthResponse,
  ProjectRecord,
  SessionRecord,
  SurfaceId,
  ThemeMode,
} from "./types";

function readInitialTheme(): ThemeMode {
  try {
    const saved = window.localStorage.getItem("forge-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // Ignore storage unavailability
  }
  return "dark";
}

export function App() {
  const [surface, setSurface] = useState<SurfaceId>("mission");
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [locale, setLocale] = useState<ExplanationLocale>("en");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string>("");
  const [activeSession, setActiveSession] = useState<SessionRecord | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [launchRequest, setLaunchRequest] = useState<{
    skillId: string;
    exerciseVersionId?: string;
    nonce: number;
  } | null>(null);

  const copy = getLocaleCopy(locale);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem("forge-theme", theme);
    } catch {
      // Ignore storage unavailability
    }
  }, [theme]);

  const loadWorkspaceMeta = useCallback(async () => {
    const [healthRes, bootRes, projectsRes, settingsRes] = await Promise.allSettled([
      forgeApi.getHealth(),
      forgeApi.bootstrap(),
      forgeApi.listProjects(),
      forgeApi.getSettings(),
    ]);

    if (healthRes.status === "fulfilled") {
      setHealth(healthRes.value);
    }
    if (bootRes.status === "fulfilled") {
      const bootLocale =
        bootRes.value.learner?.explanation_locale ||
        bootRes.value.config?.explanation_locale;
      if (bootLocale === "vi" || bootLocale === "en") {
        setLocale(bootLocale);
      }
    }
    if (settingsRes.status === "fulfilled") {
      const sLocale = settingsRes.value.explanation_locale;
      if (sLocale === "vi" || sLocale === "en") {
        setLocale(sLocale);
      }
    }
    if (projectsRes.status === "fulfilled") {
      setProjects(projectsRes.value);
    }
  }, []);

  useEffect(() => {
    void loadWorkspaceMeta();
  }, [loadWorkspaceMeta]);

  const handleToggleTheme = () => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  };

  const handleToggleLocale = () => {
    const next: ExplanationLocale = locale === "en" ? "vi" : "en";
    setLocale(next);
    if (forgeApi.hasSession()) {
      void forgeApi.updateSettings({ explanation_locale: next }).catch(() => {
        // Keep local toggle functional even if offline or settings endpoint rejects
      });
    }
  };

  const handleLaunchExercise = (skillId: string, exerciseVersionId?: string) => {
    setLaunchRequest({ skillId, exerciseVersionId, nonce: Date.now() });
    setSurface("project");
  };

  const handleDataRefresh = () => {
    setRefreshNonce((n) => n + 1);
    void loadWorkspaceMeta();
  };

  const navItems: Array<{ id: SurfaceId; label: string }> = [
    { id: "mission", label: copy.nav.mission },
    { id: "skills", label: copy.nav.skills },
    { id: "project", label: copy.nav.project },
    { id: "interview", label: copy.nav.interview },
    { id: "evidence", label: copy.nav.evidence },
  ];

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      <header className="topbar">
        <div className="topbar__brand">
          <div className="brand-title">
            <span className="brand-logo">FORGE</span>
            <span className="muted-text">{copy.appSubtitle}</span>
          </div>
          <div className="topbar__utilities">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={handleToggleTheme}
              aria-pressed={theme === "light"}
              aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
            >
              {theme === "dark" ? "Theme: Dark" : "Theme: Light"}
            </button>
            <button
              type="button"
              className="btn btn--ghost"
              onClick={handleToggleLocale}
              aria-pressed={locale === "vi"}
              aria-label="Toggle conceptual language between English and Vietnamese"
            >
              {locale === "vi" ? "Locale: VI conceptual" : "Locale: EN"}
            </button>
            <button
              type="button"
              className="btn btn--secondary"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen(true)}
            >
              System &amp; Settings
            </button>
          </div>
        </div>

        <nav className="primary-nav" aria-label="Primary surfaces">
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-tab ${surface === item.id ? "nav-tab--active" : ""}`}
              aria-current={surface === item.id ? "page" : undefined}
              onClick={() => setSurface(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>

        <div className="status-strip">
          {health?.offline_mode && (
            <div className="offline-banner" role="status">
              <StatusBadge symbol="⊘" label="Offline — Local Mode" tone="warning" />
              <span>{copy.offlineBanner}</span>
            </div>
          )}
          <div className="status-strip__pills">
            {health && (
              <StatusBadge
                symbol={health.isolation_ready ? "✓" : "⚠"}
                label={health.isolation_ready ? copy.isolationReady : copy.isolationUnavailable}
                tone={health.isolation_ready ? "success" : "warning"}
              />
            )}
            {health && !health.offline_mode && health.provider_active && (
              <StatusBadge symbol="●" label={`Provider: ${health.provider_active}`} tone="info" />
            )}
          </div>
        </div>
      </header>

      <main id="main-content" className="workspace-main">
        {surface === "mission" && (
          <MissionHome
            locale={locale}
            projects={projects}
            activeProjectId={activeProjectId}
            refreshNonce={refreshNonce}
            onSelectProject={setActiveProjectId}
            onLaunchExercise={handleLaunchExercise}
          />
        )}
        {surface === "skills" && (
          <SkillAtlas
            locale={locale}
            initialSelectedSkillId={launchRequest?.skillId}
            refreshNonce={refreshNonce}
            onLaunchExercise={handleLaunchExercise}
          />
        )}
        {surface === "project" && (
          <ProjectLab
            locale={locale}
            offlineMode={Boolean(health?.offline_mode)}
            projects={projects}
            activeProjectId={activeProjectId}
            activeSession={activeSession}
            launchRequest={launchRequest}
            onProjectsUpdated={() => void loadWorkspaceMeta()}
            onSelectProject={setActiveProjectId}
            onSessionChange={setActiveSession}
            onProgressUpdated={handleDataRefresh}
          />
        )}
        {surface === "interview" && (
          <InterviewArena
            locale={locale}
            projects={projects}
            activeProjectId={activeProjectId}
            onProgressUpdated={handleDataRefresh}
          />
        )}
        {surface === "evidence" && (
          <EvidenceJournal
            locale={locale}
            projects={projects}
            activeProjectId={activeProjectId}
          />
        )}
      </main>

      <SystemDrawer
        open={drawerOpen}
        projects={projects}
        locale={locale}
        onClose={() => setDrawerOpen(false)}
        onLocaleChange={setLocale}
        onDataChanged={handleDataRefresh}
      />
    </div>
  );
}

export default App;
