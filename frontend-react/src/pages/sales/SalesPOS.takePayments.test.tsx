// QA 17 Dec 2026 (H1/H2): taking the money at the till is "Take payments", as on jobs. A role
// without it never asks for the cashboxes, sees no cashbox picker (owner rule 22 Dec 2026, like
// Orderry: hide, don't explain), and can still save the sale unpaid.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
const who = vi.hoisted(() => ({ denied: [] as string[] }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" }, can: (c?: string) => !c || !who.denied.includes(c) }) };
});

import SalesPOS from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let gets: string[] = [];

beforeEach(() => {
  gets = []; who.denied = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = new URL(url, "http://x");
    gets.push(u.pathname);
    if (u.pathname === "/api/cash/accounts") return reply({ items: [{ id: "a0", name: "Dollar till", payment_option: "cash", currency_code: "USD" },
      { id: "a1", name: "Main Cash Drawer", payment_option: "cash", currency_code: null }] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("SalesPOS without Take payments", () => {
  it("doesn't load the cashboxes, hides the picker and saves the sale instead of charging", async () => {
    who.denied = ["can_take_payments", "can_view_finance"];
    render(<SalesPOS />);
    expect(await screen.findByRole("button", { name: "Save sale" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Take payment into")).toBeNull();
    expect(screen.queryByText(/permission|Take payments/)).toBeNull();
    expect(screen.queryByTestId("no-take")).toBeNull();
    expect(screen.queryByText(/no cash drawer set up/i)).toBeNull();
    expect(gets).not.toContain("/api/cash/accounts");
  });

  it("a finance role without Take payments loads the list for refunds, but can't charge into it", async () => {
    who.denied = ["can_take_payments"];
    render(<SalesPOS />);
    await waitFor(() => expect(gets).toContain("/api/cash/accounts"));
    expect(screen.queryByLabelText("Take payment into")).toBeNull();
    expect(screen.queryByRole("option", { name: "Main Cash Drawer" })).toBeNull();
  });

  it("the front desk (Take payments, no finance) gets the cashboxes", async () => {
    who.denied = ["can_view_finance"];
    render(<SalesPOS />);
    await waitFor(() => expect(gets).toContain("/api/cash/accounts"));
    expect(await screen.findByRole("option", { name: "Main Cash Drawer" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Charge/ })).toBeInTheDocument();
    // a sale is in rupees: the USD till is never offered, so it can't be the default either
    expect(screen.queryByRole("option", { name: "Dollar till" })).toBeNull();
    expect((screen.getByLabelText("Take payment into") as HTMLSelectElement).value).toBe("a1");
  });
});
