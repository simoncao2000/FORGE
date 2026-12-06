export type ThemeMode = "dark" | "light";
export type ExplanationLocale = "en" | "vi";
export type SurfaceId = "mission" | "skills" | "project" | "interview" | "evidence";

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
  offline_mode: boolean;
  provider_active: string | null;
  isolation_ready: boolean;
}

export interface LearnerProfile {
  learner_id: string;
  locale: string;
  explanation_locale: ExplanationLocale;
  timezone: string;
  goals: string[];
}

export interface ForgeSettings {
  timezone: string;
  locale: string;
  explanation_locale: ExplanationLocale;
  daily_minutes: number;
  providers?: {
    active?: string | null;
    consent_granted?: boolean;
  };
  runner?: {
    mode?: string;
    network?: boolean;
  };
  [key: string]: unknown;
}

export interface BootstrapResponse {
  csrf_token: string;
  session_token: string;
  learner: LearnerProfile;
  config: ForgeSettings;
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
  provider: Record<string, unknown> | string | null;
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
  due_local_date: string;
  due_utc?: string;
  timezone?: string;
  interval_index?: number;
  state: string;
  overdue_days?: number;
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
    [key: string]: unknown;
  }>;
  skills_needing_practice: Array<{
    skill_id: string;
    title?: string;
    status_label?: MasteryLabel;
    reason?: string;
    [key: string]: unknown;
  }>;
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
  edges: SkillEdge[];
}

export interface ExerciseVersion {
  exercise_version_id: string;
  exercise_id: string;
  skill_id: string;
  skill_version?: number;
  version?: number;
  kind: string;
  difficulty: number;
  expected_minutes: number;
  runner: string;
  verification_kind: VerificationKind;
  simulation_label?: string | null;
  prompt: string;
  prompt_vi?: string | null;
  starter_code?: string | null;
  hints?: Record<string, string>;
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

export interface DiffHunk {
  path: string;
  header: string;
  added_lines: number;
  removed_lines: number;
  excerpt: string;
}

export interface GuidedReviewPrompt {
  prompt_id: string;
  path: string;
  question: string;
  focus: string;
  hunk_header?: string | null;
}

export interface ImportDiffResponse {
  commit_sha: string;
  reported_evidence: {
    label: string;
    independently_verified: boolean;
    raw_output?: string | null;
  };
  guided_review_prompts: GuidedReviewPrompt[];
  transfer_exercise: ExerciseVersion;
  hunks: DiffHunk[];
}

export interface SessionRecord {
  session_id: string;
  project_id?: string | null;
  budget_minutes: number;
  stage: SessionStage;
  state: string;
  agent_client?: string | null;
  context_summary?: string;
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
  draft_content: string;
  submission_content?: string | null;
  self_attestation: SelfAttestation;
  docs_policy: string;
  assessment_kind: string;
}

export interface RunRecord {
  run_id: string;
  attempt_id: string;
  runner_identity: string;
  verification_kind: VerificationKind;
  simulation_label?: string | null;
  outcome: string;
  exit_reason: string;
  passed_tests: number;
  total_tests: number;
  stdout_excerpt: string;
  stderr_excerpt: string;
  elapsed_ms: number;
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
}

export interface SubmitAttemptResponse {
  attempt: AttemptRecord;
  run?: RunRecord | null;
  grade?: GradeRecord | null;
  mastery?: {
    skill_id: string;
    policy_state: MasteryLabel;
    p: number;
    last_explanation?: string;
  } | null;
}

export interface HintResponse {
  attempt: AttemptRecord;
  hint_level: HintLevel;
  hint_text: string;
  conversion_required?: boolean;
}

export interface TutorAskResponse {
  action_kind: string;
  message: string;
  observed_facts: string[];
  model_opinion?: string | null;
  citations: Array<{ source_kind: string; ref: string; span_start?: number | null; span_end?: number | null }>;
  offline: boolean;
  blocked: boolean;
}

export interface InterviewScenario {
  scenario_id: string;
  category: string;
  title: string;
  description: string;
  skill_id?: string;
  exercise_version_id?: string;
  default_minutes?: number;
}

export interface InterviewStartResponse {
  session?: SessionRecord;
  attempt: AttemptRecord;
  exercise: ExerciseVersion;
  scenario?: InterviewScenario;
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

export interface MLLabResult {
  synthetic: boolean;
  disclaimer: string;
  bkt_trace: Array<{
    step: number;
    label: string;
    assessment_kind: string;
    p_before: number;
    correct: boolean;
    manual_posterior: number;
    manual_updated_p: number;
    code_posterior: number;
    code_updated_p: number;
    matches_code: boolean;
    explanation: string;
  }>;
  models: Record<
    string,
    {
      model_name: string;
      accuracy: number;
      log_loss: number;
      brier_score: number;
      confusion_matrix: number[][];
      positive_predictions: number;
      mean_predicted_prob: number;
    }
  >;
  train_count: number;
  test_count: number;
  why_they_differ: string[];
}
