import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { forgeApi } from "../api/client";
import { useAsync } from "../hooks/useAsync";
import type { ActivityItem, GradeRecord, RunRecord } from "../types";
import { evidenceKind, latestGrades, latestRuns } from "../utils/evidence";
import { Activity } from "../views/Activity";

const item = (seq: number): ActivityItem =>
  ({ event_id: `e${seq}`, sequence: seq, type: "x", summary: `s${seq}`, timestamp: "2026-01-01T00:00:00Z" }) as ActivityItem;
const run = (o: Partial<RunRecord>): RunRecord =>
  ({ run_id: "r", attempt_id: "a", created_at: "2026-01-01T00:00:00Z", ...o }) as RunRecord;
const grade = (o: Partial<GradeRecord>): GradeRecord =>
  ({ grade_id: "g", attempt_id: "a", created_at: "2026-01-01T00:00:00Z", ...o }) as GradeRecord;

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("activity epoch (B1)", () => {
  it("drops a load-more page that resolves after the list was reloaded", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let release: (v: unknown) => void = () => undefined;
    const stalePage = new Promise((r) => { release = r; });
    let firsts = 0;
    vi.spyOn(forgeApi, "getActivity").mockImplementation((async (p?: { before?: number; since?: number }) => {
      if (p?.before !== undefined) return stalePage;
      if (p?.since !== undefined) return { items: [item(8)], has_more: true, next_before: 8 };
      firsts += 1;
      return firsts === 1
        ? { items: [item(5)], has_more: true, next_before: 5 }
        : { items: [item(9)], has_more: false, next_before: null };
    }) as never);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    render(<Activity />);
    await user.click(await screen.findByRole("button", { name: "Load older activity" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    await screen.findByText(/s9/);
    await act(async () => { release({ items: [item(1)], has_more: false, next_before: null }); });
    expect(screen.queryByText(/s1\b/)).toBeNull();
  });

  it("drops a poll result that resolves after the list was reloaded", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let release: (v: unknown) => void = () => undefined;
    const slowPoll = new Promise((r) => { release = r; });
    let polls = 0;
    let firsts = 0;
    vi.spyOn(forgeApi, "getActivity").mockImplementation((async (p?: { before?: number; since?: number }) => {
      if (p?.since !== undefined) {
        polls += 1;
        return polls === 1 ? slowPoll : { items: [item(8)], has_more: true, next_before: 8 };
      }
      firsts += 1;
      return firsts === 1
        ? { items: [item(5)], has_more: false, next_before: null }
        : { items: [item(9)], has_more: false, next_before: null };
    }) as never);
    render(<Activity />);
    await screen.findByText(/s5/);
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    await screen.findByText(/s9/);
    await act(async () => { release({ items: [item(7)], has_more: false, next_before: null }); });
    expect(screen.queryByText(/s7\b/)).toBeNull();
  });

  it("ignores a poll that resolves after unmount", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let release: (v: unknown) => void = () => undefined;
    const slowPoll = new Promise((r) => { release = r; });
    vi.spyOn(forgeApi, "getActivity").mockImplementation((async (p?: { since?: number }) =>
      p?.since !== undefined ? slowPoll : { items: [item(5)], has_more: false, next_before: null }) as never);
    const err = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { unmount } = render(<Activity />);
    await screen.findByText(/s5/);
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    unmount();
    await act(async () => { release({ items: [item(7)], has_more: false, next_before: null }); });
    expect(err).not.toHaveBeenCalled();
  });
});

describe("useAsync failed key switch (B2)", () => {
  it("settles to the new key's error and never shows the previous key's error", async () => {
    const load = (k: string) => async () => {
      if (k === "b") throw new Error("no-b");
      if (k === "c") return new Promise<string>(() => undefined);
      return k;
    };
    const { result, rerender } = renderHook(({ k }) => useAsync(load(k), k), { initialProps: { k: "a" } });
    await waitFor(() => expect(result.current.data).toBe("a"));
    rerender({ k: "b" });
    await waitFor(() => expect(result.current.error).toBe("no-b"));
    expect(result.current.loading).toBe(false);
    expect(result.current.data).toBeNull();
    rerender({ k: "c" });
    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(true);
  });
});

describe("evidence ordering (B3)", () => {
  it("orders by instant, not by timestamp text", () => {
    const runs = [
      run({ run_id: "x", created_at: "2026-01-01T01:00:00+02:00" }), // 2025-12-31T23:00Z
      run({ run_id: "y", created_at: "2026-01-01T00:00:00Z" }),
    ];
    expect(latestRuns(runs).get("a")?.run_id).toBe("y");
    expect(latestRuns([...runs].reverse()).get("a")?.run_id).toBe("y");
  });

  it("breaks ties by code-unit id order", () => {
    const g = [grade({ grade_id: "B" }), grade({ grade_id: "a" })];
    expect(latestGrades(g).get("a")?.grade_id).toBe("a");
  });

  it("is null without a grade even when a run exists", () => {
    expect(evidenceKind(undefined, run({ verification_kind: "verified_execution" }))).toBeNull();
  });
});

describe("client 403 handling (B4)", () => {
  const respond = (fetchMock: ReturnType<typeof vi.fn>, message: string) => {
    fetchMock.mockImplementation(async (path: string) => {
      const body = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status });
      if (String(path).includes("bootstrap")) return body({ csrf_token: "c", session_token: "s" });
      return body({ error: { code: "FORGE_SECURITY_ERROR", message } }, 403);
    });
  };

  it("surfaces a non-session 403 without re-bootstrapping", async () => {
    const fetchMock = vi.fn();
    respond(fetchMock, "Unsafe path separator or absolute path: '/etc'");
    vi.stubGlobal("fetch", fetchMock);
    const { ForgeApiClient } = await import("../api/client");
    const c = new ForgeApiClient();
    await expect(c.updateSettings({ timezone: "UTC", daily_minutes: 30 })).rejects.toThrow("Unsafe path");
    const calls = fetchMock.mock.calls.map((x) => String(x[0]));
    expect(calls.filter((p) => p.includes("bootstrap")).length).toBe(1);
    expect(calls.filter((p) => !p.includes("bootstrap")).length).toBe(1);
  });

  it("re-bootstraps once on a CSRF/session rejection", async () => {
    const fetchMock = vi.fn();
    respond(fetchMock, "Missing or invalid X-Forge-Session / X-Forge-CSRF token. Fetch tokens via GET /api/v1/session/bootstrap.");
    vi.stubGlobal("fetch", fetchMock);
    const { ForgeApiClient } = await import("../api/client");
    const c = new ForgeApiClient();
    await expect(c.updateSettings({ timezone: "UTC", daily_minutes: 30 })).rejects.toThrow("X-Forge-Session");
    const calls = fetchMock.mock.calls.map((x) => String(x[0]));
    expect(calls.filter((p) => p.includes("bootstrap")).length).toBe(2);
  });
});
