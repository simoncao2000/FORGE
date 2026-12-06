export type ThemePreference = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";
export type ExplanationLocale = "en" | "vi";

export type SectionId =
  | "overview"
  | "activity"
  | "skills"
  | "mastery"
  | "reviews"
  | "projects"
  | "evidence"
  | "settings";

export type MasteryLabel =
  | "unassessed"
  | "emerging"
  | "practicing"
  | "independently_demonstrated"
  | "review_due";

export type AssistanceMode = "tutor" | "practice" | "independent" | "build";
export type HintLevel = "H0" | "H1" | "H2" | "H3" | "H4";

export type SelfAttestation =
  | "independent"
  | "docs_only"
  | "ai_assisted"
  | "prefer_not_to_say"
  | "unknown";

export type VerificationKind =
  | "verified_execution"
  | "simulated_environment"
  | "real_library_execution"
  | "rubric_only"
  | "manual_unverified"
  | "model_judgment"
  | "learner_self_attestation";

export type SessionStage =
  | "diagnose"
  | "teach"
  | "predict"
  | "practice"
  | "feedback"
  | "transfer"
  | "schedule";

export interface HealthResponse {
  status: string;
  version: string;
  isolation_ready: boolean;
  runner_mode?: string;
}

export interface AgentStatusResponse {
  agent_client: string | null;
  last_activity_at: string | null;
  active: boolean;
}

export interface ForgeSettings {
  timezone: string;
  locale: string;
  explanation_locale: ExplanationLocale;
  daily_minutes: number;
  runner?: {
    mode?: string;
    network?: boolean;
  };
}

export interface BootstrapResponse {
  csrf_token: string;
  session_token: string;
  learner_initialized?: boolean;
}

export interface DoctorCheck {
  name: string;
  status: "pass" | "ok" | "warn" | "blocked" | "fail" | string;
  detail: string;
  remediation?: string;
}

export interface DoctorResponse {
  python: string;
  sqlite_fts5: boolean | string;
  isolation: Record<string, unknown> | string;
  data_dir: string;
  checks: DoctorCheck[];
}

export interface MissionTask {
  skill_id: string;
  exercise_version_id: string;
  expected_minutes: number;
  due: boolean;
  priority: number;
  top_factors: string[];
  title?: string;
  blocked?: boolean;
}

export interface ReviewItem {
  review_id?: string;
  skill_id: string;
  skill_title?: string;
  due_local_date: string;
  due_utc?: string;
  timezone?: string;
  interval_index?: number;
  state: string;
  due?: boolean;
  overdue_days?: number;
  recommended_exercise_version_id?: string | null;
}

export interface DueReviewsResponse {
  timezone: string;
  today_local: string;
  due: ReviewItem[];
  upcoming: ReviewItem[];
}

export interface MissionResponse {
  budget_minutes: number;
  tasks: MissionTask[];
  due_reviews: ReviewItem[];
  project_progress: {
    approved_skills: number;
    total_mapped: number;
    completed_tasks: number;
  };
  learning_progress: {
    demonstrated_skills: number;
    total_skills: number;
    practiced_skills: number;
  };
  recent_evidence: Array<{
    event_id?: string;
    skill_id?: string;
    title?: string;
    summary?: string;
    verification_kind?: VerificationKind;
    simulation_label?: string | null;
    occurred_at?: string;
  }>;
  skills_needing_practice: Array<{
    skill_id: string;
    title?: string;
    status_label?: MasteryLabel;
    reason?: string;
  }>;
}

export interface ActivityItem {
  event_id: string;
  sequence: number;
  type: string;
  skill: string | null;
  session: string | null;
  agent_client: string | null;
  evidence_source: VerificationKind | string | null;
  test_author?: string | null;
  timestamp: string;
  summary: string;
  payload: Record<string, unknown>;
}

export interface ActivityResponse {
  items: ActivityItem[];
  next_before: number | null;
  has_more: boolean;
}

export interface SessionSummary {
  id: string;
  session_id: string;
  project_id: string | null;
  project_alias: string | null;
  stage: SessionStage | string;
  state: string;
  budget_minutes: number;
  started_at: string;
  updated_at?: string | null;
  completed_at?: string | null;
  agent_client: string | null;
  context_summary: string;
  objectives_count: number;
  attempts_count: number;
}

export interface SessionsResponse {
  sessions: SessionSummary[];
  next_before: string | null;
  has_more: boolean;
}

export interface SkillLocation {
  path: string;
  line_start: number;
  line_end: number;
  symbol?: string;
}

export interface SkillSummary {
  skill_id: string;
  pack_id: string;
  title: string;
  description: string;
  track: string;
  difficulty?: number;
  origin?: string;
  author?: string | null;
  is_practical: boolean;
  status_label: MasteryLabel;
  p: number | null;
  calibrated_disclaimer: string;
  evidence_count: number;
  evidence_types: string[];
  next_review_date: string | null;
  prerequisite_ids: string[];
  prerequisite_gaps: string[];
  project_locations: SkillLocation[];
}

export interface SkillEdge {
  from_skill_id: string;
  to_skill_id: string;
}

export interface SkillsListResponse {
  skills: SkillSummary[];
  tracks: string[];
  edges: SkillEdge[];
  calibration_disclaimer?: string;
}

