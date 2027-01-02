// PR C2: the till's money rules on screen. Within the limit nothing changes (no new step). Over it,
// Charge opens one small manager-PIN dialog and the sale goes with the approval. A role at "No"
// gets the server's sentence as a toast, never a dialog. A cash refund of a card sale uses the same
// dialog, and "open the drawer first" is shown as it is.
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within, fireEvent, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/scanner", async (orig) => ({ ...(await orig<typeof import("../../lib/scanner")>()), scanBeep: vi.fn() }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));

import { MemoryRouter } from "react-router-dom";
import SalesPOS, { ReturnSheet } from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const CASE = { id: "p1", name: "Phone case", sku: "CASE", sell_price: 100, qty_available: 9 };
type Call = { method: string; path: string; body: any; key?: string };
let calls: Call[] = [];
let approval: Record<string, unknown> | undefined;
let sale: (body: any) => Response;

const quoteFor = (b: any) => {
  const sub = b.lines.reduce((s: number, l: any) => s + l.unit_price * l.qty, 0);
  const total = Math.max(sub - (b.discount || 0), 0);
  return { subtotal: sub, discount: b.discount || 0, coupon: 0, loyalty: 0, discount_total: b.discount || 0, taxes: [], tax_total: 0, tax_included: 0,
    total, gift_card: 0, due: total, cash_tendered: null, change_due: null, problems: {}, ...(approval && (b.discount || 0) > 0 ? { approval } : {}) };
};

beforeAll(() => { getComputedStyle(document.body); });
beforeEach(() => {
  calls = [];
  try { localStorage.clear(); } catch { /* ignore */ }
  approval = undefined;
  sale = (b) => reply({ id: "s1", sale_number: "S-1", total: quoteFor(b).total, due: 0, paid: true, redeemed: {}, change_due: null }, 201);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method, path: u.pathname, body, key: (init?.headers as Record<string, string> | undefined)?.["Idempotency-Key"] });
    if (u.pathname === "/api/sales/quote") return reply(quoteFor(body));
    if (u.pathname === "/api/sales" && method === "POST") return sale(body);
    if (u.pathname === "/api/sales/items") return reply({ items: [CASE], total: 1 });
    if (u.pathname === "/api/sales/till") return reply({ location: { id: "l1", name: "Main" }, branches: [{ id: "l1", name: "Main" }], accounts: [{ id: "cash", name: "Till", payment_option: "cash" }], account_id: "cash", take_payments: true, services: true, today: null });
    if (u.pathname === "/api/cash/accounts") return reply({ items: [{ id: "cash", name: "Till", payment_option: "cash" }] });
    if (u.pathname === "/api/manager-approvals/approvers") return reply({ items: [{ id: "m1", name: "Maya Manager" }] });
    if (u.pathname === "/api/manager-approvals" && method === "POST") return reply({ approval_id: "ap1" }, 201);
    if (u.pathname === "/api/sales/s1/receipt") return reply({ sale_number: "S-1", shop_name: "Shop", total: 70, paid: true, lines: [], text: "" });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

const charge = () => screen.getByRole("button", { name: /^Charge (?!on reader)/ });
const salePosts = () => calls.filter((c) => c.path === "/api/sales" && c.method === "POST");
const pinDialog = () => screen.queryByRole("dialog", { name: "A manager's PIN is needed" });

async function cartWithDiscount(u: ReturnType<typeof userEvent.setup>, off: string) {
  render(<SalesPOS />, { wrapper: MemoryRouter });
  await u.click(await screen.findByText("Phone case"));
  await u.click(screen.getByRole("button", { name: "Discount" }));
  const discount = screen.getByLabelText(/Discount/);
  await u.clear(discount); await u.type(discount, off);
  await waitFor(() => expect(charge()).toHaveTextContent(`Charge $${100 - Number(off)}`));
}

