// QA L6: a reopened job that was paid read "Credit $100" on its client card. Closing bills the
// job; reopening reverses the bill and keeps the payments, so the money is this job's
// prepayment, not credit the customer can spend.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$" }, can: () => true, fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_repair", name: "In repair", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", sort_order: 2, is_terminal: true },
];
let order: any;

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const job = (extra: object) => ({ id: "o1", order_number: "WO-00006", status: "in_repair", lines: [], total: 100, ...extra });
const show = async (o: object) => {
  order = o;
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  return screen.findByTestId("client-balance");
};

describe("WODrawer client balance", () => {
  it("a reopened, paid job shows its prepayment, not Credit", async () => {
    const el = await show(job({ client: { id: "c1", name: "Dana", balance: -100 }, client_held_here: 100, client_credit_free: 0 }));
    await vi.waitFor(() => expect(el).toHaveTextContent(/^Prepaid \$100(\.00)? on this job$/));
    expect(el.textContent).not.toMatch(/Credit/);
  });

  it("real credit beside it still reads Credit, and other open jobs' money is named", async () => {
    const el = await show(job({ client: { id: "c1", name: "Dana", balance: -180 }, client_held_here: 100, client_credit_free: 30 }));
    await vi.waitFor(() => expect(el).toHaveTextContent(/Prepaid \$100(\.00)? on this job · \$50(\.00)? on other open jobs · Credit \$30(\.00)?/));
  });

  it("a closed job's spare money is plain credit", async () => {
    const el = await show(job({ status: "done", client: { id: "c1", name: "Dana", balance: -20 }, client_held_here: 120, client_credit_free: 20 }));
    await vi.waitFor(() => expect(el).toHaveTextContent(/^Credit \$20(\.00)?$/));
  });
});
