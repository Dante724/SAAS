// Work & parts on a job that can't be changed: technician, booked hours, "For: item" and the
// recommendations read as plain text, following the server's rule (closed job, locking status, role).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: ["time_clock", "inventory"] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
  Gate: ({ children }: any) => <>{children}</>,
}));
vi.mock("../../components/sense/Sense", () => ({ DeferredWork: () => <p>deferred</p>, MarginNote: () => null, ReadyWhy: () => null, ServiceDue: () => null, TogetherChips: () => null }));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "in_work", name: "In work", status_group: "in_progress", sort_order: 1 },
  { id: "s2", key: "hold", name: "Frozen", status_group: "in_progress", sort_order: 2, locks_edits: true },
  { id: "s3", key: "done", name: "Delivered", status_group: "closed", sort_order: 3, is_terminal: true },
];
const line = { id: "l1", kind: "service", line_type: "labour", description: "Bench work", qty: 1, unit_price: 40, total: 40, technician_id: "e2", booked_hours: 1.5, order_item_id: "i2" };
const rec = { id: "r1", title: "New battery", status: "draft", unit_price: 20, qty: 1, kind: "service" };

async function open(status: string) {
  const order: any = { id: "o1", order_number: "WO-00012", status, priority: 0, total: 40, lines: [line], client: { id: "c1", name: "Dana" }, device: { id: "d1", brand: "Apple", model: "iPhone 13" } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.endsWith("/orders/o1")) return reply(order);
    if (url.endsWith("/orders/o1/items")) return reply({ enabled: true, items: [{ id: "i1", device: { brand: "Apple", model: "iPhone 13" } }, { id: "i2", device: { brand: "Dell", model: "XPS" } }] });
    if (url.endsWith("/recommendations")) return reply({ items: [rec] });
    if (url.includes("/employees")) return reply({ items: [{ id: "e1", name: "Ben" }, { id: "e2", name: "Ola" }] });
    if (url.includes("/memberships/")) return reply({ plans: [] });
    return reply({ items: [] });
  }));
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  await userEvent.click(await screen.findByRole("tab", { name: /Work & parts/ }));
  await screen.findByText("New battery");
  await screen.findAllByText(/^For: /);
}
beforeEach(() => { denied.codes = new Set(); });
afterEach(() => vi.unstubAllGlobals());

function expectPlainLine() {
  expect(screen.getByText("Ola", { selector: "[role=dialog] .form-sheet *" }).closest("button")).toBeNull();
  expect(screen.getByText("1 h 30 min booked").closest("button")).toBeNull();
  expect(screen.queryByRole("combobox", { name: /Which item Bench work/ })).not.toBeInTheDocument();
  expect(screen.getByText(/^For: /)).toBeInTheDocument();
}
const recButtons = () => ["Add", "Send to customer", "Customer said yes", "Delete New battery"].filter((name) => screen.queryByRole("button", { name }));

describe("WODrawer lines on a job that can't be changed", () => {
  it("a closed job, for a role without the closed job right", async () => {
    denied.codes = new Set(["can_edit_closed_ticket"]);
    await open("done");
    expectPlainLine();
    expect(recButtons()).toEqual([]);
    expect(screen.queryByText("deferred")).not.toBeInTheDocument();
    expect(screen.getByText(/This job is closed/)).toBeInTheDocument();
    // the server still takes time on a closed job, so clocking in stays
    expect(screen.getByRole("button", { name: /Clock in/ })).toBeInTheDocument();
  });

  it("a status that locks the job, even for a role with every right", async () => {
    await open("hold");
    expectPlainLine();
    expect(recButtons()).toEqual([]);
    expect(screen.getByText("This status locks the job. Change the status to edit it.")).toBeInTheDocument();
  });

  it("a view-only role keeps only the recommendation rights it has", async () => {
    denied.codes = new Set(["can_edit_tickets"]);
    await open("in_work");
    expectPlainLine();
    expect(recButtons()).toEqual(["Add", "Send to customer", "Delete New battery"]);
    expect(screen.getByText("Your role can view this job but not change it.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Clock in/ })).not.toBeInTheDocument();
  });

  it("an open job stays editable", async () => {
    await open("in_work");
    expect(screen.getByText("Ola", { selector: "[role=dialog] .form-sheet *" }).closest("button")).not.toBeNull();
    expect(screen.getByRole("button", { name: /Booked 1 h 30 min/ })).toBeInTheDocument();
    expect(screen.getByLabelText(/Which item Bench work/)).toBeInTheDocument();
    expect(recButtons()).toHaveLength(4);
  });
});
