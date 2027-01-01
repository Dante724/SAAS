// Home: the rules that don't need a screen. Sentences, links and who may open them, the saved
// layout (show, hide, order, snooze), the chart's numbers, packing without holes, landing.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setCurrencySymbol } from "../orders/types";
import { aheadWords, overviewSentence, periodWords, repairTime, shortMoney, teamSentence } from "./words";
import { links, mayOpen } from "./links";
import { cleanLayout, isShown, isSnoozed, moveBlock, ordered, setShown, snoozeItem, unsnooze, type Layout } from "./layout";
import { chartModel } from "./SalesChart";
import { packRows } from "./pack";
import { landingRedirect } from "./landing";
import { rangeQuery } from "./HomePage";
import { ringSpecs } from "./Performance";
import { figureList } from "./Figures";
import { repairVerdict } from "./TeamTable";
import { peopleIn } from "./ReviewPanel";
import { niceScale, running } from "./charts/scale";
import { orderLink, reportLink } from "../../lib/linkFilters";
import type { Me } from "../../context/Me";
import type { Overview, RepairTime } from "./types";

vi.mock("../../components/Shell", () => ({ M: () => null, default: () => null }));
beforeEach(() => { setCurrencySymbol("₹"); localStorage.clear(); });
const common = { period: "month" as const, from: "2027-01-01", to: "2027-01-21", previous: { from: "2026-12-01", to: "2026-12-21" }, covers: "shop" as const };

describe("words", () => {
  it("short amounts keep the shop's currency", () => {
    expect(shortMoney(1_350_000)).toBe("₹1.35M");
    expect(shortMoney(12_345_678)).toMatch(/^₹12\.3\dM$/);
    setCurrencySymbol("$");
    expect(shortMoney(500_000)).toBe("$500k");
  });
  it("the sentence says what changed, in plain words, and never invents a comparison", () => {
    const s = { measure: "sales" as const, direction: "up" as const, change_pct: 12, change: 96000, previous_exists: true, driver: { kind: "service" as const, name: "Screen repairs" }, next: null };
    expect(overviewSentence(s, "month")).toBe("Sales are up 12% this month, mostly from Screen repairs.");
    const first = overviewSentence({ ...s, previous_exists: false, change_pct: null, driver: null }, "month");
    expect(first).not.toMatch(/up|down|%/);
  });
  it("names people kindly and only with something to say", () => {
    expect(teamSentence({ most_finished: { id: "1", name: "Rahul Sharma", count: 31 }, came_back: { id: "2", name: "Arjun Mehta", count: 3 } })).toBe("Rahul finished the most jobs. Arjun has 3 jobs that came back, worth a look together.");
    expect(teamSentence({ most_finished: null, came_back: null })).not.toMatch(/undefined|null/);
  });
  it("ahead or behind the same days before", () => {
    expect(aheadWords(100, 80, "month", String)).toEqual({ text: "20 ahead of last month", good: true });
    expect(aheadWords(70, 80, "month", String)?.good).toBe(false);
    expect(aheadWords(70, null, "month", String)).toBeNull();
    expect(periodWords("7d").now).toBe("in the last 7 days");
    expect(repairTime(null)).not.toMatch(/null|NaN/);
  });
});

