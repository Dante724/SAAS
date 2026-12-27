// Money-safety: cancelling the "Delete this transaction?" prompt must not void anything.
// promptDialog resolves null on Cancel / Escape / backdrop, "" on OK with no reason.
import { within, describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

// The shop is on UTC+14 (Kiritimati), so its day differs from the test browser's (UTC) every evening.
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: "Pacific/Kiritimati", failed: false, retry: () => {} }) }));

// The shop's base currency, and permissions the role is missing.
let denied: string[] = [];
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { currency_code: "INR" }, can: (c?: string) => !denied.includes(c || "") }) };
});
// The drawer controls stand in for themselves: what matters is the currency they are counted in.
vi.mock("./CashDrawer", () => ({ default: ({ currencyCode }: { currencyCode?: string }) => <div data-testid="drawer" data-currency={currencyCode ?? ""} /> }));

import CashPanel from "./CashPanel";
import { shopToday } from "../../lib/shopTime";

let calls: { method: string; url: string; key?: string; body?: any }[] = [];
let failNextPost = false;
let expenseTotal = 10;
const ROW = { id: "t1", txn_type: "income", amount: 50, comment: "Screen repair", status: "posted" };
let txnItems: Record<string, unknown>[] = [ROW];
let accountItems: Record<string, unknown>[] = [];
let holdPost: Promise<void> | null = null;
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; failNextPost = false; txnItems = [ROW]; expenseTotal = 10; denied = []; holdPost = null;
  accountItems = [{ id: "acc1", name: "Till", payment_option: "cash", balance: 100 }, { id: "acc2", name: "Bank", payment_option: "card", balance: 0 }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, key: (init?.headers as Record<string, string> | undefined)?.["Idempotency-Key"],
                 body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "POST" && holdPost) await holdPost;
    if (method === "POST" && failNextPost) { failNextPost = false; return { ok: false, status: 502, statusText: "", headers: new Headers(), json: async () => ({ detail: "Bad gateway" }), text: async () => "{\"detail\":\"Bad gateway\"}" } as Response; }
    if (url.startsWith("/api/cash/accounts")) return reply({ items: accountItems });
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

// QA 2026-12-13 bug 23: a till in the shop's own currency has no currency code, so the count
// fell back to a generic set of notes with no coins. It now counts in the shop's currency.
describe("CashPanel drawer count currency", { timeout: 15000 }, () => {
  it("a till with no currency of its own is counted in the shop's currency", async () => {
    render(<CashPanel />);
    expect((await screen.findByTestId("drawer", {}, LOAD)).dataset.currency).toBe("INR");
  });

  it("a foreign-currency till is counted in its own currency", async () => {
    accountItems = [{ id: "acc1", name: "Dollar till", payment_option: "cash", balance: 100, currency_code: "USD" }];
    render(<CashPanel />);
    expect((await screen.findByTestId("drawer", {}, LOAD)).dataset.currency).toBe("USD");
  });
});

// QA 2026-12-13 S4: a double-clicked expense said "recorded" twice.
describe("CashPanel entry double-click", { timeout: 15000 }, () => {
  it("a double-clicked Expense is sent once and says recorded once", async () => {
    const u = userEvent.setup();
    render(<CashPanel />);
    await screen.findByText(/237 transactions/, {}, LOAD);
    await u.click(screen.getAllByRole("button", { name: "Expense" })[0]);
    await u.type(screen.getByRole("spinbutton"), "12");
    let release!: () => void;
    holdPost = new Promise((r) => { release = r; });
    await u.dblClick(screen.getAllByRole("button", { name: "Expense" }).pop()!);
    release();
    await screen.findByText("Expense recorded");
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.filter((c) => c.method === "POST" && c.url === "/api/cash/transactions")).toHaveLength(1);
    expect(screen.getAllByText("Expense recorded")).toHaveLength(1);
  });
});

// QA 2026-12-13 P6: front desk saw a live "New cashbox" that then failed.
describe("CashPanel new cashbox permission", { timeout: 15000 }, () => {
  it("Cashbox is left out when the role can't create accounts (like Orderry)", async () => {
    denied = ["can_manage_accounts"];
    render(<CashPanel />);
    await screen.findByRole("button", { name: /Income/ }, LOAD);
    expect(screen.queryByRole("button", { name: "Cashbox" })).toBeNull();
    expect(screen.queryByText(/Create, edit and delete accounts/)).toBeNull();
  });

  it("New cashbox on the empty page is left out too", async () => {
    denied = ["can_manage_accounts"]; accountItems = [];
    render(<CashPanel />);
    await screen.findByText("No cashboxes yet", undefined, LOAD);
    expect(screen.queryByText("Add your first cashbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "New cashbox" })).toBeNull();
    expect(screen.queryByText(/Create, edit and delete accounts/)).toBeNull();
  });

  it("with the permission, Cashbox opens the new cashbox form", async () => {
    render(<CashPanel />);
    const add = await screen.findByRole("button", { name: "Cashbox" }, LOAD) as HTMLButtonElement;
    expect(add.disabled).toBe(false);
    // QA Dec 2026 (low #9): the panel it opens is titled for what it makes, not "New account".
    await userEvent.setup().click(add);
    expect(await screen.findByRole("heading", { name: "New cashbox" })).toBeInTheDocument();
    expect(screen.queryByText("New account")).not.toBeInTheDocument();
  });
});

// Audit bug (Dec 22): the cashbox's Access tab is obeyed. What it doesn't allow is greyed out
// (not hidden), and a hidden balance says so instead of showing 0.
describe("CashPanel follows the cashbox's Access tab", { timeout: 15000 }, () => {
  it("greys out what the cashbox doesn't allow and doesn't show a hidden balance as 0", async () => {
    denied = ["can_manage_accounts"];
    accountItems = [{ id: "acc1", name: "Safe", payment_option: "cash", allowed_actions: ["income"] },
                    { id: "acc2", name: "Bank", payment_option: "card", balance: 0 }];
    render(<CashPanel />);
    expect(await screen.findAllByText("Hidden", undefined, LOAD)).not.toHaveLength(0);
    expect(screen.getByRole("button", { name: /Income/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /Expense/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Transfer/ })).toBeDisabled();
    expect(await screen.findByText(/transactions are hidden/i)).toBeInTheDocument();
    expect(calls.some((c) => c.url.startsWith("/api/cash/transactions?"))).toBe(false);
  });
});

// Design audit 22 Dec 2026: the chosen cashbox's balance showed in the side list and again as a 48px number.
describe("CashPanel balance shown once", { timeout: 15000 }, () => {
  it("shows the Till's balance once, in the list", async () => {
    accountItems = [{ id: "acc1", name: "Till", payment_option: "cash", balance: 2750 }, { id: "acc2", name: "Bank", payment_option: "card", balance: 0 }];
    const { container } = render(<CashPanel />);
    await within(container).findByText("In today", {}, LOAD);
    // a ledger row's "balance after" is a different figure; the cashbox balance itself shows once
    expect(within(container).getAllByText(/2,750/).filter((e) => !e.closest("table"))).toHaveLength(1);
  });
});
