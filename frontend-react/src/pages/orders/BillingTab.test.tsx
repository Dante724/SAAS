// QA 18 Dec 2026 (M4-M6), owner rule 22 Dec 2026: money controls on a job's Billing
// tab are left out for a role that can't use them (like Orderry) — never greyed, never a silent 403.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const allowed = { set: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: (c?: string) => !c || allowed.set.has(c), fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import BillingTab from "./BillingTab";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [] });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("BillingTab money rights", () => {
  it("leaves out the deposit, points, coupon and gift card for a role with none of the rights, with no note", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    await screen.findByText("Still to pay");
    expect(screen.queryByRole("button", { name: "Request" })).toBeNull();
    for (const n of ["25%", "50%", "100%"]) expect(screen.queryByRole("button", { name: n })).toBeNull();
    expect(screen.queryByLabelText("Deposit amount")).toBeNull();
    expect(screen.queryByText("Deposit request")).toBeNull();
    for (const n of ["Loyalty points", "Coupon code", "Gift card"]) expect(screen.queryByLabelText(n)).toBeNull();
    expect(screen.queryByText("Points, coupons and gift cards")).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
  });

  it("someone who takes payments can set a deposit and take a gift card, but not points or coupons", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "25%" })).toBeEnabled();
    expect(screen.getByLabelText("Deposit amount")).toBeEnabled();
    expect(screen.getByLabelText("Gift card")).toBeEnabled();
    expect(screen.queryByLabelText("Coupon code")).toBeNull();
    expect(screen.queryByLabelText("Loyalty points")).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
  });

  it("someone with the discount right also gets points and coupons", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments", "can_discount_no_approval"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByLabelText("Coupon code")).toBeEnabled();
    expect(screen.getByLabelText("Loyalty points")).toBeEnabled();
    expect(screen.getByLabelText("Gift card")).toBeEnabled();
  });

  it("without View invoices, shows neither a permission note nor the empty lines", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    await screen.findByText("Still to pay");
    expect(screen.queryByText(/View invoices/)).not.toBeInTheDocument();
    expect(screen.queryByText("No payments yet.")).not.toBeInTheDocument();
  });

  it("with View invoices, an empty job says the empty lines", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByText("No payments yet.")).toBeInTheDocument();
  });
});

describe("BillingTab prepayment", () => {
  const prepay = () => screen.queryByRole("button", { name: "Prepayment" });

  it("is offered to whoever takes payments, not to someone who only sees finance", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments"]);
    const { unmount } = render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Prepayment" })).toBeEnabled();
    unmount();
    allowed.set = new Set(["can_view_invoices_tab", "can_view_finance"]);
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    await screen.findByText("Still to pay");
    expect(prepay()).toBeNull();
  });

  it("can be taken on an open work order with nothing priced yet, without Take payment or a link", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments", "can_create_payment_links"]);
    const { unmount } = render(<BillingTab orderId="o1" total={0} takesAdvance onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Prepayment" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Take payment/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Payment link/ })).toBeNull();
    unmount();
    render(<BillingTab orderId="o1" total={0} onFlash={vi.fn()} />);   // an estimate or a closed job
    await screen.findByText("Nothing to pay yet");
    expect(prepay()).toBeNull();
  });

  it("sends the chosen method, and says what was paid in advance", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices", "can_take_payments"]);
    const sent: any[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") { sent.push(JSON.parse(String(init.body))); return reply({ ok: true }); }
      if (url.includes("/payment-context")) return reply({ order_total: 0, already_paid: 0, prepaid: 0, remaining: 0, accounts_by_method: {
        cash: [{ id: "till", name: "Till", payment_option: "cash" }], card: [{ id: "cards", name: "Card account", payment_option: "card" }] } });
      if (url.includes("/invoices")) return reply({ invoices: [], payments: sent.length ? [{ id: "p1", kind: "prepayment", method: "card", amount: 30 }] : [] });
      return reply({});
    }));
    const u = userEvent.setup();
    render(<BillingTab orderId="o1" total={0} takesAdvance onFlash={vi.fn()} />);
    await u.click(await screen.findByRole("button", { name: "Prepayment" }));
    expect(await screen.findByText(/Nothing is priced yet/)).toBeInTheDocument();
    await u.type(screen.getByLabelText(/^Amount/), "30");
    await u.selectOptions(screen.getByDisplayValue("Cash"), "card");
    await u.click(screen.getByRole("button", { name: "Take $30" }));
    await waitFor(() => expect(sent).toEqual([{ amount: 30, account_id: "cards", method: "card" }]));
    expect(await screen.findByText(/paid in advance/)).toBeInTheDocument();
  });
});

