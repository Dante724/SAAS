// Home on screen: what each role sees, what happens when a block or a whole answer fails,
// stale answers, lazy tabs, snooze, customize with the keyboard, Send all, the chart's keyboard.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../orders/CreateOrderDrawer", () => ({ default: () => <div>create order form</div> }));
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<typeof import("../../lib/shopTime")>()), useShopTz: () => "Asia/Kolkata" }));
const who = vi.hoisted(() => ({ role: "admin", deny: new Set<string>(), owner: true, reportKeys: null as string[] | null }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<typeof import("../../context/Me")>();
  return { ...real, useMe: () => ({ loading: false, refresh: async () => {}, fmt: String, can: (c?: string) => !c || !who.deny.has(c),
    me: { role: who.role, is_owner: who.owner, is_shop_owner: who.owner, permissions: Object.fromEntries([...who.deny].map((k) => [k, false])), report_keys: who.reportKeys, billing: { features: ["reports", "inventory", "time_clock"] } } }) };
});

import HomePage from "./HomePage";
import { useLoad, REFRESH_AFTER_MS } from "./useLoad";
import { setCurrencySymbol } from "../orders/types";

const common = { period: "month", from: "2027-01-01", to: "2027-01-21", previous: { from: "2026-12-01", to: "2026-12-21" }, covers: "shop" };
const P = (value: number | null, previous: number | null, more = {}) => ({ value, previous, ...more });
const overview = () => ({ ...common,
  sentence: { measure: "sales", direction: "up", change_pct: 12, change: 96000, previous_exists: true, driver: { kind: "service", name: "Screen repairs" }, next: { kind: "quotes", count: 4, amount: 86400, to: "/orders?quick=quotes" } },
  measures: ["sales", "profit", "jobs_finished"], jobs: { waiting_to_start: 12, in_progress: 18, ready: 7, urgent: 3, stages: [] }, to_collect: { amount: 12345678, invoices: 14, overdue_amount: 38900 },
  performance: { target: { pct: 70, reached: 912000, target: 1300000, to_go: 388000 }, on_time: P(92, 88), hours_billed: P(86, 86), first_time: P(96, 94) }, watchdog_count: 2, drafts_count: 3 });
const series = () => ({ ...common, points: [10, 20, 30].map((value, i) => ({ date: `2027-01-0${i + 1}`, value })), previous_points: [5, 5, 5, 5].map((value, i) => ({ date: `2026-12-0${i + 1}`, value })), total: 60, previous_to_date: 15, previous_total: 20, forecast: { total: 600, points: [] }, forecast_reason: null, target: 1000 });
const feed = () => ({ ok: true, items: [
  { key: "overdue", kind: "danger", icon: "schedule", count: 3, title: "3 jobs are late", to: "/orders?quick=late" }, { key: "messages", kind: "info", icon: "chat", count: 2, title: "2 customers are waiting for a reply", to: "/orders?quick=messages" },
  { key: "ready", kind: "success", icon: "check", count: 7, title: "7 jobs are ready for pickup", to: "/orders?group=ready" }, { key: "unpaid", kind: "warning", icon: "receipt", count: 5, title: "5 invoices are unpaid", to: "/invoices?status=overdue" }] });
const team = () => ({ ...common, sentence: { most_finished: { id: "e0", name: "Rahul Sharma", count: 31 }, came_back: null },
  people: [{ id: "e0", name: "Rahul Sharma", open: 3, late: 1, finished: 31, billed_hours: 112, clocked_hours: 118, sales: 184000, turnaround_hours: 50, came_back: 0, to: "/orders?assignee=e0&quick=open", finished_to: "/orders?closed_from=2027-01-01&closed_to=2027-01-21&assignee=e0" }], unassigned: { open: 4, late: 1 },
  repair_time: null, held_up: { late_jobs: 5, reasons: [{ key: "start", label: "Waiting to start", jobs: 1 }, { key: "part", label: "Waiting for a part", jobs: 4 }] } });
