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
afterEach(() => {
  // A confirm box left open by one test must not be found by the next.
  document.querySelectorAll('[role="alertdialog"]').forEach((d) => { const b = [...d.querySelectorAll("button")].find((x) => x.textContent === "Cancel"); act(() => { b?.click(); }); });
  vi.unstubAllGlobals(); vi.useRealTimers();
});
const show = () => render(<MemoryRouter><HomePage /></MemoryRouter>);
import { landingRedirect, rememberHome, stayedOnHome } from "./landing";
import { snoozeUntil } from "./layout";
import { peopleIn } from "./ReviewPanel";
import { shortMoney } from "./words";
const puts = (p: string) => calls.filter((c) => c.method === "PUT" && c.url.includes(p));
const patches = () => calls.filter((c) => c.method === "PATCH" && c.url.includes("/prefs/"));
const KEY = "listview:home";
describe("PROBE", () => {
  it("P1 server says snoozed:false; snoozing takes the row away at once", async () => {
    const u = userEvent.setup();
    answers["/reports/home-feed"] = { ok: false, items: feed().items.map((i) => ({ ...i, snoozed: false })) };
    show();
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const d = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(d).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(d).getByRole("button", { name: "Until tomorrow" }));
    await waitFor(() => expect(patches().length).toBe(1));
    await new Promise((r) => setTimeout(r, 100));
    expect(within(d).queryByRole("link", { name: /3 jobs are late/ })).toBeNull();
  });
  it("P2 Customize opened before overview answered doesn't clear the target", async () => {
    const u = userEvent.setup();
    let go!: (v: unknown) => void; answers["/home/overview"] = new Promise((r) => { go = r; });
    show();
    await u.click(screen.getByRole("button", { name: "Customize" }));
    const d = await screen.findByRole("dialog", { name: "Customize Home" });
    await act(async () => { go(overview()); });
    await screen.findByText(/Sales are up/);
    await u.click(within(d).getByRole("switch", { name: "Show Open jobs by stage" }));
    await u.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches().length).toBe(1));
    expect(puts("/home/target").map((c) => c.body)).toEqual([]);
  });
  it("P2b Customize from the Business tab shows the target", async () => {
    const u = userEvent.setup(); show();
    await screen.findByText(/Sales are up/);
    await u.click(screen.getByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    expect(((await screen.findByRole("textbox", { name: "Monthly target" })) as HTMLInputElement).value).toBe("1,300,000");
  });
  it("P3 my_jobs failed is not 'no jobs due'", async () => {
    who.owner = false; who.role = "technician";
    answers["/home/overview"] = { ...common, covers: "own", sentence: null, measures: ["jobs_finished"], my_jobs: { error: true } };
    show();
    await screen.findByText("My jobs today");
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.queryByText("No jobs are due for you today.")).toBeNull();
  });
  it("P4 mine.finished failed is not 'no jobs finished'", async () => {
    const u = userEvent.setup(); who.role = "technician";
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "mine"] };
    answers["/home/mine"] = { ...common, finished: { error: true }, on_time: { error: true } };
    show();
    await u.click(await screen.findByRole("tab", { name: "My numbers" }));
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.queryByText(/No jobs with your name on them were finished/)).toBeNull();
  });
  it("P5 next person with no saved layout doesn't start on the last person's tab and period", async () => {
    localStorage.setItem(KEY, JSON.stringify({ v: 1, tab: "business", period: "today", snooze: { overdue: { never: true } } }));
    answers["/prefs/"] = { value: {} };
    show();
    await waitFor(() => expect(gets("/prefs/").length).toBe(1));
    await new Promise((r) => setTimeout(r, 150));
    expect((screen.getByRole("combobox", { name: "Period" }) as HTMLSelectElement).value).toBe("month");
    expect(screen.getByRole("tab", { name: "Overview" }).getAttribute("aria-selected")).toBe("true");
  });
  it("P5b prefs fail: nothing is saved over a layout that couldn't be read, and the last person's snoozes go nowhere", async () => {
    const u = userEvent.setup();
    localStorage.setItem(KEY, JSON.stringify({ v: 1, hidden: ["chart"], snooze: { overdue: { never: true } } }));
    answers["/prefs/"] = "FAIL";
    show();
    await u.click(await screen.findByRole("button", { name: "Customize" }));
    const d = await screen.findByRole("dialog", { name: "Customize Home" });
    expect(await within(d).findByText(/Your saved Home didn't load/)).toBeTruthy();
    expect((within(d).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(d).queryByRole("switch")).toBeNull();
    // The line is back: it loads, and the save goes on top of what the server holds, without the old snoozes.
    answers["/prefs/"] = { value: { v: 1, shown: ["stages"] } };
    await u.click(within(d).getByRole("button", { name: "Try again" }));
    await u.click(await screen.findByRole("switch", { name: "Show Figures" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches().length).toBe(1));
    expect(patches()[0].body).toEqual({ hidden: ["figures"] });                 // only what was changed: the server's "stages" and snoozes are its own
    expect(puts("/prefs/")).toHaveLength(0);
    expect(localStorage.getItem(KEY)).toBeNull();
  });
  it("Customize opened before the saved layout arrived waits for it, then saves on top of it", async () => {
    const u = userEvent.setup();
    let go!: (v: unknown) => void; answers["/prefs/"] = new Promise((r) => { go = r; });
    show();
    await u.click(await screen.findByRole("button", { name: "Customize" }));
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => { go({ value: { v: 1, shown: ["stages"], snooze: { ready: { never: true } } } }); });
    expect((await screen.findByRole("switch", { name: "Show Open jobs by stage" })).getAttribute("aria-checked")).toBe("true");
    await u.click(screen.getByRole("switch", { name: "Show Figures" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches().length).toBe(1));
    expect(patches()[0].body).toEqual({ hidden: ["figures"] });
    expect(puts("/prefs/")).toHaveLength(0);
  });
  it("P6 two devices: a save here keeps what was saved on the other", async () => {
    const u = userEvent.setup();
    show();
    await screen.findByText("Waiting to start");
    answers["/prefs/"] = { value: { v: 1, hidden: ["figures"], snooze: { ready: { never: true } } } };   // saved elsewhere meanwhile
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const d = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(d).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(d).getByRole("button", { name: "Until tomorrow" }));
    await waitFor(() => expect(patches().length).toBe(1));
    expect(patches()[0].body).toEqual({ snooze: { overdue: { until: "tomorrow", count: 3 } } });   // one line: nothing of the other device's is sent back
    expect(puts("/prefs/")).toHaveLength(0);
    await waitFor(() => expect(screen.queryByText("Waiting to start")).toBeNull());               // and what the other device hid is hidden here now
  });
  it("P7 custom dates in the past don't call the last day Today", async () => {
    answers["/home/series"] = { ...series(), period: "custom", from: "2026-11-01", to: "2026-11-10", points: Array.from({ length: 10 }, (_, i) => ({ date: `2026-11-${String(i + 1).padStart(2, "0")}`, value: 5 })), forecast: null, forecast_reason: "not_this_month", target: null };
    show();
    await screen.findByRole("slider", { name: /Sales/ });
    expect(document.body.textContent).not.toMatch(/Today, Nov 10/);
  });
  it("P8 landing: the next sign-in in the same tab lands on the role's page", () => {
    sessionStorage.clear(); rememberHome(true);      // first person looked at Home, then signed out (full load)
    expect(landingRedirect("/my-work", "default", stayedOnHome())).toBe("/my-work");
  });
  it("P9 one customer by text and by email is one person", () => {
    expect(peopleIn([{ id: "1", customer: "Meera", recipient: "+1" }, { id: "2", customer: "Meera", recipient: "m@x.test" }])).toBe(1);
  });
  it("P10 999,999 on the axis", () => { expect(shortMoney(999999)).toBe("₹1M"); });
  it("P11 more than 200 drafts: after Send all it doesn't claim none are left", async () => {
    const u = userEvent.setup();
    answers["/home/overview"] = { ...overview(), drafts_count: 250 };
    answers["/sense/agents/drafts"] = { items: Array.from({ length: 200 }, (_, i) => ({ id: `d${i}`, agent: "collections", customer: `C${i}`, channel: "sms", recipient: `+${i}`, body: "x" })) };
    answers["/sense/agents/drafts/approve"] = { approved: 200 };
    show();
    await u.click(await screen.findByRole("button", { name: /250 messages/ }));
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    const ask = await screen.findByRole("alertdialog");
    await u.click(within(ask).getByRole("button", { name: "Send all" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.queryByText("No messages are waiting for your OK.")).toBeNull();
  });
  it("P12 server sent fewer than asked: it is said", async () => {
    const u = userEvent.setup();
    answers["/sense/agents/drafts/approve"] = { approved: 1 };
    show();
    await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    await u.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Send all" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    await new Promise((r) => setTimeout(r, 100));
    expect(document.body.textContent).toMatch(/2 .*(not|weren't|expired)/i);
  });
  it("P13 refunds: says why there is no forecast", async () => {
    answers["/home/series"] = { ...series(), forecast: null, forecast_reason: "refunds" };
    show();
    await screen.findByRole("slider", { name: /Sales/ });
    expect(document.body.textContent).toMatch(/refund/i);
  });
  it("P14 profit: money left out for want of a rate is said", async () => {
    const u = userEvent.setup();
    const b = business(); answers["/home/business"] = { ...b, profit: { ...b.profit, unconverted: [{ code: "USD", symbol: "$", amount: 500 }] } };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    expect(document.body.textContent).toMatch(/exchange rate|500/i);
  });
  it("P15 estimates 96%", async () => {
    const u = userEvent.setup();
    answers["/home/business"] = { ...business(), estimates: { approved: 24, waiting: 0, declined: 1, approved_pct: 96, previous_pct: 90 } };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    expect(document.body.textContent).not.toMatch(/10 of 10 estimates/);
  });
  it("P16 a layout saved before the server copy arrives doesn't wipe it", async () => {
    const u = userEvent.setup();
    let go!: (v: unknown) => void; const slow = new Promise((r) => { go = r; });
    const real = globalThis.fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { if (!init?.method && url.includes("/prefs/")) { calls.push({ method: "GET", url }); return reply(await slow); } return real(url, init); }));
    answers["/prefs/"] = { value: { v: 1, hidden: ["figures"] } };   // what the server holds
    show();
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const d = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(d).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(d).getByRole("button", { name: "Until tomorrow" }));
    await waitFor(() => expect(patches().length).toBe(1));
    await act(async () => { go({ value: { v: 1, hidden: ["figures"] } }); });
    await new Promise((r) => setTimeout(r, 50));
    expect(puts("/prefs/")).toHaveLength(0);
    for (const c of patches()) expect(Object.keys(c.body)).toEqual(["snooze"]);
    expect((answers["/prefs/"] as any).value.hidden).toEqual(["figures"]);
  });
  it("P17 overview refresh failing keeps the open review panel", async () => {
    const u = userEvent.setup();
    answers["/sense/agents/drafts/discard"] = { discarded: 1 };
    show();
    await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    const b = await screen.findAllByRole("button", { name: "Discard" });
    answers["/home/overview"] = "FAIL";
    await u.click(b[0]);
    await new Promise((r) => setTimeout(r, 150));
    expect(screen.queryByText("two")).not.toBeNull();
  });
  it("P18 double click on Send all asks once", async () => {
    const u = userEvent.setup(); show();
    await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    await u.dblClick(await screen.findByRole("button", { name: "Send all" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
  });
});

// A block the server couldn't work out says so. It never reads as "nothing there".
describe("a failed block is not an empty one", () => {
  it("accounts failed: the figures say some didn't load", async () => {
    localStorage.clear();
    answers["/prefs/"] = { value: { v: 1, shown: ["accounts"] } };
    answers["/home/overview"] = { ...overview(), accounts: { error: true } };
    show();
    await screen.findByText("To collect");
    expect(await screen.findByText(/Some figures didn't load/)).toBeTruthy();
  });
  it("one circle failed: the card says so beside the circles that did load", async () => {
    const o = overview(); answers["/home/overview"] = { ...o, performance: { ...o.performance, on_time: { error: true } } };
    show();
    await screen.findByText("Fixed first time");
    expect(screen.queryByText("Done on time")).toBeNull();
    expect(screen.getByText(/One circle didn't load/)).toBeTruthy();
  });
  it("every circle failed: the card says it didn't load and isn't left out", async () => {
    answers["/home/overview"] = { ...overview(), performance: { on_time: { error: true }, first_time: { error: true } } };
    show();
    await screen.findByText(/Sales are up/);
    expect(await screen.findByText("Performance didn't load")).toBeTruthy();
  });
  it("Team: the sentence failed", async () => {
    const u = userEvent.setup(); answers["/home/team"] = { ...team(), sentence: { error: true } };
    show(); await u.click(await screen.findByRole("tab", { name: "Team" }));
    await screen.findAllByText("Rahul Sharma");
    expect(screen.getByText(/The summary didn't load/)).toBeTruthy();
  });
  it("Technicians card on Overview: people failed, and the whole answer failed", async () => {
    answers["/prefs/"] = { value: { v: 1, shown: ["technicians"] } };
    answers["/home/team"] = { ...team(), people: { error: true } };
    const first = show();
    expect(await screen.findByText("Technicians didn't load")).toBeTruthy();
    first.unmount();
    answers["/home/team"] = "FAIL";
    show();
    expect(await screen.findByText("Technicians didn't load")).toBeTruthy();
  });
  it("My numbers: some circles failed beside ones that loaded", async () => {
    const u = userEvent.setup(); who.role = "technician";
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "mine"] };
    answers["/home/mine"] = { ...common, finished: P(4, 2), points: [{ date: "2027-01-01", value: 1 }, { date: "2027-01-02", value: 3 }], previous_points: [], on_time: { error: true }, first_time: P(100, 90, { came_back: 0, finished: 4 }) };
    show();
    await u.click(await screen.findByRole("tab", { name: "My numbers" }));
    await screen.findByText("Fixed first time");
    expect(screen.getByText(/One circle didn't load/)).toBeTruthy();
  });
});

describe("words that say what the numbers cover", () => {
  it("Jobs in and finished says it is the last 8 weeks and opens those dates, whatever the period", async () => {
    const u = userEvent.setup();
    answers["/prefs/"] = { value: { v: 1, shown: ["jobs"] } };
    answers["/home/business"] = { ...business(), period: "today", from: "2027-01-21", to: "2027-01-21", jobs: { weeks: Array.from({ length: 8 }, (_, i) => ({ from: `2026-${i < 5 ? "12" : "01"}-0${i + 1}`, created: 2, finished: 1 })).map((w, i) => ({ ...w, from: ["2026-11-30", "2026-12-07", "2026-12-14", "2026-12-21", "2026-12-28", "2027-01-04", "2027-01-11", "2027-01-18"][i] })) } };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByText(/^Last 8 weeks: 16 jobs in, 8 finished/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the jobs that came in" }).getAttribute("href")).toBe("/orders?created_from=2026-11-30&created_to=2027-01-24");
  });
  it("estimates: 4% is not '0 of 10', 70% stays '7 of 10'", async () => {
    const u = userEvent.setup();
    answers["/home/business"] = { ...business(), estimates: { approved: 1, waiting: 0, declined: 24, approved_pct: 4, previous_pct: 4 } };
    const first = show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByText("4% of estimates get approved")).toBeTruthy();
    first.unmount(); answers["/home/business"] = business(); localStorage.clear();
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByText("7 of 10 estimates get approved")).toBeTruthy();
  });
  it("estimates 96%: the percentage is said", async () => {
    const u = userEvent.setup();
    answers["/home/business"] = { ...business(), estimates: { approved: 24, waiting: 0, declined: 1, approved_pct: 96, previous_pct: 90 } };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    expect(await screen.findByText("96% of estimates get approved")).toBeTruthy();
  });
  it("a past custom range on Business and My numbers isn't labelled Today either", async () => {
    const u = userEvent.setup();
    const past = { period: "custom", from: "2026-11-01", to: "2026-11-03" };
    answers["/home/overview"] = { ...overview(), tabs: ["overview", "business", "mine"] };
    answers["/home/business"] = { ...business(), ...past };
    answers["/home/mine"] = { ...common, ...past, finished: P(4, 2), points: [{ date: "2026-11-01", value: 1 }, { date: "2026-11-02", value: 3 }, { date: "2026-11-03", value: 3 }], previous_points: [] };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    const axis = () => [...document.querySelectorAll("svg text")].map((t) => t.textContent).join("|");
    expect(axis()).toMatch(/Nov 3/); expect(axis()).not.toMatch(/Today|Now/);
    await u.click(screen.getByRole("tab", { name: "My numbers" }));
    await screen.findByText("Jobs you finished");
    expect(axis()).toMatch(/Nov 3/); expect(axis()).not.toMatch(/Today|Now/);
  });
  it("a range that ends on the shop's today is labelled Today", async () => {
    vi.useFakeTimers({ now: new Date("2027-01-03T06:00:00Z"), toFake: ["Date"] });
    show();
    await screen.findByRole("slider", { name: /Sales/ });
    expect(document.body.textContent).toMatch(/Today, Jan 3/);
  });
  it("profit on the chart: money left out for want of a rate is said", async () => {
    const u = userEvent.setup();
    answers["/home/series"] = () => ({ ...series(), unconverted: [{ code: "USD", symbol: "$", amount: 500 }] });
    show();
    await u.click(await screen.findByRole("button", { name: "Profit" }));
    expect(await screen.findByText(/Not included, no exchange rate: \$500/)).toBeTruthy();
  });
  it("a week's total near a million reads 1M on the axis, and 1,000 thousand never shows", () => {
    expect(shortMoney(999999)).toBe("₹1M"); expect(shortMoney(999949)).toBe("₹999.9k"); expect(shortMoney(999999999)).toBe("₹1B"); expect(shortMoney(1500)).toBe("₹1.5k");
  });
});


describe("Home remembered for one person, one sign-in", () => {
  it("is this person's only: the next person in the same tab lands on their role's page", () => {
    sessionStorage.clear(); rememberHome(true, "ann");
    expect(stayedOnHome("ann")).toBe(true);
    expect(stayedOnHome("bob")).toBe(false);
    expect(landingRedirect("/my-work", "default", stayedOnHome("bob"))).toBe("/my-work");
  });
  it("is forgotten when the session ends with a 401", async () => {
    sessionStorage.clear(); rememberHome(true, "ann");
    vi.stubGlobal("fetch", vi.fn(async () => reply({ detail: "expired" }, 401)));
    const { api } = await import("../../api/client");
    await api.get("/home/overview").catch(() => {});
    expect(sessionStorage.getItem("ros_home_stay")).toBeNull();
  });
  it("is forgotten at every sign-in and sign-out", async () => {
    const files = import.meta.glob(["../../components/Shell.tsx", "../../go/session.ts", "../../public/Login.tsx", "../../public/AuthPages.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
    expect(Object.keys(files)).toHaveLength(4);
    for (const [name, src] of Object.entries(files)) {
      const tokens = (src.match(/(setItem|removeItem)\("ros_tok"/g) || []).length;
      expect(tokens, name).toBeGreaterThan(0);
      expect((src.match(/forgetHome\(\)/g) || []).length, name).toBe(tokens);
    }
  });
});

describe("messages waiting for an OK", () => {
  const open = async (u: ReturnType<typeof userEvent.setup>, n = 3) => { show(); await u.click(await screen.findByRole("button", { name: new RegExp(`${n} messages`) })); };
  const posts = () => calls.filter((c) => c.method === "POST");
  it("people are counted by customer, whatever their name or address says", () => {
    expect(peopleIn([{ id: "1", customer_id: "c1", customer: "Meera", recipient: "+1" }, { id: "2", customer_id: "c1", customer: "Meera S", recipient: "m@x.test" }, { id: "3", customer_id: "c2", customer: "Meera", recipient: "+1" }, { id: "4", customer_id: "c2", customer: "Meera", recipient: "+9" }])).toBe(2);
  });
  it("the list is asked for again after every action", async () => {
    const u = userEvent.setup(); answers["/sense/agents/drafts/approve"] = { approved: 1 };
    await open(u);
    await u.click((await screen.findAllByRole("button", { name: "Send" }))[0]);
    await waitFor(() => expect(gets("/sense/agents/drafts").length).toBe(2));
  });
  it("says how many went and how many didn't, from the server's answer", async () => {
    const u = userEvent.setup(); answers["/sense/agents/drafts/approve"] = { approved: 2 };
    await open(u);
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    await u.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Send all" }));
    expect(await screen.findByText(/2 sent, 1 not sent\./)).toBeTruthy();
  });
  it("says when old ones were too old to send", async () => {
    const u = userEvent.setup(); answers["/sense/agents/drafts/approve"] = { approved: 2, expired: 1 };
    await open(u);
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    await u.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Send all" }));
    expect(await screen.findByText(/2 sent, 1 not sent\. 1 was too old to send and was taken off the list\./)).toBeTruthy();
  });
  it("more than 200 waiting: says it shows the first 200", async () => {
    const u = userEvent.setup();
    answers["/home/overview"] = { ...overview(), drafts_count: 250 };
    answers["/sense/agents/drafts"] = { items: Array.from({ length: 200 }, (_, i) => ({ id: `d${i}`, agent: "collections", customer: `C${i}`, channel: "sms", recipient: `+${i}`, body: "x" })) };
    await open(u, 250);
    expect(await screen.findByText(/The first 200 of 250 are shown/)).toBeTruthy();
  });
  it("no answer came back: it says it isn't known whether they went, and asks for the list again", async () => {
    const u = userEvent.setup();
    await open(u);
    const b = await screen.findAllByRole("button", { name: "Send" });
    const real = globalThis.fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { if (init?.method === "POST") { calls.push({ method: "POST", url }); throw new TypeError("Failed to fetch"); } return real(url, init); }));
    await u.click(b[0]);
    expect(await screen.findByText(/isn't known whether/)).toBeTruthy();
    expect(screen.queryByText(/Nothing was sent/)).toBeNull();
    await waitFor(() => expect(gets("/sense/agents/drafts").length).toBe(2));
  });
  it("Discard all asks first", async () => {
    const u = userEvent.setup(); answers["/sense/agents/drafts/discard"] = { discarded: 3 };
    await open(u);
    await u.click(await screen.findByRole("button", { name: "Discard all" }));
    const ask = await screen.findByRole("alertdialog");
    expect(posts()).toHaveLength(0);
    await u.click(within(ask).getByRole("button", { name: "Discard all" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
  });
});

describe("Home left open", () => {
  const asked = (part: string) => gets(part).length;
  it("'Until tomorrow' ends at 06:00 on the shop's clock, whatever the browser's", () => {
    // 21 Jan 23:30 in the shop (Asia/Kolkata) is 18:00 UTC; tomorrow 06:00 there is 00:30 UTC on the 22nd.
    expect(snoozeUntil("tomorrow", new Date("2027-01-21T18:00:00Z"), "Asia/Kolkata")).toBe("2027-01-22T00:30:00.000Z");
    // Just after midnight in the shop it is already "today": tomorrow is the 23rd there.
    expect(snoozeUntil("tomorrow", new Date("2027-01-21T19:00:00Z"), "Asia/Kolkata")).toBe("2027-01-23T00:30:00.000Z");
    expect(snoozeUntil("tomorrow", new Date("2027-03-13T20:00:00Z"), "America/New_York")).toBe("2027-03-14T10:00:00.000Z");   // the clocks change that night
  });
  it("after a snooze the list is asked for again", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const d = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(d).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(d).getByRole("button", { name: "For a week" }));
    await waitFor(() => expect(patches().length).toBe(1));
    expect(Date.parse(patches()[0].body.snooze.overdue.until) - Date.now()).toBeGreaterThan(6.9 * 864e5);
    await waitFor(() => expect(asked("/reports/home-feed")).toBe(2));
  });
  it("asks again about every five minutes while it is looked at, without a skeleton and with the panel still open", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const u = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    show();
    await screen.findByText(/Sales are up/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    await screen.findByRole("dialog", { name: "Customize Home" });
    const before = asked("/home/overview");
    answers["/home/overview"] = { ...overview(), sentence: { ...overview().sentence, direction: "down" } };
    await act(async () => { vi.advanceTimersByTime(4 * 60_000); });
    expect(asked("/home/overview")).toBe(before);
    await act(async () => { vi.advanceTimersByTime(90_000); });
    expect(asked("/home/overview")).toBe(before + 1);
    expect(await screen.findByText(/Sales are down/)).toBeTruthy();
    expect(document.querySelector("main [aria-busy=true], [aria-busy=true]:not(dialog *)")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Customize Home" })).toBeTruthy();
  });
  it("doesn't ask while the window is hidden", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    show();
    await screen.findByText(/Sales are up/);
    const before = asked("/home/overview");
    const vis = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => { vi.advanceTimersByTime(11 * 60_000); });
    expect(asked("/home/overview")).toBe(before);
    vis.mockRestore();
  });
  it("asks for everything again when the shop's day changes", async () => {
    // 23:58 in the shop (Asia/Kolkata): two minutes later it is tomorrow there.
    vi.useFakeTimers({ now: new Date("2027-01-21T18:28:00Z"), shouldAdvanceTime: true });
    show();
    await screen.findByText(/Sales are up/);
    const before = { o: asked("/home/overview"), f: asked("/reports/home-feed"), s: asked("/home/series") };
    await act(async () => { vi.advanceTimersByTime(3 * 60_000); });
    expect(asked("/home/overview")).toBe(before.o + 1);
    expect(asked("/reports/home-feed")).toBe(before.f + 1);
    expect(asked("/home/series")).toBe(before.s + 1);
  });
  it("opening Customize moves the keyboard into the drawer", async () => {
    const u = userEvent.setup(); show();
    await screen.findByText(/Sales are up/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    const d = await screen.findByRole("dialog", { name: "Customize Home" });
    expect(d.contains(document.activeElement)).toBe(true);
  });
});

describe("the server's newer answers", () => {
  it("profit opens Finance › Profit & loss, on the card and on the chart", async () => {
    const u = userEvent.setup();
    const to = "/finance?tab=pnl&from=2027-01-01&to=2027-01-21";
    const b = business(); answers["/home/business"] = { ...b, profit: { ...b.profit, to } };
    answers["/home/series"] = () => ({ ...series(), list_to: calls.at(-1)?.url.includes("measure=profit") ? to : undefined });
    show();
    await u.click(await screen.findByRole("button", { name: "Profit" }));
    await waitFor(() => expect(screen.getByRole("link", { name: /^Profit this month/ }).getAttribute("href")).toBe(to));
    await u.click(screen.getByRole("tab", { name: "Business" }));
    expect((await screen.findByRole("link", { name: "Open Profit & loss" })).getAttribute("href")).toBe(to);
    expect(screen.queryByRole("link", { name: "Open Total profit" })).toBeNull();
  });
  it("one branch picked: says which shop costs the profit leaves out", async () => {
    const u = userEvent.setup();
    const b = business(); answers["/home/business"] = { ...b, covers: "branch", profit: { ...b.profit, shop_costs_left_out: 42000 } };
    answers["/home/series"] = () => ({ ...series(), shop_costs_left_out: 42000 });
    show();
    await u.click(await screen.findByRole("button", { name: "Profit" }));
    expect(await screen.findByText(/Costs that belong to no location are left out: ₹42,000/)).toBeTruthy();
    await u.click(screen.getByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    expect(screen.getByText(/Costs that belong to no location are left out: ₹42,000/)).toBeTruthy();
  });
  it("nothing left out (0) says nothing", async () => {
    const u = userEvent.setup();
    const b = business(); answers["/home/business"] = { ...b, profit: { ...b.profit, shop_costs_left_out: 0 } };
    show(); await u.click(await screen.findByRole("tab", { name: "Business" }));
    await screen.findByText(/^Profit is/);
    expect(screen.queryByText(/left out/)).toBeNull();
  });
  it("To collect opens the list the server names, whose own number is the same one", async () => {
    const o = overview(); answers["/home/overview"] = { ...o, to_collect: { ...o.to_collect, to: "/orders?quick=owed", jobs: 9, without_job: 0 } };
    show();
    expect((await screen.findByRole("link", { name: /^To collect/ })).getAttribute("href")).toBe("/orders?quick=owed");
  });
  it("a snooze is sent as one change, with the shop's 'tomorrow', and the screen takes the layout the server merged", async () => {
    const u = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn(((real) => async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") { calls.push({ method: "PATCH", url, body: JSON.parse(String(init.body)) }); return reply({ ok: true, value: { v: 1, hidden: ["figures"], snooze: { overdue: { until: "2027-01-22T00:30:00Z", count: 3 } } } }); }
      return real(url, init);
    })(globalThis.fetch as any)));
    show();
    await screen.findByText("Waiting to start");
    await u.click(await screen.findByRole("button", { name: "See all 4" }));
    const d = await screen.findByRole("dialog", { name: "Everything that needs you" });
    await u.click(within(d).getAllByRole("button", { name: "Snooze" })[0]);
    await u.click(within(d).getByRole("button", { name: "Until tomorrow" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0].body).toEqual({ snooze: { overdue: { until: "tomorrow", count: 3 } } });
    expect(puts("/prefs/")).toHaveLength(0);
    await waitFor(() => expect(screen.queryByText("Waiting to start")).toBeNull());   // figures were hidden on another device meanwhile
    await u.click(within(d).getByRole("button", { name: "Bring back" }));
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()[1].body).toEqual({ snooze: { overdue: null } });
  });
  it("Customize sends only what was changed", async () => {
    const u = userEvent.setup();
    answers["/prefs/"] = { value: { v: 1, shown: ["stages"], tab: "business", period: "7d" } };
    show();
    await screen.findByText(/^Profit is/);
    await u.click(screen.getByRole("button", { name: "Customize" }));
    await u.click(await screen.findByRole("switch", { name: "Show Figures" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0].body).toEqual({ hidden: ["figures"] });
    // Back to the default: an emptied list goes as an empty list (the server refuses null for a list),
    // the tab and period as null, and snoozes are not touched.
    await u.click(screen.getByRole("button", { name: "Customize" }));
    await u.click(await screen.findByRole("button", { name: "Back to the default" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()[1].body).toEqual({ hidden: [], shown: [], tab: null, period: null });
  });
  it("messages: the whole count and the people come from the list, and the answer says what happened to each", async () => {
    const u = userEvent.setup();
    answers["/sense/agents/drafts"] = { ...drafts(), total: 3, people: 2 };
    answers["/sense/agents/drafts/approve"] = { approved: 1, sent: 1, failed: 0, expired: 1, not_allowed: 1, send_at: "2027-01-22T03:30:00Z" };
    show(); await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    await u.click(await screen.findByRole("button", { name: "Send all" }));
    const ask = await screen.findByRole("alertdialog");
    expect(ask.textContent).toMatch(/3 messages will go to 2 people/);
    await u.click(within(ask).getByRole("button", { name: "Send all" }));
    expect(await screen.findByText(/1 sent, 2 not sent\./)).toBeTruthy();
    expect(screen.getByText(/1 was too old to send/)).toBeTruthy();
    expect(screen.getByText(/1 is about a job you can't see/)).toBeTruthy();
  });
  it("messages: ones someone else already handled are said", async () => {
    const u = userEvent.setup();
    answers["/sense/agents/drafts/discard"] = { discarded: 1, failed: 2, expired: 0, not_allowed: 0 };
    show(); await u.click(await screen.findByRole("button", { name: /3 messages/ }));
    await u.click(await screen.findByRole("button", { name: "Discard all" }));
    await u.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard all" }));
    expect(await screen.findByText(/1 discarded, 2 not discarded\. 2 were already sent or discarded by someone else\./)).toBeTruthy();
  });
});
