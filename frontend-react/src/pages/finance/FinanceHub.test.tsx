// Money-safety on the Payroll tab: "Mark paid" asks first, can't double-post, and
// payroll errors are shown instead of swallowed.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({ default: () => <input aria-label="date" /> }));

import FinanceHub from "./FinanceHub";

let posts: string[] = [];
let bodies: unknown[] = [];
let keys: (string | undefined)[] = [];
let failPost = false;
let runStatus = "accrued";
let runPeriod = ["2026-10-01", "2026-10-31"];
let deletes: string[] = [];
const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => (typeof body === "string" ? body : JSON.stringify(body)) }) as Response;

beforeEach(() => {
  posts = []; bodies = []; keys = []; failPost = false; runStatus = "accrued"; runPeriod = ["2026-10-01", "2026-10-31"]; deletes = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "DELETE") { deletes.push(url); return reply(200, { ok: true }); }
    if (init?.method === "POST") { posts.push(url); keys.push((init.headers as Record<string, string> | undefined)?.["Idempotency-Key"]); bodies.push(JSON.parse(String(init.body || "{}"))); return failPost ? reply(500, "boom") : reply(200, {}); }
    if (url.startsWith("/api/payroll/runs")) return reply(200, { items: [{ id: "r1", employee_name: "Ann", period_start: runPeriod[0], period_end: runPeriod[1], status: runStatus }] });
    if (url.startsWith("/api/cash/summary")) return reply(200, { accounts: [{ id: "a1", name: "Main till" }] });
    return reply(200, { items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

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
});

// QA H6: payroll can be paid from the web: a draft is accrued (or discarded) first.
const pad = (n: number) => String(n).padStart(2, "0");
const lastMonth = () => { const d = new Date(); const p = new Date(d.getFullYear(), d.getMonth() - 1, 1); return `${p.getFullYear()}-${pad(p.getMonth() + 1)}`; };

describe("FinanceHub payroll drafts (QA H6)", () => {
  it("the month defaults to last month, and Run payroll drafts that month", async () => {
    const u = userEvent.setup();
    renderPayroll();
    const m = lastMonth();
    expect((await screen.findByLabelText("Month") as HTMLInputElement).value).toBe(m);
    await u.click(await screen.findByRole("button", { name: "Run payroll (draft)" }));
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/run-all"]));
    expect(bodies[0]).toMatchObject({ period_start: `${m}-01`, draft: true });
  });

  it("a draft offers Accrue and Discard, not Mark paid or Void", async () => {
    runStatus = "draft";
    renderPayroll();
    expect(await screen.findByRole("button", { name: "Accrue" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Discard" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Mark paid" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Void" })).toBeNull();
    expect(screen.getByText("Ann")).toBeTruthy();
  });

  it("Accrue asks first and posts once with an Idempotency-Key, even on a double-click", async () => {
    const u = userEvent.setup();
    runStatus = "draft";
    renderPayroll();
    await u.dblClick(await screen.findByRole("button", { name: "Accrue" }));
    expect(await screen.findAllByText(/Accrue this payroll run/)).toHaveLength(1);
    await u.click(screen.getAllByRole("button", { name: "Accrue" }).pop()!);
    await vi.waitFor(() => expect(posts).toEqual(["/api/payroll/runs/r1/accrue"]));
    expect(keys[0]).toBeTruthy();
  });

  it("Discard asks first, then deletes the draft", async () => {
    const u = userEvent.setup();
    runStatus = "draft";
    renderPayroll();
    await u.click(await screen.findByRole("button", { name: "Discard" }));
    await u.click(screen.getAllByRole("button", { name: "Discard" }).pop()!);
    await vi.waitFor(() => expect(deletes).toEqual(["/api/payroll/runs/r1"]));
    expect(posts).toHaveLength(0);
  });

  it("a draft for a month that isn't over can't be accrued yet, and says why", async () => {
    runStatus = "draft";
    const d = new Date();
    const m = `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
    runPeriod = [`${m}-01`, `${m}-${pad(d.getDate())}`];
    renderPayroll();
    const btn = await screen.findByRole("button", { name: "Accrue" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(screen.getAllByText(/once the month is over/)).toHaveLength(1);          // said once
    expect(btn.getAttribute("title")).toBeNull();
  });
});
