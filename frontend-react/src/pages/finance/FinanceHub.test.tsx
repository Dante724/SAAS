// Money-safety on the Payroll tab: "Mark paid" asks first, can't double-post, and
// payroll errors are shown instead of swallowed.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({ default: () => <input aria-label="date" /> }));
// A role that may or may not accrue payroll; every other permission is on.
let canAccrue = true;
let canManage = true;   // the server's right for running, accruing and discarding payroll
// A bookkeeper with payroll rights only (no finance right): Finance opens on Payroll for them.
let payrollOnly = false;
let payReply: Record<string, unknown> = {};   // what POST /payroll/runs/{id}/pay answers
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" },
    can: (c?: string) => payrollOnly ? ["can_view_payroll", "can_manage_payroll", "can_accrue_payroll"].includes(c || "") : (c === "can_see_profit" ? !noProfitRight : c === "can_accrue_payroll" ? canAccrue : c === "can_manage_payroll" ? canManage : true) }) };
});

// The shop's timezone; null = not loaded yet (the browser's clock is used until then).
let shopTz: string | null = null;
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: shopTz, failed: false, retry: () => {} }) }));

import FinanceHub from "./FinanceHub";

let posts: string[] = [];
let bodies: unknown[] = [];
let keys: (string | undefined)[] = [];
let failPost = false;
let runStatus = "accrued";
let runPeriod = ["2020-10-01", "2020-10-31"];
let tillBalance = 5000;
let tillSymbol: string | undefined;
let usdTill = false;   // a second till held in USD
let deletes: string[] = [];
let gets: string[] = [];
let summaryHeld: Promise<void> | null = null;   // the Overview summary answers only when this resolves
let profitPeriod: { date_from: string; date_to: string } | undefined = { date_from: "2026-12-01", date_to: "2026-12-16" };
let hideProfit = false;   // a role without the profit right: the summary omits the profit figures
let noProfitRight = false;   // can_see_profit is off: no Profit & loss tab, Sales/Expenses tiles adjust
const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => (typeof body === "string" ? body : JSON.stringify(body)) }) as Response;

