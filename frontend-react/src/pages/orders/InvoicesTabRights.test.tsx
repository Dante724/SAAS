// QA 18 Dec 2026 (M4-M6), owner rule 22 Dec 2026: money controls on a job's Invoices and payments
// tab are left out for a role that can't use them (like Orderry) — never greyed, never a silent 403.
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
  it("leaves out the deposit, points, coupon and gift card for a role with none of the rights, with no note", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    await screen.findByText(/collected/);
    expect(screen.queryByRole("button", { name: "Set" })).toBeNull();
    for (const n of ["25%", "50%", "100%"]) expect(screen.queryByRole("button", { name: n })).toBeNull();
    expect(screen.queryByLabelText("Deposit amount")).toBeNull();
    expect(screen.queryByText("Requested deposit")).toBeNull();
    for (const n of ["Loyalty points", "Coupon code", "Gift card"]) expect(screen.queryByLabelText(n)).toBeNull();
    expect(screen.queryByText("Rewards & credits")).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
  });

  it("someone who takes payments can set a deposit and take a gift card, but not points or coupons", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "25%" })).toBeEnabled();
    expect(screen.getByLabelText("Deposit amount")).toBeEnabled();
    expect(screen.getByLabelText("Gift card")).toBeEnabled();
    expect(screen.queryByLabelText("Coupon code")).toBeNull();
    expect(screen.queryByLabelText("Loyalty points")).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
  });

  it("someone with the discount right also gets points and coupons", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_take_payments", "can_discount_no_approval"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByLabelText("Coupon code")).toBeEnabled();
    expect(screen.getByLabelText("Loyalty points")).toBeEnabled();
    expect(screen.getByLabelText("Gift card")).toBeEnabled();
  });

  it("without View invoices, shows neither a permission note nor 'No invoices or payments yet'", async () => {
    allowed.set = new Set(["can_view_invoices_tab"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    await screen.findByText(/collected/);
    expect(screen.queryByText(/View invoices/)).not.toBeInTheDocument();
    expect(screen.queryByText("No invoices or payments yet.")).not.toBeInTheDocument();
  });

  it("with View invoices, an empty job says 'No invoices or payments yet'", async () => {
    allowed.set = new Set(["can_view_invoices_tab", "can_view_invoices"]);
    render(<InvoicesTab orderId="o1" total={100} onFlash={vi.fn()} />);
    expect(await screen.findByText("No invoices or payments yet.")).toBeInTheDocument();
  });
});
