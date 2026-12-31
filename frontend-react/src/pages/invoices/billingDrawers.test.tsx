// Billing drawers: record payment (partial / overpay), credit notes (totals, draft → issue), invoice view.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/BulkPrintDialog", () => ({ default: () => null }));
const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false }) }));
vi.mock("../../lib/dialog", () => ({ confirmDialog: vi.fn(async () => true), alertDialog: vi.fn(async () => {}) }));

import RecordPaymentDrawer from "./RecordPaymentDrawer";
import CreditNoteDrawer, { linesFromInvoice, lineAmounts } from "./CreditNoteDrawer";
import InvoiceDrawer from "./InvoiceDrawer";
import { round2, type InvoiceDetail } from "./billing";

type Call = { url: string; method: string; body: any };
let calls: Call[] = [];
let routes: Record<string, (body: any) => unknown> = {};
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; perms.deny = new Set();
  routes = { "GET /api/cash/accounts": () => ({ items: [{ id: "a1", name: "Front till", payment_option: "cash" }, { id: "a2", name: "Card reader", payment_option: "card" }] }) };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const key = Object.keys(routes).find((k) => { const [m, p] = k.split(" "); return m === method && url.split("?")[0] === p; });
    return reply(key ? routes[key](body) : {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const inv = (o: Partial<InvoiceDetail> = {}): InvoiceDetail => ({
  id: "i1", invoice_number: "INV-00007", status: "partial", subtotal: 100, total: 100, amount_paid: 40, credited: 0, balance_due: 60,
  client_id: "c1", customer: { id: "c1", name: "Ravi" }, display_mode: "detailed", discount: 0, tax: 0,
  lines: [{ description: "Screen", qty: 1, unit_price: 100, total: 100 }], payments: [], credit_notes: [], ...o,
});
const posted = (path: string) => calls.filter((c) => c.method !== "GET" && c.url === `/api${path}`);

describe("RecordPaymentDrawer", () => {
  it("records a partial payment into the chosen account", async () => {
    const u = userEvent.setup(); const onPaid = vi.fn();
    routes["POST /api/finance/invoices/i1/pay"] = () => ({ ok: true });
    render(<RecordPaymentDrawer invoice={inv()} onClose={() => {}} onPaid={onPaid} />);
    const amount = screen.getByLabelText("Amount");
    expect((amount as HTMLInputElement).value).toBe("60");          // defaults to the balance due
    await u.clear(amount); await u.type(amount, "25");
    await screen.findByRole("option", { name: "Front till" });
    await u.click(screen.getByRole("button", { name: /Record .*25\b/ }));
    await vi.waitFor(() => expect(onPaid).toHaveBeenCalled());
    expect(posted("/finance/invoices/i1/pay")[0].body).toMatchObject({ amount: 25, method: "cash", account_id: "a1", overpay: null, paid_at: null });
  });

  it("won't record money that lands in no account (audit FIN-04)", async () => {
    const u = userEvent.setup(); const onPaid = vi.fn();
    routes["POST /api/finance/invoices/i1/pay"] = () => ({ ok: true });
    render(<RecordPaymentDrawer invoice={inv()} onClose={() => {}} onPaid={onPaid} />);
    await screen.findByRole("option", { name: "Front till" });
    await u.click(screen.getByRole("radio", { name: "Bank transfer" }));   // no cashless account set up
    expect(screen.getByText("Set up an account for this method first.")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Record/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(posted("/finance/invoices/i1/pay")).toHaveLength(0);
  });

  it("asks what to do with an overpayment and sends the choice", async () => {
    const u = userEvent.setup(); const onPaid = vi.fn();
    routes["POST /api/finance/invoices/i1/pay"] = () => ({ ok: true });
    render(<RecordPaymentDrawer invoice={inv()} onClose={() => {}} onPaid={onPaid} />);
    const amount = screen.getByLabelText("Amount");
    await u.clear(amount); await u.type(amount, "75.5");
    expect(screen.getByText(/15\.50 more than the balance due/)).toBeTruthy();
    expect((screen.getByRole("radio", { name: /Keep as customer balance/ }) as HTMLInputElement).checked).toBe(true);
    await u.click(screen.getByRole("radio", { name: /Refund the difference/ }));
    await u.click(screen.getByRole("button", { name: /Record/ }));
    await vi.waitFor(() => expect(onPaid).toHaveBeenCalled());
    expect(posted("/finance/invoices/i1/pay")[0].body).toMatchObject({ amount: 75.5, overpay: "refund" });
  });

  it("sends an Idempotency-Key and re-sends the same one when the click is retried", async () => {
    const u = userEvent.setup(); const onPaid = vi.fn();
    const keys: (string | undefined)[] = [];
    let first = true;
    const f = vi.mocked(fetch);
    const base = f.getMockImplementation()!;
    f.mockImplementation(async (url: any, init?: RequestInit) => {
      if (init?.method === "POST") {
        keys.push((init.headers as Record<string, string>)["Idempotency-Key"]);
        if (first) { first = false; return reply({ detail: "timeout" }, 504); }
      }
      return base(url, init);
    });
    render(<RecordPaymentDrawer invoice={inv()} onClose={() => {}} onPaid={onPaid} />);
    await screen.findByRole("option", { name: "Front till" });
    await u.click(screen.getByRole("button", { name: /Record/ }));
    await screen.findByText(/timeout/);
    await u.click(screen.getByRole("button", { name: /Record/ }));
    await vi.waitFor(() => expect(onPaid).toHaveBeenCalled());
    expect(keys).toHaveLength(2);
    expect(keys[0]).toMatch(/^web-/);
    expect(keys[1]).toBe(keys[0]);
  });

  it("can't keep credit on a walk-in invoice or refund without the permission", async () => {
    perms.deny.add("can_create_returns");
    const u = userEvent.setup();
    render(<RecordPaymentDrawer invoice={inv({ client_id: null })} onClose={() => {}} onPaid={() => {}} />);
    const amount = screen.getByLabelText("Amount");
    await u.clear(amount); await u.type(amount, "80");
    expect((screen.getByRole("radio", { name: /Keep as customer balance/ }) as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByRole("radio", { name: /Refund the difference/ })).toBeNull();   // left out (like Orderry)
    expect(screen.queryByText(/can't create refunds/)).toBeNull();
    expect((screen.getByRole("button", { name: /Record/ }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("CreditNoteDrawer", () => {
  it("computes line tax half-up like the server", () => {
    expect(lineAmounts({ description: "x", qty: 3, unit_price: 33.33, tax_rate: 7.5 })).toEqual({ net: 99.99, tax: 7.5, total: 107.49 });
  });

  it("prefills from the invoice at its discount and tax, or the remainder once part is credited", () => {
    // discount and tax are amounts: 10 off 100, then 4.50 tax on the 90 left is 5%
    expect(linesFromInvoice(inv({ subtotal: 100, discount: 10, tax: 4.5, total: 94.5 }))).toEqual([{ description: "Screen", qty: 1, unit_price: 90, tax_rate: 5 }]);
    // discount is a money amount, not a percent: 20 off 200 leaves 90% of each line
    expect(linesFromInvoice(inv({ subtotal: 200, discount: 20, tax: 9, total: 189,
      lines: [{ description: "Screen", qty: 1, unit_price: 150, total: 150 }, { description: "Battery", qty: 2, unit_price: 25, total: 50 }] })))
      .toEqual([{ description: "Screen", qty: 1, unit_price: 135, tax_rate: 5 }, { description: "Battery", qty: 2, unit_price: 22.5, tax_rate: 5 }]);
    // auto-drafted invoices carry the tax AMOUNT in .tax: the rate comes from the totals
    expect(linesFromInvoice(inv({ subtotal: 300, tax: 9, total: 309 }))[0].tax_rate).toBe(3);
    expect(linesFromInvoice(inv({ credited: 40, tax: 0 }))[0]).toMatchObject({ unit_price: 60, qty: 1 });
  });

  it("credits the whole invoice whichever way its kit is printed", () => {
    const L = (description: string, qty: number, unit_price: number, total: number) => ({ description, qty, unit_price, total });
    const cases = [
      { subtotal: 150, tax: 15, total: 165, kit: L("Kit", 1, 165, 165), items: [L("Screen", 1, 90, 99), L("Fitting", 1, 60, 66)] },   // tax on top
      { subtotal: 105, tax: 0, total: 105, kit: L("Kit", 1, 105, 105), items: [L("Screen", 1, 90, 45), L("Fitting", 1, 60, 60)] },     // half off one item
      { subtotal: 90, tax: 0, total: 90, kit: L("Kit", 1, 90, 90), items: [L("Screen", 1, 90, 90), L("Fitting", 1, 60, 0)] },          // a free item
      { subtotal: 100, tax: 0, total: 100, kit: L("Kit", 1, 100, 100), items: [L("Screen", 3, 20, 60), L("Fitting", 3, 13.33, 40)] },  // doesn't divide
      { subtotal: 10.03, tax: 0.75, total: 10.78, kit: L("Kit", 1, 10.78, 10.78), items: [L("A", 1, 3.34, 3.59), L("B", 1, 3.34, 3.59), L("C", 1, 3.35, 3.6)] },
    ];
    for (const { kit, items, ...money } of cases) for (const lines of [[kit], items]) {
      const got = linesFromInvoice(inv({ ...money, lines }));
      expect(round2(got.reduce((s, l) => s + lineAmounts(l).total, 0))).toBe(money.total);
    }
    expect(linesFromInvoice(inv({ ...cases[3], lines: cases[3].items }))[1]).toMatchObject({ description: "Fitting × 3", qty: 1, unit_price: 40 });
  });

  it("rounds an exact half like the server, and never offers more than the invoice allows", () => {
    expect(lineAmounts({ description: "x", qty: 1, unit_price: 1001.62, tax_rate: 18 }).total).toBe(1181.91);
    expect(lineAmounts({ description: "x", qty: 1, unit_price: 0.25, tax_rate: 18 })).toEqual({ net: 0.25, tax: 0.05, total: 0.3 });   // 4.5 cents
    expect(lineAmounts({ description: "x", qty: 100, unit_price: "0.125", tax_rate: 0 }).total).toBe(12.5);   // a typed price keeps its decimals, as on the server
    expect(lineAmounts({ description: "x", qty: 3, unit_price: "1.005", tax_rate: 0 }).total).toBe(3.02);
    for (const [q, p] of [[1, 90000000.01], [3, 29999999.99], [7, 12345678.91]]) expect(lineAmounts({ description: "x", qty: q, unit_price: p, tax_rate: 0 }).total).toBe(Math.round(q * Math.round(p * 100)) / 100);
    let seed = 7; const rnd = (n: number) => { seed = (seed * 48271) % 2147483647; return seed % n; };
    // The server's sums, in whole numbers only: prices in cents, quantities and rates in thousandths.
    const server = (ls: { qty: number | string; unit_price: number | string; tax_rate: number | string }[]) => ls.reduce((s, l) => {
      const half = (v: bigint, d: bigint) => (v * 2n + d) / (d * 2n);
      const net = half(BigInt(Math.round(Number(l.qty) * 1000)) * BigInt(Math.round(Number(l.unit_price) * 100)), 1000n);
      return s + net + half(net * BigInt(Math.round(Number(l.tax_rate) * 1000)), 100000n);
    }, 0n);
    for (let i = 0; i < 3000; i++) {
      const top = i % 10 ? 50000 : 90000000;   // now and then a very large invoice
      const lines = Array.from({ length: 1 + rnd(5) }, () => {
        const qty = [1, 1, 2, 3, 1.5, 0.3335][rnd(6)], unit = 1 + rnd(top), rate = [0, 5, 7.25, 10, 18, 20, 28][rnd(7)];
        const net = Math.round(qty * unit);
        return { net, description: "Item", qty, unit_price: unit / 100, total: (net + Math.round((net * rate) / 100)) / 100 };
      });
      const sub = lines.reduce((s, l) => s + l.net, 0);
      const full = lines.reduce((s, l) => s + Math.round(l.total * 100), 0);
      const share = [1, 1, 0.9, 0.67][rnd(4)];
      const total = Math.round(full * share), credited = rnd(4) ? 0 : rnd(total + 1);
      const got = linesFromInvoice(inv({ lines, subtotal: sub / 100, discount: (sub - Math.round(sub * share)) / 100, total: total / 100, credited: credited / 100 }));
      expect(Number(server(got))).toBe(total - credited);
      expect(got.every((l) => Number(l.unit_price) >= 0 && Number(l.qty) > 0)).toBe(true);
    }
    const long = linesFromInvoice(inv({ subtotal: 100, tax: 0, total: 100, lines: [{ description: "x".repeat(499), qty: 3, unit_price: 33.33, total: 100 }] }))[0];
    expect(long.description).toHaveLength(500);
  });

  it("saves the draft and issues it", async () => {
    const u = userEvent.setup(); const onChanged = vi.fn();
    const note = { id: "cn1", status: "draft", invoice_id: "i1", invoice_number: "INV-00007", client_id: "c1", client_name: "Ravi",
      subtotal: 100, tax_total: 0, total: 100, lines: [{ description: "Screen", qty: 1, unit_price: 100, tax_rate: 0 }] };
    routes["POST /api/finance/credit-notes"] = (b) => ({ ...note, lines: b.lines });
    routes["POST /api/finance/credit-notes/cn1/issue"] = () => ({ ...note, status: "issued", number: "CN-00001", issued_at: "2026-10-21T10:00:00" });
    render(<CreditNoteDrawer invoice={inv()} onClose={() => {}} onChanged={onChanged} />);
    const price = screen.getByLabelText("Line 1 unit price");
    await u.clear(price); await u.type(price, "20");
    await u.type(screen.getByLabelText("Reason"), "Cracked bezel");
    await u.click(screen.getByRole("button", { name: /Issue .*20\b/ }));
    await screen.findByText("Credit note CN-00001");
    const body = posted("/finance/credit-notes")[0].body;
    expect(body).toMatchObject({ invoice_id: "i1", client_id: null, reason: "Cracked bezel" });
    expect(body.lines).toEqual([{ description: "Screen", qty: 1, unit_price: 20, tax_rate: 0 }]);
    expect(posted("/finance/credit-notes/cn1/issue")).toHaveLength(1);
    expect(onChanged).toHaveBeenCalled();
    // issued is locked: no inputs, no save/issue, but it can be canceled
    expect(screen.queryByLabelText("Line 1 unit price")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save draft" })).toBeNull();
    // the extra actions (PDF, print, cancel) live in the footer's "⋮" menu
    await u.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Cancel credit note" })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Download PDF" })).toBeTruthy();
    expect(screen.queryByRole("menuitem", { name: "Delete draft" })).toBeNull();
  });

  it("a standalone note needs a client", async () => {
    const u = userEvent.setup();
    routes["GET /api/clients"] = () => ({ items: [{ id: "c9", name: "Mia" }] });
    render(<CreditNoteDrawer onClose={() => {}} />);
    await u.type(screen.getByLabelText("Line 1 description"), "Goodwill");
    await u.click(screen.getByRole("button", { name: "Save draft" }));
    expect(screen.getByRole("alert").textContent).toMatch(/Pick the customer/);
    expect(posted("/finance/credit-notes")).toHaveLength(0);
  });
});

describe("InvoiceDrawer", () => {
  it("offers the kit choice only when a kit prints as one line, and to roles that may change it", async () => {
    routes["GET /api/finance/invoices/i1"] = () => inv({ has_folded_kits: true });
    routes["PATCH /api/finance/invoices/i1"] = (b) => inv({ has_folded_kits: true, bundle_display: b.bundle_display });
    const { unmount } = render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    const kits = await screen.findByRole("radiogroup", { name: "Kits on the invoice" });
    expect(within(kits).getByRole("radio", { name: "As on the job" })).toBeChecked();
    await userEvent.setup().click(within(kits).getByRole("radio", { name: "Item by item" }));
    await vi.waitFor(() => expect(within(screen.getByRole("radiogroup", { name: "Kits on the invoice" })).getByRole("radio", { name: "Item by item" })).toBeChecked());
    expect(posted("/finance/invoices/i1")[0].body).toEqual({ bundle_display: "ungrouped" });
    unmount();
    perms.deny.add("can_change_kit_print");
    const second = render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByRole("radiogroup", { name: "Display on the invoice" });
    expect(screen.queryByRole("radiogroup", { name: "Kits on the invoice" })).toBeNull();
    second.unmount();
    perms.deny.delete("can_change_kit_print");
    for (const over of [{ has_folded_kits: false }, { has_folded_kits: true, display_mode: "simplified" }]) {
      routes["GET /api/finance/invoices/i1"] = () => inv(over);
      const r = render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
      await screen.findByRole("radiogroup", { name: "Display on the invoice" });
      expect(screen.queryByRole("radiogroup", { name: "Kits on the invoice" })).toBeNull();
      r.unmount();
    }
  });

  it("shows the balance due block and switches the display mode", async () => {
    const u = userEvent.setup();
    routes["GET /api/finance/invoices/i1"] = () => inv({ credited: 10, balance_due: 50, credit_notes: [{ id: "cn1", number: "CN-00001", status: "issued", total: 10 }] });
    routes["PATCH /api/finance/invoices/i1"] = (b) => inv({ display_mode: b.display_mode });
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    const block = await screen.findByRole("region", { name: "Balance due" });
    expect(within(block).getByText(/50\b/)).toBeTruthy();
    expect(within(block).getByText(/10\b/)).toBeTruthy();
    expect(screen.getByText("CN-00001")).toBeTruthy();
    await u.click(screen.getByRole("radio", { name: "One line" }));
    expect(posted("/finance/invoices/i1")[0].body).toEqual({ display_mode: "one_line" });
    expect(screen.getByRole("button", { name: "Record payment" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Print / PDF" })).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Print itemised copy", "Create credit note"]);
  });

  it("Escape closes an open menu but not the panel, and the keyboard goes back to the menu button", async () => {
    const u = userEvent.setup(); const onClose = vi.fn();
    routes["GET /api/finance/invoices/i1"] = () => inv();
    render(<InvoiceDrawer id="i1" onClose={onClose} onChanged={() => {}} />);
    const more = await screen.findByRole("button", { name: "More actions" });
    for (const opener of [more, screen.getByRole("button", { name: /choose email or text/ })]) {
      await u.click(opener);
      expect(screen.getByRole("menu")).toBeTruthy();
      await u.keyboard("{Escape}");
      expect(screen.queryByRole("menu")).toBeNull();
      expect(document.activeElement).toBe(opener);
    }
    expect(onClose).not.toHaveBeenCalled();
    await u.click(more);
    await u.click(screen.getByRole("menuitem", { name: "Create credit note" }));
    await u.click(within(screen.getByRole("dialog", { name: "New credit note" })).getByRole("button", { name: "Close" }));
    expect(document.activeElement).toBe(more);
    await u.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("reads as a statement: total, then each payment and credit note, then Balance due", async () => {
    routes["GET /api/finance/invoices/i1"] = () => inv({ amount_paid: 40, credited: 10, balance_due: 50,
      payments: [{ id: "p1", kind: "payment", method: "cash", amount: 40, paid_at: "2026-10-02T10:00:00" }],
      credit_notes: [{ id: "cn1", number: "CN-00001", status: "issued", total: 10, issued_at: "2026-10-03T10:00:00" }] });
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    const statement = await screen.findByRole("list", { name: "Statement" });
    const rows = [...statement.querySelectorAll("[data-row]")].map((r) => r.getAttribute("data-row"));
    expect(rows).toEqual(["total", "payment", "credit", "balance"]);
    expect(statement.querySelector('[data-row="payment"]')!.textContent).toMatch(/−\s*\$?40\b/);
    expect(statement.querySelector('[data-row="credit"]')!.textContent).toMatch(/−\s*\$?10\b/);
  });

  it("keeps Balance due in ink until the due date has passed, then shows it red with the days late", async () => {
    const soon = new Date(Date.now() + 5 * 86400000).toISOString();
    routes["GET /api/finance/invoices/i1"] = () => inv({ due_at: soon });
    const { unmount } = render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    const ok = await screen.findByTestId("balance-due");
    expect(ok.className).not.toMatch(/rose/);
    expect(screen.queryByText(/days? late/)).toBeNull();
    unmount();

    const past = new Date(Date.now() - 3 * 86400000).toISOString();
    routes["GET /api/finance/invoices/i1"] = () => inv({ due_at: past });
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    const late = await screen.findByTestId("balance-due");
    expect(late.className).toMatch(/text-rose-600/);
    expect(screen.getAllByText(/3 days late/).length).toBeGreaterThan(0);
  });

  it("hides money actions on a settled invoice", async () => {
    routes["GET /api/finance/invoices/i1"] = () => inv({ status: "paid", amount_paid: 100, balance_due: 0, credited: 0 });
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByRole("region", { name: "Balance due" });
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
  });
});
