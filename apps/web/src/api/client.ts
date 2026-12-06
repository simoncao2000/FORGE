import type {
  ActivityItem,
  ActivityResponse,
  AgentStatusResponse,
  BktHistoryEntry,
  BootstrapResponse,
  DecisionRecord,
  DoctorCheck,
  DoctorResponse,
  DueReviewsResponse,
  EvidenceResponse,
  ExerciseVersion,
  ForgeSettings,
  HealthResponse,
  MissionResponse,
  MissionTask,
  PortfolioExportResponse,
  ProjectDetailResponse,
  ProjectRecord,
  ReviewItem,
  SessionSummary,
  SessionsResponse,
  SkillDetailResponse,
  SkillEdge,
  SkillLocation,
  SkillsListResponse,
  SkillSummary,
} from "../types";

export class ForgeApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ForgeApiError";
    this.status = status;
    this.code = code;
  }
}

type RawRecord = Record<string, unknown>;

function asRecord(val: unknown): RawRecord {
  return val && typeof val === "object" && !Array.isArray(val) ? (val as RawRecord) : {};
}

function asArray<T = unknown>(val: unknown): T[] {
  return Array.isArray(val) ? (val as T[]) : [];
}

function normalizeSkillSummary(rawItem: unknown, defaultDisclaimer = ""): SkillSummary {
  const s = asRecord(rawItem);
  return {
    skill_id: String(s.skill_id ?? ""),
    pack_id: String(s.pack_id ?? ""),
    title: String(s.title ?? s.skill_id ?? ""),
    description: String(s.description ?? ""),
    track: String(s.track ?? ""),
    difficulty: typeof s.difficulty === "number" ? s.difficulty : undefined,
    origin: typeof s.origin === "string" ? s.origin : undefined,
    author: typeof s.author === "string" ? s.author : null,
    is_practical: Boolean(s.is_practical ?? true),
    status_label: (s.status_label ?? s.display_label ?? "unassessed") as SkillSummary["status_label"],
    p: typeof s.p === "number" ? s.p : null,
    calibrated_disclaimer: String(
      s.calibrated_disclaimer ?? s.calibration_disclaimer ?? defaultDisclaimer,
    ),
    evidence_count: Number(s.evidence_count ?? 0),
    evidence_types: Array.isArray(s.evidence_types)
      ? (s.evidence_types as string[])
      : Object.keys(asRecord(s.evidence_types)),
    next_review_date: typeof s.next_review_date === "string" ? s.next_review_date : null,
    prerequisite_ids: asArray<string>(s.prerequisite_ids),
    prerequisite_gaps: asArray<unknown>(s.prerequisite_gaps).map((g) =>
      typeof g === "string" ? g : String(asRecord(g).skill_id ?? ""),
    ),
    project_locations: asArray<SkillLocation>(s.project_locations),
  };
}

export class ForgeApiClient {
  private csrfToken = "";
  private sessionToken = "";
  private bootstrapping: Promise<BootstrapResponse> | null = null;

  setAuthTokens(csrf: string, session: string): void {
    this.csrfToken = csrf;
    this.sessionToken = session;
  }

  hasSession(): boolean {
    return Boolean(this.csrfToken && this.sessionToken);
  }

  private async request<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
    const method = (init.method || "GET").toUpperCase();
    const isMutating = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
    const headers = new Headers(init.headers);