const business = () => ({ ...common, profit: { value: 238000, previous: 187000, points: series().points, previous_points: series().previous_points },
  sales_types: { total: 100, rows: [{ key: "parts", amount: 38, share_pct: 38, margin_pct: 24 }, { key: "labour", amount: 48, share_pct: 48, margin_pct: 71 }, { key: "counter", amount: 14, share_pct: 14 }] },
  owed: { total: 124500, overdue: 38900, invoices: 14, buckets: [{ key: "not_due", amount: 85600, invoices: 8 }, { key: "1_7", amount: 21400, invoices: 3 }, { key: "8_14", amount: 9800, invoices: 2 }, { key: "15_30", amount: 7700, invoices: 1 }, { key: "30_plus", amount: 0, invoices: 0 }] },
  estimates: { approved: 21, waiting: 6, declined: 3, approved_pct: 70, previous_pct: 64 } });
const drafts = () => ({ items: [{ id: "d1", agent: "collections", customer: "Meera", channel: "sms", recipient: "+1", body: "one" }, { id: "d2", agent: "win_back", customer: "Meera", channel: "sms", recipient: "+1", body: "two" }, { id: "d3", agent: "quote_followup", customer: "Karan", channel: "email", recipient: "k@example.test", body: "three" }] });

type Answer = unknown | (() => unknown) | Promise<unknown>;
let answers: Record<string, Answer> = {};
let calls: { method: string; url: string; body?: any }[] = [];
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const gets = (part: string) => calls.filter((c) => c.method === "GET" && c.url.includes(part));
beforeEach(() => {
  localStorage.clear(); setCurrencySymbol("₹"); who.deny = new Set(); who.owner = true; who.role = "admin"; who.reportKeys = null; calls = [];
  answers = { "/home/overview": overview, "/home/series": series, "/reports/home-feed": feed, "/home/team": team, "/home/business": business, "/sense/brief": { enabled: true, yesterday: { jobs_closed: 6, paid: 100 }, today: { due: 9 }, attention: [] },
    "/sense/agents/drafts": drafts, "/sense/watchdog": { enabled: false }, "/prefs/": { value: null } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = Object.keys(answers).filter((k) => url.includes(k)).sort((a, b) => b.length - a.length)[0];
    if (method === "PATCH" && url.includes("/prefs/")) {   // the server merges one change into the saved layout
      const held = answers["/prefs/"] as { value?: Record<string, any> } | undefined, body = JSON.parse(String(init!.body));
      const value: Record<string, any> = { v: 1, ...(held && typeof held === "object" && held.value ? held.value : {}) };
      for (const [k, v] of Object.entries(body)) {
        if (k !== "snooze") { if (v == null) delete value[k]; else value[k] = v; continue; }
        const lines: Record<string, any> = { ...(value.snooze || {}) };
        for (const [key, s] of Object.entries(v as Record<string, any>)) { if (s == null) delete lines[key]; else lines[key] = s.until === "tomorrow" ? { ...s, until: "2027-01-22T00:30:00Z" } : s; }
        if (Object.keys(lines).length) value.snooze = lines; else delete value.snooze;
      }
      answers["/prefs/"] = { value };
      return reply({ ok: true, value });
    }
    if (method !== "GET" && !(hit && url.includes("/sense/"))) return reply({ ok: true });
    let a = hit ? answers[hit] : {};
    if (typeof a === "function") a = (a as () => unknown)();
    a = await a;
    return a === "FAIL" ? reply({ detail: "boom" }, 500) : reply(a);
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });
const show = () => render(<MemoryRouter><HomePage /></MemoryRouter>);

describe("Overview", () => {
  it("shows the sentence, the chart, the top three, the rings and the figures, each with its link", async () => {
    show();
    expect(await screen.findByText("Sales are up 12% this month, mostly from Screen repairs.")).toBeTruthy();
    const needs = await screen.findByRole("region", { name: "Needs you" });
    await within(needs).findByText("3 jobs are late");
    expect(within(needs).queryByText("5 invoices are unpaid")).toBeNull();                   // only the top three
    expect(within(needs).getByRole("button", { name: "See all 4" })).toBeTruthy();
    expect(within(needs).getByRole("link", { name: "Reassign: 3 jobs are late" }).getAttribute("href")).toBe("/orders?quick=late");
    expect(screen.getByRole("img", { name: /^Fixed first time: 96%, up from 94%/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /^Monthly target: 70%/ })).toBeTruthy();
    expect(screen.getByRole("link", { name: /^To collect: ₹12,345,678/ }).getAttribute("href")).toBe("/invoices?status=unpaid");
    expect(screen.getByRole("link", { name: /^Waiting to start: 12/ }).getAttribute("href")).toBe("/orders?group=new");
    expect(await screen.findByText("On track for ₹600")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Business" })).toBeTruthy(); expect(screen.getByRole("tab", { name: "Team" })).toBeTruthy();
  });
  it("loads a tab only when it is opened, with the same period", async () => {
    const u = userEvent.setup();
    show();
    await screen.findByText(/Sales are up/);
    expect(gets("/home/team")).toHaveLength(0); expect(gets("/home/business")).toHaveLength(0);
    await u.selectOptions(screen.getByRole("combobox", { name: "Period" }), "7d");
    await waitFor(() => expect(gets("/home/overview").at(-1)!.url).toContain("period=7d"));
    await u.click(screen.getByRole("tab", { name: "Team" }));
    await screen.findByText("Rahul finished the most jobs.");
    expect(gets("/home/team").at(-1)!.url).toContain("period=7d");
    expect(gets("/home/business")).toHaveLength(0);
  });
  it("the chart reads out each day from the keyboard and has a text summary", async () => {
    const u = userEvent.setup();
    show();
    const chart = await screen.findByRole("slider", { name: /Sales/ });
    chart.focus();
    await u.keyboard("{Home}");
    expect(chart.getAttribute("aria-valuetext")).toMatch(/₹10/);
    await u.keyboard("{ArrowRight}");
    expect(chart.getAttribute("aria-valuetext")).toMatch(/₹30/);            // running total: 10 + 20
    expect(document.getElementById(chart.getAttribute("aria-describedby")!)!.textContent).toMatch(/₹60/);
  });
});

describe("rights", () => {
  it("a missing field leaves its block out, and the tabs with nothing in them are not there", async () => {
    who.owner = false; who.deny = new Set(["can_view_finance", "can_view_reports"]);
    const o = overview();
    answers["/home/overview"] = { ...common, sentence: { ...o.sentence, measure: "jobs", change: 7, driver: null, next: null }, measures: ["jobs_finished"], jobs: o.jobs, performance: { on_time: o.performance.on_time } };
    show();
    await screen.findByRole("link", { name: /^Ready for pickup: 7/ });
    expect(screen.queryByText("To collect")).toBeNull();
    expect(screen.queryByRole("img", { name: /Monthly target/ })).toBeNull();
    expect(screen.getAllByRole("img", { name: /%/ })).toHaveLength(1);                       // one ring, not four with gaps
    expect(screen.queryByRole("tab", { name: "Business" })).toBeNull(); expect(screen.queryByRole("tab", { name: "Team" })).toBeNull();
    await waitFor(() => expect(gets("/home/series").at(-1)!.url).toContain("measure=jobs_finished"));
    expect(screen.queryByRole("button", { name: "Sales" })).toBeNull();
    expect(screen.queryByText(/Watchdog/)).toBeNull();
    expect(document.body.textContent).not.toMatch(/₹/);
  });
  it("a number whose list this person can't open is plain text, not a link", async () => {
    who.owner = false; who.deny = new Set(["can_view_invoices"]);
    show();
    await screen.findByText("To collect");
    expect(screen.queryByRole("link", { name: /^To collect/ })).toBeNull();
    expect(screen.getByText("₹12,345,678")).toBeTruthy();
  });
  it("a technician gets their own jobs and numbers, and no shop money", async () => {
    who.owner = false; who.deny = new Set(["can_view_finance", "can_view_reports", "can_create_tickets"]);
    answers["/home/overview"] = { ...common, covers: "own", sentence: null, measures: ["jobs_finished"], my_jobs: [{ id: "o1", number: "WO-1204", item: "iPhone 14 Pro", work: "Screen", stage: "in_progress", stage_label: "In repair", due_at: null, late: true, urgent: false }] };
    answers["/home/mine"] = { ...common, covers: "own", finished: P(23, 19), points: series().points, previous_points: [], on_time: P(94, 90), hours_billed: P(88, 84), first_time: P(96, 96) };
    show();
    expect((await screen.findByRole("link", { name: /WO-1204/ })).getAttribute("href")).toBe("/orders?open=o1");
    expect(screen.getByText("Late")).toBeTruthy();
    await screen.findByRole("img", { name: /^Fixed first time: 96%/ });
    expect(screen.queryByRole("button", { name: "Order" })).toBeNull();
    expect(gets("/home/series")).toHaveLength(0);
  });
});

describe("failures", () => {
  it("a failed answer shows Try again, never zeros or an all-clear, and the rest still loads", async () => {
    const u = userEvent.setup();
    answers["/home/overview"] = "FAIL"; answers["/reports/home-feed"] = "FAIL";
    show();
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Needs you" })).getByRole("button", { name: "Try again" })).toBeTruthy());
    const needs = screen.getByRole("region", { name: "Needs you" });
    expect(within(needs).queryByText(/Nothing needs you/)).toBeNull();
    expect(within(screen.getByRole("region", { name: "Trend" })).getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("Waiting to start")).toBeNull();
    expect(screen.queryByText(/^0$/)).toBeNull();
    answers["/reports/home-feed"] = feed;
    await u.click(within(needs).getByRole("button", { name: "Try again" }));
    await within(needs).findByText("3 jobs are late");
    expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);  // overview still failed, alone
  });
  it("one failed block fails alone", async () => {
    answers["/home/overview"] = { ...overview(), performance: { error: true } };
    show();
    await screen.findByRole("link", { name: /^Waiting to start: 12/ });
    expect(within(screen.getByRole("region", { name: "Performance" })).getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByRole("img", { name: /Done on time/ })).toBeNull();
  });
  it("Watchdog switched off is not an all-clear", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("button", { name: /Watchdog/ }));
    expect(await screen.findByText(/Watchdog is switched off, so nothing was checked/)).toBeTruthy();
    expect(screen.queryByText(/Nothing unusual/)).toBeNull();
  });
});

