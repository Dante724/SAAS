// A role without "Edit work orders" (can_edit_tickets) sees the work order as a clean view-only
// drawer: no edit controls are shown at all (hidden, not greyed), every value reads as plain text.
// A role without client / asset info can't open those drawers from the cards either.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: ["time_clock", "inventory"] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_work", name: "In work", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", sort_order: 2, is_terminal: true },
];
const order: any = {
  id: "o1", order_number: "WO-00012", status: "in_work", priority: 0, total: 40, lines: [],
  client: { id: "c1", name: "Dana Fox", phone: "555-0100" },
  device: { id: "d1", brand: "Apple", model: "iPhone 13", serial: "SN1" },
  manager: { id: "e1", name: "Ben" }, assigned_to: { id: "e2", name: "Ola" },
  marketing: { source: "Google Maps", campaign: null, medium: null },
};
const NO_EDIT = ["can_edit_tickets", "can_view_client_info", "can_view_asset_info"];

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.endsWith("/orders/o1")) return reply(order);
    if (url.match(/\/checklists\/cl1$/)) return reply({ id: "cl1", title: "Intake check", items: [{ id: "i1", label: "Screen", field_kind: "check_result", value: "fail", done: true }] });
    if (url.endsWith("/checklists")) return reply({ items: [{ id: "cl1", title: "Intake check", items_done: 1, items_total: 1 }] });
    if (url.includes("/employees")) return reply({ items: [{ id: "e1", name: "Ben" }, { id: "e2", name: "Ola" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied.codes = new Set(); });

const open = () => render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);

describe("WODrawer for a role without Edit work orders", () => {
  beforeEach(() => { denied.codes = new Set(NO_EDIT); });

  it("hides every edit action in the header and footer", async () => {
    open();
    await screen.findByText("In work");
    expect(screen.getAllByRole("button", { name: "Close" })).toHaveLength(2);   // the X and the footer button
    expect(screen.queryByRole("button", { name: /Save and close/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Customer signature|Sign again/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Tag/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Timer/ })).not.toBeInTheDocument();
    // the status reads as a pill, not a menu button
    expect(screen.queryByRole("button", { name: /^In work/ })).not.toBeInTheDocument();
    expect(screen.getByText("In work")).toBeInTheDocument();
  });

  it("keeps only harmless items in the More actions menu", async () => {
    open();
    await screen.findByText("In work");
    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText("Copy staff link")).toBeInTheDocument();
    expect(within(menu).queryByText("Copy customer tracking link")).not.toBeInTheDocument();
    expect(within(menu).queryByText(/Parts/)).not.toBeInTheDocument();
    expect(within(menu).queryByText(/linked job/)).not.toBeInTheDocument();
    expect(within(menu).queryByText("Share with the customer")).not.toBeInTheDocument();
    expect(within(menu).queryByText(/watch-out/i)).not.toBeInTheDocument();
  });

  it("shows job details as plain text with no inputs or greyed hints", async () => {
    open();
    await screen.findByText("In work");
    const details = await screen.findByRole("region", { name: "Job" });
    expect(screen.getByText("Ola").closest("button")).toBeNull();   // the technician, in the line under the number
    expect(within(details as HTMLElement).queryAllByRole("combobox")).toHaveLength(0);
    expect(within(details as HTMLElement).queryAllByRole("textbox")).toHaveLength(0);
    expect(within(details as HTMLElement).getByText("Normal")).toBeInTheDocument();
    expect(within(details as HTMLElement).getByText("Google Maps")).toBeInTheDocument();
    expect(screen.queryByText("Needs the Create tickets right")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save notes/ })).not.toBeInTheDocument();
  });

  it("doesn't open the customer or the asset without the info rights", async () => {
    open();
    await screen.findByText("Dana Fox");
    expect(screen.queryByRole("button", { name: "Open asset" })).not.toBeInTheDocument();
    // The customer card: the name is plain text, with no way to open the contact, change it or search.
    const card = screen.getByRole("region", { name: "Customer" });
    expect(within(card).getByText("Dana Fox").closest("button")).toBeNull();
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
    expect(within(card).queryByRole("combobox")).toBeNull();
    expect(screen.getAllByText("Apple iPhone 13").length).toBeGreaterThan(0);
  });
});

describe("WODrawer checklists for a role without Edit work orders or Fill in checklists", () => {
  beforeEach(() => { denied.codes = new Set([...NO_EDIT, "can_edit_checklist"]); });
  it("shows answers as text with no apply, remove, attach or answer buttons", async () => {
    open();
    await userEvent.click(await screen.findByRole("tab", { name: /Checklists/ }));
    expect(await screen.findByText("Fail")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Fail/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Attach")).not.toBeInTheDocument();
  });
});

describe("WODrawer for a role that can edit", () => {
  it("still has Save and close, the status menu and the card links", async () => {
    open();
    expect(await screen.findByRole("button", { name: /Save and close/ })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /^In work/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Customer signature/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open asset" })).toBeInTheDocument();
  });
});
