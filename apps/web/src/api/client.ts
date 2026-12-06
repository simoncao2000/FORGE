import type {
  AttemptRecord,
  BktHistoryEntry,
  BootstrapResponse,
  DecisionRecord,
  DoctorCheck,
  DoctorResponse,
  EvidenceResponse,
  ExerciseVersion,
  ForgeSettings,
  HealthResponse,
  HintLevel,
  HintResponse,
  ImportDiffResponse,
  InterviewScenario,
  InterviewStartResponse,
  MissionResponse,
  MissionTask,
  MLLabResult,
  PortfolioExportResponse,
  ProjectDetailResponse,
  ProjectRecord,
  ReviewItem,
  SelfAttestation,
  SessionRecord,
  SessionStage,
  SkillDetailResponse,
  SkillEdge,
  SkillLocation,
  SkillsListResponse,
  SkillSummary,
  SubmitAttemptResponse,
  TutorAskResponse,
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

  setAuthTokens(csrf: string, session: string): void {
    this.csrfToken = csrf;
    this.sessionToken = session;
  }

  hasSession(): boolean {
    return Boolean(this.csrfToken && this.sessionToken);
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const method = (init.method || "GET").toUpperCase();
    const isMutating = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
    const headers = new Headers(init.headers);

    if (init.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    if (isMutating) {
      if (this.csrfToken) {
        headers.set("X-Forge-CSRF", this.csrfToken);
      }
      if (this.sessionToken) {
        headers.set("X-Forge-Session", this.sessionToken);
      }
    }

    const response = await fetch(path, {
      ...init,
      method,
      headers,
    });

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
      const detailObj = asRecord(parsed?.detail);
      const errObj = Object.keys(detailObj).length > 0 ? detailObj : (parsed ?? {});
      const code = typeof errObj.code === "string" ? errObj.code : `HTTP_${response.status}`;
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
      offline_mode: Boolean(raw.offline_mode ?? raw.offline ?? false),
      provider_active: typeof raw.provider_active === "string" ? raw.provider_active : null,
      isolation_ready: Boolean(raw.isolation_ready ?? raw.runner_available ?? false),
    };
  }

  async bootstrap(): Promise<BootstrapResponse> {
    const data = await this.request<BootstrapResponse>("/api/v1/session/bootstrap");
    this.setAuthTokens(data.csrf_token || "", data.session_token || "");
    return data;
  }

  async getDoctor(): Promise<DoctorResponse> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/doctor"));
    const pyObj = asRecord(raw.python);
    const sqliteObj = asRecord(raw.sqlite);
    const isoObj = asRecord(raw.runner_isolation ?? raw.isolation);
    const provObj = asRecord(raw.provider);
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
          detail: String(isoObj.reason || (isoObj.available ? "Container isolation ready" : "Isolation unavailable")),
          remediation: typeof isoObj.remediation === "string" ? isoObj.remediation : undefined,
        },
        {
          name: "model_provider",
          status: provObj.offline ? "blocked" : "pass",
          detail: provObj.offline
            ? "Offline local mode active (no remote provider configured)"
            : `Active provider: ${String(provObj.active ?? "configured")}`,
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
      provider: (raw.provider ?? null) as DoctorResponse["provider"],
      data_dir: typeof raw.data_dir === "string" ? raw.data_dir : String(dataDirObj.path ?? ""),
      checks,
    };
  }

  async getMission(params: {
    minutes: number;
    projectId?: string;
    overrideBlocked?: boolean;
  }): Promise<MissionResponse> {
    const qs = new URLSearchParams({
      minutes: String(params.minutes),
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
      ...item,
      skill_id: String(item.skill_id ?? ""),
      title: typeof item.title === "string" ? item.title : undefined,
      status_label: (item.status_label ?? item.display_label ?? "unassessed") as SkillSummary["status_label"],
      reason: typeof item.reason === "string" ? item.reason : undefined,
    }));

    return {
      budget_minutes: Number(raw.budget_minutes ?? raw.available_minutes ?? params.minutes),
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

    return { skills, edges };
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

  async listProjects(): Promise<ProjectRecord[]> {
    const res = await this.request<{ projects?: ProjectRecord[] } | ProjectRecord[]>("/api/v1/projects");
    return Array.isArray(res) ? res : (res.projects ?? []);
  }

  createProject(payload: { path: string; alias?: string }): Promise<ProjectDetailResponse | ProjectRecord> {
    return this.request("/api/v1/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async refreshProject(projectId: string): Promise<ProjectDetailResponse> {
    const raw = asRecord(
      await this.request<RawRecord>(`/api/v1/projects/${encodeURIComponent(projectId)}/refresh`, {
        method: "POST",
        body: JSON.stringify({}),
      }),
    );
    return this.normalizeProjectDetail(raw);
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

  approveProjectSkill(
    projectId: string,
    projectSkillId: string,
    approved: boolean,
  ): Promise<Record<string, unknown>> {
    return this.request(
      `/api/v1/projects/${encodeURIComponent(projectId)}/skills/${encodeURIComponent(projectSkillId)}/approval`,
      {
        method: "POST",
        body: JSON.stringify({ approved }),
      },
    );
  }

  createDecision(
    projectId: string,
    payload: {
      question: string;
      chosen_option: string;
      alternatives: string[];
      learner_rationale: string;
      ticket_id?: string;
    },
  ): Promise<DecisionRecord> {
    return this.request<DecisionRecord>(`/api/v1/projects/${encodeURIComponent(projectId)}/decisions`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  exportHandoff(
    projectId: string,
    payload: {
      ticket_title: string;
      problem_statement: string;
      predictions: string[] | string;
      permitted_paths: string[];
      acceptance_criteria: string[];
      risks: string[];
    },
  ): Promise<{ markdown: string }> {
    const predictions = Array.isArray(payload.predictions)
      ? payload.predictions
      : payload.predictions
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean);
    return this.request<{ markdown: string }>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/handoff`,
      {
        method: "POST",
        body: JSON.stringify({
          ...payload,
          predictions,
        }),
      },
    );
  }

  importDiff(
    projectId: string,
    payload: { commit_ref: string; reported_test_output?: string },
  ): Promise<ImportDiffResponse> {
    return this.request<ImportDiffResponse>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/import-diff`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  }

  async createSession(payload: { budget_minutes: number; project_id?: string }): Promise<SessionRecord> {
    const raw = await this.request<SessionRecord | { session: SessionRecord }>("/api/v1/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return "session" in raw ? raw.session : raw;
  }

  advanceSessionStage(
    sessionId: string,
    payload: { stage: SessionStage; allow_skip?: boolean },
  ): Promise<SessionRecord> {
    return this.request<SessionRecord>(`/api/v1/sessions/${encodeURIComponent(sessionId)}/stage`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  createAttempt(payload: {
    exercise_version_id: string;
    mode: string;
    session_id?: string;
    assessment_kind?: string;
    docs_policy?: string;
  }): Promise<{ attempt: AttemptRecord; exercise?: ExerciseVersion } | AttemptRecord> {
    return this.request("/api/v1/attempts", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  saveDraft(attemptId: string, draftContent: string): Promise<AttemptRecord> {
    return this.request<AttemptRecord>(`/api/v1/attempts/${encodeURIComponent(attemptId)}/draft`, {
      method: "PUT",
      body: JSON.stringify({ draft_content: draftContent }),
    });
  }

  requestHint(
    attemptId: string,
    payload: { level: HintLevel; convert_to_assisted?: boolean },
  ): Promise<HintResponse> {
    return this.request<HintResponse>(`/api/v1/attempts/${encodeURIComponent(attemptId)}/hint`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  submitAttempt(
    attemptId: string,
    payload: {
      submission_content: string;
      self_attestation: SelfAttestation;
      idempotency_key: string;
    },
  ): Promise<SubmitAttemptResponse> {
    return this.request<SubmitAttemptResponse>(
      `/api/v1/attempts/${encodeURIComponent(attemptId)}/submit`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  }

  regradeAttempt(attemptId: string, reason?: string): Promise<SubmitAttemptResponse> {
    return this.request<SubmitAttemptResponse>(
      `/api/v1/attempts/${encodeURIComponent(attemptId)}/regrade`,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
      },
    );
  }

  cancelRun(runId: string): Promise<Record<string, unknown>> {
    return this.request(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, {
      method: "POST",
      body: JSON.stringify({}),
    });
  }

  askTutor(payload: {
    attempt_id?: string;
    skill_id?: string;
    question: string;
  }): Promise<TutorAskResponse> {
    return this.request<TutorAskResponse>("/api/v1/tutor/ask", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async getDueReviews(): Promise<{ due_reviews: ReviewItem[] }> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/reviews/due"));
    return {
      due_reviews: asArray<ReviewItem>(raw.due_reviews ?? raw.due),
    };
  }

  async getInterviewScenarios(): Promise<{ scenarios: InterviewScenario[] }> {
    const raw = asRecord(await this.request<RawRecord>("/api/v1/interviews/scenarios"));
    const scenarios = asArray<RawRecord>(raw.scenarios).map((s) => ({
      scenario_id: String(s.scenario_id ?? ""),
      category: String(s.category ?? s.kind ?? s.scenario_id ?? "interview"),
      title: String(s.title ?? s.scenario_id ?? ""),
      description: String(s.description ?? ""),
      skill_id: typeof s.skill_id === "string" ? s.skill_id : undefined,
      exercise_version_id: typeof s.exercise_version_id === "string" ? s.exercise_version_id : undefined,
      default_minutes: typeof s.default_minutes === "number"
        ? s.default_minutes
        : typeof s.expected_minutes === "number"
          ? s.expected_minutes
          : undefined,
    }));
    return { scenarios };
  }

  startInterview(payload: {
    scenario_id?: string;
    project_id?: string;
    duration_minutes: number;
    timed: boolean;
  }): Promise<InterviewStartResponse> {
    return this.request<InterviewStartResponse>("/api/v1/interviews/start", {
      method: "POST",
      body: JSON.stringify({
        project_id: payload.project_id || null,
        minutes: payload.duration_minutes,
        scenario_id: payload.scenario_id || null,
      }),
    });
  }

  getEvidence(): Promise<EvidenceResponse> {
    return this.request<EvidenceResponse>("/api/v1/evidence");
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

  runMlLab(): Promise<MLLabResult> {
    return this.request<MLLabResult>("/api/v1/ml-lab/run");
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
    const providersCfg = asRecord(cfg.providers ?? raw.providers);
    const runnerCfg = asRecord(cfg.runner ?? raw.runner);
    return {
      timezone: String(raw.timezone ?? learnerCfg.timezone ?? "America/Chicago"),
      locale: String(raw.locale ?? learnerCfg.locale ?? "en"),
      explanation_locale: (raw.explanation_locale ??
        learnerCfg.explanation_locale ??
        "en") as ForgeSettings["explanation_locale"],
      daily_minutes: Number(raw.daily_minutes ?? learnerCfg.daily_minutes ?? 60),
      providers: {
        active: typeof providersCfg.active === "string" ? providersCfg.active : null,
        consent_granted: Boolean(providersCfg.consent_granted),
      },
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
    return {
      timezone: String(learnerCfg.timezone ?? settings.timezone ?? "America/Chicago"),
      locale: String(learnerCfg.locale ?? settings.locale ?? "en"),
      explanation_locale: (learnerCfg.explanation_locale ??
        settings.explanation_locale ??
        "en") as ForgeSettings["explanation_locale"],
      daily_minutes: Number(learnerCfg.daily_minutes ?? settings.daily_minutes ?? 60),
    };
  }
}

export const forgeApi = new ForgeApiClient();

export function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}