    if (init.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    if (isMutating) {
      if (!this.hasSession()) await this.bootstrap();
      if (this.csrfToken) headers.set("X-Forge-CSRF", this.csrfToken);
      if (this.sessionToken) headers.set("X-Forge-Session", this.sessionToken);
    }

    const response = await fetch(path, { ...init, method, headers });
    const text = await response.text();
    let parsed: RawRecord | null = null;
    if (text) {
      try {
        parsed = JSON.parse(text) as RawRecord;
      } catch {
        parsed = null;
      }
    }

    if (!response.ok) {
      // Backend envelope is {error: {code, message}}; `detail` covers framework errors.
      const envelope = asRecord(parsed?.error);
      const detailObj = asRecord(parsed?.detail);
      const errObj = Object.keys(envelope).length > 0
        ? envelope
        : Object.keys(detailObj).length > 0 ? detailObj : (parsed ?? {});
      const code = typeof errObj.code === "string" ? errObj.code : `HTTP_${response.status}`;
      const rejectedToken =
        code === "FORGE_SECURITY_ERROR" && /X-Forge-(Session|CSRF)/i.test(String(errObj.message ?? ""));
      if (isMutating && response.status === 403 && rejectedToken && !retried) {
        this.setAuthTokens("", "");
        await this.bootstrap();
        return this.request<T>(path, init, true);
      }
      const message =
        typeof errObj.message === "string"
          ? errObj.message
          : typeof parsed?.detail === "string"
            ? parsed.detail
            : response.statusText || `Request failed (${response.status})`;
      throw new ForgeApiError(response.status, code, message);
    }

    return (parsed as T) ?? ({} as T);
  }