describe("stale answers and quiet refresh", () => {
  const defer = <T,>() => { let ok!: (v: T) => void, no!: (e: unknown) => void; const p = new Promise<T>((a, b) => { ok = a; no = b; }); return { p, ok, no }; };
  it("an older answer that arrives late doesn't overwrite the newer one", async () => {
    const a = defer<string>(), b = defer<string>();
    const { result, rerender } = renderHook(({ k }) => useLoad(k, () => (k === "a" ? a.p : b.p)), { initialProps: { k: "a" } });
    rerender({ k: "b" });
    await act(async () => { b.ok("new"); });
    await act(async () => { a.ok("old"); });
    expect(result.current.data).toBe("new");
  });
  it("a failure is an error with no data; reload tries again", async () => {
    let n = 0;
    const { result } = renderHook(() => useLoad("k", () => (n++ === 0 ? Promise.reject(new Error("x")) : Promise.resolve("ok"))));
    await waitFor(() => expect(result.current.error).toBe(true));
    expect(result.current.data).toBeNull();
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.data).toBe("ok"));
    expect(result.current.error).toBe(false);
  });
  it("refreshes quietly on focus after a minute, and keeps the numbers if that refresh fails", async () => {
    let n = 0, fail = false;
    const { result } = renderHook(() => useLoad("k", () => (fail ? Promise.reject(new Error("x")) : Promise.resolve(++n))));
    await waitFor(() => expect(result.current.data).toBe(1));
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(n).toBe(1);                                                        // too soon
    const now = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(now + REFRESH_AFTER_MS + 1000);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    await waitFor(() => expect(result.current.data).toBe(2));
    expect(result.current.loading).toBe(false);
    fail = true;
    vi.spyOn(Date, "now").mockReturnValue(now + 3 * REFRESH_AFTER_MS);
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(result.current.data).toBe(2); expect(result.current.error).toBe(false);
    vi.restoreAllMocks();
  });
  it("no key, no request", () => {
    const f = vi.fn(() => Promise.resolve(1));
    const { result } = renderHook(() => useLoad(null, f));
    expect(f).not.toHaveBeenCalled(); expect(result.current.loading).toBe(false);
  });
});

