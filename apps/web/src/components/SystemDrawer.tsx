import { useEffect, useState } from "react";
import { forgeApi } from "../api/client";
import type {
  DoctorResponse,
  ExplanationLocale,
  ForgeSettings,
  ProjectRecord,
} from "../types";
import { CheckStatusBadge } from "./StatusBadge";

interface SystemDrawerProps {
  open: boolean;
  projects: ProjectRecord[];
  locale: ExplanationLocale;
  onClose: () => void;
  onLocaleChange: (locale: ExplanationLocale) => void;
  onDataChanged: () => void;
}

export function SystemDrawer({
  open,
  projects,
  locale,
  onClose,
  onLocaleChange,
  onDataChanged,
}: SystemDrawerProps) {
  const [doctor, setDoctor] = useState<DoctorResponse | null>(null);
  const [settings, setSettings] = useState<ForgeSettings | null>(null);
  const [timezone, setTimezone] = useState("America/Chicago");
  const [dailyMinutes, setDailyMinutes] = useState(60);
  const [explanationLocale, setExplanationLocale] = useState<ExplanationLocale>(locale);

  const [backupPath, setBackupPath] = useState("./forge-backup.zip");
  const [deleteScope, setDeleteScope] = useState<"project" | "skill" | "all">("project");
  const [deleteProjectId, setDeleteProjectId] = useState("");
  const [deleteSkillId, setDeleteSkillId] = useState("");
  const [deleteAck, setDeleteAck] = useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = useState("");

  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    setExplanationLocale(locale);
  }, [locale]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const load = async () => {
      setErrorMessage(null);
      const [docRes, setRes] = await Promise.allSettled([
        forgeApi.getDoctor(),
        forgeApi.getSettings(),
      ]);
      if (cancelled) return;
      if (docRes.status === "fulfilled") setDoctor(docRes.value);
      if (setRes.status === "fulfilled") {
        setSettings(setRes.value);
        if (typeof setRes.value.timezone === "string") setTimezone(setRes.value.timezone);
        if (typeof setRes.value.daily_minutes === "number") setDailyMinutes(setRes.value.daily_minutes);
        if (setRes.value.explanation_locale === "vi" || setRes.value.explanation_locale === "en") {
          setExplanationLocale(setRes.value.explanation_locale);
        }
      }
    };
    void load();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      cancelled = true;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  if (!open) return null;

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const updated = await forgeApi.updateSettings({
        timezone: timezone.trim(),
        daily_minutes: dailyMinutes,
        explanation_locale: explanationLocale,
      });
      setSettings(updated);
      onLocaleChange(explanationLocale);
      setStatusMessage("Settings saved.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setBusy(false);
    }
  };

  const handleBackup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!backupPath.trim()) return;
    setBusy(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      await forgeApi.createBackup(backupPath.trim());
      setStatusMessage(`Backup created at ${backupPath.trim()}.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Backup failed.");
    } finally {
      setBusy(false);
    }
  };

  const canDelete =
    deleteAck &&
    deleteConfirmText.trim() === "DELETE" &&
    (deleteScope === "all" ||
      (deleteScope === "project" && Boolean(deleteProjectId)) ||
      (deleteScope === "skill" && Boolean(deleteSkillId.trim())));

  const handleDelete = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canDelete) return;
    setBusy(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      await forgeApi.deleteScopedData({
        project_id: deleteScope === "project" ? deleteProjectId : undefined,
        skill_id: deleteScope === "skill" ? deleteSkillId.trim() : undefined,
        delete_learner: deleteScope === "all",
        confirm: true,
      });
      setDeleteAck(false);
      setDeleteConfirmText("");
      setStatusMessage("Scoped records deleted and derived mastery views rebuilt.");
      onDataChanged();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to delete scoped data.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="drawer-backdrop" role="presentation" onClick={onClose}>
      <div
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="system-drawer-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer__header">
          <h2 id="system-drawer-title">System Status, Doctor &amp; Settings</h2>
          <button type="button" className="btn btn--ghost" onClick={onClose}>
            Close
          </button>
        </div>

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

        <section className="drawer-section" aria-labelledby="doctor-heading">
          <h3 id="doctor-heading">Environment Doctor</h3>
          {!doctor ? (
            <p className="muted-text">Loading diagnostics...</p>
          ) : (
            <div className="detail-stack">
              <dl className="kv-grid">
                <dt>Python</dt>
                <dd className="mono">{doctor.python}</dd>
                <dt>SQLite FTS5</dt>
                <dd className="mono">{String(doctor.sqlite_fts5)}</dd>
                <dt>Data directory</dt>
                <dd className="mono">{doctor.data_dir}</dd>
              </dl>
              <ul className="compact-list">
                {doctor.checks.map((chk) => (
                  <li key={chk.name} className="compact-list__row">
                    <div>
                      <strong>{chk.name}</strong>
                      <div className="muted-text">{chk.detail}</div>
                      {chk.remediation && (
                        <div className="muted-text">Remediation: {chk.remediation}</div>
                      )}
                    </div>
                    <CheckStatusBadge status={chk.status} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        <section className="drawer-section" aria-labelledby="settings-heading">
          <h3 id="settings-heading">Learner Settings</h3>
          <form className="form-stack" onSubmit={(e) => void handleSaveSettings(e)}>
            <div className="field">
              <label htmlFor="settings-timezone">Timezone (IANA)</label>
              <input
                id="settings-timezone"
                type="text"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="settings-locale">Conceptual Explanation Locale</label>
              <select
                id="settings-locale"
                value={explanationLocale}
                onChange={(e) => setExplanationLocale(e.target.value as ExplanationLocale)}
              >
                <option value="en">English (en)</option>
                <option value="vi">Vietnamese conceptual + EN technical terms (vi)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="settings-minutes">Default Daily Minutes</label>
              <input
                id="settings-minutes"
                type="number"
                min={5}
                max={480}
                value={dailyMinutes}
                onChange={(e) => setDailyMinutes(Number(e.target.value))}
              />
            </div>
            {settings?.providers && (
              <p className="muted-text">
                Provider active: {settings.providers.active || "none (offline mode)"} · Credentials stay in env/keychain only.
              </p>
            )}
            <button type="submit" className="btn btn--primary" disabled={busy}>
              Save Settings
            </button>
          </form>
        </section>

        <section className="drawer-section" aria-labelledby="backup-heading">
          <h3 id="backup-heading">Local Backup</h3>
          <form className="inline-form" onSubmit={(e) => void handleBackup(e)}>
            <label htmlFor="backup-path-input" className="sr-only">
              Backup destination path
            </label>
            <input
              id="backup-path-input"
              type="text"
              value={backupPath}
              onChange={(e) => setBackupPath(e.target.value)}
            />
            <button type="submit" className="btn btn--secondary" disabled={busy}>
              Create Backup
            </button>
          </form>
        </section>

        <section className="drawer-section drawer-section--danger" aria-labelledby="delete-heading">
          <h3 id="delete-heading">Scoped Data Deletion</h3>
          <p className="muted-text">
            Deleting scoped events removes matching records and deterministically rebuilds mastery views.
          </p>
          <form className="form-stack" onSubmit={(e) => void handleDelete(e)}>
            <div className="field">
              <label htmlFor="delete-scope-select">Deletion Scope</label>
              <select
                id="delete-scope-select"
                value={deleteScope}
                onChange={(e) => setDeleteScope(e.target.value as "project" | "skill" | "all")}
              >
                <option value="project">Specific Project</option>
                <option value="skill">Specific Skill</option>
                <option value="all">All Learner Evidence</option>
              </select>
            </div>

            {deleteScope === "project" && (
              <div className="field">
                <label htmlFor="delete-project-select">Select Project to Delete</label>
                <select
                  id="delete-project-select"
                  value={deleteProjectId}
                  onChange={(e) => setDeleteProjectId(e.target.value)}
                >
                  <option value="">Choose a project...</option>
                  {projects.map((p) => (
                    <option key={p.project_id} value={p.project_id}>
                      {p.root_alias} ({p.project_id})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {deleteScope === "skill" && (
              <div className="field">
                <label htmlFor="delete-skill-input">Skill ID to Delete</label>
                <input
                  id="delete-skill-input"
                  type="text"
                  value={deleteSkillId}
                  onChange={(e) => setDeleteSkillId(e.target.value)}
                  placeholder="backend.rls.owner_policy"
                />
              </div>
            )}

            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={deleteAck}
                onChange={(e) => setDeleteAck(e.target.checked)}
              />
              <span>I understand this permanently deletes scoped records and rebuilds derived state</span>
            </label>

            <div className="field">
              <label htmlFor="delete-confirm-input">Type DELETE to confirm</label>
              <input
                id="delete-confirm-input"
                type="text"
                value={deleteConfirmText}
                onChange={(e) => setDeleteConfirmText(e.target.value)}
                placeholder="DELETE"
              />
            </div>

            <button type="submit" className="btn btn--danger" disabled={!canDelete || busy}>
              Confirm Permanent Delete
            </button>
          </form>
        </section>
      </div>
    </div>
  );
}
