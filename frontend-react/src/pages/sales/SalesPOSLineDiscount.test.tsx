// QA 12-13 bug 15 (part): the till had no per-line discount though the server takes one (a percent
// per line). Each cart line gets a "% off" box; without the discount right it's greyed with why.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
const who = vi.hoisted(() => ({ denied: [] as string[], levels: null as any }));
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ me: who.levels ? { levels: who.levels } : null, loading: false, can: (c?: string) => !c || !who.denied.includes(c), fmt: (n: number) => `${n}` }) }));

import SalesPOS from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const CABLE = { id: "p1", name: "USB-C cable", sku: "USB-C-1M", sell_price: 20, qty_available: 4 };
let quotes: any[] = [];
beforeEach(() => {
  quotes = []; who.denied = []; who.levels = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (u.pathname === "/api/sales/quote") {
      quotes.push(body);
      const sub = body.lines.reduce((s: number, l: any) => s + l.unit_price * l.qty * (1 - (l.discount || 0) / 100), 0);
      return reply({ subtotal: sub, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: sub, gift_card: 0, due: sub, problems: {} });
    }
    if (u.pathname === "/api/catalog/products") return reply({ items: [CABLE] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Till line discount", () => {
  it("a percent off one line is priced and sent with that line", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    const line = (await screen.findAllByTestId("cart-line"))[0];
    const box = within(line).getByLabelText("Percent off USB-C cable");
    await u.clear(box); await u.type(box, "10");
    await waitFor(() => expect(quotes.at(-1)?.lines[0].discount).toBe(10));
    expect(within(line).getByText(/18/)).toBeInTheDocument();
  });

  it("keeps it between 0 and 100", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    const box = within((await screen.findAllByTestId("cart-line"))[0]).getByLabelText(/Percent off/);
    await u.clear(box); await u.type(box, "150");
    await waitFor(() => expect(quotes.at(-1)?.lines[0].discount).toBe(100));
  });

  it("is greyed with the reason without the discount right", async () => {
    who.denied = ["can_set_discount"];
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    const box = within((await screen.findAllByTestId("cart-line"))[0]).getByLabelText(/Percent off/);
    expect(box).toBeDisabled();
    expect(box.getAttribute("title")).toBe("A discount needs the “Give discounts (jobs, the till, coupons)” permission. Ask the owner to add it to your role.");
  });

  it("greys the whole-sale Discount box with the same reason without the discount right", async () => {
    who.denied = ["can_set_discount"];
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    const line = within((await screen.findAllByTestId("cart-line"))[0]).getByLabelText(/Percent off/);
    const sale = screen.getByLabelText(/^Discount/);
    expect(sale).toBeDisabled();
    expect(sale.getAttribute("title")).toBe(line.getAttribute("title"));
  });

  // QA 21 Dec 2026 (M5): /auth/me reports can_set_discount false for "Needs approval" (jobs and
  // coupons need Yes), but at the till such a role discounts with a manager's PIN.
  it("leaves both discount boxes open for a role whose discounts need approval", async () => {
    who.denied = ["can_set_discount"]; who.levels = { sale_discount: "approval" };
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    expect(within((await screen.findAllByTestId("cart-line"))[0]).getByLabelText(/Percent off/)).toBeEnabled();
    expect(screen.getByLabelText(/^Discount/)).toBeEnabled();
  });

  it("still greys them when discounts are No", async () => {
    who.denied = ["can_set_discount"]; who.levels = { sale_discount: "deny" };
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    expect(within((await screen.findAllByTestId("cart-line"))[0]).getByLabelText(/Percent off/)).toBeDisabled();
  });

  it("leaves the whole-sale Discount box open with the right", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />);
    await u.click(await screen.findByRole("button", { name: /USB-C cable/ }));
    expect(screen.getByLabelText(/^Discount/)).toBeEnabled();
  });
});