describe("links", () => {
  const me = (over: Partial<Me> = {}) => ({ permissions: {}, billing: { features: ["reports", "inventory", "time_clock"] }, ...over }) as unknown as Me;
  const all = () => true;
  it("carries the period to the list or report", () => {
    expect(links.finished({ from: "2027-01-01", to: "2027-01-21" })).toBe("/orders?closed_from=2027-01-01&closed_to=2027-01-21");
    expect(links.assignee(null)).toBe("/orders?assignee=__none&quick=open");
    expect(links.report("payments_received", { from: "2027-01-01", to: "2027-01-21" })).toBe("/reports?report=payments_received&from=2027-01-01&to=2027-01-21");
    localStorage.setItem("ros_loc", "loc-2");
    expect(links.report("wo_closed", {})).toBe("/reports?report=wo_closed&location=loc-2");
  });
  it("gives no link to a page or report this person can't open", () => {
    expect(mayOpen(me(), all, "/orders?quick=late")).toBe(true);
    expect(mayOpen(me(), all, null)).toBe(false);
    expect(mayOpen(me(), (c) => c !== "can_view_chats", "/orders?quick=messages")).toBe(false);
    expect(mayOpen(me({ report_keys: ["wo_closed"] } as Partial<Me>), all, "/reports?report=total_profit")).toBe(false);
    expect(mayOpen(me({ report_keys: ["wo_closed"] } as Partial<Me>), all, "/reports?report=wo_closed")).toBe(true);
    expect(mayOpen(me({ billing: { features: [] } } as unknown as Partial<Me>), all, "/inventory?avail=low")).toBe(false);
    expect(mayOpen(me(), (c) => c !== "can_view_invoices", "/invoices?status=overdue")).toBe(false);
  });
  it("reads link filters from the address and ignores anything malformed", () => {
    const l = orderLink(new URLSearchParams("group=new,in_progress&created_from=2027-01-01&created_to=2027-01-21"));
    expect(l?.params).toEqual({ group: "new,in_progress", created_from: "2027-01-01", created_to: "2027-01-21", is_estimate: "false" });
    expect(l?.label).toMatch(/^Waiting to start, Being worked on, Came in /);
    expect(orderLink(new URLSearchParams("quick=stuck"))?.label).toBe("5 days or more in one status");
    expect(orderLink(new URLSearchParams("quick=late"))).toBeNull();                       // the four numbers above the list keep their own filter
    expect(orderLink(new URLSearchParams("group=new;drop&closed_from=x&closed_to=y"))).toBeNull();
    expect(orderLink(new URLSearchParams("closed_from=2027-02-01&closed_to=2027-01-01"))).toBeNull();
    expect(reportLink(new URLSearchParams("report=wo_closed&from=2027-01-01&to=2027-01-21&location=L1"))).toEqual({ report: "wo_closed", from: "2027-01-01", to: "2027-01-21", location: "L1" });
    expect(reportLink(new URLSearchParams("report=technicians&basis=earned"))).toEqual({ report: "technicians", basis: "earned" });
    expect(reportLink(new URLSearchParams("report=technicians&basis=anything"))).toEqual({ report: "technicians" });
    expect(reportLink(new URLSearchParams("report=../x"))).toBeNull();
    expect(reportLink(new URLSearchParams("report=wo_closed&from=bad"))).toEqual({ report: "wo_closed" });
  });
});

