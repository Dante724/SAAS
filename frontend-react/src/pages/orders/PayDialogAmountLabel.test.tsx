// QA Dec 2026 (low #9): the job's payment dialog said "Amount (base)". It says "Amount"; only a job
// priced in another currency names the shop's own currency the amount is typed in.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import { InvoicesTab } from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let currencies: { status: number; body: unknown } = { status: 403, body: { detail: "no" } };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/finance/currencies")) return reply(currencies.body, currencies.status);
    if (url.includes("/payment-context")) return reply({ order_total: 100, already_paid: 0, prepaid: 0, remaining: 100, accounts_by_method: { cash: [{ id: "a1", name: "Till" }] } });
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Take payment amount label", () => {
  it("says just Amount, never (base)", async () => {
    currencies = { status: 403, body: { detail: "no" } };
    render(<InvoicesTab orderId="o1" total={100} askPay onFlash={vi.fn()} />);
    await screen.findByRole("heading", { name: "Take payment" });
    expect(screen.queryByText(/\(base\)/)).not.toBeInTheDocument();
    expect(screen.getByText("Amount", { selector: "label" })).toBeInTheDocument();
  });

  it("names the shop's currency when the job is priced in another one", async () => {
    currencies = { status: 200, body: { base: { code: "INR", symbol: "₹" }, items: [{ code: "USD", symbol: "$", rate: 0.012 }] } };
    render(<InvoicesTab orderId="o1" total={100} askPay currencyCode="USD" currencySymbol="$" fxRate={0.012} onFlash={vi.fn()} />);
    await screen.findByRole("heading", { name: "Take payment" });
    expect(await screen.findByText("Amount (INR)", { selector: "label" })).toBeInTheDocument();
  });
});