describe("Needs you: snooze", () => {
  it("snoozes a row through the layout store, lets the next one up, and brings it back", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const panel = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(panel).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(panel).getByRole("button", { name: "Until tomorrow" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.url.includes("/prefs/listview%3Ahome") && c.body?.snooze?.overdue?.count === 3)).toBe(true));
    const card = screen.getByRole("region", { name: "Needs you" });
    await waitFor(() => expect(within(card).queryByText("3 jobs are late")).toBeNull());
    expect(within(card).getByText("5 invoices are unpaid")).toBeTruthy();
    await u.click(within(panel).getByRole("button", { name: "Bring back" }));
    await waitFor(() => expect(within(card).getByText("3 jobs are late")).toBeTruthy());
  });
  it("a snoozed row is back when its number has grown", async () => {
    answers["/prefs/"] = { value: { v: 1, snooze: { overdue: { until: new Date(Date.now() + 864e5).toISOString(), count: 2 }, messages: { until: new Date(Date.now() + 864e5).toISOString(), count: 2 } } } };
    show();
    const card = await screen.findByRole("region", { name: "Needs you" });
    await within(card).findByText("5 invoices are unpaid");
    expect(within(card).getByText("3 jobs are late")).toBeTruthy();                              // 3 is more than the 2 it was snoozed at
    expect(within(card).queryByText("2 customers are waiting for a reply")).toBeNull();
  });
});