beforeEach(() => {
  posts = []; bodies = []; keys = []; failPost = false; runStatus = "accrued"; runPeriod = ["2020-10-01", "2020-10-31"]; tillBalance = 5000; tillSymbol = undefined; usdTill = false; shopTz = null; deletes = []; canAccrue = true; canManage = true; payrollOnly = false; payReply = {}; gets = [];
  profitPeriod = { date_from: "2026-12-01", date_to: "2026-12-16" }; summaryHeld = null; hideProfit = false; noProfitRight = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "DELETE") { deletes.push(url); return reply(200, { ok: true }); }
    if (init?.method === "POST") { posts.push(url); keys.push((init.headers as Record<string, string> | undefined)?.["Idempotency-Key"]); bodies.push(JSON.parse(String(init.body || "{}"))); return failPost ? reply(500, "boom") : reply(200, url.endsWith("/pay") ? payReply : {}); }
    gets.push(url);
    if (url.startsWith("/api/payroll/pay-accounts")) return reply(200, { items: [{ id: "a1", name: "Main till" }] });
    if (url.startsWith("/api/payroll/runs")) return reply(200, { items: [{ id: "r1", employee_name: "Asha", period_start: runPeriod[0], period_end: runPeriod[1], status: runStatus, gross_total: 1000 }] });
    if (url.startsWith("/api/finance/reports/summary") && summaryHeld) await summaryHeld;
    if (url.startsWith("/api/finance/reports/summary")) return reply(200, { total_revenue: 900, total_expenses: 700, ...(hideProfit ? {} : { profit_before_tax: 35, gross_profit: 35 }), profit_period: profitPeriod });
    if (url.startsWith("/api/cash/summary")) return reply(200, { accounts: [{ id: "a1", name: "Main till", balance: tillBalance, currency_symbol: tillSymbol },
      ...(usdTill ? [{ id: "a2", name: "USD till", balance: 100, currency_code: "USD", currency_symbol: "$" }] : [])] });
    return reply(200, { items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

const renderPayroll = () => render(<MemoryRouter><FinanceHub initialTab="payroll" /></MemoryRouter>);

describe("FinanceHub payroll", () => {
  it("Mark paid asks for confirmation; Cancel posts nothing", async () => {
    const u = userEvent.setup();
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    await u.click(await screen.findByRole("button", { name: "Cancel" }));
    await new Promise((r) => setTimeout(r, 0));
    expect(posts).toHaveLength(0);
  });

  it("Mark paid never offers a till in another currency (QA 17 Dec 2026)", async () => {
    usdTill = true;
    const u = userEvent.setup();
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    // only Main till is left, so there's no account question: straight to the confirmation
    const msg = await screen.findByText(/Mark this payroll run as paid/);
    expect(msg.textContent).toMatch(/paid from Main till\?/);
    expect(msg.textContent).not.toMatch(/USD till/);
    await u.click(screen.getByRole("button", { name: "Cancel" }));
  });

  it("Mark paid posts once after confirming, even on a double-click", async () => {
    const u = userEvent.setup();
    renderPayroll();
    await u.dblClick(await screen.findByRole("button", { name: "Mark paid" }));
    // Only one confirmation opens.
    const dialogs = await screen.findAllByText(/Mark this payroll run as paid/);
    expect(dialogs).toHaveLength(1);
    const confirm = screen.getAllByRole("button", { name: "Mark paid" }).pop()!;
    await u.click(confirm);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/pay"]));
    // the payout is taken out of a real account
    expect(bodies).toEqual([{ account_id: "a1" }]);
  });

  it("Mark paid sends an Idempotency-Key, reused when the same run's pay is retried", async () => {
    const u = userEvent.setup();
    failPost = true;
    renderPayroll();
    const pay = async () => {
      await u.click(await screen.findByRole("button", { name: "Mark paid" }));
      await screen.findByText(/Mark this payroll run as paid/);
      await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    };
    await pay();
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    await u.click(await screen.findByRole("button", { name: "OK" }));       // "Could not mark paid"
    failPost = false;
    await pay();
    await vi.waitFor(() => expect(posts).toHaveLength(2));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it("Void asks for a reason and posts it", async () => {
    const u = userEvent.setup();
    runStatus = "paid";
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Void" }));
    await u.type(await screen.findByRole("textbox"), "Wrong period");
    await u.click(screen.getByRole("button", { name: "Void run" }));
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/void"]));
    expect(bodies).toEqual([{ reason: "Wrong period" }]);
    expect(screen.queryByRole("button", { name: "Mark paid" })).toBeNull();
  });

  it("a failed payroll run is shown, not swallowed", async () => {
    const u = userEvent.setup();
    failPost = true;
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Run payroll (draft)" }));
    expect(await screen.findByText(/Could not run payroll/)).toBeTruthy();
    expect(posts).toEqual(["/api/payroll/run-all"]);
    // close it: dialogs queue, so an open one would hold up the next test's dialogs
    await u.click(screen.getAllByRole("button", { name: "OK" }).pop()!);
    await vi.waitFor(() => expect(screen.queryByText(/Could not run payroll/)).toBeNull());
  });

  it("Record payout keeps one Idempotency-Key per payout until it goes through", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><FinanceHub initialTab="reconcile" /></MemoryRouter>);
    const payout = async () => {
      await u.click(await screen.findByRole("button", { name: "Record payout" }));
      await screen.findByText(/Payout gross amount/);
      await u.type(screen.getAllByRole("textbox").pop()!, "100");
      await u.click(screen.getAllByRole("button", { name: "OK" }).pop()!);   // gross
      await screen.findByText(/Processing fee/);
      await u.click(screen.getAllByRole("button", { name: "OK" }).pop()!);   // fee (blank)
      await screen.findByText(/Reference/);
      await u.click(screen.getAllByRole("button", { name: "OK" }).pop()!);   // reference (blank)
    };
    failPost = true;
    await payout();
    await vi.waitFor(() => expect(posts).toEqual(["/api/finance/payouts"]));
    await screen.findByText("Could not record payout.");
    await u.click(screen.getAllByRole("button", { name: "OK" }).pop()!);
    await vi.waitFor(() => expect(screen.queryByText("Could not record payout.")).toBeNull());
    failPost = false;
    await payout();                                                       // the same payout, retried
    await vi.waitFor(() => expect(posts).toHaveLength(2));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    await payout();                                                       // the next payout
    await vi.waitFor(() => expect(posts).toHaveLength(3));
    expect(keys[2]).toBeTruthy();
    expect(keys[2]).not.toBe(keys[0]);
  });

  // QA 2026-12-13 bug 6: "Run payroll" saves drafts, and a draft could only be "Mark paid", which the
  // server refused. A draft now offers Confirm pay (and Discard); Mark paid waits until the pay is confirmed.
  it("a draft offers Confirm pay and Discard, not Mark paid", async () => {
    const u = userEvent.setup();
    runStatus = "draft";
    renderPayroll();
    const accrue = await screen.findByRole("button", { name: "Confirm pay" });
    expect(screen.getByRole("columnheader", { name: "Confirmed" })).toBeTruthy();
    expect(screen.queryByText(/Accru/)).toBeNull();                      // the old word is gone
    expect(screen.queryByRole("button", { name: "Mark paid" })).toBeNull();
    expect(screen.getByRole("button", { name: "Discard" })).toBeTruthy();
    await u.click(accrue);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/accrue"]));
  });

  it("Confirm pay and Discard are left out when the role can't confirm pay (like Orderry)", async () => {
    runStatus = "draft"; canAccrue = false;
    renderPayroll();
    await screen.findByText("Asha");
    expect(screen.queryByRole("button", { name: "Confirm pay" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull();
    expect(screen.queryByText(/“Confirm pay” permission/)).toBeNull();
  });

  it("a draft for the month still running can't be confirmed yet, and says why", async () => {
    runStatus = "draft";
    const now = new Date(); const m = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    runPeriod = [`${m}-01`, `${m}-28`];
    renderPayroll();
    const accrue = await screen.findByRole("button", { name: "Confirm pay" }) as HTMLButtonElement;
    expect(accrue.disabled).toBe(true);
    expect(accrue.title).toMatch(/month is over/);
  });

  it("'the month is over' goes by the shop's clock, not this computer's", async () => {
    // 23:30 UTC on 30 Nov is already 1 Dec in Kiritimati (UTC+14), so November is over for the shop
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-30T23:30:00Z"));
    shopTz = "Pacific/Kiritimati"; runStatus = "draft"; runPeriod = ["2026-11-01", "2026-11-30"];
    renderPayroll();
    const accrue = await screen.findByRole("button", { name: "Confirm pay" }) as HTMLButtonElement;
    expect(accrue.disabled).toBe(false);
  });

  it("Discard asks first, then deletes the draft", async () => {
    const u = userEvent.setup();
    runStatus = "draft";
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Discard" }));
    await screen.findByText(/Discard this draft/);
    await u.click(screen.getAllByRole("button", { name: "Discard draft" }).pop()!);
    await vi.waitFor(() => expect(deletes).toEqual(["/api/payroll/runs/r1"]));
  });

  // QA 21 Dec 2026 (M1): a payroll-only role sees no balances, so it got no warning at all. The
  // server's answer says the pay took the account below zero; that is said, without the amount.
  it("a payroll-only role is told when the pay took the account below zero", async () => {
    payrollOnly = true; payReply = { ok: true, overdrawn: true, account_balance: -800 };
    const u = userEvent.setup();
    render(<MemoryRouter><FinanceHub /></MemoryRouter>);
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    await screen.findByText(/Mark this payroll run as paid/);
    await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    const note = await screen.findByText(/Main till is now below zero/);
    expect(note.textContent).not.toMatch(/800/);                     // the balance is finance data
    await u.click(screen.getByRole("button", { name: "OK" }));
    await vi.waitFor(() => expect(screen.queryByText(/is now below zero/)).toBeNull());
  });

  it("a payroll-only role gets no note when the account covers the pay", async () => {
    payrollOnly = true; payReply = { ok: true, overdrawn: false };
    const u = userEvent.setup();
    render(<MemoryRouter><FinanceHub /></MemoryRouter>);
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    await screen.findByText(/Mark this payroll run as paid/);
    await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/pay"]));
    expect(screen.queryByText(/below zero/)).toBeNull();
  });

  it("a finance role, already warned before paying, gets no second note", async () => {
    tillBalance = 200; payReply = { ok: true, overdrawn: true, account_balance: -800 };
    const u = userEvent.setup();
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    await screen.findByText(/left below zero/);
    await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/pay"]));
    expect(screen.queryByText(/is now below zero/)).toBeNull();
  });

  // QA 2026-12-13 bug 26: paying could take a till below zero without a word.
  it("Mark paid shows what's in the account and warns when the pay is more than that", async () => {
    const u = userEvent.setup();
    tillBalance = 200;
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    const msg = await screen.findByText(/Mark this payroll run as paid/);
    expect(msg.textContent).toMatch(/Main till has \D*200\b/);
    expect(msg.textContent).toMatch(/more than Main till has, so it will be left below zero/);
    await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/pay"]));   // a warning, not a block
  });

  it("Mark paid shows every amount in the account's currency", async () => {
    const u = userEvent.setup();
    tillBalance = 200; tillSymbol = "£";
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    const msg = await screen.findByText(/Mark this payroll run as paid/);
    expect(msg.textContent).toMatch(/Main till has £200\b/);
    expect(msg.textContent).toMatch(/This takes £1,000 out of that account\./);
    expect(msg.textContent).not.toMatch(/payout|posts/);                // plain words, no bookkeeping jargon
    expect(msg.textContent).toMatch(/at \D?£800\b/);
    await u.click(screen.getByRole("button", { name: "Cancel" }));
  });

  it("Mark paid gives no warning when the account covers the pay", async () => {
    const u = userEvent.setup();
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    const msg = await screen.findByText(/Mark this payroll run as paid/);
    expect(msg.textContent).toMatch(/Main till has \D*5,000\b/);
    expect(msg.textContent).not.toMatch(/below zero/);
    await u.click(screen.getByRole("button", { name: "Cancel" }));   // dialogs queue: don't hold up the next test
    await vi.waitFor(() => expect(screen.queryByText(/Mark this payroll run as paid/)).toBeNull());
  });

  // QA 2026-12-13 bug 21: the Overview profit was all-time sales minus all-time expenses. It is now
  // the P&L's profit for this month so far, and says which days it covers.
  it("Overview profit is the P&L figure and names its period", async () => {
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect(await screen.findByText("Profit this month")).toBeTruthy();
    expect(await screen.findByText(/Dec 1 – Dec 16, 2026, as on Profit & loss/)).toBeTruthy();
    expect(screen.getByText("$35")).toBeTruthy();
  });

  // 392: a role without the profit right gets no profit figure from the server. The tile is dropped
  // entirely — not shown as $0, NaN or an empty card.
  it("hides the Profit tile when the summary carries no profit (no profit right)", async () => {
    hideProfit = true;
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect(await screen.findByText("Sales")).toBeTruthy();          // the Overview did load
    expect(screen.queryByText("Profit this month")).toBeNull();     // but the profit tile is gone
    expect(screen.queryByText(/NaN/)).toBeNull();                   // and nothing renders as NaN
  });

  // 392 B5: /finance/pnl needs can_see_profit. A finance role without it can't open Profit & loss,
  // so the tab is left out and the Overview tiles that linked there adjust.
  it("drops the Profit & loss tab for a role without the profit right", async () => {
    noProfitRight = true; hideProfit = true;
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect(await screen.findByText("Sales")).toBeTruthy();
    expect((await screen.findAllByRole("tab")).map((t) => t.textContent)).not.toContain("Profit & loss");
  });

  it("without the profit right, Sales isn't clickable and Expenses opens the Expenses tab", async () => {
    noProfitRight = true; hideProfit = true;
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    // Sales has no tab to link to → rendered as static text, not a button.
    const sales = (await screen.findByText("Sales")).closest("button, [role=button]");
    expect(sales).toBeNull();
    // Expenses links to the Expenses tab (one they can open), not Profit & loss. "Expenses" is also a
    // tab label, so pick the KPI tile — the button that isn't a tab.
    const expensesTile = screen.getAllByText("Expenses")
      .map((e) => e.closest("button")).find((b) => b && b.getAttribute("role") !== "tab");
    expect(expensesTile).toBeTruthy();
    await userEvent.click(expensesTile!);
    const active = (await screen.findAllByRole("tab")).find((t) => t.getAttribute("aria-selected") === "true");
    expect(active?.textContent).toBe("Expenses");
  });

  // QA 2026-12-18 M2: Profit & loss took "this month" from the browser's clock while Overview uses
  // the shop's, so with the browser in another timezone the two disagreed.
  it("Profit & loss opens on the same period as Overview's profit", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2027-01-01T05:00:00Z"));   // the browser's month is long past Overview's
    render(<MemoryRouter><FinanceHub initialTab="pnl" /></MemoryRouter>);
    await vi.waitFor(() => expect(gets.filter((u) => u.startsWith("/api/finance/pnl"))).toEqual(
      ["/api/finance/pnl?date_from=2026-12-01&date_to=2026-12-16"]));
  });

  it("with no period from Overview, Profit & loss opens on this month on the shop's clock", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-01T05:00:00Z"));
    // 1 Dec 19:00 in Kiritimati (UTC+14), 30 Nov 18:00 in Pago Pago (UTC-11): pick the shop whose
    // date isn't this computer's, whatever timezone the tests run in.
    const here = `${new Date().getFullYear()}-${String(new Date().getMonth() + 1).padStart(2, "0")}-${String(new Date().getDate()).padStart(2, "0")}`;
    const [tz, from, to] = here === "2026-12-01" ? ["Pacific/Pago_Pago", "2026-11-01", "2026-11-30"] : ["Pacific/Kiritimati", "2026-12-01", "2026-12-01"];
    shopTz = tz; profitPeriod = undefined;
    render(<MemoryRouter><FinanceHub initialTab="pnl" /></MemoryRouter>);
    await vi.waitFor(() => expect(gets.filter((u) => u.startsWith("/api/finance/pnl"))).toEqual(
      [`/api/finance/pnl?date_from=${from}&date_to=${to}`]));
  });

  // Review of M2: Profit & loss mustn't wait for Overview's all-time totals; it starts on the shop's
  // month and moves to Overview's period only if that differs and no dates were picked.
  it("Profit & loss loads on the shop's month before Overview's summary answers", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-18T05:00:00Z"));
    shopTz = "Asia/Kolkata";
    let answer = () => {};
    summaryHeld = new Promise<void>((r) => { answer = r; });
    render(<MemoryRouter><FinanceHub initialTab="pnl" /></MemoryRouter>);
    await vi.waitFor(() => expect(gets.filter((u) => u.startsWith("/api/finance/pnl"))).toEqual(
      ["/api/finance/pnl?date_from=2026-12-01&date_to=2026-12-18"]));
    answer();   // Overview's period (Dec 1–16) differs: one more load, on that period
    await vi.waitFor(() => expect(gets.filter((u) => u.startsWith("/api/finance/pnl"))).toEqual(
      ["/api/finance/pnl?date_from=2026-12-01&date_to=2026-12-18", "/api/finance/pnl?date_from=2026-12-01&date_to=2026-12-16"]));
  });

  it("Overview's period answering with the same dates loads Profit & loss once", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-16T05:00:00Z"));
    shopTz = "Asia/Kolkata";
    let answer = () => {};
    summaryHeld = new Promise<void>((r) => { answer = r; });
    render(<MemoryRouter><FinanceHub initialTab="pnl" /></MemoryRouter>);
    await vi.waitFor(() => expect(gets.filter((u) => u.startsWith("/api/finance/pnl")).length).toBe(1));
    answer();
    await vi.waitFor(() => expect(gets.some((u) => u.startsWith("/api/finance/reports/summary"))).toBe(true));
    await new Promise((r) => setTimeout(r, 50));
    expect(gets.filter((u) => u.startsWith("/api/finance/pnl"))).toEqual(["/api/finance/pnl?date_from=2026-12-01&date_to=2026-12-16"]);
  });

  // Review of #318: the month's profit sat under "Since you started" beside all-time cards, as if
  // sales minus expenses should equal it. The all-time cards now say so, and the heading is gone.
  it("Overview labels the all-time cards apart from this month's profit", async () => {
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect(await screen.findByText("Profit this month")).toBeTruthy();
    expect(screen.getByText("All time, after returns and refunds")).toBeTruthy();
    expect(screen.getAllByText("All time").length).toBe(1);        // Expenses
    expect(screen.queryByText("Since you started")).toBeNull();
  });

  // Owner 2026-12-17: someone who only runs payroll opens Finance on Payroll and can pay a run.
  it("a payroll-only role opens on Payroll, loads no finance data, and can mark a run paid", async () => {
    payrollOnly = true;
    const u = userEvent.setup();
    render(<MemoryRouter><FinanceHub /></MemoryRouter>);
    await u.click(await screen.findByRole("button", { name: "Mark paid" }));
    const msg = await screen.findByText(/Mark this payroll run as paid/);
    expect(msg.textContent).toContain("Main till");
    expect(msg.textContent).not.toContain(" has ");          // no balance: that's finance data
    await u.click(screen.getAllByRole("button", { name: "Mark paid" }).pop()!);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/pay"]));
    expect(bodies[0]).toEqual({ account_id: "a1" });
    expect(gets.some((g) => g.startsWith("/api/finance/") || g.startsWith("/api/cash/"))).toBe(false);
  });

  it("a payroll-only role sent to another Finance tab lands on Payroll, with only that tab", async () => {
    payrollOnly = true;
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Mark paid" })).toBeTruthy();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Payroll"]);
  });

  // QA 21 Dec 2026 (H1): the payroll data needs View payroll calculation and Manage payroll, so a
  // role missing either gets no Payroll tab (it used to show everyone's pay with the finance right).
  it("without Manage payroll there is no Payroll tab, even with the finance right", async () => {
    canManage = false;
    render(<MemoryRouter><FinanceHub initialTab="payroll" /></MemoryRouter>);
    expect((await screen.findAllByRole("tab")).map((t) => t.textContent)).not.toContain("Payroll");
    expect(gets.some((g) => g.startsWith("/api/payroll/"))).toBe(false);
  });

  // QA H1: paying out of a cashbox and voiding need Confirm pay, as the server does.
  it("without Confirm pay, Mark paid and Void are left out", async () => {
    canAccrue = false;
    render(<MemoryRouter><FinanceHub initialTab="payroll" /></MemoryRouter>);
    await screen.findByText("Asha");
    expect(screen.queryByRole("button", { name: "Mark paid" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Void" })).toBeNull();
  });
});

