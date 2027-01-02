// Recent sales reads like the work orders and the invoices: the strip, the numbers, the kinds of payment and the day.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import { MemoryRouter } from "react-router-dom";
import RecentSales from "./RecentSales";
import { paidBy } from "./types";
import { resetShopTz } from "../../lib/shopTime";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const row = (id: string, more: object) => ({ id, sale_number: `S-${id}`, total: 200, due: 0, paid: true, refunded: 0, created_at: "2026-10-29T20:00:00Z", voided_at: null, items: "Cable", ...more });
beforeEach(() => {
  resetShopTz("Asia/Kolkata", "US");      // 8:00 PM in London is already the next morning there
  vi.stubGlobal("fetch", vi.fn(async () => reply({ total: 2, summary: { count: 2, paid: 2, unpaid: 0, refunds: 0, deleted: 0, amount: 400 },
    items: [row("1", { kinds: ["cash", "card"], client_name: "Ann Lee" }), row("2", { kinds: ["cashless"] })] })));
});
afterEach(() => { vi.unstubAllGlobals(); resetShopTz(); });
const show = () => render(<RecentSales onNew={() => {}} onFlash={() => {}} readerOk={false} />, { wrapper: MemoryRouter });

describe("Recent sales", () => {
  it("names the kinds of payment, not the cashboxes", async () => {
    show();
    const first = (await screen.findByText("S-1")).closest("tr")!;
    expect(first).toHaveTextContent("Cash and card");
    expect(screen.getByText("S-2").closest("tr")).toHaveTextContent("Bank transfer");
    expect(paidBy(["cash", "card", "gift_card"])).toBe("Cash, card and gift card");
    expect(paidBy([])).toBe("");
  });
  it("shows the day and time on the shop's clock, and both with the customer on a phone", async () => {
    show();
    const first = (await screen.findByText("S-1")).closest("tr")!;
    const [sale, date] = within(first).getAllByRole("cell");
    expect(date.textContent!.replace(/\s/g, " ")).toBe("Oct 30, 2026 1:30 AM");
    expect(sale.textContent!.replace(/\s/g, " ")).toBe("S-1Oct 30, 1:30 AM, Ann Lee");
  });
  it("marks the chosen number, and a second click shows all sales again", async () => {
    show();
    await screen.findByText("S-1");
    const strip = screen.getByRole("group", { name: "Filter sales" });
    expect(within(strip).getAllByRole("button")).toHaveLength(5);
    expect(strip.children).toHaveLength(5);
    const paid = within(strip).getByRole("button", { name: /^Paid/ });
    await userEvent.click(paid);
    expect(paid).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(paid);
    expect(within(strip).getByRole("button", { name: /^All sales/ })).toHaveAttribute("aria-pressed", "true");
  });
});
