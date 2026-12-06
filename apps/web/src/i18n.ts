import type { ExerciseVersion, ExplanationLocale, SessionStage } from "./types";

export interface LocaleStrings {
  appSubtitle: string;
  companionNote: string;
  tutorOptionalNote: string;
  isolationReady: string;
  isolationUnavailable: string;
  nav: {
    mission: string;
    skills: string;
    project: string;
    interview: string;
    evidence: string;
  };
  mission: {
    title: string;
    intro: string;
    budgetLabel: string;
    projectCompletion: string;
    learningMastery: string;
    metersNote: string;
    recommendedTasks: string;
    dueReviews: string;
    recentEvidence: string;
    needsPractice: string;
  };
  skills: {
    title: string;
    intro: string;
    dagTitle: string;
    listTitle: string;
    detailTitle: string;
    rawPToggle: string;
  };
  project: {
    title: string;
    intro: string;
    hypothesisNote: string;
    loopTitle: string;
    observedTitle: string;
    opinionTitle: string;
    tutorTitle: string;
  };
  interview: {
    title: string;
    intro: string;
    independentBanner: string;
    boundaryNotice: string;
  };
  evidence: {
    title: string;
    intro: string;
    mlLabTitle: string;
    exportTitle: string;
  };
  stageDescriptions: Record<SessionStage, string>;
}

const EN_COPY: LocaleStrings = {
  appSubtitle: "Companion dashboard — your coding agent teaches, FORGE verifies and remembers",
  companionNote:
    "Agents connect with `forge mcp`. Progress, hints, evidence, and reviews they record appear here.",
  tutorOptionalNote:
    "The in-app tutor is optional and not configured. Ask your connected agent instead; it records hints and evidence through FORGE.",
  isolationReady: "Isolation Ready (--network=none)",
  isolationUnavailable: "Manual Only (Container isolation unavailable)",
  nav: {
    mission: "Mission Home",
    skills: "Skill Atlas",
    project: "Project Lab",
    interview: "Interview Arena",
    evidence: "Evidence Journal",
  },
  mission: {
    title: "Daily Engineering Mission",
    intro:
      "Plan a focused study session within your time budget. Unfinished tasks carry over without penalty; independent evidence updates mastery.",
    budgetLabel: "Study budget",
    projectCompletion: "Project Completion",
    learningMastery: "Learning Mastery",
    metersNote:
      "Project Completion tracks approved repo mappings and delivered tasks; Learning Mastery counts skills meeting independent policy gates.",
    recommendedTasks: "Recommended Next Tasks",
    dueReviews: "Due Spaced Reviews",
    recentEvidence: "Recent Independent Evidence",
    needsPractice: "Skills Needing Practice",
  },
  skills: {
    title: "Skill Atlas & Prerequisite Graph",
    intro:
      "Explore micro-skills across packs. Prerequisite mastery never transfers automatically—each skill requires its own independent evidence.",
    dagTitle: "Directed Prerequisite Graph",
    listTitle: "Searchable Skill Directory",
    detailTitle: "Skill Evidence Detail",
    rawPToggle: "Show raw BKT estimate (p)",
  },
  project: {
    title: "Project Laboratory & Learning Loop",
    intro:
      "Import a local Git repository read-only, audit proposed skill mappings, practice in isolated sandboxes, and review agent diffs without modifying production trees.",
    hypothesisNote:
      "Repository skill mappings are unconfirmed hypotheses until you verify and approve them.",
    loopTitle: "Learning Loop & Exercise Workspace",
    observedTitle: "Observed Facts (Runner & Rubric)",
    opinionTitle: "Model Opinion (Advisory Only)",
    tutorTitle: "Grounded Tutor Ask",
  },
  interview: {
    title: "Independent Interview Arena",
    intro:
      "Simulate technical walkthroughs, debugging, trade-offs, and live coding without AI assistance. Results separate verified execution, rubric judgments, and declarations.",
    independentBanner:
      "Independent Mode Active — AI hints, solution retrieval, and tutor generation are disabled in this surface.",
    boundaryNotice:
      "Local self-practice boundary: no camera, screen recording, or tamper-proof proctoring claim.",
  },
  evidence: {
    title: "Evidence Journal, ML Lab & Portfolio Export",
    intro:
      "Inspect your immutable event ledger, descriptive evaluation metrics, Section 7.5 BKT/classifier lab, and generate cited, redacted portfolio artifacts.",
    mlLabTitle: "ML Learning Lab (Section 7.5 — Synthetic Toy Data)",
    exportTitle: "Cited & Redacted Portfolio Export",
  },
  stageDescriptions: {
    diagnose: "Check baseline understanding before teaching.",
    teach: "Review concise mental models and official source citations.",
    predict: "Predict concrete runtime/state behavior before running code.",
    practice: "Implement or debug independently in an isolated workspace.",
    feedback: "Compare observed runner/rubric facts against model opinion.",
    transfer: "Apply the skill to a fresh variant or imported commit diff.",
    schedule: "Lock spaced review schedule based on deterministic policy.",
  },
};

