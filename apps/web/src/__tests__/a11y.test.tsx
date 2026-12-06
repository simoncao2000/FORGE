import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { computeDagLayout } from "../utils/dagLayout";

function createMockApi() {
  const mutatingHeaders: Array<{ url: string; csrf: string | null; session: string | null }> = [];
  let deletedCalledWith: Record<string, unknown> | null = null;
  let exportCalled = false;
  let approvalPayload: Record<string, unknown> | null = null;
  let decisionPayload: Record<string, unknown> | null = null;
  let handoffPayload: Record<string, unknown> | null = null;
  let importDiffPayload: Record<string, unknown> | null = null;
  const missionUrls: string[] = [];
  let lastAttemptMode = "independent";
  let lastAttemptAssisted = false;

  const sampleExercise = {
    exercise_version_id: "exv-pdfium-cache-v1",
    exercise_id: "ex-pdfium-cache",
    skill_id: "pdfium.cache.invalidation",
    kind: "debugging",
    difficulty: 2,
    expected_minutes: 15,
    runner: "python",
    verification_kind: "simulated_environment",
    simulation_label: "local-handle-sim",
    prompt: "Diagnose retained handle bug in `render_page()` without leaking bitmaps.",
    prompt_vi: "Chẩn đoán lỗi giữ handle trong `render_page()` mà không làm rò rỉ bitmap.",
    starter_code: "def render_page(doc, page_idx):\n    return None\n",
    is_diagnostic: false,
    is_transfer: false,
    is_recall: false,
  };

  const sampleRealExercise = {
    exercise_version_id: "exv-fund-http-v1",
    exercise_id: "ex-fund-http",
    skill_id: "fundamentals.http.basics",
    kind: "diagnostic",
    difficulty: 1,
    expected_minutes: 10,
    runner: "manual",
    verification_kind: "verified_execution",
    simulation_label: null,
    prompt: "Explain why POST /api/items returns 400 vs 503.",
    prompt_vi: "Giải thích vì sao POST /api/items trả về 400 so với 503.",
    starter_code: "",
    is_diagnostic: true,
  };

  const skillsPayload = {
    skills: [
      {
        skill_id: "fundamentals.http.basics",
        pack_id: "pack.fundamentals",
        title: "HTTP Methods and Idempotency",
        description: "Distinguish 4xx vs 5xx status semantics.",
        track: "fundamentals",
        is_practical: true,
        status_label: "independently_demonstrated",
        p: 0.91,
        calibrated_disclaimer: "Product policy heuristic, not a calibrated real-world probability.",
        evidence_count: 2,
        evidence_types: ["verified_execution", "delayed_review"],
        next_review_date: "2026-12-12",
        prerequisite_ids: [],
        prerequisite_gaps: [],
        project_locations: [{ path: "src/api/items.ts", line_start: 10, line_end: 25, symbol: "postItem" }],
      },
      {
        skill_id: "pdfium.cache.invalidation",
        pack_id: "pack.pdfium_systems",
        title: "Render Cache Keys and Invalidation",
        description: "Key render caches cleanly and release native handles.",
        track: "systems",
        is_practical: true,
        status_label: "practicing",
        p: 0.648,
        calibrated_disclaimer: "Product policy heuristic, not a calibrated real-world probability.",
        evidence_count: 1,
        evidence_types: ["simulated_environment"],
        next_review_date: "2026-12-06",
        prerequisite_ids: ["fundamentals.http.basics"],
        prerequisite_gaps: [],
        project_locations: [{ path: "src/pdf/cache.ts", line_start: 14, line_end: 42, symbol: "renderPage" }],
      },
      {
        skill_id: "backend.rls.owner_policy",
        pack_id: "pack.backend_supabase",
        title: "Row-Level Security Owner Policy",
        description: "Enforce row isolation across non-owner sessions.",
        track: "backend",
        is_practical: true,
        status_label: "unassessed",
        p: null,
        calibrated_disclaimer: "Product policy heuristic, not a calibrated real-world probability.",
        evidence_count: 0,
        evidence_types: [],
        next_review_date: null,
        prerequisite_ids: ["fundamentals.http.basics"],
        prerequisite_gaps: ["fundamentals.http.basics"],
        project_locations: [],
      },
    ],
    edges: [
      { from_skill_id: "fundamentals.http.basics", to_skill_id: "pdfium.cache.invalidation" },
      { from_skill_id: "fundamentals.http.basics", to_skill_id: "backend.rls.owner_policy" },
    ],
  };

  const jsonResponse = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init?.method || "GET").toUpperCase();
    const headers = new Headers(init?.headers);

    if (method !== "GET") {
      mutatingHeaders.push({
        url,
        csrf: headers.get("X-Forge-CSRF"),
        session: headers.get("X-Forge-Session"),
      });
    }

    if (url.endsWith("/api/v1/health")) {
      return jsonResponse({
        status: "ok",
        version: "1.0.0",
        isolation_ready: true,
      });
    }

    if (url.endsWith("/api/v1/session/bootstrap")) {
      return jsonResponse({
        csrf_token: "csrf-test-token",
        session_token: "sess-test-token",
        learner: {
          learner_id: "learner-local",
          locale: "en",
          explanation_locale: "en",
          timezone: "America/Chicago",
          goals: ["backend", "systems"],
        },
        config: {
          timezone: "America/Chicago",
          locale: "en",
          explanation_locale: "en",
          daily_minutes: 60,
        },
      });
    }

    if (url.startsWith("/api/v1/mission")) {
      missionUrls.push(url);
      return jsonResponse({
        budget_minutes: 60,
        tasks: [
          {
            skill_id: "pdfium.cache.invalidation",
            exercise_version_id: "exv-pdfium-cache-v1",
            expected_minutes: 15,
            due: true,
            priority: 4.7,
            top_factors: ["Due review (+3)", "Project relevance (+2)"],
            title: "Render Cache Keys and Invalidation",
          },
        ],
        due_reviews: [
          {
            review_id: "rev-1",
            skill_id: "pdfium.cache.invalidation",
            due_local_date: "2026-12-05",
            timezone: "America/Chicago",
            state: "due",
          },
        ],
        project_progress: { approved_skills: 1, total_mapped: 2, completed_tasks: 1 },
        learning_progress: { demonstrated_skills: 1, total_skills: 3, practiced_skills: 2 },
        recent_evidence: [
          {
            event_id: "ev-1",
            skill_id: "fundamentals.http.basics",
            title: "HTTP Idempotency Lab",
            summary: "2/2 tests passed",
            verification_kind: "verified_execution",
            occurred_at: "2026-12-05T00:00:00Z",
          },
        ],
        skills_needing_practice: [
          {
            skill_id: "backend.rls.owner_policy",
            title: "Row-Level Security Owner Policy",
            status_label: "unassessed",
            reason: "No independent attempts recorded",
          },
        ],
      });
    }

    if (url.startsWith("/api/v1/skills/")) {
      const skillId = decodeURIComponent(url.split("/api/v1/skills/")[1]);
      const summary = skillsPayload.skills.find((s) => s.skill_id === skillId) || skillsPayload.skills[0];
      const exercises =
        skillId === "pdfium.cache.invalidation" ? [sampleExercise] : [sampleRealExercise];
      return jsonResponse({
        skill: summary,
        status_label: summary.status_label,
        p: summary.p,
        calibrated_disclaimer: summary.calibrated_disclaimer,
        evidence_count: summary.evidence_count,
        evidence_types: summary.evidence_types,
        next_review_date: summary.next_review_date,
        prerequisite_gaps: summary.prerequisite_gaps,
        project_locations: summary.project_locations,
        history: [
          {
            event_id: "evt-hist-1",
            occurred_at: "2026-12-04T18:00:00Z",
            p_before: 0.25,
            p_after: 0.648,
            explanation: "Practice pass updated BKT p from 0.250 to 0.648.",
          },
        ],
        exercises,
      });
    }

    if (url.startsWith("/api/v1/skills")) {
      return jsonResponse(skillsPayload);
    }

    if (url === "/api/v1/projects" && method === "GET") {
      return jsonResponse({
        projects: [
          {
            project_id: "proj-pdf",
            root_alias: "pdf-editor",
            root_path: "/tmp/pdf-editor",
            latest_snapshot_id: "snap-1",
            created_at: "2026-12-05T00:00:00Z",
          },
        ],
      });
    }

    if (url === "/api/v1/projects/proj-pdf" && method === "GET") {
      return jsonResponse({
        project: {
          project_id: "proj-pdf",
          root_alias: "pdf-editor",
          root_path: "/tmp/pdf-editor",
          latest_snapshot_id: "snap-1",
          created_at: "2026-12-05T00:00:00Z",
        },
        snapshot: {
          snapshot_id: "snap-1",
          project_id: "proj-pdf",
          root_alias: "pdf-editor",
          commit_sha: "abc1234",
          dirty_hash: "0000",
          file_count: 12,
          excluded_count: 3,
          created_at: "2026-12-05T00:00:00Z",
        },
        project_skills: [
          {
            project_skill_id: "ps-1",
            snapshot_id: "snap-1",
            skill_id: "pdfium.cache.invalidation",
            source_spans: [{ path: "src/pdf/cache.ts", line_start: 14, line_end: 42 }],
            relevance: 0.9,
            hypothesis: "Hypothesis (unconfirmed): page cache lacks revision key.",
            approval_status: "proposed",
          },
        ],
        decisions: [],
        sources: [
          {
            source_id: "src-1",
            origin: "src/pdf/cache.ts",
            source_kind: "repo_snapshot",
            title: "cache.ts",
            version_or_commit: "abc1234",
            content_hash: "deadbeef12345678",
            retrieval_status: "cached",
          },
        ],
      });
    }

    if (url === "/api/v1/attempts" && method === "POST") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      lastAttemptMode = parsed.mode || "independent";
      lastAttemptAssisted = lastAttemptMode === "tutor";
      return jsonResponse({
        attempt: {
          attempt_id: "att-1",
          exercise_version_id: parsed.exercise_version_id,
          skill_id: "pdfium.cache.invalidation",
          mode: lastAttemptMode,
          is_assisted: lastAttemptAssisted,
          highest_hint_level: "H0",
          solution_revealed: false,
          state: "active",
          draft_content: sampleExercise.starter_code,
          self_attestation: "unknown",
          docs_policy: parsed.docs_policy || "none",
          assessment_kind: parsed.assessment_kind || "practice",
        },
      });
    }

    if (url === "/api/v1/attempts/att-1/hint" && method === "POST") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      lastAttemptAssisted = true;
      return jsonResponse({
        attempt: {
          attempt_id: "att-1",
          exercise_version_id: "exv-pdfium-cache-v1",
          skill_id: "pdfium.cache.invalidation",
          mode: lastAttemptMode,
          is_assisted: true,
          highest_hint_level: parsed.level,
          solution_revealed: false,
          state: "active",
          draft_content: sampleExercise.starter_code,
          self_attestation: "unknown",
          docs_policy: "none",
          assessment_kind: "practice",
        },
        hint_level: parsed.level,
        hint_text: "Destroy transient bitmap handles in a finally block.",
      });
    }

    if (url === "/api/v1/attempts/att-1/submit" && method === "POST") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({
        attempt: {
          attempt_id: "att-1",
          exercise_version_id: "exv-pdfium-cache-v1",
          skill_id: "pdfium.cache.invalidation",
          mode: lastAttemptMode,
          is_assisted: lastAttemptAssisted,
          highest_hint_level: lastAttemptAssisted ? "H1" : "H0",
          solution_revealed: false,
          state: "graded",
          draft_content: parsed.submission_content,
          submission_content: parsed.submission_content,
          self_attestation: parsed.self_attestation,
          docs_policy: "none",
          assessment_kind: "practice",
        },
        run: {
          run_id: "run-1",
          attempt_id: "att-1",
          runner_identity: "local-handle-sim",
          verification_kind: "simulated_environment",
          simulation_label: "local-handle-sim",
          outcome: "passed",
          exit_reason: "All 2 simulated handle tests passed",
          passed_tests: 2,
          total_tests: 2,
          stdout_excerpt: "2 passed",
          stderr_excerpt: "",
          elapsed_ms: 42,
        },
        grade: {
          grade_id: "grd-1",
          attempt_id: "att-1",
          rubric_version: "1",
          evidence: [
            {
              criterion_id: "close-before-doc",
              passed: true,
              mandatory: true,
              rationale: "Child bitmap released before document close.",
            },
          ],
          result: "pass",
          correct: true,
          uncertainty: "low",
          disagreement_flag: false,
          provisional: false,
          feedback: "Good deterministic handle cleanup.",
          model_opinion: "Consider adding cache eviction cap for large PDFs.",
          observed_facts: ["2/2 simulator assertions passed in 42ms"],
        },
        mastery: {
          skill_id: "pdfium.cache.invalidation",
          policy_state: "practicing",
          p: 0.648,
          last_explanation: "Assisted attempt recorded; independent BKT unchanged.",
        },
      });
    }

    if (url === "/api/v1/interviews/scenarios") {
      return jsonResponse({
        scenarios: [
          {
            scenario_id: "iv-arch",
            category: "architecture_walkthrough",
            title: "PDFium Handle & Cache Architecture",
            description: "Walk through ownership boundaries.",
            skill_id: "interview.architecture.explanation",
            default_minutes: 20,
          },
        ],
      });
    }

    if (url === "/api/v1/interviews/start" && method === "POST") {
      return jsonResponse({
        attempt: {
          attempt_id: "att-iv-1",
          exercise_version_id: "exv-iv-arch-v1",
          skill_id: "interview.architecture.explanation",
          mode: "independent",
          is_assisted: false,
          highest_hint_level: "H0",
          solution_revealed: false,
          state: "active",
          draft_content: "",
          self_attestation: "unknown",
          docs_policy: "none",
          assessment_kind: "interview",
        },
        exercise: {
          exercise_version_id: "exv-iv-arch-v1",
          exercise_id: "ex-iv-arch",
          skill_id: "interview.architecture.explanation",
          kind: "short_explanation",
          difficulty: 2,
          expected_minutes: 20,
          runner: "manual",
          verification_kind: "rubric_only",
          prompt: "Explain trust boundaries and handle lifecycle without AI.",
        },
      });
    }

    if (url === "/api/v1/attempts/att-iv-1/submit" && method === "POST") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({
        attempt: {
          attempt_id: "att-iv-1",
          exercise_version_id: "exv-iv-arch-v1",
          skill_id: "interview.architecture.explanation",
          mode: "independent",
          is_assisted: false,
          highest_hint_level: "H0",
          solution_revealed: false,
          state: "graded",
          draft_content: parsed.submission_content,
          submission_content: parsed.submission_content,
          self_attestation: parsed.self_attestation,
          docs_policy: "none",
          assessment_kind: "interview",
        },
        run: null,
        grade: {
          grade_id: "grd-iv-1",
          attempt_id: "att-iv-1",
          rubric_version: "1",
          evidence: [
            {
              criterion_id: "trust-boundaries",
              passed: true,
              mandatory: true,
              rationale: "Named runner isolation and untrusted input framing.",
            },
          ],
          result: "pass",
          correct: true,
          uncertainty: "low",
          disagreement_flag: false,
          provisional: false,
          feedback: "Clear boundary explanation.",
          observed_facts: [],
        },
      });
    }

    if (url === "/api/v1/evidence") {
      return jsonResponse({
        events: [
          {
            event_id: "evt-1",
            event_type: "AttemptSubmitted",
            occurred_at: "2026-12-05T01:00:00Z",
            payload: { attempt_id: "att-1" },
          },
        ],
        attempts: [],
        runs: [
          {
            run_id: "run-1",
            attempt_id: "att-1",
            runner_identity: "local-handle-sim",
            verification_kind: "simulated_environment",
            simulation_label: "local-handle-sim",
            outcome: "passed",
            exit_reason: "2/2 passed",
            passed_tests: 2,
            total_tests: 2,
            stdout_excerpt: "",
            stderr_excerpt: "",
            elapsed_ms: 42,
          },
        ],
        grades: [],
        decisions: [],
        evaluation: {
          total_attempts: 2,
          graded_attempts: 2,
          baseline_diagnostic: { rate: 0.5, numerator: 1, sample_size: 2 },
          followup_diagnostic: { rate: null, numerator: 0, sample_size: 0 },
          independent_pass_rate: { rate: 1.0, numerator: 1, sample_size: 1 },
          hint_dependence: { rate: 0.5, numerator: 1, sample_size: 2 },
          delayed_recall: { rate: null, numerator: 0, sample_size: 0 },
          novel_transfer_pass_rate: { rate: null, numerator: 0, sample_size: 0 },
          median_time_to_correct_debug_seconds: 120,
          missing_observations: ["followup_diagnostic", "delayed_recall"],
          limitations: "Descriptive single-learner metrics only; no causal learning gains are claimed.",
        },
      });
    }

    if (url === "/api/v1/ml-lab/run") {
      return jsonResponse({
        synthetic: true,
        disclaimer: "Bundled toy dataset labeled synthetic=true for instructional inspection only.",
        train_count: 28,
        test_count: 12,
        bkt_trace: [
          {
            step: 1,
            label: "Practice pass from p0=0.25 (A09)",
            assessment_kind: "practice",
            p_before: 0.25,
            correct: true,
            manual_posterior: 0.6,
            manual_updated_p: 0.648,
            code_posterior: 0.6,
            code_updated_p: 0.648,
            matches_code: true,
            explanation: "Correct practice updated p from 0.250 to 0.648.",
          },
        ],
        models: {
          constant_rate: {
            model_name: "constant_rate",
            accuracy: 0.667,
            log_loss: 0.6512,
            brier_score: 0.221,
            confusion_matrix: [
              [2, 2],
              [2, 6],
            ],
            positive_predictions: 8,
            mean_predicted_prob: 0.64,
          },
          bkt_baseline: {
            model_name: "bkt_baseline",
            accuracy: 0.833,
            log_loss: 0.441,
            brier_score: 0.145,
            confusion_matrix: [
              [3, 1],
              [1, 7],
            ],
            positive_predictions: 8,
            mean_predicted_prob: 0.69,
          },
          logistic_regression: {
            model_name: "logistic_regression",
            accuracy: 0.833,
            log_loss: 0.412,
            brier_score: 0.132,
            confusion_matrix: [
              [3, 1],
              [1, 7],
            ],
            positive_predictions: 8,
            mean_predicted_prob: 0.71,
          },
        },
        why_they_differ: [
          "Latent BKT p estimates hidden skill state whereas P(correct) incorporates slip S and guess G.",
        ],
      });
    }

    if (url === "/api/v1/evidence/export" && method === "POST") {
      exportCalled = true;
      return jsonResponse({
        markdown: "# FORGE Evidence Portfolio\n- [clm-1] Verified HTTP Idempotency Lab [evidence: run-0]",
        json_data: { claims: ["clm-1"], redaction_count: 1 },
        claims: [
          {
            claim_id: "clm-1",
            category: "verified_execution",
            skill_id: "fundamentals.http.basics",
            statement: "Passed HTTP idempotency tests independently.",
            evidence_ids: ["run-0", "grd-0"],
            simulation_label: null,
            verified: true,
          },
        ],
        redaction_count: 1,
      });
    }

    if (url === "/api/v1/doctor") {
      return jsonResponse({
        python: "3.13.0",
        sqlite_fts5: true,
        isolation: { available: true },
        data_dir: "/tmp/forge-data",
        checks: [
          { name: "docker_isolation", status: "pass", detail: "Docker --network=none verified" },
        ],
      });
    }

    if (url === "/api/v1/settings" && method === "GET") {
      return jsonResponse({
        timezone: "America/Chicago",
        locale: "en",
        explanation_locale: "en",
        daily_minutes: 60,
      });
    }

    if (url === "/api/v1/settings" && method === "PUT") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({
        timezone: parsed.timezone || "America/Chicago",
        locale: "en",
        explanation_locale: parsed.explanation_locale || "en",
        daily_minutes: parsed.daily_minutes || 60,
      });
    }

    if (url.endsWith("/approval") && method === "POST") {
      approvalPayload = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({ ok: true });
    }

    if (url.endsWith("/decisions") && method === "POST") {
      decisionPayload = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({
        decision_id: "dec-1",
        project_id: "proj-pdf",
        snapshot_id: "snap-1",
        ...decisionPayload,
        created_at: "2026-12-05T02:00:00Z",
      });
    }

    if (url.endsWith("/handoff") && method === "POST") {
      handoffPayload = JSON.parse(String(init?.body || "{}"));
      const preds = Array.isArray(handoffPayload?.predictions)
        ? (handoffPayload.predictions as string[]).join("\n")
        : String(handoffPayload?.predictions || "");
      return jsonResponse({
        markdown: `# Handoff: ${String(handoffPayload?.ticket_title || "")}\n\n## Predictions\n${preds}`,
      });
    }

    if (url.endsWith("/import-diff") && method === "POST") {
      importDiffPayload = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({
        commit_sha: "def5678",
        reported_evidence: {
          label: "Reported by external agent — not independently verified",
          independently_verified: false,
          raw_output: String(importDiffPayload?.reported_test_output || ""),
        },
        guided_review_prompts: [
          {
            prompt_id: "gp-1",
            path: "src/pdf/cache.ts",
            question: "Does cache eviction release native bitmap buffers before eviction?",
            focus: "resource-cleanup",
          },
        ],
        transfer_exercise: {
          ...sampleExercise,
          exercise_version_id: "exv-transfer-cache-v1",
          kind: "transfer",
          is_transfer: true,
          prompt: "Write an independent transfer fix for stale zoom invalidation.",
        },
        hunks: [
          {
            path: "src/pdf/cache.ts",
            header: "@@ -10,2 +10,3 @@",
            added_lines: 2,
            removed_lines: 1,
            excerpt: "+  key = f'{doc_id}:{page}:{rev}'",
          },
        ],
      });
    }

    if (url === "/api/v1/data/delete" && method === "POST") {
      deletedCalledWith = JSON.parse(String(init?.body || "{}"));
      return jsonResponse({ deleted: true });
    }

    return jsonResponse({});
  });

  return {
    fetchMock,
    getMutatingHeaders: () => mutatingHeaders,
    wasExportCalled: () => exportCalled,
    getDeletedPayload: () => deletedCalledWith,
    getMissionUrls: () => missionUrls,
    getProjectWorkflowPayloads: () => ({
      approvalPayload,
      decisionPayload,
      handoffPayload,
      importDiffPayload,
    }),
  };
}

