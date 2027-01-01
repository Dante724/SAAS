// QA 17 Dec 2026 (H1/H2): taking the money at the till is "Take payments", as on jobs. A role without it
// sees no cashbox and no Charge (owner rule 22 Dec 2026, like Orderry: hide, don't explain), and can
// still save the sale unpaid. The server says which cashboxes the till may use (GET /sales/till).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));

import { MemoryRouter } from "react-router-dom";
import SalesPOS from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let take = true;
beforeEach(() => {
  try { localStorage.clear(); } catch { /* ignore */ }
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    if (u.pathname === "/api/sales/till") return reply({ location: { id: "l1", name: "Main" }, branches: [{ id: "l1", name: "Main" }], account_id: take ? "a1" : null, take_payments: take, services: true, today: null,
      accounts: take ? [{ id: "a1", name: "Main Cash Drawer", payment_option: "cash" }, { id: "a2", name: "Card", payment_option: "card" }] : [] });
    if (u.pathname === "/api/sales/items") return reply({ items: [{ id: "p1", name: "Cable", sell_price: 10, qty_available: 3 }], total: 1 });
    if (u.pathname === "/api/sales/quote") { const b = JSON.parse(String(init!.body)); const t = b.lines.reduce((s: number, l: any) => s + l.qty * l.unit_price, 0);
      return reply({ subtotal: t, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: t, gift_card: 0, due: t, problems: {} }); }
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("SalesPOS and Take payments", () => {
  it("without it there is no cashbox and no Charge, and the sale can be saved", async () => {
    take = false;
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Cable"));
    expect(await screen.findByRole("button", { name: /^Save sale/ })).toBeInTheDocument();
    expect(screen.queryByText("Paid by")).toBeNull();
    expect(screen.queryByRole("button", { name: "Set up a cashbox" })).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
  });

  it("with it the till's own cash drawer is picked first", async () => {
    take = true;
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Cable"));
    expect(await screen.findByRole("radio", { name: "Cash, Main Cash Drawer" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Card" })).not.toBeChecked();
    expect(await screen.findByRole("button", { name: /^Charge/ })).toBeInTheDocument();
  });
});
