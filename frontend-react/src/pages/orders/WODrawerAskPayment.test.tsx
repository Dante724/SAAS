// QA 18 Dec 2026 (M7): a status set to "Ask for payment" opens the drawer's take-payment window
// when the job still owes money, as the mobile app prompts. Closing it without paying is fine.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "ready", name: "Ready", status_group: "ready", color: "#2cd4c0", sort_order: 1 },
  { id: "s2", key: "delivered", name: "Delivered", status_group: "closed", color: "#3dca7a", sort_order: 2, is_terminal: true, triggers_payment: true },
  { id: "s3", key: "waiting", name: "Waiting", status_group: "pending", color: "#999999", sort_order: 3 },
];
const order: any = { id: "o1", order_number: "WO-00012", status: "ready", client: { name: "Dana" }, lines: [], total: 300 };
let remaining = 300;
let unpaidGate = false;   // the server refuses closing with money owed until allow_unpaid is sent
let holdCtx: Promise<void> | null = null;

beforeEach(() => {
  remaining = 300; unpaidGate = false; holdCtx = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PATCH" && url.endsWith("/orders/o1/status")) {
      const body = JSON.parse(String(init.body));
      if (unpaidGate && !body.allow_unpaid) return reply({ detail: { code: "unpaid", message: "WO-00012 still has $300.00 to pay.", can_override: true } }, 409);
      return reply({ ok: true, status: body.status, triggers_payment: body.status === "delivered" });
    }
    if (url.includes("/payment-context")) { if (holdCtx) await holdCtx; return reply({ order_total: 300, already_paid: 300 - remaining, prepaid: 0, remaining, accounts_by_method: { cash: [{ id: "acc1", name: "Till" }] } }); }
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [] });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function moveTo(name: RegExp) {
  const u = userEvent.setup();
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  await u.click(await screen.findByRole("button", { name: /^Ready/ }));
  await u.click(await screen.findByRole("button", { name }));
  return u;
}

describe("WODrawer: a status that asks for payment", () => {
  it("opens the take-payment window when money is owed, and it can be closed without paying", async () => {
    const u = await moveTo(/^Delivered/);
    const title = await screen.findByRole("heading", { name: "Take payment" });
    expect(title).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Record payment" })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Take payment" })).not.toBeInTheDocument();
    // leaving the tab and coming back doesn't ask again
    await u.click(screen.getByRole("tab", { name: /General/ }));
    await u.click(screen.getByRole("tab", { name: /Invoices/ }));
    await screen.findByText(/Still to pay/);
    expect(screen.queryByRole("heading", { name: "Take payment" })).not.toBeInTheDocument();
  });

  it("doesn't ask when nothing is owed", async () => {
    remaining = 0;
    await moveTo(/^Delivered/);
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes("/payment-context"))).toBe(true));
    expect(screen.queryByRole("heading", { name: "Take payment" })).not.toBeInTheDocument();
  });

  it("doesn't ask for a status without the setting", async () => {
    await moveTo(/^Waiting/);
    await screen.findByText("Status updated");
    expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes("/payment-context"))).toBe(false);
  });

  it("doesn't ask after the user chose to move it unpaid", async () => {
    unpaidGate = true;
    const u = await moveTo(/^Delivered/);
    await u.click(await screen.findByRole("button", { name: "Move to Delivered unpaid" }));
    await screen.findByText("Status updated");
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("heading", { name: "Take payment" })).not.toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes("/payment-context"))).toBe(false);
  });

  it("doesn't pop up later once the user has left the Invoices tab", async () => {
    let release: () => void = () => {};
    holdCtx = new Promise<void>((r) => { release = r; });
    const u = await moveTo(/^Delivered/);
    await screen.findByText(/Still to pay/);
    await u.click(screen.getByRole("tab", { name: /General/ }));
    release();
    await new Promise((r) => setTimeout(r, 50));
    await u.click(screen.getByRole("tab", { name: /Invoices/ }));
    await screen.findByText(/Still to pay/);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("heading", { name: "Take payment" })).not.toBeInTheDocument();
  });
});