const VI_COPY: LocaleStrings = {
  appSubtitle: "Bảng điều khiển đồng hành — agent dạy, FORGE xác minh và ghi nhớ",
  companionNote:
    "Agent kết nối qua `forge mcp`. Tiến độ, gợi ý, bằng chứng và lịch ôn tập do agent ghi lại sẽ hiển thị tại đây.",
  tutorOptionalNote:
    "Tutor trong ứng dụng là tùy chọn và chưa được cấu hình. Hãy hỏi agent đã kết nối; agent ghi lại gợi ý và bằng chứng qua FORGE.",
  isolationReady: "Isolation Ready (--network=none)",
  isolationUnavailable: "Manual Only (Không có container cô lập)",
  nav: {
    mission: "Mission Home",
    skills: "Skill Atlas",
    project: "Project Lab",
    interview: "Interview Arena",
    evidence: "Evidence Journal",
  },
  mission: {
    title: "Nhiệm vụ Học tập Hằng ngày (Daily Mission)",
    intro:
      "Lập kế hoạch học tập theo quỹ thời gian. Task chưa xong sẽ chuyển tiếp không bị phạt; chỉ bằng chứng độc lập mới cập nhật mastery.",
    budgetLabel: "Quỹ thời gian học",
    projectCompletion: "Tiến độ Dự án (Project Completion)",
    learningMastery: "Mức độ Thành thạo (Learning Mastery)",
    metersNote:
      "Project Completion đo lường task và mapping đã duyệt; Learning Mastery chỉ tính các skill đạt chuẩn kiểm chứng độc lập.",
    recommendedTasks: "Bài tập Đề xuất Tiếp theo",
    dueReviews: "Ôn tập Đến hạn (Spaced Reviews)",
    recentEvidence: "Bằng chứng Độc lập Gần đây",
    needsPractice: "Kỹ năng Cần Luyện thêm",
  },
  skills: {
    title: "Bản đồ Kỹ năng & Điều kiện tiên quyết (Skill Atlas)",
    intro:
      "Khám phá từng micro-skill theo track. Thành thạo prerequisite không tự động chuyển sang skill con—mỗi skill cần bằng chứng độc lập riêng.",
    dagTitle: "Đồ thị Điều kiện tiên quyết (DAG)",
    listTitle: "Danh mục Skill có thể tìm kiếm",
    detailTitle: "Chi tiết Bằng chứng Skill",
    rawPToggle: "Hiện ước lượng BKT thô (p)",
  },
  project: {
    title: "Phòng Lab Dự án & Vòng lặp Học tập",
    intro:
      "Import Git repo local ở chế độ chỉ đọc (read-only), duyệt các skill map đề xuất, thực hành trong sandbox cô lập và review diff từ agent.",
    hypothesisNote:
      "Các mapping từ repository chỉ là giả thuyết (hypothesis) cho tới khi bạn kiểm tra và xác nhận.",
    loopTitle: "Vòng lặp Học tập & Không gian Bài tập",
    observedTitle: "Sự kiện Quan sát được (Observed Facts)",
    opinionTitle: "Nhận định Tham khảo (Model Opinion)",
    tutorTitle: "Hỏi Tutor có Dẫn chứng (Grounded Tutor)",
  },
  interview: {
    title: "Đấu trường Phỏng vấn Độc lập (Interview Arena)",
    intro:
      "Luyện phỏng vấn kiến trúc, đọc code, debug, trade-offs và live coding không có gợi ý AI. Kết quả tách bạch Verified Execution, Rubric và Self-attestation.",
    independentBanner:
      "Chế độ Độc lập Đang Bật — Gợi ý AI, xem lời giải và tutor bị vô hiệu hóa hoàn toàn tại màn hình này.",
    boundaryNotice:
      "Giới hạn tự luyện local: không quay camera, không ghi màn hình và không tuyên bố giám sát chống gian lận.",
  },
  evidence: {
    title: "Nhật ký Bằng chứng, ML Lab & Xuất Portfolio",
    intro:
      "Theo dõi event ledger bất biến, chỉ số đánh giá mô tả, bài lab BKT/classifier mục 7.5 và xuất portfolio có trích dẫn nguồn.",
    mlLabTitle: "ML Learning Lab (Mục 7.5 — Dữ liệu mẫu Synthetic)",
    exportTitle: "Xuất Portfolio Có Trích dẫn & Che Bí mật",
  },
  stageDescriptions: {
    diagnose: "Chẩn đoán hiểu biết nền trước khi giải thích khái niệm.",
    teach: "Đọc giải thích khái niệm súc tích kèm tài liệu chính thức.",
    predict: "Dự đoán hành vi runtime/state trước khi chạy code.",
    practice: "Tự viết code hoặc debug độc lập trong môi trường cô lập.",
    feedback: "Đối chiếu Observed Facts từ test runner với Model Opinion.",
    transfer: "Áp dụng sang bài toán biến thể mới hoặc commit diff vừa import.",
    schedule: "Lập lịch ôn tập giãn cách (spaced review) theo quy tắc xác định.",
  },
};

export function getLocaleCopy(locale: ExplanationLocale): LocaleStrings {
  return locale === "vi" ? VI_COPY : EN_COPY;
}

export function pickExercisePrompt(
  exercise: Pick<ExerciseVersion, "prompt" | "prompt_vi">,
  locale: ExplanationLocale,
): { text: string; usingVi: boolean } {
  if (locale === "vi" && exercise.prompt_vi && exercise.prompt_vi.trim()) {
    return { text: exercise.prompt_vi, usingVi: true };
  }
  return { text: exercise.prompt, usingVi: false };
}