describe("Needs you: small lists and the server's own snooze marks", () => {
  it("has no See all under two rows that are both on screen", async () => {
    answers["/reports/home-feed"] = { ok: false, items: feed().items.slice(0, 2) };
    show();
    const card = await screen.findByRole("region", { name: "Needs you" });
    await within(card).findByText("3 jobs are late");
    expect(within(card).queryByRole("button", { name: /See all|Snoozed/ })).toBeNull();
  });
  it("hides a row the server marks as put away, and offers the way back", async () => {
    answers["/reports/home-feed"] = { ok: false, items: feed().items.slice(0, 2).map((it, i) => ({ ...it, snoozed: i === 0 })) };
    show();
    const card = await screen.findByRole("region", { name: "Needs you" });
    await within(card).findByText("2 customers are waiting for a reply");
    expect(within(card).queryByText("3 jobs are late")).toBeNull();
    expect(within(card).getByRole("button", { name: "Snoozed" })).toBeTruthy();
  });
});

describe("Hours by week", () => {
  it("is asked for and shown only when switched on", async () => {
    const u = userEvent.setup();
    answers["/prefs/"] = { value: { v: 1, shown: ["hours_weeks"] } };
    answers["/home/team"] = { ...team(), hours_weeks: [{ from: "2027-01-04", billed: 60, clocked: 80 }, { from: "2027-01-11", billed: 90, clocked: 120 }] };
    show();
    await u.click(await screen.findByRole("tab", { name: "Team" }));
    expect(await screen.findByRole("heading", { name: "75% of clocked hours were billed over the last 2 weeks" })).toBeTruthy();
    expect(gets("/home/team").at(-1)!.url).toContain("extras=hours_weeks");
  });
});

