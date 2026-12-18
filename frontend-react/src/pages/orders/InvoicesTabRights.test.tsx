// QA 18 Dec 2026 (M4-M6): money controls on a job's Invoices and payments tab are greyed, with
// a plain reason, for a role that can't use them — never hidden, never a silent 403.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const allowed = { set: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: (c?: string) => !c || allowed.set.has(c), fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import { InvoicesTab } from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [] });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("InvoicesTab money rights", () => {
  it("greys the deposit, points, coupon and gift card for a role with none of the rights, and says why", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Set" })).toBeDisabled();
    for (const n of ["25%", "50%", "100%"]) expect(screen.getByRole("button", { name: n })).toBeDisabled();
    expect(screen.getByLabelText("Deposit amount")).toBeDisabled();
    expect(screen.getByText(/Setting a deposit needs the “Take payments at the till and on jobs \(cash, card, pay link\)” permission/)).toBeInTheDocument();
    for (const n of ["Loyalty points", "Coupon code", "Gift card"]) expect(screen.getByLabelText(n)).toBeDisabled();
    expect(screen.getByRole("button", { name: "Redeem points" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Apply coupon" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Redeem gift card" })).toBeDisabled();
    expect(screen.getByText(/A gift card needs the “Take payments at the till and on jobs \(cash, card, pay link\)” permission; points and coupons need the “Give discounts without a manager's PIN/)).toBeInTheDocument();
  });

  it("someone who takes payments can set a deposit and take a gift card, but not points or coupons", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "25%" })).toBeEnabled();
    expect(screen.getByLabelText("Deposit amount")).toBeEnabled();
    expect(screen.getByLabelText("Gift card")).toBeEnabled();
    expect(screen.getByLabelText("Coupon code")).toBeDisabled();
    expect(screen.queryByText(/Setting a deposit needs/)).not.toBeInTheDocument();
    expect(screen.getByText(/^Points and coupons need the “Give discounts without a manager's PIN/)).toBeInTheDocument();
  });

  it("says invoices need a permission instead of 'No invoices or payments yet'", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByText(/needs the “View invoices” permission/)).toBeInTheDocument();
    expect(screen.queryByText("No invoices or payments yet.")).not.toBeInTheDocument();
  });
});
