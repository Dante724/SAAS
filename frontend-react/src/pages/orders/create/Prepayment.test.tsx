// The last line of a new work order: money the customer pays now, sent with the job.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const perms = vi.hoisted(() => ({ off: new Set<string>() }));
vi.mock("../../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../../context/Me", () => ({ useMe: () => ({ can: (p: string) => !perms.off.has(p), me: null }), hasFeature: () => false }));
vi.mock("../../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../../components/AutoPrintPicker", () => ({ default: () => null }));

import CreateOrderDrawer from "../CreateOrderDrawer";
import { _resetNotices } from "../../../lib/notice";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const LAYOUT = { items: [{ ref: "sys:complaint", kind: "system", key: "complaint", label: "Complaint", visible: true, required: false }] };
const TILL = { id: "till", name: "Front desk till", payment_option: "cash", location_id: "l2" }, SAFE = { id: "safe", name: "Back office", payment_option: "cash", location_id: "l1" };
const CARD = { id: "card", name: "Card account", payment_option: "card" };

let bodies: any[], accounts: any[], accountsFail: boolean;
beforeEach(() => {
  bodies = []; accounts = [TILL, SAFE, CARD]; accountsFail = false; perms.off.clear(); localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/orders") { const b = JSON.parse(String(init.body)); bodies.push(b); return reply({ id: "o1", order_number: "WO-31", prepayment_total: b.prepayment?.amount || 0 }); }
    if (url === "/api/cash/accounts") return accountsFail ? reply({ detail: "Down." }, 500) : reply({ items: accounts });
    if (url === "/api/staff/locations") return reply({ items: [{ id: "l0", active: false }, { id: "l1", active: true }, { id: "l2", active: true }] });
    if (url === "/api/forms/types") return reply({ items: [{ id: "t1", name: "Repair" }] });
    if (url.startsWith("/api/forms/layout")) return reply(LAYOUT);
    return reply({ items: [] });
  }));
});
afterEach(() => { _resetNotices(); vi.unstubAllGlobals(); });

const show = (isEstimate = false) => { const onClose = vi.fn(); render(<MemoryRouter><CreateOrderDrawer isEstimate={isEstimate} onClose={onClose} onCreated={() => {}} /></MemoryRouter>); return { onClose, u: userEvent.setup() }; };
const box = () => screen.getByRole("spinbutton", { name: /Amount|Prepayment amount/ });
// the shop's own form is in: it hides the item, so nothing else is asked for
const ready = () => waitFor(() => expect(screen.queryByRole("region", { name: "Customer" })).toBeNull());
const create = (u: ReturnType<typeof userEvent.setup>) => u.click(screen.getByRole("button", { name: "Create work order" }));

describe("the prepayment line", () => {
  it("is one optional box until there is an amount, and sends nothing when left empty", async () => {
    const { u } = show(); await ready();
    expect(screen.getByText("Optional. Money the customer pays now.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Method")).toBeNull();
    await create(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty("prepayment");
  });

  it("keeps the cursor while typing, offers the job's own cashbox first, and sends the money with the job", async () => {
    const { u } = show(); await ready();
    await u.type(box(), "2000");
    expect(box()).toHaveFocus(); expect(box()).toHaveValue(2000);
    expect(screen.getByText("Recorded when you create the work order. It comes off the total.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Goes into")).toHaveValue("safe"));
    await u.selectOptions(screen.getByLabelText("Method"), "card");
    await waitFor(() => expect(screen.getByLabelText("Goes into")).toHaveValue("card"));
    await create(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].prepayment).toEqual({ amount: 2000, method: "card", account_id: "card" });
  });

  it("refuses an amount below zero and shows the box", async () => {
    const { u } = show(); await ready();
    await u.type(box(), "-5"); await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Enter the prepayment as an amount above zero, or clear it.");
    await waitFor(() => expect(box()).toHaveFocus());
    expect(bodies).toHaveLength(0);
  });

  it("offers to set up a cashbox when the method has none, and won't create the job without one", async () => {
    accounts = [CARD];
    const { u } = show(); await ready();
    await u.type(box(), "50");
    expect(await screen.findByRole("button", { name: "Set up a cashbox" })).toBeInTheDocument();
    await create(u);
    expect(screen.getByRole("alert")).toHaveTextContent("Choose where the prepayment goes, or clear the amount.");
    expect(bodies).toHaveLength(0);
  });

  it("can load the cashboxes again when that failed", async () => {
    accountsFail = true;
    const { u } = show(); await ready();
    await u.type(box(), "50");
    const again = await screen.findByRole("button", { name: "Couldn't load, try again" });
    accountsFail = false; await u.click(again);
    await waitFor(() => expect(screen.getByLabelText("Goes into")).toHaveValue("safe"));
  });

  it("clears the amount for the next job, so it is never taken twice", async () => {
    const { u } = show(); await ready();
    await u.type(box(), "50"); await waitFor(() => expect(screen.getByLabelText("Goes into")).toHaveValue("safe"));
    await u.click(screen.getByRole("button", { name: "Save and create another" }));
    await waitFor(() => expect(box()).toHaveValue(null));
    await create(u);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[0].prepayment.amount).toBe(50); expect(bodies[1]).not.toHaveProperty("prepayment");
  });

  it("isn't on estimates, or for someone who can't take payments", async () => {
    show(true); await screen.findByRole("button", { name: "Create estimate" });
    expect(screen.queryByText("Prepayment")).toBeNull();
    perms.off.add("can_take_payments");
    show(); await screen.findByRole("button", { name: "Create work order" });
    expect(screen.queryByText("Prepayment")).toBeNull();
  });
});
