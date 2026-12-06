import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { forgeApi } from "../api/client";
import type { SkillSummary, SkillsListResponse } from "../types";

function skill(id: string, title: string, overrides: Partial<SkillSummary> = {}): SkillSummary {
  return {
    skill_id: id,
    pack_id: "",
    title,
    description: `${title} description`,
    track: "rust",
    is_practical: true,
    status_label: "unassessed",
    p: null,
    calibrated_disclaimer: "",
    evidence_count: 0,
    evidence_types: [],
    next_review_date: null,
    prerequisite_ids: [],
    prerequisite_gaps: [],
    project_locations: [],
    ...overrides,
  };
}

const EMPTY_SKILLS: SkillsListResponse = { skills: [], tracks: [], edges: [] };
const FIXTURE_SKILLS: SkillsListResponse = {
  skills: [
    skill("a", "Basics", { status_label: "emerging" }),
    skill("b", "Ownership", { prerequisite_ids: ["a"] }),
  ],
  tracks: ["rust"],
  edges: [{ from_skill_id: "a", to_skill_id: "b" }],
};

function mockApi(skills: SkillsListResponse) {
  vi.spyOn(forgeApi, "bootstrap").mockResolvedValue({ csrf_token: "c", session_token: "s" });
  vi.spyOn(forgeApi, "getAgentStatus").mockResolvedValue({ agent_client: null, last_activity_at: null, active: false });
  vi.spyOn(forgeApi, "getSkills").mockResolvedValue(skills);
  vi.spyOn(forgeApi, "getDueReviews").mockResolvedValue({ timezone: "UTC", today_local: "2026-12-06", due: [], upcoming: [] });
  vi.spyOn(forgeApi, "getActivity").mockResolvedValue({ items: [], next_before: null, has_more: false });
  vi.spyOn(forgeApi, "getMission").mockResolvedValue(null as never);
  vi.spyOn(forgeApi, "listProjects").mockResolvedValue([]);
  vi.spyOn(forgeApi, "getSessions").mockResolvedValue({ sessions: [], next_before: null, has_more: false });
  vi.spyOn(forgeApi, "getEvidence").mockResolvedValue({
    events: [], attempts: [], runs: [], grades: [], decisions: [], masteries: [], reviews: [],
    evaluation: {} as never,
  });
}

function go(hash: string) {
  window.location.hash = hash;
}

beforeEach(() => go("#/overview"));
afterEach(() => vi.restoreAllMocks());

describe("empty install", () => {
  beforeEach(() => mockApi(EMPTY_SKILLS));

  it.each([
    ["overview", /Use FORGE to teach me Rust/],
    ["skills", /REST API in Go/],
    ["mastery", /assess where I am/],
    ["reviews", /quiz me/],
    ["projects", /import ~\/code\/my-app/],
    ["evidence", /give me a Rust exercise/],
    ["activity", /teach me Rust/],
  ])("%s shows one agent prompt and the setup pointer, never a percent", async (section, prompt) => {
    go(`#/${section}`);
    render(<App />);
    expect(await screen.findByText(prompt)).toBeInTheDocument();
    expect(screen.getByText("forge mcp")).toBeInTheDocument();
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument();
  });

  it("keeps the sidebar navigable with landmarks and a skip link", async () => {
    render(<App />);
    await screen.findByText(/Nothing learned yet/);
    expect(screen.getByRole("main")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Sections" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
  });
});

describe("populated skill map", () => {
  beforeEach(() => {
    mockApi(FIXTURE_SKILLS);
    vi.spyOn(forgeApi, "getSkillDetail").mockResolvedValue({
      skill: FIXTURE_SKILLS.skills[1],
      status_label: "unassessed",
      p: null,
      calibrated_disclaimer: "",
      evidence_count: 0,
      evidence_types: [],
      next_review_date: null,
      prerequisite_gaps: ["a"],
      project_locations: [],
      history: [],
      exercises: [],
    });
  });

  it("selects a node with the keyboard and shows unassessed honestly", async () => {
    go("#/skills?view=map");
    render(<App />);
    const node = await screen.findByRole("button", { name: /Ownership, Unassessed/ });
    node.focus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByText("Not assessed yet. No estimate exists.")).toBeInTheDocument();
    expect(screen.queryByText(/0%/)).not.toBeInTheDocument();
  });

  it("outline view lists every skill as a button", async () => {
    go("#/skills?view=outline");
    render(<App />);
    expect(await screen.findByRole("button", { name: "Basics" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ownership" })).toBeInTheDocument();
  });

  it("overview states counts in a sentence, no hero percent", async () => {
    render(<App />);
    expect(await screen.findByText(/2 skills planned/)).toBeInTheDocument();
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument();
  });
});

describe("reviews", () => {
  it("shows a calendar day with its due count and opens the day on click", async () => {
    mockApi(FIXTURE_SKILLS);
    vi.spyOn(forgeApi, "getDueReviews").mockResolvedValue({
      timezone: "UTC",
      today_local: "2026-12-06",
      due: [],
      upcoming: [{ skill_id: "a", due_local_date: "2026-12-08", state: "scheduled" }],
    });
    go("#/reviews");
    render(<App />);
    const day = await screen.findByRole("button", { name: /2026-12-08, 1 review/ });
    await userEvent.click(day);
    expect(day).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(screen.getAllByText("Basics").length).toBeGreaterThan(0));
  });
});

describe("theme", () => {
  it("toggles and persists the preference", async () => {
    mockApi(EMPTY_SKILLS);
    render(<App />);
    await screen.findByText(/Nothing learned yet/);
    await userEvent.click(screen.getAllByRole("button", { name: /Switch to dark theme|Switch to light theme/ })[0]);
    expect(["light", "dark"]).toContain(window.localStorage.getItem("forge-theme-pref"));
  });
});