const LINES = [{ id: "l1", description: "Keyboard labour", qty: 1, total: 60 }, { id: "l2", description: "Screws", qty: 2, total: 40 }];
const PAYOUT = ["can_view_invoices_tab", "can_view_invoices", "can_create_returns", "can_make_client_payments"];
/** The server with ₹80 prepaid; `answer` may refuse a POST. */
function server(answer: (url: string, body: any) => Response | undefined = () => undefined, extra: object = {}) {
  const sent: { url: string; body: any; key?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body || "{}"));
      sent.push({ url, body, key: (init.headers as Record<string, string>)["Idempotency-Key"] });
      return answer(url, body) || reply({ ok: true, invoice_number: "INV-7" });
    }
    if (url.includes("/payment-context")) return reply({ order_total: 100, already_paid: 80, prepaid: 80, remaining: 20, payout_max: 80, payout_keeps_total: 80, accounts_by_method: {
      cash: [{ id: "till", name: "Till", payment_option: "cash" }], card: [{ id: "cards", name: "Card account", payment_option: "card" }] }, ...extra });
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [
      { id: "p2", kind: "refund", method: "cash", amount: 20, account: "Till", by: "Priya Patel", comment: "Part not needed", paid_at: "2026-12-28T10:00:00Z" },
      { id: "p1", kind: "prepayment", method: "cash", amount: 100, account: "Till", by: "Priya Patel" }], ...extra });
    return reply({ items: [] });
  }));
  return sent;
}

