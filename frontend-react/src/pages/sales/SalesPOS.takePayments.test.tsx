// QA 17 Dec 2026 (H1/H2): taking the money at the till is "Take payments", as on jobs. A role
// without it never asks for the cashboxes, is told why, and can still save the sale unpaid.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
const who = vi.hoisted(() => ({ denied: [] as string[] }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), can: (c?: string) => !c || !who.denied.includes(c) }) };
});

import SalesPOS from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let gets: string[] = [];

beforeEach(() => {
  gets = []; who.denied = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = new URL(url, "http://x");
    gets.push(u.pathname);
    if (u.pathname === "/api/cash/accounts") return reply({ items: [{ id: "a1", name: "Main Cash Drawer", payment_option: "cash" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("SalesPOS without Take payments", () => {
  it("doesn't load the cashboxes and says who takes the payment", async () => {
    who.denied = ["can_take_payments"];
    render(<SalesPOS />);
    expect(await screen.findByTestId("no-take")).toHaveTextContent("Take payments");
    expect(screen.queryByText(/no cash drawer set up/i)).toBeNull();
    expect(gets).not.toContain("/api/cash/accounts");
  });

  it("the front desk (Take payments, no finance) gets the cashboxes", async () => {
    who.denied = ["can_view_finance"];
    render(<SalesPOS />);
    await waitFor(() => expect(gets).toContain("/api/cash/accounts"));
    expect(await screen.findByRole("option", { name: "Main Cash Drawer" })).toBeInTheDocument();
    expect(screen.queryByTestId("no-take")).toBeNull();
  });
});