export interface ExerciseVersion {
  exercise_version_id: string;
  exercise_id: string;
  skill_id: string;
  kind: string;
  difficulty: number;
  expected_minutes: number;
  runner: string;
  verification_kind: VerificationKind;
  simulation_label?: string | null;
  prompt: string;
  prompt_vi?: string | null;
  author?: string | null;
  is_diagnostic?: boolean;
  is_transfer?: boolean;
  is_recall?: boolean;
}

export interface BktHistoryEntry {
  event_id?: string;
  occurred_at: string;
  p_before?: number | null;
  p_after?: number | null;
  explanation: string;
  event_type?: string;
  evidence_source?: VerificationKind | string | null;
}

export interface SkillDetailResponse {
  skill: SkillSummary;
  status_label: MasteryLabel;
  p: number | null;
  calibrated_disclaimer: string;
  evidence_count: number;
  evidence_types: string[];
  next_review_date: string | null;
  prerequisite_gaps: string[];
  project_locations: SkillLocation[];
  history: BktHistoryEntry[];
  exercises: ExerciseVersion[];
}

export interface ProjectRecord {
  project_id: string;
  root_alias: string;
  root_path: string;
  latest_snapshot_id?: string | null;
  created_at: string;
}

export interface SnapshotRecord {
  snapshot_id: string;
  project_id: string;
  root_alias: string;
  commit_sha?: string | null;
  dirty_hash: string;
  file_count: number;
  excluded_count: number;
  created_at: string;
}

export interface ProjectSkillRecord {
  project_skill_id: string;
  snapshot_id: string;
  skill_id: string;
  source_spans: SkillLocation[];
  relevance: number;
  hypothesis: string;
  approval_status: "proposed" | "approved" | "rejected" | string;
}

export interface DecisionRecord {
  decision_id: string;
  project_id: string;
  snapshot_id: string;
  ticket_id?: string | null;
  question: string;
  chosen_option: string;
  alternatives: string[];
  learner_rationale: string;
  verification_links?: string[];
  created_at: string;
}

export interface ProjectSourceRecord {
  source_id: string;
  origin: string;
  source_kind: string;
  title: string;
  version_or_commit: string;
  span?: string;
  content_hash: string;
  retrieval_status: string;
}

export interface ProjectDetailResponse {
  project: ProjectRecord;
  snapshot: SnapshotRecord | null;
  project_skills: ProjectSkillRecord[];
  decisions: DecisionRecord[];
  sources: ProjectSourceRecord[];
}

export interface AttemptRecord {
  attempt_id: string;
  session_id?: string | null;
  exercise_version_id: string;
  skill_id: string;
  mode: AssistanceMode;
  is_assisted: boolean;
  highest_hint_level: HintLevel;
  solution_revealed: boolean;
  state: string;
  self_attestation: SelfAttestation;
  docs_policy: string;
  assessment_kind: string;
  created_at: string;
  updated_at?: string;
  submitted_at?: string | null;
}

export interface RunRecord {
  run_id: string;
  attempt_id: string;
  runner_identity: string;
  verification_kind: VerificationKind;
  simulation_label?: string | null;
  test_author?: string | null;
  outcome: string;
  exit_reason: string;
  passed_tests: number;
  total_tests: number;
  stdout_excerpt: string;
  stderr_excerpt: string;
  elapsed_ms: number;
  created_at: string;
}

export interface RubricItemResult {
  criterion_id: string;
  passed: boolean;
  mandatory: boolean;
  rationale: string;
  citations?: Array<{ source_kind: string; ref: string }>;
}

export interface GradeRecord {
  grade_id: string;
  attempt_id: string;
  rubric_version: string;
  evidence: RubricItemResult[];
  result: string;
  correct: boolean | null;
  uncertainty: string;
  disagreement_flag: boolean;
  provisional: boolean;
  feedback: string;
  model_opinion?: string | null;
  observed_facts: string[];
  evidence_source?: VerificationKind;
  supersedes_grade_id?: string | null;
  created_at: string;
}

export interface MetricRate {
  rate: number | null;
  numerator: number;
  sample_size: number;
}

export interface EvidenceEvaluation {
  total_attempts: number;
  graded_attempts: number;
  baseline_diagnostic: MetricRate;
  followup_diagnostic: MetricRate;
  independent_pass_rate: MetricRate;
  hint_dependence: MetricRate;
  delayed_recall: MetricRate;
  novel_transfer_pass_rate: MetricRate;
  median_time_to_correct_debug_seconds: number | null;
  missing_observations: string[];
  limitations: string;
}

export interface EvidenceResponse {
  events: Array<{
    event_id: string;
    event_type: string;
    occurred_at: string;
    payload: Record<string, unknown>;
  }>;
  attempts: AttemptRecord[];
  runs: RunRecord[];
  grades: GradeRecord[];
  decisions: DecisionRecord[];
  masteries: Array<Record<string, unknown>>;
  reviews: ReviewItem[];
  evaluation: EvidenceEvaluation;
}

export interface PortfolioClaim {
  claim_id: string;
  category: string;
  skill_id?: string | null;
  statement: string;
  evidence_ids: string[];
  simulation_label?: string | null;
  verified: boolean;
}

export interface PortfolioExportResponse {
  markdown: string;
  json_data: Record<string, unknown>;
  claims: PortfolioClaim[];
  redaction_count: number;
}