describe("layout", () => {
  const base: Layout = { v: 1 };
  it("keeps only what it knows from a stored value", () => {
    expect(cleanLayout(null)).toEqual({ v: 1 });
    const l = cleanLayout({ v: 1, hidden: ["chart", "nope", 3], shown: ["stages"], tab: "team", period: "7d", snooze: { overdue: { until: "2027-01-02T00:00:00Z", count: 3 }, bad: 5 } });
    expect(l.hidden).toEqual(["chart"]); expect(l.shown).toEqual(["stages"]); expect(l.tab).toBe("team"); expect(l.period).toBe("7d");
    expect(Object.keys(l.snooze || {})).toEqual(["overdue"]);
  });
  it("extras are off until switched on; Needs you can't be switched off", () => {
    expect(isShown(base, "chart")).toBe(true); expect(isShown(base, "stages")).toBe(false);
    expect(isShown(base, "repair_time")).toBe(true); expect(isShown(base, "held_up")).toBe(true);
    expect(isShown(setShown(base, "stages", true), "stages")).toBe(true);
    expect(isShown(setShown(base, "chart", false), "chart")).toBe(false);
    expect(isShown(setShown(base, "needs", false), "needs")).toBe(true);
  });
  it("moves a block up, down or onto another, inside its own tab only", () => {
    const ids = (l: Layout) => ordered(l, "business").map((b) => b.id);
    const start = ids(base);
    const down = moveBlock(base, start[0], 1);
    expect(ids(down).slice(0, 2)).toEqual([start[1], start[0]]);
    expect(moveBlock(base, start[0], -1)).toBe(base);                                  // already first
    expect(ids(moveBlock(base, start[2], start[0]))[0]).toBe(start[2]);
    expect(ordered(down, "overview").map((b) => b.id)).toEqual(ordered(base, "overview").map((b) => b.id));
  });
  it("a snoozed row comes back when its time passes or its number grows", () => {
    const now = new Date("2027-01-21T10:00:00");
    const l = snoozeItem(base, { key: "overdue", count: 3 }, "tomorrow", now);
    expect(isSnoozed(l, { key: "overdue", count: 3 }, now.getTime())).toBe(true);
    expect(isSnoozed(l, { key: "overdue", count: 2 }, now.getTime())).toBe(true);
    expect(isSnoozed(l, { key: "overdue", count: 4 }, now.getTime())).toBe(false);
    expect(isSnoozed(l, { key: "overdue", count: 3 }, new Date("2027-01-22T07:00:00").getTime())).toBe(false);
    const week = snoozeItem(base, { key: "unpaid", count: 1 }, "week", now);
    expect(isSnoozed(week, { key: "unpaid", count: 1 }, new Date("2027-01-27T10:00:00").getTime())).toBe(true);
    const never = snoozeItem(base, { key: "lowstock", count: 1 }, "never", now);
    expect(isSnoozed(never, { key: "lowstock", count: 99 }, now.getTime() + 1e12)).toBe(true);
    expect(isSnoozed(unsnooze(never, "lowstock"), { key: "lowstock", count: 1 })).toBe(false);
  });
});

describe("chart numbers", () => {
  it("sums running totals on the screen and ends the forecast on the last day", () => {
    const m = chartModel({ ...common, points: [{ date: "2027-01-01", value: 10 }, { date: "2027-01-02", value: 0 }, { date: "2027-01-03", value: 5 }], previous_points: [{ date: "2026-12-01", value: 4 }, { date: "2026-12-02", value: 4 }],
      forecast: { total: 90, points: [] }, target: 100 }, "running");
    expect(m.now).toEqual([10, 10, 15]); expect(m.before).toEqual([4, 8]); expect(m.last).toBe(2);
    expect(chartModel({ ...common, points: [{ date: "2027-01-01", value: 10 }, { date: "2027-01-02", value: 3 }], previous_points: [], forecast: null, target: null }, "daily").now).toEqual([10, 3]);
    expect(running([1, 2, 3])).toEqual([1, 3, 6]);
  });
  it("an empty chart has one zero line, not a broken axis", () => {
    expect(niceScale(0)).toEqual({ top: 1, bottom: 0, ticks: [0] });
    for (const max of [212_471, 4.6, 1_300_000, 31, 9, 100]) expect(niceScale(max).ticks.filter((t) => t > 0).length, String(max)).toBeGreaterThanOrEqual(2);
    const s = niceScale(1_300_000);
    expect(s.top).toBeGreaterThan(1_300_000); expect(new Set(s.ticks).size).toBe(s.ticks.length);
  });
});

