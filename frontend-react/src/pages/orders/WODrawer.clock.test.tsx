// The clocks of an open job, end to end: a line's clock and the Timer send the right requests, the
// job is read again after each, and nothing about clocking shows when the shop turned it off.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const who = vi.hoisted(() => ({ me: {} as any, denied: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: who.me, can: (c?: string) => !who.denied.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true, Gate: ({ children }: any) => <>{children}</>,
}));
vi.mock("../../components/sense/Sense", () => ({ DeferredWork: () => null, MarginNote: () => null, ReadyWhy: () => null, ServiceDue: () => null, TogetherChips: () => null }));

import WODrawer from "./WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const work = (id: string, description: string, extra: any = {}) => ({ id, kind: "service", line_type: "labour", description, qty: 1, unit_price: 40, total: 40, booked_hours: 1, ...extra });
const row = (over: any) => ({ employee_id: "e1", name: "Ben Hall", order_line_id: "l1", total_seconds: 1512, running: false, paused: false, entry_ids: [], jobs: 1, ...over });
let people: any[], lines: any[], estimate: boolean, calls: { m: string; url: string; body?: any }[];

async function open(tab = true) {
  const order: any = { id: "o1", order_number: "WO-00012", status: "in_work", priority: 0, total: 80, is_estimate: estimate, lines, client: { id: "c1", name: "Dana" } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const m = init?.method || "GET";
    calls.push({ m, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (m === "GET" && url.includes("/statuses")) return reply({ items: [{ id: "s1", key: "in_work", name: "In work", status_group: "in_progress", sort_order: 1 }] });
    if (m === "GET" && url.endsWith("/orders/o1")) return reply(order);
    if (url.endsWith("/orders/o1/labor")) return reply({ total_seconds: 1512, running: false, by_employee: [], by_line: [], entries: [{ id: "auto1", employee_id: "e1", running: false }], people });
    if (url.includes("/memberships/")) return reply({ plans: [] });
    if (url.endsWith("/timeclock/active")) return reply({ active: null, running: [], paused: [], when_another: "pause", max_jobs: 2 });
    return reply({ items: [] });
  }));
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  if (tab) await userEvent.click(await screen.findByRole("tab", { name: /Work & parts/ }));
  await waitFor(() => expect(calls.some((c) => c.url.endsWith("/labor"))).toBe(true));
}
const posts = () => calls.filter((c) => c.m === "POST" && c.url.includes("/timeclock/"));
const reads = () => calls.filter((c) => c.url.endsWith("/labor")).length;
beforeEach(() => {
  who.me = { id: "e1", name: "Ben", currency: "$", features: ["time_clock", "inventory"] }; who.denied = new Set();
  people = []; calls = []; estimate = false; lines = [work("l1", "Bench work"), work("l2", "Cleaning")];
});
afterEach(() => vi.unstubAllGlobals());

describe("the clocks of an open job", () => {
  it("clocks in to one line, and reads the job's time again", async () => {
    await open();
    const b = await screen.findByRole("button", { name: "Clock in to Bench work" });
    const before = reads();
    people = [row({ running: true, entry_ids: ["t1"] })];
    await userEvent.click(b);
    expect(await screen.findByRole("button", { name: "Pause Bench work" })).toBeInTheDocument();
    expect(posts()[0].body).toMatchObject({ order_id: "o1", order_line_id: "l1", category: "job" });
    expect(reads()).toBeGreaterThan(before);
  });

  it("pauses and clocks out through the clock's own requests", async () => {
    people = [row({ running: true, entry_ids: ["t1"] })];
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "Pause Bench work" }));
    await waitFor(() => expect(posts().some((c) => c.url.endsWith("/timeclock/entries/t1/stop?pause=true"))).toBe(true));
    await userEvent.click(await screen.findByRole("button", { name: "Clock out of Bench work" }));
    await waitFor(() => expect(posts().some((c) => c.url.endsWith("/timeclock/entries/t1/stop"))).toBe(true));
  });

  it("the Timer asks which line, and starts the one picked", async () => {
    await open(false);
    await userEvent.click(await screen.findByRole("button", { name: /^Timer/ }));
    await userEvent.click(within(screen.getByRole("menu", { name: "What are you working on?" })).getByRole("menuitem", { name: /Cleaning/ }));
    await waitFor(() => expect(posts()[0]?.body).toMatchObject({ order_id: "o1", order_line_id: "l2" }));
  });

  it("a line billed from tracked time has no clock and is not asked about", async () => {
    lines = [work("l1", "Bench work"), work("l9", "Labor (tracked time)", { ref_id: "auto1" })];
    await open();
    await screen.findByRole("button", { name: "Clock in to Bench work" });
    expect(screen.queryByRole("button", { name: /tracked time\)$/, description: /Clock/ })).toBeNull();
    expect(screen.queryByRole("group", { name: /Clock for Labor/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /^Timer/ }));
    await waitFor(() => expect(posts()[0]?.body).toMatchObject({ order_line_id: "l1" }));
    expect(screen.queryByRole("menu", { name: "What are you working on?" })).toBeNull();
  });

  it.each([["the shop turned job timers off", () => { who.me.clock_wo_enabled = false; }], ["a view-only role", () => { who.denied.add("can_edit_tickets"); }]])(
    "%s: time to read, nothing to press", async (_, set) => {
      set();
      people = [row({ running: true, employee_id: "e2", name: "Ola Berg", entry_ids: ["t2"] })];
      await open();
      expect(await screen.findByText("Ola")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^(Clock in|Clock out|Pause|Resume|Timer|Stop your timer)/ })).toBeNull();
    });

  it("an estimate has no clock", async () => {
    estimate = true;
    await open();
    await screen.findByRole("heading", { name: "Bench work" });
    expect(screen.queryByRole("button", { name: /^(Clock in|Timer)/ })).toBeNull();
  });

  it("reads the clock again when the person comes back to the window, and does not poll", async () => {
    await open();
    await screen.findByRole("button", { name: "Clock in to Bench work" });
    const before = reads();
    await new Promise((r) => setTimeout(r, 1200));
    expect(reads()).toBe(before);
    people = [row({ running: true, employee_id: "e2", name: "Ola Berg", entry_ids: ["t2"] })];
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(await screen.findByText("Ola")).toBeInTheDocument();
  });
});
