import { useState } from "react";
import { forgeApi } from "../api/client";
import { ErrorNotice, Loading, PageHeader, Section } from "../components/Layout";
import { errorMessage, useAsync } from "../hooks/useAsync";
import type { ThemePreference } from "../types";
import { Banner, Button } from "../ui";

interface Props {
  themePreference: ThemePreference;
  onThemeChange: (next: ThemePreference) => void;
}

const DELETE_PHRASE = "delete";

export function Settings({ themePreference, onThemeChange }: Props) {
  const { data, error, reload } = useAsync(
    async () => ({
      settings: await forgeApi.getSettings(),
      doctor: await forgeApi.getDoctor(),
      health: await forgeApi.getHealth(),
    }),
    "settings",
  );
  const [timezone, setTimezone] = useState<string | null>(null);
  const [minutes, setMinutes] = useState<string | null>(null);
  const [backupPath, setBackupPath] = useState("");
  const [confirm, setConfirm] = useState("");
  const [notice, setNotice] = useState<{ status: "success" | "error"; text: string } | null>(null);

  if (error) return <><PageHeader title="Settings" /><ErrorNotice message={error} onRetry={reload} /></>;
  if (!data) return <><PageHeader title="Settings" /><Loading /></>;
  const { settings, doctor, health } = data;

  const run = async (okText: string, action: () => Promise<unknown>) => {
    try {
      await action();
      setNotice({ status: "success", text: okText });
    } catch (e) {
      setNotice({ status: "error", text: errorMessage(e) });
    }
  };

  const save = () =>
    run("Settings saved.", async () => {
      await forgeApi.updateSettings({
        timezone: timezone ?? settings.timezone,
        daily_minutes: Number(minutes ?? settings.daily_minutes),
      });
      reload();
    });

  return (
    <>
      <PageHeader title="Settings" lead={`FORGE ${health.version}. Data stays on this machine.`} />
      {notice ? (
        <div className="notice-stack">
          <Banner status={notice.status} title={notice.text} isDismissable onDismiss={() => setNotice(null)} />
        </div>
      ) : null}

      <Section title="Appearance">
        <div className="field-row">
          <label htmlFor="theme-pref">Theme</label>
          <select id="theme-pref" className="filter-select" value={themePreference} onChange={(e) => onThemeChange(e.target.value as ThemePreference)}>
            <option value="system">Match system</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </div>
      </Section>

      <Section title="Learning">
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <div className="field-row">
            <label htmlFor="tz">Timezone</label>
            <input id="tz" className="ledger-input" value={timezone ?? settings.timezone} onChange={(e) => setTimezone(e.target.value)} />
            <span className="field-hint">IANA name, for example Asia/Ho_Chi_Minh. Review dates follow it.</span>
          </div>
          <div className="field-row">
            <label htmlFor="mins">Daily minutes</label>
            <input id="mins" className="ledger-input" type="number" min={5} max={480} value={minutes ?? String(settings.daily_minutes)} onChange={(e) => setMinutes(e.target.value)} />
          </div>
          <div><Button label="Save settings" variant="primary" type="submit" /></div>
        </form>
      </Section>

      <Section title="System checks" meta={health.isolation_ready ? "runner isolated" : "runner not isolated"}>
        <ul className="ledger-list">
          {doctor.checks.map((c) => (
            <li className="ledger-row" key={c.name}>
              <div className="ledger-row__body">
                <div>{c.name}</div>
                <div className="ledger-row__sub">{c.detail}{c.remediation ? ` ${c.remediation}` : ""}</div>
              </div>
              <span className={["pass", "ok"].includes(c.status) ? "ledger-row__aside" : "overdue-text"}>{["pass", "ok"].includes(c.status) ? "ok" : `! ${c.status}`}</span>
            </li>
          ))}
        </ul>
        <p className="muted text-xs mono">Data directory: {doctor.data_dir}</p>
      </Section>

      <Section title="Backup and deletion">
        <div className="form-grid">
          <div className="field-row">
            <label htmlFor="backup">Backup destination path</label>
            <input id="backup" className="ledger-input" value={backupPath} onChange={(e) => setBackupPath(e.target.value)} placeholder="/path/to/forge-backup.db" />
          </div>
          <div>
            <Button label="Create backup" isDisabled={backupPath.trim() === ""} onClick={() => void run("Backup created.", () => forgeApi.createBackup(backupPath.trim()))} />
          </div>
          <div className="field-row">
            <label htmlFor="del">Delete all learner data</label>
            <input id="del" className="ledger-input" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={`Type "${DELETE_PHRASE}" to enable`} />
            <span className="field-hint">Erases progress, evidence and reviews. Cannot be undone.</span>
          </div>
          <div>
            <Button
              label="Delete learner data"
              variant="destructive"
              isDisabled={confirm.trim().toLowerCase() !== DELETE_PHRASE}
              onClick={() => void run("Learner data deleted.", async () => { await forgeApi.deleteScopedData({ delete_learner: true, confirm: true }); setConfirm(""); })}
            />
          </div>
        </div>
      </Section>
    </>
  );
}