describe("rights and empty shops", () => {
  const P = (value: number | null, previous: number | null = null) => ({ value, previous });
  it("a ring without a right, or with nothing to measure, is left out", () => {
    const all = ringSpecs({ target: { pct: 70, reached: 70, target: 100, to_go: 30 }, on_time: { ...P(92, 88), done: 1, counted: 1 }, hours_billed: { ...P(86, 86), billed: 1, clocked: 1 }, first_time: { ...P(96, 94), came_back: 0, finished: 1 } }, "month", {});
    expect(all.map((r) => r.title)).toEqual(["Monthly target", "Done on time", "Hours billed", "Fixed first time"]);
    expect(all[1].note).toBe("up from 88%"); expect(all[2].note).toBe("same as last month");
    expect(ringSpecs({ target: null, on_time: { ...P(92), done: 1, counted: 1 } }, "month", {}).map((r) => r.id)).toEqual(["on_time"]);
    expect(ringSpecs({ on_time: { ...P(null), done: 0, counted: 0 }, hours_billed: { error: true } }, "month", {})).toEqual([]);
  });
  it("figures follow the rights: no money right, no To collect", () => {
    const o = { ...common, jobs: { waiting_to_start: 1, in_progress: 2, ready: 3, urgent: 4, stages: [] } } as Overview;
    expect(figureList(o, { urgent: false, accounts: false }).map((f) => f.id)).toEqual(["waiting", "working", "ready"]);
    expect(figureList({ ...o, to_collect: { amount: 12_345_678, invoices: 2, overdue_amount: 0 } }, { urgent: true, accounts: true }).map((f) => f.id)).toEqual(["waiting", "working", "ready", "urgent", "collect"]);
    expect(figureList({ ...o, jobs: { error: true } }, { urgent: false, accounts: false })).toEqual([]);
  });
  it("blocks close up: a wide and a narrow block share a row, a lone block takes it all", () => {
    const w = (id: string, wide: boolean) => ({ id, wide });
    expect(packRows([w("chart", true), w("needs", false), w("performance", true), w("figures", false)]).map((r) => r.map((x) => `${x.id}:${x.span}`))).toEqual([["chart:2", "needs:1"], ["performance:2", "figures:1"]]);
    expect(packRows([w("needs", false), w("figures", false)]).map((r) => r.map((x) => x.span))).toEqual([[3], [3]]);
    expect(packRows([w("chart", true), w("needs", false), w("figures", false)]).map((r) => r.map((x) => x.span))).toEqual([[2, 1], [3]]);
  });
});

describe("repair time title follows the data", () => {
  const pts = (n: number) => Array.from({ length: n }, (_, i) => ({ date: `2027-01-${String(i + 1).padStart(2, "0")}`, days: 2.4, jobs: 3 }));
  const r = (over: Partial<RepairTime>): RepairTime => ({ average_days: 2.4, previous_days: 2.3, usual: { from: 1.6, to: 3.2 }, points: pts(8), unusual: [], ...over });
  it("steady, slower, quicker, or not enough yet", () => {
    expect(repairVerdict(r({}), "last month").title).toBe("Repair time is steady at 2.4 days");
    expect(repairVerdict(r({ average_days: 3.4 }), "last month").title).toBe("Repairs take 3.4 days, up from 2.3 days");
    expect(repairVerdict(r({ average_days: 1.8 }), "last month").title).toMatch(/^Repairs take 1.8 days, down from/);
    expect(repairVerdict(r({ unusual: [{ date: "2027-01-03", days: 4.6 }] }), "last month").sub).toBe("One day was slower than usual.");
    const few = repairVerdict(r({ points: pts(2) }), "last month");
    expect(few.title).toMatch(/Not enough finished jobs yet/); expect(few.band).toBe(false);
    expect(repairVerdict(null, "last month").band).toBe(false);
    const noHistory = repairVerdict(r({ usual: null }), "last month");
    expect(noHistory.band).toBe(false); expect(noHistory.title).toBe("Repair time is 2.4 days");
  });
  it("never uses quality jargon", () => {
    const words = [repairVerdict(r({}), "x"), repairVerdict(r({ average_days: 9 }), "x"), repairVerdict(null, "x")].map((v) => `${v.title} ${v.sub}`).join(" ");
    expect(words).not.toMatch(/sigma|defect|pareto|control limit/i);
  });
});