  async getHealth(): Promise<HealthResponse> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/health"));
    return {
      status: String(raw.status ?? "ok"),
      version: String(raw.version ?? "1.0.0"),
      isolation_ready: Boolean(raw.isolation_ready ?? raw.runner_available ?? false),
      runner_mode: typeof raw.runner_mode === "string" ? raw.runner_mode : undefined,
    };
  }

  async bootstrap(): Promise<BootstrapResponse> {
    this.bootstrapping ??= this.request<BootstrapResponse>("/api/v1/session/bootstrap")
      .then((data) => {
        this.setAuthTokens(data.csrf_token || "", data.session_token || "");
        return data;
      })
      .finally(() => {
        this.bootstrapping = null;
      });
    return this.bootstrapping;
  }

  async getAgentStatus(): Promise<AgentStatusResponse> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/agent/status"));
    return {
      agent_client: typeof raw.agent_client === "string" ? raw.agent_client : null,
      last_activity_at: typeof raw.last_activity_at === "string" ? raw.last_activity_at : null,
      active: Boolean(raw.active),
    };
  }

  async getActivity(params: {
    limit?: number;
    before?: number | string;
    since?: number;
    type?: string;
    skillId?: string;
  } = {}): Promise<ActivityResponse> {
    const qs = new URLSearchParams();
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.before !== undefined && params.before !== "") qs.set("before", String(params.before));
    if (params.since !== undefined) qs.set("since", String(params.since));
    if (params.type) qs.set("type", params.type);
    if (params.skillId) qs.set("skill_id", params.skillId);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    const raw = asRecord(await this.request<RawRecord>(`/api/v1/activity${suffix}`));
    const items: ActivityItem[] = asArray<RawRecord>(raw.items).map((item) => ({
      event_id: String(item.event_id ?? ""),
      sequence: Number(item.sequence ?? 0),
      type: String(item.type ?? ""),
      skill: typeof item.skill === "string" ? item.skill : null,
      session: typeof item.session === "string" ? item.session : null,
      agent_client: typeof item.agent_client === "string" ? item.agent_client : null,
      evidence_source: typeof item.evidence_source === "string" ? item.evidence_source : null,
      test_author: typeof item.test_author === "string" ? item.test_author : null,
      timestamp: String(item.timestamp ?? ""),
      summary: String(item.summary ?? ""),
      payload: asRecord(item.payload),
    }));
    return {
      items,
      next_before: typeof raw.next_before === "number" ? raw.next_before : null,
      has_more: Boolean(raw.has_more),
    };
  }

  async getSessions(params: {
    limit?: number;
    before?: string;
    projectId?: string;
  } = {}): Promise<SessionsResponse> {
    const qs = new URLSearchParams();
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.before) qs.set("before", params.before);
    if (params.projectId) qs.set("project_id", params.projectId);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    const raw = asRecord(await this.request<RawRecord>(`/api/v1/sessions${suffix}`));
    const sessions: SessionSummary[] = asArray<RawRecord>(raw.sessions).map((s) => ({
      id: String(s.id ?? s.session_id ?? ""),
      session_id: String(s.session_id ?? s.id ?? ""),
      project_id: typeof s.project_id === "string" ? s.project_id : typeof s.project === "string" ? s.project : null,
      project_alias: typeof s.project_alias === "string" ? s.project_alias : null,
      stage: String(s.stage ?? "diagnose"),
      state: String(s.state ?? "active"),
      budget_minutes: Number(s.budget_minutes ?? 30),
      started_at: String(s.started_at ?? s.started ?? ""),
      updated_at: typeof s.updated_at === "string" ? s.updated_at : null,
      completed_at: typeof s.completed_at === "string" ? s.completed_at : typeof s.completed === "string" ? s.completed : null,
      agent_client: typeof s.agent_client === "string" ? s.agent_client : null,
      context_summary: String(s.context_summary ?? ""),
      objectives_count: Number(s.objectives_count ?? 0),
      attempts_count: Number(s.attempts_count ?? 0),
    }));
    return {
      sessions,
      next_before: typeof raw.next_before === "string" ? raw.next_before : null,
      has_more: Boolean(raw.has_more),
    };
  }

  async getDoctor(): Promise<DoctorResponse> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/doctor"));
    const pyObj = asRecord(raw.python);
    const sqliteObj = asRecord(raw.sqlite);
    const isoObj = asRecord(raw.runner_isolation ?? raw.isolation);
    const dataDirObj = asRecord(raw.data_dir);

    let checks: DoctorCheck[] = asArray<DoctorCheck>(raw.checks);
    if (checks.length === 0) {
      checks = [
        {
          name: "sqlite_fts5",
          status: sqliteObj.fts5 ? "pass" : "fail",
          detail: sqliteObj.fts5
            ? `SQLite ${String(sqliteObj.version ?? "")} FTS5 ready`
            : "SQLite FTS5 unavailable",
        },
        {
          name: "runner_isolation",
          status: isoObj.available ? "pass" : "blocked",
          detail: String(
            isoObj.reason ||
              (isoObj.available ? "Container isolation ready" : "Isolation unavailable"),
          ),
          remediation: typeof isoObj.remediation === "string" ? isoObj.remediation : undefined,
        },
      ];
      for (const rem of asArray<string>(raw.remediation)) {
        checks.push({ name: "remediation", status: "warn", detail: rem });
      }
    }

    return {
      python: typeof raw.python === "string" ? raw.python : String(pyObj.version ?? "unknown"),
      sqlite_fts5: raw.sqlite_fts5 !== undefined ? Boolean(raw.sqlite_fts5) : Boolean(sqliteObj.fts5),
      isolation: (raw.isolation ?? isoObj) as DoctorResponse["isolation"],
      data_dir: typeof raw.data_dir === "string" ? raw.data_dir : String(dataDirObj.path ?? ""),
      checks,
    };
  }

  async getMission(params: {
    minutes?: number;
    projectId?: string;
    overrideBlocked?: boolean;
  } = {}): Promise<MissionResponse> {
    const minutes = params.minutes ?? 60;
    const qs = new URLSearchParams({
      minutes: String(minutes),
      override_blocked: String(Boolean(params.overrideBlocked)),
    });
    if (params.projectId) qs.set("project_id", params.projectId);
    const raw = asRecord(await this.request<RawRecord>(`/api/v1/mission?${qs.toString()}`));

    const planObj = asRecord(raw.plan);
    const rawTasks = asArray<RawRecord>(raw.tasks ?? planObj.tasks);
    const tasks: MissionTask[] = rawTasks.map((t) => ({
      skill_id: String(t.skill_id ?? ""),
      exercise_version_id: String(t.exercise_version_id ?? ""),
      expected_minutes: Number(t.expected_minutes ?? 15),
      due: Boolean(t.due),
      priority: Number(t.priority ?? 0),
      top_factors: asArray<string>(t.top_factors),
      title: typeof t.title === "string" ? t.title : typeof t.skill_title === "string" ? t.skill_title : undefined,
      blocked: Boolean(t.blocked),
    }));

    const projSrc = asRecord(raw.project_progress ?? raw.project_completion);
    const learnSrc = asRecord(raw.learning_progress);
    const rawPractice = asArray<RawRecord>(raw.skills_needing_practice).map((item) => ({
      skill_id: String(item.skill_id ?? ""),
      title: typeof item.title === "string" ? item.title : undefined,
      status_label: (item.status_label ?? item.display_label ?? "unassessed") as SkillSummary["status_label"],
      reason: typeof item.reason === "string" ? item.reason : undefined,
    }));

    return {
      budget_minutes: Number(raw.budget_minutes ?? raw.available_minutes ?? minutes),
      tasks,
      due_reviews: asArray<ReviewItem>(raw.due_reviews),
      project_progress: {
        approved_skills: Number(projSrc.approved_skills ?? 0),
        total_mapped: Number(projSrc.total_mapped ?? projSrc.mapped_skills ?? 0),
        completed_tasks: Number(projSrc.completed_tasks ?? projSrc.demonstrated_mapped_skills ?? 0),
      },
      learning_progress: {
        demonstrated_skills: Number(learnSrc.demonstrated_skills ?? 0),
        total_skills: Number(learnSrc.total_skills ?? 0),
        practiced_skills: Number(learnSrc.practiced_skills ?? 0),
      },
      recent_evidence: asArray<MissionResponse["recent_evidence"][number]>(
        raw.recent_evidence ?? raw.recent_independent_evidence,
      ),
      skills_needing_practice: rawPractice,
    };
  }

  async getSkills(params: { track?: string; q?: string } = {}): Promise<SkillsListResponse> {
    const qs = new URLSearchParams();
    if (params.track) qs.set("track", params.track);
    if (params.q) qs.set("q", params.q);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    const raw = asRecord(await this.request<RawRecord>(`/api/v1/skills${suffix}`));
    const defaultDisclaimer = String(raw.calibration_disclaimer ?? "");

    const skills = asArray(raw.skills).map((item) => normalizeSkillSummary(item, defaultDisclaimer));
    const edges: SkillEdge[] = asArray<RawRecord>(raw.edges).map((e) => ({
      from_skill_id: String(e.from_skill_id ?? e.from ?? ""),
      to_skill_id: String(e.to_skill_id ?? e.to ?? ""),
    }));
    const tracks = asArray<string>(raw.tracks);

    return { skills, tracks, edges, calibration_disclaimer: defaultDisclaimer };
  }

  async getSkillDetail(skillId: string): Promise<SkillDetailResponse> {
    const raw = asRecord(
      await this.request<RawRecord>(`/api/v1/skills/${encodeURIComponent(skillId)}`),
    );
    const defaultDisclaimer = String(raw.calibration_disclaimer ?? raw.calibrated_disclaimer ?? "");
    const skill = normalizeSkillSummary(raw.skill, defaultDisclaimer);

    const evidenceTypesRaw = raw.evidence_types;
    const evidence_types = Array.isArray(evidenceTypesRaw)
      ? (evidenceTypesRaw as string[])
      : Object.keys(asRecord(evidenceTypesRaw));

    const prereqRaw = raw.prerequisite_gaps ?? raw.prereq_gaps;
    const prerequisite_gaps = asArray<unknown>(prereqRaw).map((g) =>
      typeof g === "string" ? g : String(asRecord(g).skill_id ?? ""),
    );

    const locRaw = raw.project_locations ?? raw.linked_project_locations;
    const project_locations: SkillLocation[] = [];
    for (const loc of asArray<RawRecord>(locRaw)) {
      if (Array.isArray(loc.source_spans)) {
        for (const span of asArray<SkillLocation>(loc.source_spans)) {
          project_locations.push(span);
        }
      } else if (loc.path) {
        project_locations.push(loc as unknown as SkillLocation);
      }
    }

    const historyRaw = raw.history ?? raw.bkt_events;
    const history: BktHistoryEntry[] = asArray<RawRecord>(historyRaw).map((entry) => {
      const payload = asRecord(entry.payload);
      const gradeObj = asRecord(payload.grade);
      const src =
        typeof entry.evidence_source === "string"
          ? entry.evidence_source
          : typeof gradeObj.evidence_source === "string"
            ? gradeObj.evidence_source
            : typeof payload.verification_kind === "string"
              ? payload.verification_kind
              : null;
      return {
        event_id: typeof entry.event_id === "string" ? entry.event_id : undefined,
        occurred_at: String(entry.occurred_at ?? ""),
        p_before:
          typeof entry.p_before === "number"
            ? entry.p_before
            : typeof payload.p_before === "number"
              ? payload.p_before
              : null,
        p_after:
          typeof entry.p_after === "number"
            ? entry.p_after
            : typeof payload.p_after === "number"
              ? payload.p_after
              : null,
        explanation: String(
          entry.explanation ?? payload.explanation ?? entry.event_type ?? "Event recorded",
        ),
        event_type: typeof entry.event_type === "string" ? entry.event_type : undefined,
        evidence_source: src,
      };
    });

    return {
      skill,
      status_label: (raw.status_label ?? raw.display_label ?? skill.status_label) as SkillDetailResponse["status_label"],
      p: typeof raw.p === "number" ? raw.p : null,
      calibrated_disclaimer: defaultDisclaimer,
      evidence_count: Number(raw.evidence_count ?? 0),
      evidence_types,
      next_review_date: typeof raw.next_review_date === "string" ? raw.next_review_date : null,
      prerequisite_gaps,
      project_locations,
      history,
      exercises: asArray<ExerciseVersion>(raw.exercises),
    };
  }

  async getDueReviews(): Promise<DueReviewsResponse> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/reviews/due"));
    const today =
      typeof raw.today_local === "string"
        ? raw.today_local
        : new Date().toISOString().slice(0, 10);
    return {
      timezone: typeof raw.timezone === "string" ? raw.timezone : "UTC",
      today_local: today,
      due: asArray<ReviewItem>(raw.due ?? raw.due_reviews),
      upcoming: asArray<ReviewItem>(raw.upcoming),
    };
  }

  async listProjects(): Promise<ProjectRecord[]> {
    const res = await this.request<{ projects?: ProjectRecord[] } | ProjectRecord[]>("/api/v1/projects");
    return Array.isArray(res) ? res : (res.projects ?? []);
  }

  async getProject(projectId: string): Promise<ProjectDetailResponse> {
    const raw = asRecord(
      await this.request<RawRecord>(`/api/v1/projects/${encodeURIComponent(projectId)}`),
    );
    return this.normalizeProjectDetail(raw);
  }

  private normalizeProjectDetail(raw: RawRecord): ProjectDetailResponse {
    const sources = Array.isArray(raw.sources)
      ? (raw.sources as ProjectDetailResponse["sources"])
      : asArray<string>(raw.files).map((filePath, idx) => ({
          source_id: `file-${idx}`,
          origin: filePath,
          source_kind: "repo_snapshot",
          title: filePath,
          version_or_commit: String(asRecord(raw.snapshot).commit_sha ?? "snapshot"),
          content_hash: String(asRecord(raw.snapshot).dirty_hash ?? "indexed").slice(0, 8),
          retrieval_status: "cached",
        }));
    return {
      project: raw.project as ProjectDetailResponse["project"],
      snapshot: (raw.snapshot ?? null) as ProjectDetailResponse["snapshot"],
      project_skills: asArray<ProjectDetailResponse["project_skills"][number]>(raw.project_skills),
      decisions: asArray<DecisionRecord>(raw.decisions),
      sources,
    };
  }

  async getEvidence(params: { projectId?: string; skillId?: string } = {}): Promise<EvidenceResponse> {
    const qs = new URLSearchParams();
    if (params.projectId) qs.set("project_id", params.projectId);
    if (params.skillId) qs.set("skill_id", params.skillId);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    const raw = asRecord(await this.request<RawRecord>(`/api/v1/evidence${suffix}`));
    return {
      events: asArray(raw.events),
      attempts: asArray(raw.attempts),
      runs: asArray(raw.runs),
      grades: asArray(raw.grades),
      decisions: asArray(raw.decisions),
      masteries: asArray(raw.masteries),
      reviews: asArray(raw.reviews),
      evaluation: raw.evaluation as EvidenceResponse["evaluation"],
    };
  }

  exportEvidence(payload: {
    project_id?: string;
    include_unverified?: boolean;
    redact_secrets?: boolean;
    edited_markdown?: string;
  }): Promise<PortfolioExportResponse> {
    return this.request<PortfolioExportResponse>("/api/v1/evidence/export", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  createBackup(destPath: string): Promise<Record<string, unknown>> {
    return this.request("/api/v1/data/backup", {
      method: "POST",
      body: JSON.stringify({ dest_path: destPath }),
    });
  }

  deleteScopedData(payload: {
    project_id?: string;
    skill_id?: string;
    delete_learner?: boolean;
    confirm: true;
  }): Promise<Record<string, unknown>> {
    return this.request("/api/v1/data/delete", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async getSettings(): Promise<ForgeSettings> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/settings"));
    const cfg = asRecord(raw.config);
    const learnerCfg = asRecord(cfg.learner ?? raw.learner);
    const runnerCfg = asRecord(cfg.runner ?? raw.runner);
    return {
      timezone: String(raw.timezone ?? learnerCfg.timezone ?? "America/Chicago"),
      locale: String(raw.locale ?? learnerCfg.locale ?? "en"),
      explanation_locale: (raw.explanation_locale ??
        learnerCfg.explanation_locale ??
        "en") as ForgeSettings["explanation_locale"],
      daily_minutes: Number(raw.daily_minutes ?? learnerCfg.daily_minutes ?? 60),
      runner: {
        mode: typeof runnerCfg.mode === "string" ? runnerCfg.mode : "isolated",
        network: Boolean(runnerCfg.network),
      },
    };
  }

  async updateSettings(settings: Partial<ForgeSettings>): Promise<ForgeSettings> {
    const learnerPatch: RawRecord = {};
    if (settings.timezone !== undefined) learnerPatch.timezone = settings.timezone;
    if (settings.locale !== undefined) learnerPatch.locale = settings.locale;
    if (settings.explanation_locale !== undefined) {
      learnerPatch.explanation_locale = settings.explanation_locale;
    }
    if (settings.daily_minutes !== undefined) learnerPatch.daily_minutes = settings.daily_minutes;

    const raw = asRecord(
      await this.request<RawRecord>("/api/v1/settings", {
        method: "PUT",
        body: JSON.stringify({ learner: learnerPatch }),
      }),
    );
    const cfg = asRecord(raw.config);
    const learnerCfg = asRecord(cfg.learner ?? raw);
    const runnerCfg = asRecord(cfg.runner ?? raw.runner);
    return {
      timezone: String(learnerCfg.timezone ?? settings.timezone ?? "America/Chicago"),
      locale: String(learnerCfg.locale ?? settings.locale ?? "en"),
      explanation_locale: (learnerCfg.explanation_locale ??
        settings.explanation_locale ??
        "en") as ForgeSettings["explanation_locale"],
      daily_minutes: Number(learnerCfg.daily_minutes ?? settings.daily_minutes ?? 60),
      runner: {
        mode: typeof runnerCfg.mode === "string" ? runnerCfg.mode : "isolated",
        network: Boolean(runnerCfg.network),
      },
    };
  }
}

export const forgeApi = new ForgeApiClient();
