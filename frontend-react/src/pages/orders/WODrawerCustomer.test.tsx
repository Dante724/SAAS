// The customer card on an open job, against the routes the server gives it: the search and the
// attach with the job's version, the money due on THIS job, and unpaid handover with no customer.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const perms = vi.hoisted(() => ({ deny: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$" }, can: (c?: string) => !c || !perms.deny.has(c), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "ready", name: "Ready", status_group: "ready", color: "#2cd4c0", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", color: "#3dca7a", sort_order: 2, is_terminal: true },
];
const ROHAN = { id: "c2", name: "Rohan Mehta", phone: "+91-9812345670", order_count: 0 };
let order: any;
let calls: { method: string; url: string; body: any; headers: Record<string, string> }[];
let routes: (method: string, url: string, body: any) => Response | undefined;

beforeEach(() => {
  calls = [];
  routes = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method, url, body, headers: (init?.headers || {}) as Record<string, string> });
    const own = routes(method, url, body);
    if (own) return own;
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (/\/orders\/o1$/.test(url)) return reply(order);
    if (url.includes("/clients?")) return reply({ items: [ROHAN] });
    if (url.includes("/payment-context")) return reply({ order_total: 700, already_paid: 0, prepaid: 0, remaining: 700, accounts_by_method: {} });
    if (url.includes("/invoices")) return reply({ invoices: [], payments: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); perms.deny = new Set(); });

const job = (extra: object = {}) => ({ id: "o1", order_number: "WO-00003", status: "ready", lines: [], total: 700, updated_at: "v1", client: null, ...extra });
const show = async (o: object) => {
  order = o;
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  return screen.findByRole("region", { name: "Customer" });
};
const sent = (method: string, part: string) => calls.filter((c) => c.method === method && c.url.includes(part));

