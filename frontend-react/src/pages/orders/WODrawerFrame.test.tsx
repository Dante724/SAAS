// The open job's frame: one line under each tab, the Activity beside the job on a wide screen and as a
// tab on a narrow one, and what the ⋯ menu keeps from the old Activity tab.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: ["time_clock", "inventory"] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";
import { resetShopTz } from "../../lib/shopTime";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const order: any = {
  id: "o1", order_number: "WO-00012", status: "in_work", priority: 0, total: 7920, job_paid: 2000, job_due: 5920, checklists_pending: true,
  lines: [{ id: "l1", description: "Labour" }, { id: "l2", description: "Keyboard" }], client: { id: "c1", name: "Ananya Iyer", balance: -4500 }, device: { id: "d1", brand: "Apple", model: "MacBook" },
};
let incoming: object = { po_number: "PO-1" };
let sent: { url: string; body: any }[] = [];
beforeEach(() => {
  incoming = { po_number: "PO-1" }; sent = []; denied.codes = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") { sent.push({ url, body: JSON.parse(String(init.body || "{}")) }); return reply(url.includes("/summary") ? { summary: "Keyboard replaced." } : { ok: true }); }
    if (url.includes("/activity?")) return reply({ items: [], counts: {}, unread: 0, next_cursor: null, can: { note: true, see_messages: true }, customer: { name: "Ananya Iyer", first_name: "Ananya" },
      waiting: { direction: "in", channel: "sms", text: "Yes, please", since: "2026-12-30T10:00:00Z" } });
    if (url.includes("/statuses")) return reply({ items: [{ id: "s1", key: "in_work", name: "In work", status_group: "in_progress" }] });
    if (url.endsWith("/incoming-po")) return reply({ items: [{ ...incoming, parts: [{ part: "Keyboard", outstanding: 1 }] }] });
    if (url.endsWith("/checklists")) return reply({ items: [{ id: "k", title: "Intake", items_done: 5, items_total: 8 }] });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });
const screenWidth = (px: number) => vi.stubGlobal("matchMedia", (q: string) => ({ matches: /min-width: (\d+)/.test(q) ? px >= Number(RegExp.$1) : /max-width: (\d+)/.test(q) ? px <= Number(RegExp.$1) : false, addEventListener() {}, removeEventListener() {} }));
const open = () => render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);

describe("an open job", () => {
  it("shows a quiet placeholder for the number until the job has loaded, never its internal id", async () => {
    screenWidth(390);
    const normal = globalThis.fetch; let go = () => {}; const wait = new Promise<void>((r) => { go = r; });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { if (url.endsWith("/orders/o1")) await wait; return normal(url, init); }));
    render(<MemoryRouter><WODrawer order={{ id: "o1" } as any} onClose={() => {}} /></MemoryRouter>);
    const heading = screen.getByRole("heading", { name: "Loading work order" });
    expect(heading.querySelector(".sk")).not.toBeNull(); expect(heading).not.toHaveTextContent("o1");
    go(); expect(await screen.findByRole("heading", { name: "WO-00012" })).toBeVisible();
  });
  it("stops waiting for the number when the job can't be loaded", async () => {
    screenWidth(1440);
    const normal = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { if (url.endsWith("/orders/o1")) throw new Error("offline"); return normal(url, init); }));
    render(<MemoryRouter><WODrawer order={{ id: "o1" } as any} onClose={() => {}} /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Work order" })).toBeVisible();
  });
  it("says under each tab what is in it", async () => {
    screenWidth(1440); open();
    await waitFor(() => expect(screen.getByRole("tab", { name: /Checklists/ })).toHaveTextContent("Checklists5 of 8 done, a required check isn't done"));
    expect(screen.getByRole("tab", { name: /Details/ })).toHaveTextContent("Customer, asset, notes");
    expect(screen.getByRole("tab", { name: /Work & parts/ })).toHaveTextContent("2 items, 1 on order");
    expect(screen.getByRole("tab", { name: /Billing/ })).toHaveTextContent(/\$2,000(\.00)? paid/);
  });

  it("has the Activity beside it on a wide screen, and as a tab on a narrow one", async () => {
    screenWidth(1440); const { unmount } = open();
    expect(await screen.findByRole("complementary", { name: "Activity" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Activity/ })).toBeNull();
    unmount();
    screenWidth(390); open();
    const tab = await screen.findByRole("tab", { name: /Activity/ });
    await waitFor(() => expect(tab).toHaveTextContent("Waiting for us"));
    expect(screen.queryByText("“Yes, please”")).toBeNull();
    await userEvent.click(tab);
    expect(await screen.findByText("“Yes, please”")).toBeInTheDocument();
  });

  it("a role that can't see prices gets the time, and no total", async () => {
    denied.codes = new Set(["can_view_item_prices", "can_view_invoices_tab"]); screenWidth(1440);
    const { job_due, job_paid, ...hidden } = order;   // the server leaves these out for this role
    const all = fetch; vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => url.endsWith("/orders/o1") ? Promise.resolve(reply(hidden)) : all(url, init)));
    open();
    expect(await screen.findByText("Time so far")).toBeInTheDocument();
    expect(screen.queryByText("Total")).toBeNull();
    expect(screen.queryByTestId("client-balance")).toBeNull();   // nor what the customer has with the shop
    expect(screen.queryByRole("tab", { name: /Billing/ })).toBeNull();
  });

  it("writes the booked time as the Activity writes its times, in the shop's style", async () => {
    resetShopTz("Asia/Kolkata", "IN"); order.scheduled_for = order.due_at = `${new Date().getFullYear()}-12-28T09:12:00`;
    screenWidth(1440); open();
    await waitFor(() => expect(screen.getAllByText(/^28 Dec, 9:12\sam$/)).toHaveLength(2));
    order.scheduled_for = order.due_at = null; resetShopTz();
  });

  it("doesn't ask for the job's invoices for a role without the Billing tab", async () => {
    denied.codes = new Set(["can_view_invoices_tab"]); screenWidth(1440); open();
    await screen.findByRole("tab", { name: /Details/ });
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(5));
    expect(vi.mocked(fetch).mock.calls.filter(([u]) => String(u).endsWith("/invoices"))).toEqual([]);
  });

  it("keeps the summary and sharing with the customer in the More actions menu", async () => {
    const u = userEvent.setup(); screenWidth(1440); open();
    await u.click(await screen.findByRole("button", { name: "More actions" }));
    await u.click(screen.getByRole("menuitem", { name: "Summarize this job" }));
    expect(await screen.findByText("Keyboard replaced.")).toBeInTheDocument();
    await u.click(within(screen.getByRole("dialog", { name: "Job summary" })).getAllByRole("button", { name: "Close" })[0]);
    await u.click(screen.getByRole("button", { name: "More actions" }));
    await u.click(screen.getByRole("menuitem", { name: /Share with the customer/ }));
    await u.type(await screen.findByLabelText("Note"), "Ready Friday");
    await u.click(screen.getByRole("button", { name: "Share" }));
    await waitFor(() => expect(sent.at(-1)).toEqual({ url: "/api/feed/order/o1", body: { item_type: "comment", body: "Ready Friday", visibility: "client" } }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Share with the customer" })).toBeNull());
  });
});

it("waiting on parts: says which parts, and the order only when it was sent", async () => {
  const first = open();
  expect(await screen.findByRole("button", { name: "Waiting on parts" })).toHaveAttribute("title", "PO-1: Keyboard ×1");
  first.unmount(); incoming = {};
  open();
  expect(await screen.findByRole("button", { name: "Waiting on parts" })).toHaveAttribute("title", "On order: Keyboard ×1");
});