describe("BillingTab payout", () => {
  const openPayout = async (u: ReturnType<typeof userEvent.setup>) => { await u.click(await screen.findByRole("button", { name: "Payout" })); return screen.findByRole("dialog", { name: "Payout to Ananya Iyer" }); };

  it("needs a reason, never goes above what was paid, and sends both", async () => {
    allowed.set = new Set([...PAYOUT, "can_refund_cash"]);
    const sent = server(); const u = userEvent.setup(); const onFlash = vi.fn();
    render(<BillingTab orderId="o1" customer="Ananya Iyer" total={100} lines={LINES} onFlash={onFlash} />);
    await openPayout(u);
    expect(screen.getByText(/They have paid \$80(\.00)?, so that is the most you can pay out/)).toBeInTheDocument();
    await u.type(screen.getByLabelText(/^Amount/), "90");
    expect(screen.getByRole("button", { name: "Pay out $90" })).toBeDisabled();   // no reason yet
    await u.type(screen.getByLabelText(/^Reason/), "Too much taken");
    await u.click(screen.getByRole("button", { name: "Pay out $90" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/At most \$80/);
    expect(sent).toHaveLength(0);
    await u.clear(screen.getByLabelText(/^Amount/)); await u.type(screen.getByLabelText(/^Amount/), "30");
    await u.click(screen.getByRole("button", { name: "Pay out $30" }));
    await waitFor(() => expect(onFlash).toHaveBeenCalledWith("$30 paid out"));
    expect(sent).toEqual([{ url: "/api/returns/refunds", key: expect.stringMatching(/^web-/), body: { order_id: "o1", account_id: "till", amount: 30, reason: "Too much taken" } }]);
  });

  it("offers only the ways this role may pay money back, and nothing at all without one", async () => {
    allowed.set = new Set([...PAYOUT, "can_refund_card_payments"]); server(); const u = userEvent.setup();
    const { unmount } = render(<BillingTab orderId="o1" customer="Ananya Iyer" total={100} onFlash={vi.fn()} />);
    await openPayout(u);
    expect(screen.getByLabelText("Method")).toHaveTextContent(/^Card$/);
    unmount();
    allowed.set = new Set(PAYOUT);
    render(<BillingTab orderId="o1" customer="Ananya Iyer" total={100} onFlash={vi.fn()} />);
    await screen.findByText("Payments");
    expect(screen.queryByRole("button", { name: "Payout" })).toBeNull();
  });

  it("is left out when nothing can be paid out, as when a gift card paid it all", async () => {
    allowed.set = new Set([...PAYOUT, "can_refund_cash"]); server(undefined, { payout_max: 0 });
    render(<BillingTab orderId="o1" customer="Ananya Iyer" total={100} onFlash={vi.fn()} />);
    await screen.findByText("Payments");
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes("/payment-context"))).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("button", { name: "Payout" })).toBeNull();
  });

  it("an estimate takes a payment or a deposit request, never a prepayment", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments"]); server();
    const { unmount } = render(<BillingTab orderId="o1" total={100} isEstimate onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Take payment" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Prepayment" })).toBeNull();
    unmount();
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Prepayment" })).toBeInTheDocument();
  });

  it("says when part of it also lowers the job's total", async () => {
    allowed.set = new Set([...PAYOUT, "can_refund_cash"]); server(undefined, { payout_keeps_total: 50 }); const u = userEvent.setup();
    render(<BillingTab orderId="o1" customer="Ananya Iyer" total={100} onFlash={vi.fn()} />);
    await openPayout(u);
    await u.type(screen.getByLabelText(/^Amount/), "60");
    expect(screen.getByText(/\$10(\.00)? of this also comes off the job's total/)).toBeInTheDocument();
  });

  it("lists the reason and who took it, newest first, with money back in minus", async () => {
    allowed.set = new Set(PAYOUT); server();
    render(<BillingTab orderId="o1" total={100} onFlash={vi.fn()} />);
    const rows = await screen.findAllByRole("listitem");
    expect(rows[0]).toHaveTextContent(/^PayoutPart not needed\. Cash, Till, Priya Patel, .*−\$20/);
    expect(rows[1]).toHaveTextContent(/^PrepaymentCash, Till, Priya Patel\$100/);
  });
});

describe("BillingTab + Invoice", () => {
  it("bills only the ticked lines; all of them make one invoice for the whole job", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices", "can_create_invoices"]);
    const sent = server(); const u = userEvent.setup();
    render(<BillingTab orderId="o1" total={100} lines={LINES} onFlash={vi.fn()} />);
    await u.click(await screen.findByRole("button", { name: "Invoice" }));
    await u.click(await screen.findByRole("checkbox", { name: /Screws/ }));
    await u.click(screen.getByRole("button", { name: "Create invoice" }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ url: "/api/cash/orders/o1/invoices", body: { line_ids: ["l1"] } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await u.click(screen.getByRole("button", { name: "Invoice" }));
    await u.click(await screen.findByRole("button", { name: "Create invoice" }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ url: "/api/finance/invoices", body: { order_id: "o1" } }));
  });

  it("isn't offered once the whole job is billed, without lines, or without the right", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices", "can_create_invoices"]);
    server(undefined, { whole: "INV-1" });
    const a = render(<BillingTab orderId="o1" total={100} lines={LINES} onFlash={vi.fn()} />);
    await screen.findByText("Invoices");
    expect(screen.queryByRole("button", { name: "Invoice" })).toBeNull(); a.unmount();
    server();
    const b = render(<BillingTab orderId="o1" total={0} lines={[]} onFlash={vi.fn()} />);
    expect(await screen.findByText("Add work or parts first, then you can invoice them.")).toBeInTheDocument(); b.unmount();
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices"]);
    render(<BillingTab orderId="o1" total={100} lines={LINES} onFlash={vi.fn()} />);
    await screen.findByText("Invoices");
    expect(screen.queryByRole("button", { name: "Invoice" })).toBeNull();
  });
});