describe("FORGE UI Accessibility & Workflow Conformance (A32)", () => {
  let mockContext: ReturnType<typeof createMockApi>;

  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.setAttribute("data-theme", "dark");
    mockContext = createMockApi();
    vi.stubGlobal("fetch", mockContext.fetchMock);
    vi.stubGlobal("URL", {
      ...URL,
      createObjectURL: vi.fn(() => "blob:mock-url"),
      revokeObjectURL: vi.fn(),
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("navigates all 5 surfaces via keyboard only (Tab/Enter) with accessible labels and non-color-only badges", async () => {
    const user = userEvent.setup();
    render(<App />);

    // Companion dashboard banner & isolation status present with non-color-only symbols + text
    expect(await screen.findByText("Companion Dashboard")).toBeInTheDocument();
    expect(screen.getByText("Isolation Ready (--network=none)")).toBeInTheDocument();

    // Separate Project Completion vs Learning Mastery progressbars
    const progressBars = screen.getAllByRole("progressbar");
    expect(progressBars).toHaveLength(2);
    expect(screen.getByRole("progressbar", { name: /Project Completion/i })).toHaveAttribute("aria-valuenow", "1");
    expect(screen.getByRole("progressbar", { name: /Learning Mastery/i })).toHaveAttribute("aria-valuenow", "1");

    // Sequential Tab traversal reaches skip link -> theme -> locale -> system -> Mission Home -> Skill Atlas
    await user.tab(); // skip link
    await user.tab(); // theme
    await user.tab(); // locale
    await user.tab(); // system & settings
    await user.tab(); // Mission Home
    await user.tab(); // Skill Atlas
    const nav = screen.getByRole("navigation", { name: "Primary surfaces" });
    const skillsTab = within(nav).getByRole("button", { name: "Skill Atlas" });
    expect(skillsTab).toHaveFocus();
    await user.keyboard("{Enter}");

    expect(await screen.findByRole("heading", { name: /Skill Atlas & Prerequisite Graph/i })).toBeInTheDocument();
    expect(screen.getAllByText("Independently Demonstrated").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Practicing").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Unassessed").length).toBeGreaterThanOrEqual(1);

    // Keyboard select SVG DAG node via Tab/focus + Enter
    const dagNode = await screen.findByRole("button", {
      name: /Render Cache Keys and Invalidation \(pdfium\.cache\.invalidation\) — Practicing/i,
    });
    dagNode.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Practice pass updated BKT p from 0.250 to 0.648.")).toBeInTheDocument();

    // Toggle raw BKT estimate p + verify disclaimer appears
    const rawToggle = screen.getByLabelText(/Show raw BKT estimate/i);
    await user.click(rawToggle);
    expect(screen.getByText(/Raw BKT p = 0\.6480/i)).toBeInTheDocument();
    expect(screen.getByText(/not a calibrated real-world probability/i)).toBeInTheDocument();

    // Navigate to Project Lab, Interview Arena, Evidence Journal via keyboard Enter
    const projectTab = within(nav).getByRole("button", { name: "Project Lab" });
    projectTab.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: /Project Laboratory/i })).toBeInTheDocument();

    const interviewTab = within(nav).getByRole("button", { name: "Interview Arena" });
    interviewTab.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: /Independent Interview Arena/i })).toBeInTheDocument();
    expect(screen.getByText(/Hints Disabled \(Independent Mode\)/i)).toBeInTheDocument();

    const evidenceTab = within(nav).getByRole("button", { name: "Evidence Journal" });
    evidenceTab.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: /Evidence Journal, ML Lab & Portfolio Export/i })).toBeInTheDocument();

    // Verify every visible form control has an accessible label
    const controls = document.querySelectorAll("input, select, textarea");
    for (const el of controls) {
      const hasAccessibleLabel =
        el.hasAttribute("aria-label") ||
        el.hasAttribute("aria-labelledby") ||
        (el.id && document.querySelector(`label[for="${el.id}"]`) !== null) ||
        el.closest("label") !== null;
      expect(hasAccessibleLabel).toBe(true);
    }
  });

  it("completes a full lesson/attempt flow with A07 hint conversion, observed vs opinion feedback, theme/VI toggle, and cited portfolio export", async () => {
    const user = userEvent.setup();
    render(<App />);

    // Launch recommended task from Mission Home
    const startTaskBtn = await screen.findByRole("button", { name: /Start Lesson \/ Practice/i });
    startTaskBtn.focus();
    await user.keyboard("{Enter}");

    // Verify simulated environment badge (A24)
    expect(await screen.findByText("Simulated (local-handle-sim)")).toBeInTheDocument();

    // Switch theme to Light and verify persistence
    const themeBtn = screen.getByRole("button", { name: /Switch to light theme/i });
    await user.click(themeBtn);
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(window.localStorage.getItem("forge-theme")).toBe("light");

    // Toggle Vietnamese conceptual mode and verify prompt_vi renders while code terms stay English
    const localeBtn = screen.getByRole("button", { name: /Toggle conceptual language/i });
    await user.click(localeBtn);
    expect(await screen.findByText(/Chẩn đoán lỗi giữ handle trong/i)).toBeInTheDocument();
    expect(screen.getByText(/render_page\(\)/i)).toBeInTheDocument();

    // Start independent attempt explicitly, then verify A07 hint conversion
    await user.selectOptions(screen.getByLabelText(/Assistance Mode/i), "independent");
    await user.click(screen.getByRole("button", { name: "Start Attempt" }));
    expect(await screen.findByLabelText(/Submission Editor/i)).toBeInTheDocument();

    // A07: Requesting hint in independent mode triggers explicit conversion confirmation
    await user.click(screen.getByRole("button", { name: "Request Hint" }));
    expect(await screen.findByText(/Convert to Assisted\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Confirm Convert & Reveal Hint/i }));
    expect(await screen.findByText(/Destroy transient bitmap handles in a finally block\./i)).toBeInTheDocument();
    expect(screen.getByText(/Assisted \(independent, H1\)/i)).toBeInTheDocument();

    // Edit submission, choose self-attestation, submit
    const editor = screen.getByLabelText(/Submission Editor/i);
    await user.clear(editor);
    await user.type(editor, "def render_page(doc, page_idx): return 'ok'");
    await user.click(screen.getByRole("button", { name: "Submit Attempt" }));

    // Inspect separated Observed Facts vs Model Opinion feedback
    const feedbackRegion = await screen.findByRole("region", { name: "Assessment breakdown" }).catch(() =>
      screen.getByLabelText("Assessment breakdown"),
    );
    expect(within(feedbackRegion).getByText(/2\/2 tests/i)).toBeInTheDocument();
    expect(within(feedbackRegion).getByText(/2\/2 simulator assertions passed in 42ms/i)).toBeInTheDocument();
    expect(within(feedbackRegion).getByText(/Consider adding cache eviction cap/i)).toBeInTheDocument();

    // FORGE has no in-app tutor: point to the connected agent instead
    expect(screen.queryByRole("button", { name: "Ask Tutor" })).not.toBeInTheDocument();
    expect(screen.getByText(/FORGE has no in-app tutor/i)).toBeInTheDocument();

    // Switch to Evidence Journal -> ML Lab -> Portfolio Export
    await user.click(screen.getByRole("button", { name: "Evidence Journal" }));
    await user.click(screen.getByRole("tab", { name: "ML Learning Lab" }));
    expect(await screen.findByText(/Synthetic Toy Dataset \(synthetic=true\)/i)).toBeInTheDocument();
    expect(screen.getByText("logistic_regression")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Portfolio Export" }));
    await user.click(screen.getByRole("button", { name: "Generate Portfolio Export" }));
    expect(await screen.findByText(/1 cited claims/i)).toBeInTheDocument();
    expect(screen.getByText(/1 secrets redacted/i)).toBeInTheDocument();
    const mdEditor = screen.getByLabelText("Editable Portfolio Markdown") as HTMLTextAreaElement;
    expect(mdEditor.value).toContain("FORGE Evidence Portfolio");
    await user.click(screen.getByRole("button", { name: "Download Markdown" }));
    expect(mockContext.wasExportCalled()).toBe(true);

    // Verify CSRF + Session headers were passed on mutating calls
    const mutating = mockContext.getMutatingHeaders();
    expect(mutating.length).toBeGreaterThan(0);
    for (const call of mutating) {
      expect(call.csrf).toBe("csrf-test-token");
      expect(call.session).toBe("sess-test-token");
    }
  });

  it("enforces double confirmation on scoped delete in System & Settings drawer and closes on Escape", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(await screen.findByRole("button", { name: /System & Settings/i }));
    const dialog = await screen.findByRole("dialog", { name: /System Status, Doctor & Settings/i });
    expect(within(dialog).getByText("docker_isolation")).toBeInTheDocument();

    const deleteBtn = within(dialog).getByRole("button", { name: "Confirm Permanent Delete" });
    expect(deleteBtn).toBeDisabled();

    await user.selectOptions(within(dialog).getByLabelText("Select Project to Delete"), "proj-pdf");
    await user.click(within(dialog).getByLabelText(/I understand this permanently deletes/i));
    expect(deleteBtn).toBeDisabled();

    await user.type(within(dialog).getByLabelText("Type DELETE to confirm"), "DELETE");
    expect(deleteBtn).toBeEnabled();
    await user.click(deleteBtn);

    await waitFor(() => {
      expect(mockContext.getDeletedPayload()).toEqual({
        project_id: "proj-pdf",
        skill_id: undefined,
        delete_learner: false,
        confirm: true,
      });
    });

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("supports Mission budget/override, Project Lab approval/decision/handoff/import-diff, Interview Arena breakdown, and acyclic DAG layout", async () => {
    const user = userEvent.setup();
    render(<App />);

    // Mission budget 30 min + override blocked prerequisites
    await user.click(await screen.findByRole("button", { name: "30 min" }));
    await user.click(screen.getByLabelText(/Override blocked prerequisites/i));
    await waitFor(() => {
      const urls = mockContext.getMissionUrls();
      expect(urls.some((u) => u.includes("minutes=30") && u.includes("override_blocked=true"))).toBe(true);
    });

    // Switch to Project Lab & select proj-pdf
    await user.click(screen.getByRole("button", { name: "Project Lab" }));
    await user.selectOptions(await screen.findByLabelText("Selected Project"), "proj-pdf");
    expect(await screen.findByText(/Hypothesis \(unconfirmed\): page cache lacks revision key\./i)).toBeInTheDocument();

    // Approve ProjectSkill, record Decision, generate Handoff, import Diff & launch Transfer exercise
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await user.type(screen.getByLabelText("Architecture Question"), "Who owns document handles?");
    await user.type(screen.getByLabelText("Chosen Option"), "DocumentStore owner");
    await user.type(screen.getByLabelText("Learner Rationale"), "Avoids dangling page pointers across tabs.");
    await user.click(screen.getByRole("button", { name: "Record Decision" }));

    await user.type(screen.getByLabelText("Ticket Title"), "Fix cache key invalidation");
    await user.type(screen.getByLabelText("Learner Predictions"), "Zoom change should miss stale cache entry.");
    await user.click(screen.getByRole("button", { name: "Export Agent Handoff" }));
    expect(await screen.findByLabelText("Generated Handoff Contract")).toHaveValue(
      "# Handoff: Fix cache key invalidation\n\n## Predictions\nZoom change should miss stale cache entry.",
    );

    await user.click(screen.getByRole("button", { name: "Import Diff" }));
    expect(await screen.findByText(/Reported by external agent — not independently verified/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Launch Post-Diff Transfer Exercise" }));
    expect(await screen.findByText(/Write an independent transfer fix for stale zoom invalidation\./i)).toBeInTheDocument();

    const payloads = mockContext.getProjectWorkflowPayloads();
    expect(payloads.approvalPayload).toEqual({ approved: true });
    expect(payloads.decisionPayload).toMatchObject({ question: "Who owns document handles?" });

    // Interview Arena: strict independent mode (no hints) + 3-part result breakdown
    await user.click(screen.getByRole("button", { name: "Interview Arena" }));
    await user.click(await screen.findByRole("button", { name: "Start Interview" }));
    expect(await screen.findByLabelText(/Interview Response/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Request Hint" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ask Tutor" })).not.toBeInTheDocument();

    await user.type(screen.getByLabelText(/Interview Response/i), "Runner uses --network=none and untrusted data framing.");
    await user.click(screen.getByRole("button", { name: "Submit Interview" }));
    expect(await screen.findByText("1. Verified Execution")).toBeInTheDocument();
    expect(screen.getByText("2. Rubric Judgments")).toBeInTheDocument();
    expect(screen.getByText("3. Learner Declarations")).toBeInTheDocument();

    // Pure DAG layout computes layered positions deterministically
    const layout = computeDagLayout(
      [
        {
          skill_id: "b",
          pack_id: "p",
          title: "B",
          description: "",
          track: "fundamentals",
          is_practical: true,
          status_label: "unassessed",
          p: null,
          calibrated_disclaimer: "",
          evidence_count: 0,
          evidence_types: [],
          next_review_date: null,
          prerequisite_ids: ["a"],
          prerequisite_gaps: [],
          project_locations: [],
        },
        {
          skill_id: "a",
          pack_id: "p",
          title: "A",
          description: "",
          track: "fundamentals",
          is_practical: true,
          status_label: "independently_demonstrated",
          p: 0.9,
          calibrated_disclaimer: "",
          evidence_count: 2,
          evidence_types: ["verified_execution"],
          next_review_date: null,
          prerequisite_ids: [],
          prerequisite_gaps: [],
          project_locations: [],
        },
      ],
      [{ from_skill_id: "a", to_skill_id: "b" }],
    );
    const nodeA = layout.nodes.find((n) => n.skill.skill_id === "a")!;
    const nodeB = layout.nodes.find((n) => n.skill.skill_id === "b")!;
    expect(nodeA.layer).toBe(0);
    expect(nodeB.layer).toBe(1);
    expect(nodeB.x).toBeGreaterThan(nodeA.x);
  });

  it("normalizes live Wave 3A FastAPI response shapes and sends strict Pydantic request bodies", async () => {
    const user = userEvent.setup();
    const capturedBodies: Record<string, unknown> = {};

    const v3Fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method || "GET").toUpperCase();
      if (init?.body && method !== "GET") {
        capturedBodies[`${method} ${url}`] = JSON.parse(String(init.body));
      }
      const okJson = (body: unknown) =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });

      if (url.endsWith("/api/v1/health")) {
        return okJson({ status: "ok", version: "1.0.0", runner_available: true });
      }
      if (url.endsWith("/api/v1/session/bootstrap")) {
        return okJson({ session_token: "s1", csrf_token: "c1", learner_initialized: true });
      }
      if (url.endsWith("/api/v1/settings") && method === "GET") {
        return okJson({
          config: { learner: { timezone: "America/Chicago", locale: "en", explanation_locale: "en", daily_minutes: 60 } },
        });
      }
      if (url.endsWith("/api/v1/settings") && method === "PUT") {
        return okJson({
          config: { learner: { timezone: "America/Chicago", locale: "en", explanation_locale: "vi", daily_minutes: 60 } },
        });
      }
      if (url.endsWith("/api/v1/projects")) {
        return okJson({ projects: [] });
      }
      if (url.startsWith("/api/v1/mission")) {
        return okJson({
          available_minutes: 60,
          plan: {
            tasks: [
              {
                skill_id: "backend.rls.owner_policy",
                skill_title: "Row-Level Security Owner Policy",
                exercise_version_id: "ex-rls-v1",
                expected_minutes: 20,
                due: false,
                priority: 3.5,
                top_factors: ["Low mastery estimate (+1.5)"],
              },
            ],
            total_minutes: 20,
          },
          due_reviews: [],
          project_completion: { approved_skills: 0, mapped_skills: 1, demonstrated_mapped_skills: 0 },
          learning_progress: { total_skills: 50, demonstrated_skills: 2, practiced_skills: 5 },
          recent_independent_evidence: [],
          skills_needing_practice: [
            { skill_id: "backend.rls.owner_policy", title: "Row-Level Security Owner Policy", display_label: "practicing" },
          ],
        });
      }
      if (url.startsWith("/api/v1/skills/")) {
        return okJson({
          skill: {
            skill_id: "backend.rls.owner_policy",
            pack_id: "pack.backend_supabase",
            title: "Row-Level Security Owner Policy",
            description: "RLS policy",
            track: "backend",
            is_practical: true,
            prerequisite_ids: ["fundamentals.http.basics"],
          },
          display_label: "practicing",
          p: 0.648,
          calibration_disclaimer: "Heuristic only.",
          evidence_count: 1,
          evidence_types: { verified_execution: 1 },
          next_review_date: "2026-12-08",
          prereq_gaps: [{ skill_id: "fundamentals.http.basics", title: "HTTP", display_label: "emerging" }],
          linked_project_locations: [{ source_spans: [{ path: "supabase/rls.sql", line_start: 1, line_end: 12 }] }],
          bkt_events: [{ event_id: "e1", occurred_at: "2026-12-05T00:00:00Z", payload: { p_before: 0.25, p_after: 0.648, explanation: "Updated p" } }],
          exercises: [],
        });
      }
      if (url.startsWith("/api/v1/skills")) {
        return okJson({
          skills: [
            {
              skill_id: "backend.rls.owner_policy",
              pack_id: "pack.backend_supabase",
              title: "Row-Level Security Owner Policy",
              description: "RLS policy",
              track: "backend",
              is_practical: true,
              prerequisite_ids: ["fundamentals.http.basics"],
              display_label: "practicing",
              p: 0.648,
              evidence_count: 1,
            },
          ],
          edges: [{ from: "fundamentals.http.basics", to: "backend.rls.owner_policy" }],
          calibration_disclaimer: "Heuristic only.",
        });
      }
      if (url === "/api/v1/interviews/scenarios") {
        return okJson({
          scenarios: [
            { scenario_id: "architecture_walkthrough", title: "Architecture Walkthrough", kind: "diagnostic", expected_minutes: 15 },
          ],
        });
      }
      if (url === "/api/v1/sessions" && method === "POST") {
        return okJson({
          session: {
            session_id: "sess-unwrapped-1",
            learner_id: "learner-default",
            budget_minutes: 60,
            stage: "diagnose",
            state: "active",
            task_plan: [],
          },
          exercises: [],
        });
      }
      if (url === "/api/v1/interviews/start") {
        return okJson({
          attempt: { attempt_id: "att-live", exercise_version_id: "ex1", skill_id: "interview.architecture.explanation", mode: "independent", is_assisted: false, highest_hint_level: "H0", solution_revealed: false, state: "active", draft_content: "", self_attestation: "independent", docs_policy: "none", assessment_kind: "interview" },
          exercise: { exercise_version_id: "ex1", exercise_id: "ex1", skill_id: "interview.architecture.explanation", kind: "diagnostic", difficulty: 2, expected_minutes: 15, runner: "manual", verification_kind: "rubric_only", prompt: "Walk through FORGE." },
        });
      }
      return okJson({});
    });

    vi.stubGlobal("fetch", v3Fetch);
    render(<App />);

    expect((await screen.findAllByText("Row-Level Security Owner Policy")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("progressbar", { name: /Learning Mastery/i })).toHaveAttribute("aria-valuemax", "50");

    // Toggle locale sends nested SettingsUpdateRequest { learner: { explanation_locale: "vi" } }
    await user.click(screen.getByRole("button", { name: /Toggle conceptual language/i }));
    await waitFor(() => {
      expect(capturedBodies["PUT /api/v1/settings"]).toEqual({ learner: { explanation_locale: "vi" } });
    });

    // Skill Atlas normalizes display_label, prereq_gaps, linked_project_locations, bkt_events
    await user.click(screen.getByRole("button", { name: "Skill Atlas" }));
    expect(await screen.findByText("supabase/rls.sql:1-12")).toBeInTheDocument();
    expect(screen.getByText(/Missing prereq: fundamentals\.http\.basics/i)).toBeInTheDocument();

    // Project Lab Start Learning Session unwraps { session, exercises } cleanly
    await user.click(screen.getByRole("button", { name: "Project Lab" }));
    await user.click(await screen.findByRole("button", { name: "Start Learning Session" }));
    expect(await screen.findByText(/Active session: sess-unwrapped-1/i)).toBeInTheDocument();

    // Interview start sends strict InterviewStartRequest { project_id, minutes, scenario_id }
    await user.click(screen.getByRole("button", { name: "Interview Arena" }));
    await user.click(await screen.findByRole("button", { name: "Start Interview" }));
    await waitFor(() => {
      expect(capturedBodies["POST /api/v1/interviews/start"]).toEqual({
        project_id: null,
        minutes: 20,
        scenario_id: "architecture_walkthrough",
      });
    });
  });

  it("renders empty-curriculum Mission Home and Skill Atlas without crashing or inventing 0% bars", async () => {
    const user = userEvent.setup();
    const okJson = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    const emptyFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/api/v1/health") return okJson({ status: "ok", version: "1.0.0", isolation_ready: true });
      if (url === "/api/v1/session/bootstrap") {
        return okJson({
          csrf_token: "csrf-empty",
          session_token: "sess-empty",
          learner_initialized: true,
        });
      }
      if (url === "/api/v1/settings") {
        return okJson({
          config: { learner: { timezone: "America/Chicago", locale: "en", explanation_locale: "en", daily_minutes: 60 } },
        });
      }
      if (url === "/api/v1/projects") return okJson({ projects: [] });
      if (url.startsWith("/api/v1/mission")) {
        return okJson({
          available_minutes: 60,
          plan: { tasks: [], total_minutes: 0, note: "Empty" },
          due_reviews: [],
          recent_independent_evidence: [],
          skills_needing_practice: [],
          project_completion: { approved_skills: 0, mapped_skills: 0, demonstrated_mapped_skills: 0, fraction: null },
          learning_progress: { total_skills: 0, assessed_skills: 0, unassessed_skills: 0, practicing_skills: 0, demonstrated_skills: 0, fraction: null },
        });
      }
      if (url.startsWith("/api/v1/skills")) return okJson({ skills: [], tracks: [], edges: [] });
      return okJson({});
    });

    vi.stubGlobal("fetch", emptyFetch);
    render(<App />);

    expect(await screen.findByText(/No skills yet/i)).toBeInTheDocument();
    expect(screen.queryAllByRole("progressbar")).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Skill Atlas" }));
    expect(await screen.findByText(/No skills yet\. Ask your coding agent/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "PDFium / Systems" })).not.toBeInTheDocument();
  });
});