describe("Send all", () => {
  it("asks first, saying how many people get a message, and tells when it fails", async () => {
    const u = userEvent.setup();
    answers["/sense/agents/drafts/approve"] = "FAIL";
    show();
    await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    const ask = await screen.findByRole("alertdialog").catch(() => screen.findByRole("dialog", { name: /Send 3 messages/ }));
    expect(ask.textContent).toMatch(/3 messages will go to 2 people/);
    expect(calls.some((c) => c.method === "POST" && c.url.includes("/approve"))).toBe(false);
    await u.click(within(ask).getByRole("button", { name: "Send all" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Nothing was sent/);
    expect(screen.getByText("one")).toBeTruthy();                                               // still there to send again
  });
});

describe("Customize", () => {
  it("moves and hides blocks with the keyboard and saves through the layout store", async () => {
    const u = userEvent.setup();
    show();
    await screen.findByText(/Sales are up/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    const d = await screen.findByRole("dialog", { name: "Customize Home" });
    const up = within(d).getByRole("button", { name: "Move Figures up" });
    up.focus(); await u.keyboard("{Enter}");
    await u.click(within(d).getByRole("switch", { name: "Show Chart" }));
    await u.click(within(d).getByRole("switch", { name: "Show Open jobs by stage" }));
    expect(within(d).getByRole("switch", { name: "Show Needs you" })).toHaveProperty("disabled", true);
    await u.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Customize Home" })).toBeNull());
    expect(calls.some((c) => c.method === "PUT" && c.url.includes("/prefs/"))).toBe(false);      // one merged change, never the whole layout
    const put = calls.filter((c) => c.method === "PATCH" && c.url.includes("/prefs/")).at(-1)!.body;
    expect(put.hidden).toEqual(["chart"]); expect(put.shown).toEqual(["stages"]);
    expect(put.order.indexOf("figures")).toBeLessThan(put.order.indexOf("performance"));
    expect(screen.queryByRole("slider")).toBeNull();                                            // the chart is gone from Home
    expect(calls.some((c) => c.url.includes("/home/target"))).toBe(false);                       // the target wasn't touched
  });
  it("only the owner gets the monthly target, and it saves to the shop", async () => {
    const u = userEvent.setup();
    show();
    await screen.findByText("On track for ₹600");
    await u.click(screen.getByRole("button", { name: "Customize" }));
    const field = await screen.findByRole("textbox", { name: "Monthly target" });
    expect((field as HTMLInputElement).value).toBe("1,300,000");                 // from overview's target, with separators until it is edited
    await u.clear(field); await u.type(field, "1500000");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.includes("/home/target") && c.body.amount === 1500000)).toBe(true));
  });
  it("a manager has no target field; a failed save stays open and says so", async () => {
    const u = userEvent.setup();
    who.owner = false;
    answers["/home/overview"] = { ...overview(), watchdog_count: undefined };
    show();
    await screen.findByText(/Sales are up/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    const d = await screen.findByRole("dialog", { name: "Customize Home" });
    expect(within(d).queryByRole("textbox", { name: "Monthly target" })).toBeNull();
    await u.click(within(d).getByRole("switch", { name: "Show Figures" }));
    vi.stubGlobal("fetch", vi.fn(async () => reply({ detail: "no" }, 500)));
    await u.click(within(d).getByRole("button", { name: "Save" }));
    expect((await within(d).findByRole("alert")).textContent).toMatch(/didn't save/);
  });
});

describe("Team and Business", () => {
  it("Team: five columns, the row opens for more, and the quality cards answer in plain words", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("tab", { name: "Team" }));
    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Person", "Open", "Late", "Finished", "Hours billed, % of clocked"]);
    expect(within(table).getByRole("link", { name: /Rahul Sharma: 3 open/ }).getAttribute("href")).toBe("/orders?assignee=e0&quick=open");
    expect(within(table).queryByText(/Repair time/)).toBeNull();
    await u.click(within(table).getByRole("button", { name: /Rahul Sharma/ }));
    expect(within(table).getByText("Repair time")).toBeTruthy(); expect(within(table).getByText("₹184,000")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Most late jobs were held up by: Waiting for a part" })).toBeTruthy();   // sorted: the biggest reason is the answer
    expect(screen.getByRole("heading", { name: /Not enough finished jobs yet/ })).toBeTruthy();
    expect(screen.queryByText("Usual range")).toBeNull();
    expect(document.body.textContent).not.toMatch(/sigma|defect|pareto|control limit/i);
  });
  it("Business: each card's title is the answer", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByRole("heading", { name: "Profit is ₹238,000, up 27%" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /^Most money comes from lab/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "₹38,900 is overdue" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "7 of 10 estimates get approved" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open overdue invoices" }).getAttribute("href")).toBe("/invoices?status=overdue");
  });
});

describe("what the server changed", () => {
  it("too few jobs to compare: only the next thing is said, and it opens its list", async () => {
    answers["/home/overview"] = { ...overview(), sentence: { measure: "sales", direction: null, change_pct: null, change: 0, previous_exists: true, driver: null, next: { kind: "late", count: 2, to: "/orders?quick=late" } } };
    show();
    expect((await screen.findByRole("link", { name: "2 jobs are late." })).getAttribute("href")).toBe("/orders?quick=late");
    expect(screen.queryByText(/Sales are/)).toBeNull();
  });
  it("nothing to say is a calm line, and a shop with no target has no target ring", async () => {
    const o = overview();
    answers["/home/overview"] = { ...o, sentence: null, performance: { on_time: o.performance.on_time, first_time: P(96, 94, { came_back: 2, finished: 50, watching: 12 }) } };
    show();
    expect(await screen.findByText(/^Nothing to report yet this month/)).toBeTruthy();
    expect(screen.queryByRole("img", { name: /^Monthly target/ })).toBeNull();
    // recent jobs can still come back: the hover says so
    expect(screen.getByRole("link", { name: /^Fixed first time: 96%/ }).getAttribute("title")).toBe("2 came back of 50 finished. 12 jobs are still inside 30 days and can still come back, so this can fall.");
  });
  it("the tabs are the ones the server lists, and My numbers shows the person's own figures", async () => {
    const u = userEvent.setup();
    who.role = "technician"; who.owner = false;
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "mine"] };
    answers["/home/mine"] = { ...common, covers: "own", unit: "day", finished: P(4, 2), points: series().points, previous_points: series().previous_points, on_time: P(90, 80), first_time: P(100, 100, { came_back: 0, finished: 4, watching: 4 }) };
    show();
    await screen.findByRole("tab", { name: "My numbers" });
    expect(screen.queryByRole("tab", { name: "Business" })).toBeNull(); expect(screen.queryByRole("tab", { name: "Team" })).toBeNull();
    expect(gets("/home/mine")).toHaveLength(0);
    await u.click(screen.getByRole("tab", { name: "My numbers" }));
    expect(await screen.findByRole("heading", { name: "Jobs you finished" })).toBeTruthy();
    expect(screen.getByRole("img", { name: /^Done on time: 90%/ })).toBeTruthy();
  });
  it("Business: the rest row keeps the types adding up, and work not invoiced stands with the money owed", async () => {
    const u = userEvent.setup();
    const b = business();
    answers["/home/business"] = { ...b,
      sales_types: { total: 110, rows: [...b.sales_types.rows.map((r) => ({ ...r, share_pct: null })), { key: "other", label: "Fees and rounding", amount: 10, share_pct: null }] },
      owed: { ...b.owed, total: 130500, not_invoiced: { amount: 6000, jobs: 3 } } };
    show();
    await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByText("Fees and rounding")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /^Most money comes from lab/ })).toBeTruthy();   // never "from other"
    expect(document.body.textContent).not.toMatch(/NaN|null%/);
    expect(screen.getByText(/^Not invoiced yet, 3 jobs:/).textContent).toBe("Not invoiced yet, 3 jobs: ₹6,000");
  });
  it("Team: nobody's finished jobs show, a held-up reason is not a link, and missing history is said in numbers", async () => {
    const u = userEvent.setup();
    const t = team();
    answers["/home/team"] = { ...t, report_to: "/reports?report=technicians&basis=earned", unassigned: { open: 0, late: 0, finished: 6 },
      repair_time: { average_days: 2.5, previous_days: 2, usual: null, points: [1, 2, 3].map((d) => ({ date: `2027-01-0${d}`, days: d, jobs: 2 })), unusual: [], history: { days: 12, jobs: 30, needed_days: 20, needed_jobs: 30 } } };
    show();
    await u.click(await screen.findByRole("tab", { name: "Team" }));
    const table = await screen.findByRole("table");
    expect(within(within(table).getByText("Nobody yet").closest("tr")!).getByText("6")).toBeTruthy();
    expect(screen.getByText("The usual range shows after 8 more days of history.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Open late jobs" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Waiting for a part" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open Technician performance" }).getAttribute("href")).toBe("/reports?report=technicians&basis=earned");
  });
});

describe("My numbers", () => {
  it("is there for whoever the server lists it for, whatever their role, and for nobody else", async () => {
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "business", "team", "mine"] };
    const first = show();
    await screen.findByRole("tab", { name: "Team" });
    expect(screen.getByRole("tab", { name: "My numbers" })).toBeTruthy();
    first.unmount();
    who.role = "technician";
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "business", "team"] };
    show();
    await screen.findByRole("tab", { name: "Team" });
    expect(screen.queryByRole("tab", { name: "My numbers" })).toBeNull();
  });
});
