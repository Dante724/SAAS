// Tekly Go: a job with no customer says so, offers the customer sheet, and an unpaid handover
// with nobody to owe it opens that sheet with the server's sentence instead of a dead end.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";

const perms = vi.hoisted(() => ({ deny: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$" }, can: (c?: string) => !c || !perms.deny.has(c), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));
const MSG = "This job still has $40.00 to pay and no customer. Add the customer or take the payment first.";
vi.mock("../lib/offlineQueue", async (orig) => ({
  ...(await orig<typeof import("../lib/offlineQueue")>()),
  goQueue: () => ({ status: async () => ({ pending: 0, online: true, syncing: false, conflicts: 0, held: false }), subscribe: () => () => {}, flush: async () => {}, mutate: async () => ({ ok: false, queued: false, status: 409, data: { detail: { code: "unpaid_no_customer", message: MSG } } }) }),
}));

import Job from "./Job";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_repair", name: "In repair", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "ready", name: "Ready", status_group: "ready", sort_order: 2 },
];
let order: any;
let posts: { url: string; body: any }[];

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  posts = [];
  order = { id: "o1", order_number: "WO-00003", status: "in_repair", lines: [], total: 40, client: null, updated_at: "v1" };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") posts.push({ url, body: JSON.parse(String(init.body || "null")) });
    if (init?.method === "POST" && url.endsWith("/orders/o1/customer")) { order = { ...order, client: { id: "c2", name: "Rohan Mehta" } }; return reply({ ok: true, updated_at: "v2" }); }
    if (url.includes("/customer-change")) return reply({ from: null, to: { id: "c2", name: "Rohan Mehta" }, blocked: null, warnings: [], items: null });
    if (url.includes("/clients?")) return reply({ items: [{ id: "c2", name: "Rohan Mehta", phone: "+91-9812345670", order_count: 0 }] });
    if (url.includes("/statuses/allowed")) return reply({ items: ["in_repair", "ready"] });
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/payment-context")) return reply({ remaining: 40 });
    if (/\/orders\/o1$/.test(url)) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); perms.deny = new Set(); });

const show = () => render(<MemoryRouter initialEntries={["/job/o1"]}><Routes><Route path="/job/:id" element={<Job />} /></Routes></MemoryRouter>);

describe("Teckli Go job with no customer", () => {
  it("says No customer yet, and adds one from the sheet", async () => {
    const u = userEvent.setup();
    show();
    expect((await screen.findAllByText("No customer yet")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Walk-in")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Customer" }));
    const sheet = await screen.findByRole("dialog", { name: "Customer" });
    await u.type(within(sheet).getByRole("combobox", { name: "Find a customer" }), "Rohan");
    await u.click(await within(sheet).findByRole("option", { name: /Rohan Mehta/ }));
    await waitFor(() => expect(posts.find((p) => p.url.endsWith("/orders/o1/customer"))?.body).toEqual({ client_id: "c2", move_items: false }));
    expect((await screen.findAllByText("Rohan Mehta")).length).toBeGreaterThan(0);
  });

  it("an unpaid move with no customer opens the sheet with the server's sentence", async () => {
    const u = userEvent.setup();
    show();
    await u.click(await screen.findByRole("button", { name: /Mark ready/i }));
    const sheet = await screen.findByRole("dialog", { name: "Add a customer first" });
    expect(within(sheet).getByText(MSG)).toBeInTheDocument();
    expect(within(sheet).getByRole("combobox", { name: "Find a customer" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /unpaid/i })).toBeNull();
  });

  it("a role that can't edit jobs gets no way to add a customer", async () => {
    perms.deny = new Set(["can_edit_tickets"]);
    show();
    await screen.findAllByText("No customer yet");
    expect(screen.queryByRole("button", { name: "Customer" })).toBeNull();
  });
});