describe("landing, period, send all", () => {
  it("a role that opens elsewhere lands there on sign-in, but a click on Home stays on Home", () => {
    expect(landingRedirect("/my-work", "default", false)).toBe("/my-work");       // the first page of this visit
    expect(landingRedirect("/my-work", "k3j2", false)).toBeNull();                // arrived by a click inside the app
    expect(landingRedirect("/my-work", "default", true)).toBeNull();              // reloaded while on Home
    expect(landingRedirect("/", "default", false)).toBeNull();
    expect(landingRedirect(null, "default", false)).toBeNull();
  });
  it("half-picked custom dates ask the server for nothing", () => {
    expect(rangeQuery({ period: "month" })).toBe("period=month");
    expect(rangeQuery({ period: "custom", from: "2027-01-01" })).toBeNull();
    expect(rangeQuery({ period: "custom", from: "2027-01-05", to: "2027-01-01" })).toBeNull();
    expect(rangeQuery({ period: "custom", from: "2027-01-01", to: "2027-01-05" })).toBe("period=custom&from=2027-01-01&to=2027-01-05");
  });
  it("Send all counts people, not messages", () => {
    expect(peopleIn([{ id: "1", recipient: "a" }, { id: "2", recipient: "a" }, { id: "3", recipient: "b" }, { id: "4" }])).toBe(3);
  });
});

describe("a long range comes by the week", () => {
  it("steps are weeks, named by their first day", async () => {
    const { chartModel } = await import("./SalesChart");
    const m = chartModel({ period: "custom", from: "2026-10-01", to: "2026-12-31", unit: "week", points: [{ date: "2026-09-28", value: 5 }, { date: "2026-10-05", value: 7 }], previous_points: [], forecast: null, target: null }, "each");
    expect(m.weekly).toBe(true); expect(m.hourly).toBe(false);
    expect(m.length).toBe(14);
    expect(m.label(1)).toMatch(/^Week of /);
  });
});

describe("a line under zero", () => {
  it("gets lines below zero and stays inside the chart", async () => {
    const { niceScale } = await import("./charts/scale");
    const s = niceScale(66000, 2, -170000);
    expect(s.ticks).toEqual([-100000, 0]);
    expect(s.bottom).toBeLessThan(-170000); expect(s.top).toBeGreaterThan(66000);
  });
});

describe("words on real data", () => {
  it("a due time is the shop's own clock, with the day when it isn't today", async () => {
    const { dueWords } = await import("./words");
    expect(dueWords("2027-01-21T17:00:00", "2027-01-21", "en-US")).toBe("5:00 PM");
    expect(dueWords("2027-01-20T17:00:00", "2027-01-21", "en-US")).toBe("Yesterday, 5:00 PM");
    expect(dueWords("2027-01-22T16:00:00", "2027-01-21", "en-US")).toBe("Tomorrow, 4:00 PM");
    expect(dueWords("2027-01-26T16:00:00", "2027-01-21", "en-US")).toBe("Jan 26, 4:00 PM");
  });
  it("Needs you uses the sentence's wording", async () => {
    const { feedTitle } = await import("./words");
    expect(feedTitle({ key: "overdue", count: 8, title: "8 work orders overdue" })).toBe("8 jobs are late");
    expect(feedTitle({ key: "messages", count: 1, title: "x" })).toBe("1 customer is waiting for a reply");
    expect(feedTitle({ key: "ready", count: 7, title: "x" })).toBe("7 jobs are ready for pickup");
    expect(feedTitle({ key: "lowstock", count: 6, title: "6 items low or out of stock" })).toBe("6 items low or out of stock");
  });
  it("the first day of a month claims nothing against last month", async () => {
    const { overviewSentence, aheadWords, wholeMoney } = await import("./words");
    expect(overviewSentence({ measure: "sales", direction: "up", change_pct: null, change: 41097.4, previous_exists: false, driver: null, next: null }, "month")).toBe("The month has just started. ₹41,097 in sales so far.");
    expect(overviewSentence({ measure: "jobs", direction: "up", change_pct: null, change: 4, previous_exists: false, driver: null, next: null }, "month")).toBe("The month has just started. 4 jobs finished so far.");
    expect(aheadWords(41097, 0, "month", String)).toBeNull();
    expect(wholeMoney(108557.46)).toBe("₹108,557");
    expect(overviewSentence({ measure: "sales", direction: "up", change_pct: 23, change: 1, previous_exists: true, driver: { kind: "type", name: "Parts", key: "parts" }, next: null }, "month")).toBe("Sales are up 23% this month, mostly from parts.");
  });
});
