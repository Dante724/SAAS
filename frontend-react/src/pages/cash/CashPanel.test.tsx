// Money-safety: cancelling the "Delete this transaction?" prompt must not void anything.
// promptDialog resolves null on Cancel / Escape / backdrop, "" on OK with no reason.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

// The shop is on UTC+14 (Kiritimati), so its day differs from the test browser's (UTC) every evening.
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: "Pacific/Kiritimati", failed: false, retry: () => {} }) }));

import CashPanel from "./CashPanel";
import { shopToday } from "../../lib/shopTime";

let calls: { method: string; url: string; key?: string; body?: any }[] = [];
let failNextPost = false;
let expenseTotal = 10;
const ROW = { id: "t1", txn_type: "income", amount: 50, comment: "Screen repair", status: "posted" };
let txnItems: Record<string, unknown>[] = [ROW];
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; failNextPost = false; txnItems = [ROW]; expenseTotal = 10;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, key: (init?.headers as Record<string, string> | undefined)?.["Idempotency-Key"],
                 body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "POST" && failNextPost) { failNextPost = false; return { ok: false, status: 502, statusText: "", headers: new Headers(), json: async () => ({ detail: "Bad gateway" }), text: async () => "{\"detail\":\"Bad gateway\"}" } as Response; }
    if (url.startsWith("/api/cash/accounts")) return reply({ items: [{ id: "acc1", name: "Till", payment_option: "cash", balance: 100 }, { id: "acc2", name: "Bank", payment_option: "card", balance: 0 }] });
    if (url.startsWith("/api/cash/transactions?")) return reply({ items: txnItems, total: 240,
      summary: { count: 237, income: 9000, expense: expenseTotal, today_in: 50, today_out: 0, today_net: 50 } });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const deletes = () => calls.filter((c) => c.method === "DELETE");

// The ledger row (and its Delete button) only appears after the accounts + transactions
// fetches resolve. Under a fully parallel `vitest run` that can exceed findBy's 1s default,
// so the first wait is generous and the tests get room for it.
const LOAD = { timeout: 5000 };
const findDelete = () => screen.findByRole("button", { name: "Delete" }, LOAD);

describe("CashPanel delete transaction", { timeout: 15000 }, () => {
  it("Cancel on the reason prompt sends no DELETE", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await u.click(await findDelete());
    await u.click(await screen.findByRole("button", { name: "Cancel" }));
    await new Promise((r) => setTimeout(r, 0));
    expect(deletes()).toHaveLength(0);
  });

  it("Escape on the reason prompt sends no DELETE", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await u.click(await findDelete());
    await screen.findByRole("button", { name: "Cancel" });
    await u.keyboard("{Escape}");
    await new Promise((r) => setTimeout(r, 0));
    expect(deletes()).toHaveLength(0);
  });

  it("OK with no reason still voids the transaction", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await u.click(await findDelete());
    await u.click(await screen.findByRole("button", { name: "OK" }));
    await vi.waitFor(() => expect(deletes()).toHaveLength(1));
    expect(deletes()[0].url).toBe("/api/cash/transactions/t1");
  });

  it("OK with a reason sends it along", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await u.click(await findDelete());
    await u.type(await screen.findByRole("textbox"), "duplicate");
    await u.click(screen.getByRole("button", { name: "OK" }));
    await vi.waitFor(() => expect(deletes()).toHaveLength(1));
    expect(deletes()[0].url).toBe("/api/cash/transactions/t1?reason=duplicate");
  });
});

describe("CashPanel ledger paging", { timeout: 15000 }, () => {
  it("asks the server for one page plus full-set totals", async () => {
    render(<CashPanel />);
    expect(await screen.findByText(/237 transactions/, {}, LOAD)).toBeTruthy();
    const u = new URL(calls.find((c) => c.url.startsWith("/api/cash/transactions?"))!.url, "http://x");
    expect(u.searchParams.get("account_id")).toBe("acc1");
    expect(u.searchParams.get("limit")).toBe("50");
    expect(u.searchParams.get("summary")).toBe("true");
    expect(calls.every((c) => !c.url.includes("limit=1000"))).toBe(true);
  });
});