describe("WODrawer customer card", () => {
  it("a job with no customer says No customer yet and shows what is due on it", async () => {
    const card = await show(job({ job_due: 700 }));
    expect(within(card).getByRole("heading", { name: "No customer yet" })).toBeInTheDocument();
    await waitFor(() => expect(within(card).getByTestId("client-balance")).toHaveTextContent(/^\$700(\.00)? due on this job$/));
    expect(card.textContent).not.toMatch(/Walk-in|Unknown customer|Nothing owed/);
  });

  it("adds a picked customer with the job's version, then shows them", async () => {
    const u = userEvent.setup();
    routes = (m, url) => {
      if (url.includes("/customer-change")) return reply({ from: null, to: { id: "c2", name: "Rohan Mehta" }, blocked: null, warnings: [], items: null });
      if (m === "POST" && url.endsWith("/orders/o1/customer")) { order = job({ updated_at: "v2", client: { ...ROHAN, email: null, balance: 0 } }); return reply({ ok: true, updated_at: "v2" }); }
    };
    const card = await show(job());
    await waitFor(() => expect(sent("GET", "/orders/o1").length).toBeGreaterThan(0));
    await u.type(within(card).getByRole("combobox", { name: "Find a customer" }), "Rohan");
    await u.click(await within(card).findByRole("option", { name: /Rohan Mehta/ }));
    expect(await within(card).findByRole("button", { name: "Rohan Mehta" })).toBeInTheDocument();
    const post = sent("POST", "/orders/o1/customer")[0];
    expect(post.body).toEqual({ client_id: "c2", move_items: false });
    expect(post.headers["If-Match"]).toBe("v1");
    expect(sent("GET", "/customer-change?client_id=c2")).toHaveLength(1);
    expect(await screen.findByText("Customer added")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Change" })).toBeInTheDocument();
  });

  it("never says Nothing owed while this job has money due", async () => {
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", phone: "+91-9777888999", email: null, balance: 0 }, job_due: 700 }));
    await waitFor(() => expect(within(card).getByTestId("client-balance")).toHaveTextContent(/\$700(\.00)? due on this job/));
    expect(card.textContent).not.toMatch(/Nothing owed/);
    expect(within(card).getByText("No email")).toBeInTheDocument();
  });

  it("with nothing due here, the account wording stays: Nothing owed, or the customer's own balance", async () => {
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 }, job_due: 0 }));
    await waitFor(() => expect(within(card).getByTestId("client-balance")).toHaveTextContent(/^Nothing owed$/));
  });

  it("a role that can't see prices is not told Nothing owed on a job that still owes", async () => {
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 }, job_due: null, payment_due: true }));
    await within(card).findByText("No email");
    expect(within(card).queryByTestId("client-balance")).toBeNull();
  });

  it("hides phone, email and money when the server hides the customer's details", async () => {
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", phone: null, email: null, balance: null }, client_info_hidden: true, job_due: 700 }));
    await waitFor(() => expect(sent("GET", "/orders/o1").length).toBeGreaterThan(0));
    await waitFor(() => expect(card.textContent).not.toMatch(/No email/));
    expect(card.textContent).not.toMatch(/No phone|700|owed/);
  });

  it("blocked: the full row, the server's words, and Open Billing lands on the Billing tab", async () => {
    const u = userEvent.setup();
    routes = (_m, url) => url.includes("/customer-change")
      ? reply({ from: { id: "c1", name: "Ananya Iyer" }, to: null, blocked: { code: "paid", message: "Ananya Iyer already paid $200 on this job. Refund it, change the customer, then take the payment again.", open: "billing" }, warnings: [], items: null })
      : undefined;
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 }, device: { id: "d1", brand: "Apple", model: "MacBook Pro 14" } }));
    expect(screen.getAllByText("Apple MacBook Pro 14").length).toBeGreaterThan(0);
    await u.click(within(card).getByRole("button", { name: "Change" }));
    expect(await within(card).findByRole("heading", { name: "The customer can't be changed yet" })).toBeInTheDocument();
    expect(within(card).getByText(/already paid \$200 on this job/)).toBeInTheDocument();
    await u.click(within(card).getByRole("button", { name: "Open Billing" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: /Billing/ })).toHaveAttribute("aria-selected", "true"));
  });

  it("someone else saved first: reloads the job, keeps the pick, and the second press carries the new version", async () => {
    const u = userEvent.setup();
    let posts = 0;
    routes = (m, url) => {
      if (url.includes("/customer-change")) return reply({ from: { id: "c1", name: "Ananya Iyer" }, to: url.includes("client_id") ? { id: "c2", name: "Rohan Mehta" } : null, blocked: null, warnings: [], items: null });
      if (m === "POST" && url.endsWith("/orders/o1/customer")) {
        posts += 1;
        if (posts === 1) { order = { ...order, updated_at: "v2" }; return reply({ detail: { code: "stale_order", message: "Someone else saved this job." } }, 409); }
        return reply({ ok: true, updated_at: "v3" });
      }
    };
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 } }));
    await u.click(within(card).getByRole("button", { name: "Change" }));
    await u.type(await within(card).findByRole("combobox"), "Rohan");
    await u.click(await within(card).findByRole("option", { name: /Rohan Mehta/ }));
    await u.click(await within(card).findByRole("button", { name: "Change customer" }));
    expect(await within(card).findByText(/Someone else saved this job while you had it open.*Press Change customer again\./)).toBeInTheDocument();
    expect(within(card).getByRole("heading", { name: "Change customer to Rohan Mehta?" })).toBeInTheDocument();
    await u.click(within(card).getByRole("button", { name: "Change customer" }));
    await waitFor(() => expect(sent("POST", "/orders/o1/customer")).toHaveLength(2));
    const [first, second] = sent("POST", "/orders/o1/customer");
    expect(first.headers["If-Match"]).toBe("v1");
    expect(second.headers["If-Match"]).toBe("v2");
  });

  it("Save and close never adds someone typed in and closed again: it asks, as closing does", async () => {
    const u = userEvent.setup(), onClose = vi.fn();
    routes = (_m, url) => url.includes("/customer-change") ? reply({ from: { id: "c1", name: "Ananya Iyer" }, to: null, blocked: null, warnings: [], items: null }) : undefined;
    order = job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 } });
    render(<MemoryRouter><WODrawer order={order} onClose={onClose} /></MemoryRouter>);
    const card = await screen.findByRole("region", { name: "Customer" });
    await u.click(within(card).getByRole("button", { name: "Change" })); await u.click(await within(card).findByRole("button", { name: "Customer" }));
    await u.type(within(card).getByLabelText(/^Name/), "Al"); await u.type(within(card).getByLabelText(/^Phone/), "5550199"); await u.keyboard("{Escape}{Escape}");
    expect(within(card).getByText("Not on this job yet: Al")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save and close" }));
    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument(); expect(onClose).not.toHaveBeenCalled();
    await u.click(screen.getByRole("button", { name: "Close without saving" })); await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent("POST", "/clients")).toHaveLength(0); expect(sent("GET", "/customer-change?client_id")).toHaveLength(0);
  });

  it("without Edit work orders there is no Change and no search", async () => {
    perms.deny = new Set(["can_edit_tickets"]);
    const card = await show(job({ client: { id: "c1", name: "Ananya Iyer", balance: 0 } }));
    await within(card).findByText("No email");
    expect(within(card).queryByRole("button", { name: "Change" })).toBeNull();
    expect(within(card).queryByRole("combobox")).toBeNull();
  });

  it("without Create contacts there is no + Customer", async () => {
    perms.deny = new Set(["can_create_clients"]);
    const card = await show(job());
    expect(within(card).getByRole("combobox")).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Customer" })).toBeNull();
  });
});

describe("WODrawer unpaid handover with no customer", () => {
  const MSG = "This job still has $700.00 to pay and no customer. Add the customer or take the payment first.";
  it("shows the server's sentence with a way to the customer card, and no way to move it unpaid", async () => {
    const u = userEvent.setup();
    routes = (m, url) => m === "PATCH" && url.endsWith("/orders/o1/status")
      ? reply({ detail: { code: "unpaid_no_customer", message: MSG, owed: 700, can_override: true } }, 409) : undefined;
    await show(job({ job_due: 700 }));
    await u.click(await screen.findByRole("button", { name: /^Ready/ }));
    await u.click(await screen.findByRole("button", { name: /^Delivered/ }));
    const gate = await screen.findByRole("region", { name: "Still to pay" });
    expect(within(gate).getByText(MSG)).toBeInTheDocument();
    expect(within(gate).queryByRole("button", { name: /unpaid/i })).toBeNull();
    expect(within(gate).getAllByRole("button").map((b) => b.textContent)).toEqual(["Add customer", "Take payment", "Cancel"]);
    await u.click(within(gate).getByRole("button", { name: "Add customer" }));
    expect(screen.queryByRole("region", { name: "Still to pay" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Find a customer" })).toHaveFocus());
  });
});
