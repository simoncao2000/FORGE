import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgeApi } from "../api/client";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { useAsync } from "../hooks/useAsync";
import { parseHash } from "../hooks/useHashRoute";
import type { ActivityItem, GradeRecord, RunRecord } from "../types";
import { appendUnique, prependUnique } from "../utils/activity";
import { evidenceKind, latestGrades, latestRuns } from "../utils/evidence";
import { Activity } from "../views/Activity";

const grade = (o: Partial<GradeRecord>): GradeRecord =>
  ({ grade_id: "g", attempt_id: "a", created_at: "2026-01-01T00:00:00Z", ...o }) as GradeRecord;
const run = (o: Partial<RunRecord>): RunRecord =>
  ({ run_id: "r", attempt_id: "a", created_at: "2026-01-01T00:00:00Z", ...o }) as RunRecord;
const item = (seq: number): ActivityItem =>
  ({ event_id: `e${seq}`, sequence: seq, type: "x", summary: `s${seq}`, timestamp: "2026-01-01T00:00:00Z" }) as ActivityItem;

afterEach(() => vi.restoreAllMocks());

describe("evidence (fix 1)", () => {
  it("drops superseded grades regardless of list order", () => {
    const old = grade({ grade_id: "z-old", evidence_source: "verified_execution" });
    const next = grade({ grade_id: "a-new", supersedes_grade_id: "z-old", created_at: "2026-02-01T00:00:00Z", evidence_source: "learner_self_attestation" });
    expect(latestGrades([old, next]).get("a")?.grade_id).toBe("a-new");
    expect(latestGrades([next, old]).get("a")?.grade_id).toBe("a-new");
  });

  it("keeps the newest run by (created_at, id)", () => {
    const runs = [run({ run_id: "b", created_at: "2026-03-01T00:00:00Z" }), run({ run_id: "a", created_at: "2026-01-01T00:00:00Z" })];
    expect(latestRuns(runs).get("a")?.run_id).toBe("b");
  });

  it("grade source beats run, and ungraded shows none", () => {
    const g = grade({ evidence_source: "learner_self_attestation" });
    const r = run({ verification_kind: "verified_execution" });
    expect(evidenceKind(g, r)).toBe("learner_self_attestation");
    expect(evidenceKind(undefined, undefined)).toBeNull();
  });
});

describe("activity (fix 3)", () => {
  it("dedupes by event_id", () => {
    expect(appendUnique([item(2)], [item(2), item(1)]).map((i) => i.sequence)).toEqual([2, 1]);
    expect(prependUnique([item(2)], [item(3), item(2)]).map((i) => i.sequence)).toEqual([3, 2]);
  });

  it("shows an inline error when load-more fails and guards double clicks", async () => {
    let calls = 0;
    vi.spyOn(forgeApi, "getActivity").mockImplementation(async (p) => {
      if (p?.before === undefined) return { items: [item(2)], has_more: true, next_before: 2 } as never;
      calls += 1;
      await new Promise((r) => setTimeout(r, 20));
      throw new Error("boom");
    });
    render(<Activity />);
    const btn = await screen.findByRole("button", { name: "Load older activity" });
    await userEvent.dblClick(btn);
    expect(await screen.findByText("boom")).toBeTruthy();
    expect(calls).toBe(1);
  });
});

describe("hash route (fix 4)", () => {
  it("survives malformed percent-encoding", () => {
    expect(parseHash("#/skills/%")).toMatchObject({ section: "skills", itemId: "%" });
  });

  it("boundary shows a recovery message", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const Boom = () => {
      throw new Error("x");
    };
    render(<ErrorBoundary><Boom /></ErrorBoundary>);
    expect(screen.getByRole("alert").textContent).toContain("Something went wrong");
  });
});

describe("useAsync (fix 7)", () => {
  it("resets data on key change and clears error on reload", async () => {
    let fail = true;
    const { result, rerender } = renderHook(({ k }) => useAsync(async () => k, k), { initialProps: { k: "a" } });
    await waitFor(() => expect(result.current.data).toBe("a"));
    rerender({ k: "b" });
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.data).toBe("b"));

    const err = renderHook(() => useAsync(async () => { if (fail) throw new Error("no"); return 1; }, "e"));
    await waitFor(() => expect(err.result.current.error).toBe("no"));
    fail = false;
    act(() => err.result.current.reload());
    await waitFor(() => expect(err.result.current.data).toBe(1));
    expect(err.result.current.error).toBeNull();
  });
});

describe("client (fix 5)", () => {
  it("bootstraps lazily, retries a 403 once, and surfaces the error envelope", async () => {
    const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
      const body = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status });
      if (path.includes("bootstrap")) return body({ csrf_token: "c", session_token: "s" });
      const n = fetchMock.mock.calls.filter((c) => !String(c[0]).includes("bootstrap")).length;
      if (n === 1) return body({ error: { code: "FORGE_SECURITY_ERROR", message: "Missing or invalid X-Forge-CSRF token" } }, 403);
      if (n === 2) return body({ ok: true });
      void init;
      return body({ error: { code: "FORGE_VALIDATION_ERROR", message: "Bad timezone" } }, 422);
    });
    vi.stubGlobal("fetch", fetchMock);
    const { ForgeApiClient } = await import("../api/client");
    const c = new ForgeApiClient();
    await c.updateSettings({ timezone: "UTC", daily_minutes: 30 });
    expect(fetchMock.mock.calls.filter((x) => String(x[0]).includes("bootstrap")).length).toBe(2);
    await expect(c.updateSettings({ timezone: "x", daily_minutes: 30 })).rejects.toThrow("Bad timezone");
    vi.unstubAllGlobals();
  });
});