async function approveInDialog() {
  const dlg = await screen.findByRole("dialog", { name: "A manager's PIN is needed" });
  await within(dlg).findByRole("option", { name: "Maya Manager" });
  await waitFor(() => expect(within(dlg).getByLabelText("Manager")).toHaveValue("m1"));
  fireEvent.change(within(dlg).getByLabelText("Their PIN"), { target: { value: "4826" } });
  fireEvent.change(within(dlg).getByLabelText("Reason"), { target: { value: "Price match" } });
  await act(async () => { fireEvent.click(within(dlg).getByRole("button", { name: "Approve" })); });
  return dlg;
}

describe("Till: within the limit", () => {
  it("charges straight away: no PIN line, no dialog, no approval sent", async () => {
    const u = userEvent.setup();
    await cartWithDiscount(u, "10");
    expect(screen.queryByText("Needs a manager's PIN")).toBeNull();
    await u.click(charge());
    await waitFor(() => expect(salePosts()).toHaveLength(1));
    expect(pinDialog()).toBeNull();
    expect(salePosts()[0].body.approval_id).toBeUndefined();
    expect(calls.some((c) => c.path.startsWith("/api/manager-approvals"))).toBe(false);
  });
});

describe("Till: over the limit", () => {
  const OVER = { needed: true, message: "This discount (30%) is over your 25% limit. Ask a manager to enter their PIN.", action: "sale.discount", requested_pct: 30, max_pct: 25, fingerprint: "f" };

  it("says so under Charge, opens the dialog on Charge and sends the sale with the approval", async () => {
    approval = OVER;
    const u = userEvent.setup();
    await cartWithDiscount(u, "30");
    expect(screen.getByText("Needs a manager's PIN")).toBeInTheDocument();
    expect(charge()).toBeEnabled();
    await u.click(charge());
    const dlg = await screen.findByRole("dialog", { name: "A manager's PIN is needed" });
    expect(within(dlg).getByText(OVER.message)).toBeInTheDocument();
    expect(salePosts()).toHaveLength(0);                       // nothing is sent before the manager approves
    await approveInDialog();
    await waitFor(() => expect(salePosts()).toHaveLength(1));
    expect(salePosts()[0].body.approval_id).toBe("ap1");
    const asked = calls.find((c) => c.path === "/api/manager-approvals" && c.method === "POST")!.body;
    expect(asked.action).toBe("sale.discount");
    expect(asked.body.discount).toBe(30);                      // the manager approves this exact cart
    expect(asked.body.lines[0]).toMatchObject({ ref_id: "p1", unit_price: 100 });
    await waitFor(() => expect(pinDialog()).toBeNull());
  });

  it("Cancel keeps the cart and sends nothing", async () => {
    approval = OVER;
    const u = userEvent.setup();
    await cartWithDiscount(u, "30");
    await u.click(charge());
    const dlg = await screen.findByRole("dialog", { name: "A manager's PIN is needed" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(pinDialog()).toBeNull());
    expect(salePosts()).toHaveLength(0);
    expect(screen.getAllByTestId("cart-line")).toHaveLength(1);
  });

  it("if the sale itself comes back needs_approval (an old quote), the dialog opens and the sale is re-sent once", async () => {
    let first = true;
    sale = (b) => {
      if (first) { first = false; return reply({ detail: { code: "needs_approval", action: "sale.discount", message: OVER.message, requested_pct: 30 } }, 403); }
      return reply({ id: "s1", sale_number: "S-1", total: 70, due: 0, paid: true, redeemed: {}, change_due: null, approval_id: b.approval_id }, 201);
    };
    const u = userEvent.setup();
    await cartWithDiscount(u, "30");
    await u.click(charge());
    await approveInDialog();
    await waitFor(() => expect(salePosts()).toHaveLength(2));
    expect(salePosts()[1].body.approval_id).toBe("ap1");
    expect(salePosts()[1].key).not.toBe(salePosts()[0].key);   // a different request, so a fresh key
  });

  it("a role at No: the server's sentence as a toast, never a dialog", async () => {
    approval = { needed: true, denied: true, code: "discount_denied", message: "A discount needs the “Give discounts (jobs, the till, coupons)” permission, and a price below the list price is a discount. Ask a manager to ring up this sale." };
    const u = userEvent.setup();
    await cartWithDiscount(u, "30");
    await u.click(charge());
    expect(await screen.findByRole("status")).toHaveTextContent("A discount needs the “Give discounts (jobs, the till, coupons)” permission, and a price below the list price is a discount. Ask a manager to ring up this sale.");
    expect(pinDialog()).toBeNull();
    expect(salePosts()).toHaveLength(0);
  });

  it("a 403 discount_denied from the sale is shown as its sentence", async () => {
    sale = () => reply({ detail: { code: "price_denied", message: "Your role can't change prices. Use the list price or ask a manager." } }, 403);
    const u = userEvent.setup();
    await cartWithDiscount(u, "10");
    await u.click(charge());
    expect(await screen.findByRole("status")).toHaveTextContent("Your role can't change prices. Use the list price or ask a manager.");
    expect(pinDialog()).toBeNull();
  });
});

describe("Returns: money back another way", () => {
  const SALE = { id: "s9", sale_number: "S-9", total: 40, account_id: "card", gift_card: 0,
    lines: [{ id: "l1", kind: "product", description: "Phone case", qty: 1, total: 40, returnable: 1 }] };
  const ACCOUNTS = [{ id: "card", name: "Card", payment_option: "card" }, { id: "cash", name: "Till", payment_option: "cash" }];
  let refund: (b: any, n: number) => Response;
  let n = 0;
  beforeEach(() => {
    n = 0;
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url: any, init?: RequestInit) => {
      const u = new URL(url, "http://x");
      if (u.pathname === "/api/sales/s9") return reply(SALE);
      if (u.pathname === "/api/sales/s9/returns") {
        const body = JSON.parse(String(init!.body));
        calls.push({ method: "POST", path: u.pathname, body, key: (init!.headers as Record<string, string>)["Idempotency-Key"] });
        return refund(body, n++);
      }
      return base(url, init);
    });
  });

  async function returnInCash(onDone = vi.fn()) {
    const u = userEvent.setup();
    render(<ReturnSheet saleId="s9" accounts={ACCOUNTS} onClose={() => {}} onDone={onDone} />);
    await u.click(await screen.findByRole("button", { name: "Return one more Phone case" }));
    fireEvent.change(screen.getByLabelText("Refund from"), { target: { value: "cash" } });
    await u.click(screen.getByRole("button", { name: /Return and refund/ }));
    return u;
  }
  const posts = () => calls.filter((c) => c.path === "/api/sales/s9/returns");

  it("a cash refund of a card sale opens the same dialog, then returns with the approval", async () => {
    const msg = "This sale was paid by card. Refund it the same way, or ask a manager to approve a cash refund with their PIN.";
    refund = (b, i) => i === 0
      ? reply({ detail: { code: "needs_approval", action: "refund.other_tender", message: msg, amount: 40, cash_room: 0 } }, 409)
      : reply({ refunded: 40, gift_card: 0 }, 201);
    const onDone = vi.fn();
    await returnInCash(onDone);
    const dlg = await screen.findByRole("dialog", { name: "A manager's PIN is needed" });
    expect(within(dlg).getByText(msg)).toBeInTheDocument();
    await approveInDialog();
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(posts()).toHaveLength(2);
    expect(posts()[1].body).toMatchObject({ account_id: "cash", approval_id: "ap1", lines: [{ line_id: "l1", qty: 1 }] });
    expect(posts()[1].key).not.toBe(posts()[0].key);
    const asked = calls.find((c) => c.path === "/api/manager-approvals" && c.method === "POST")!.body;
    expect(asked).toMatchObject({ action: "refund.other_tender", body: { sale_id: "s9", account_id: "cash", lines: [{ line_id: "l1", qty: 1 }] } });
  });

  it("\"Open the cash drawer first\" is shown plainly, with no dialog", async () => {
    refund = () => reply({ detail: "Open the cash drawer first, then refund." }, 409);
    await returnInCash();
    expect(await screen.findByRole("alert")).toHaveTextContent("Open the cash drawer first, then refund.");
    expect(pinDialog()).toBeNull();
  });

  it("a missing refund right is shown as the server says it", async () => {
    refund = () => reply({ detail: "Your role can't refund in cash. Ask a manager." }, 403);
    await returnInCash();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role can't refund in cash. Ask a manager.");
  });
});
