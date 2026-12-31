// Starting another job: pause, run together, or ask. And the seconds shown while jobs share time.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const get = vi.fn(), post = vi.fn();
vi.mock("../api/client", () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) } }));
import { liveSec, startJob, type ClockEntry } from "./jobClock";

const e = (n: number, extra: Partial<ClockEntry> = {}): ClockEntry =>
  ({ id: `e${n}`, category: "job", order_id: `o${n}`, order_number: `WO-${n}`, started_at: "2026-12-29T10:00:00Z", duration_sec: 60, ...extra });
const clock = (when_another: string, running: ClockEntry[], max_jobs = 2) => ({ active: running[0] || null, running, paused: [], when_another, max_jobs });

beforeEach(() => { get.mockReset(); post.mockReset().mockResolvedValue({ paused_jobs: [] }); });
afterEach(() => { document.body.innerHTML = ""; });

describe("startJob", () => {
  it("doesn't ask when the shop pauses, and says what was paused", async () => {
    get.mockResolvedValue(clock("pause", [e(1)]));
    post.mockResolvedValue({ paused_jobs: ["WO-1"] });
    expect(await startJob({ order_id: "o2" }, "WO-2")).toBe("Paused WO-1. Started WO-2.");
    expect(post).toHaveBeenCalledWith("/timeclock/start?switch=true", { category: "job", order_id: "o2" });
  });

  it.each([["Pause WO-1", "pause"], ["Run both", "keep"]])("asks, and sends the answer: %s", async (button, answer) => {
    get.mockResolvedValue(clock("ask", [e(1)]));
    let done: Promise<string | null>;
    await act(async () => { done = startJob({ order_id: "o2" }, "WO-2"); });
    expect(await screen.findByRole("dialog", { name: "WO-1 is still running" })).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: button }));
    await done!;
    expect(post.mock.calls[0][1]).toEqual({ category: "job", order_id: "o2", others: answer });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("starts nothing when the person cancels", async () => {
    get.mockResolvedValue(clock("ask", [e(1)]));
    let done: Promise<string | null>;
    await act(async () => { done = startJob({ order_id: "o2" }, "WO-2"); });
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await done!).toBeNull();
    expect(post).not.toHaveBeenCalled();
  });

  it("at the most jobs allowed, offers to pause only the oldest", async () => {
    get.mockResolvedValue(clock("ask", [e(2), e(1)]));
    await act(async () => { void startJob({ order_id: "o3" }, "WO-3"); });
    expect(await screen.findByRole("dialog", { name: "WO-1 and WO-2 are still running" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause both" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pause only WO-1" }));
    await waitFor(() => expect(post.mock.calls[0][1].others).toBe("keep"));
  });

  it("doesn't ask about a break or a general timer", async () => {
    get.mockResolvedValue(clock("ask", [e(1, { order_id: null, order_number: null, category: "break" })]));
    await startJob({ task_id: "t1" }, "Order parts");
    expect(post).toHaveBeenCalledWith("/timeclock/start?switch=true", { category: "task", task_id: "t1" });
  });
});

describe("liveSec", () => {
  it("shares each second between the running jobs", () => {
    expect(liveSec(e(1), { running: [e(1)] }, 30)).toBe(90);
    expect(liveSec(e(1), { running: [e(1), e(2)] }, 30)).toBe(75);
    expect(liveSec(e(1, { day_sec: 600 }), { running: [e(1)] }, 30)).toBe(630);
    expect(liveSec(e(1, { left_sec: 10 }), { running: [e(1)] }, 30)).toBe(70);      // it is stopped at 12 h
  });
});