// Architecture review: a manual entry or a transfer must post once, however often it is sent.
// Each one carries an Idempotency-Key; a retry of the same entry reuses it, the next entry gets a new one.
describe("CashPanel money entries send an Idempotency-Key", { timeout: 15000 }, () => {
  const posts = (path: string) => calls.filter((c) => c.method === "POST" && c.url === path);

  it("income: a retry after a failure reuses the key, the next entry gets a new one", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await screen.findByText(/237 transactions/, {}, LOAD);
    await u.click(screen.getAllByRole("button", { name: "Income" })[0]);
    await u.type(screen.getByRole("spinbutton"), "25");
    failNextPost = true;
    await u.click(screen.getAllByRole("button", { name: "Income" }).pop()!);   // fails (502)
    await vi.waitFor(() => expect(posts("/api/cash/transactions")).toHaveLength(1));
    await u.click(screen.getAllByRole("button", { name: "Income" }).pop()!);   // retried: goes through
    await vi.waitFor(() => expect(posts("/api/cash/transactions")).toHaveLength(2));
    const [a, b] = posts("/api/cash/transactions");
    expect(a.key).toBeTruthy();
    expect(b.key).toBe(a.key);
    await u.click(screen.getAllByRole("button", { name: "Income" })[0]);         // a new entry
    await u.type(screen.getByRole("spinbutton"), "25");
    await u.click(screen.getAllByRole("button", { name: "Income" }).pop()!);
    await vi.waitFor(() => expect(posts("/api/cash/transactions")).toHaveLength(3));
    expect(posts("/api/cash/transactions")[2].key).toBeTruthy();
    expect(posts("/api/cash/transactions")[2].key).not.toBe(a.key);
  });

  it("transfer carries a key", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await screen.findByText(/237 transactions/, {}, LOAD);
    await u.click(screen.getAllByRole("button", { name: "Transfer" })[0]);
    await u.type(screen.getByRole("spinbutton"), "40");
    await u.click(screen.getAllByRole("button", { name: "Transfer" }).pop()!);
    await vi.waitFor(() => expect(posts("/api/cash/transfer")).toHaveLength(1));
    expect(posts("/api/cash/transfer")[0].key).toBeTruthy();
    expect(posts("/api/cash/transfer")[0].body).toMatchObject({ from_account_id: "acc1", to_account_id: "acc2", amount: 40 });
  });
});

// Wave 4 C1: "Accept" only where the server says a split contact leg is pending; "Reverse payment" only on
// a reversible supplier payment, sent once with an Idempotency-Key.
describe("CashPanel split-leg and supplier-payment actions", { timeout: 15000 }, () => {
  const posts = () => calls.filter((c) => c.method === "POST");

  it("shows Accept only on a pending split leg and sends the reason", async () => {
    txnItems = [ROW, { id: "t2", txn_type: "income", amount: 60, comment: "Advance", status: "deleted", ref_type: "client", split_pending: true }];
    const u = userEvent.setup();
    render(<CashPanel />);
    const accept = await screen.findAllByRole("button", { name: "Accept" }, LOAD);
    expect(accept).toHaveLength(1);
    await u.click(accept[0]);
    await u.type(await screen.findByRole("textbox"), "refunded by bank transfer");
    await u.click(screen.getByRole("button", { name: "OK" }));
    await vi.waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].url).toBe("/api/cash/transactions/t2/accept-split");
    expect(posts()[0].body).toEqual({ reason: "refunded by bank transfer" });
  });

  it("Cancel on Accept sends nothing", async () => {
    txnItems = [{ ...ROW, split_pending: true }];
    const u = userEvent.setup();
    render(<CashPanel />);
    await u.click(await screen.findByRole("button", { name: "Accept" }, LOAD));
    await u.click(await screen.findByRole("button", { name: "Cancel" }));
    await new Promise((r) => setTimeout(r, 0));
    expect(posts()).toHaveLength(0);
  });

  it("reverses a supplier payment with a key", async () => {
    txnItems = [ROW, { id: "t3", txn_type: "expense", amount: -310, comment: "Invoice PP-2231", status: "active", ref_type: "supplier_payment", ref_id: "sup1", supplier_payment_reversible: true }];
    const u = userEvent.setup();
    render(<CashPanel />);
    const rev = await screen.findAllByRole("button", { name: "Reverse payment" }, LOAD);
    expect(rev).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    await u.click(rev[0]);
    await u.type(await screen.findByRole("textbox"), "paid twice");
    await u.click(screen.getByRole("button", { name: "OK" }));
    await vi.waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].url).toBe("/api/suppliers/sup1/payments/t3/reverse");
    expect(posts()[0].body).toEqual({ reason: "paid twice" });
    expect(posts()[0].key).toBeTruthy();
  });
});

// Polish: a zero "Out today" is not money going out, so it isn't shown in red.
describe("CashPanel today tiles", { timeout: 15000 }, () => {
  it("a zero Out today is not red; a non-zero In today is green", async () => {
    render(<CashPanel />);
    await findDelete();
    const out = screen.getByText("Out today").nextElementSibling as HTMLElement;
    const inn = screen.getByText("In today").nextElementSibling as HTMLElement;
    expect(out.className).not.toMatch(/rose/);
    expect(inn.className).toMatch(/emerald/);
  });

  it("a zero Expense total in the ledger footer is not red", async () => {
    expenseTotal = 0;
    render(<CashPanel />);
    await findDelete();
    const foot = document.querySelector("tfoot tr")!.children;
    expect((foot[2] as HTMLElement).className).not.toMatch(/rose/);    // expense total (0 here)
  });
});

describe("CashPanel › shop clock", { timeout: 15000 }, () => {
  it("asks for the shop's today and dates each row on the shop's clock", async () => {
    txnItems = [{ ...ROW, actual_date: "2026-12-09T20:00:00Z" }];   // Dec 9 in UTC, Dec 10 in the shop
    render(<CashPanel />);
    expect(await screen.findByText(/Dec 10, 2026/, {}, LOAD)).toBeTruthy();
    const u = new URL(calls.find((c) => c.url.startsWith("/api/cash/transactions?"))!.url, "http://x");
    expect(u.searchParams.get("day")).toBe(shopToday("Pacific/Kiritimati"));
  });
});
