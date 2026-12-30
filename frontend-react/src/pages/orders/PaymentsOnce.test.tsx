// Design audit (22 Dec 2026): a paid job said "paid" five ways (₹0 hero, Settled pill, full bar,
// "X of X collected", "X collected" on Payments). It now says it once.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import { InvoicesTab } from "./WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let payments: any[] = [];
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/invoices")) return reply({ invoices: [], payments });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("a paid job's balance", () => {
  it("says Paid in full once: no ₹0 hero, no bar, no 'collected' totals", async () => {
    payments = [{ id: "p1", kind: "payment", amount: 9400, method: "card", created_at: "2026-12-20T10:00:00" }];
    render(<InvoicesTab orderId="o1" total={9400} onFlash={vi.fn()} />);
    expect(await screen.findByText("Paid in full")).toBeInTheDocument();
    expect(screen.queryByText("Still to pay")).toBeNull();
    expect(screen.queryByText("Settled")).toBeNull();
    expect(screen.queryByRole("img", { name: /collected/ })).toBeNull();
    expect(screen.queryByText(/collected/)).toBeNull();
  });

  it("still shows the amount due, big, while money is owed", async () => {
    payments = [{ id: "p1", kind: "payment", amount: 400, method: "card", created_at: "2026-12-20T10:00:00" }];
    render(<InvoicesTab orderId="o1" total={9400} onFlash={vi.fn()} />);
    expect(await screen.findByText("Still to pay")).toBeInTheDocument();
    expect(screen.queryByText("Paid in full")).toBeNull();
  });
});
