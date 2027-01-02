// Links from Home filter the lists: the filter goes to the server, shows on the page, and one
// click clears it. The four quick numbers and the assignee keep using the page's own filters.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../orders/WODrawer", () => ({ default: () => null }));
vi.mock("../orders/CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("../orders/JobLabels", () => ({ JobLabelsButton: () => null }));
vi.mock("../../components/BulkPrintDialog", () => ({ default: () => null }));

import WorkOrdersHub from "../orders/WorkOrdersHub";
import InvoicesHub from "../invoices/InvoicesHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: string[] = [];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url.includes("/orders/quick-counts")) return reply({ open: 2, unassigned: 1, urgent: 1, same_day: 0, late: 0, due_today: 0, owed: 30, owed_jobs: 2, owed_on_jobs: 30, owed_finished: 10, late_week: 0, oldest_late_days: null, open_statuses: { new: 2 } });
    if (url.includes("/orders?")) return reply({ items: [{ id: "o1", order_number: "WO-00001", status: "new", total: 10, client: { name: "Ann" } }], total: 1, status_counts: { new: 1 }, assignees: [{ id: "e7", name: "Rahul" }], open_jobs: 1 });
    if (url.includes("/statuses")) return reply({ items: [{ id: "s1", key: "new", name: "New" }] });
    if (url.includes("/finance/invoices")) return reply({ items: [], total: 0 });
    if (url.includes("/filters/saved")) return reply({ items: [] });
    return reply({ items: {} });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const lists = () => calls.filter((u) => u.includes("/api/orders?"));

describe("Work orders opened from a link", () => {
  it("sends the link's filters, shows them, and clears them on request", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter initialEntries={["/orders?group=ready&closed_from=2027-01-01&closed_to=2027-01-21"]}><WorkOrdersHub /></MemoryRouter>);
    const chip = await screen.findByRole("status");
    expect(chip.textContent).toMatch(/Showing only: Ready for pickup, Finished/);
    await waitFor(() => expect(lists().some((x) => x.includes("group=ready") && x.includes("closed_from=2027-01-01") && x.includes("closed_to=2027-01-21"))).toBe(true));
    const before = lists().length;
    await u.click(screen.getByRole("button", { name: /^Clear the filter/ }));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    await waitFor(() => expect(lists().length).toBeGreaterThan(before));
    expect(lists().at(-1)).not.toMatch(/group=|closed_from/);
  });
  it("created dates leave estimates out, like Home's number", async () => {
    render(<MemoryRouter initialEntries={["/orders?created_from=2027-01-01&created_to=2027-01-21"]}><WorkOrdersHub /></MemoryRouter>);
    await waitFor(() => expect(lists().some((x) => x.includes("created_from=2027-01-01") && x.includes("is_estimate=false"))).toBe(true));
  });
  it("an assignee link uses the page's own technician filter, with open jobs", async () => {
    render(<MemoryRouter initialEntries={["/orders?assignee=e7&quick=open"]}><WorkOrdersHub /></MemoryRouter>);
    await waitFor(() => expect(lists().some((x) => x.includes("assigned_to_id=e7") && x.includes("quick=open"))).toBe(true));
    expect(screen.queryByRole("status")).toBeNull();   // shown by the page's own filter controls instead
  });
  it("ignores a filter it doesn't know", async () => {
    render(<MemoryRouter initialEntries={["/orders?group=new;drop table"]}><WorkOrdersHub /></MemoryRouter>);
    await screen.findAllByText("WO-00001");
    expect(lists().every((x) => !x.includes("group="))).toBe(true);
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("Invoices opened from a link", () => {
  it("asks for overdue invoices only, says so, and shows all again when cleared", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter initialEntries={["/invoices?status=overdue"]}><InvoicesHub /></MemoryRouter>);
    expect((await screen.findByRole("status")).textContent).toMatch(/Overdue invoices/);
    await screen.findByText("No invoices are overdue");
    expect(calls.some((x) => x.includes("/finance/invoices") && x.includes("status=overdue"))).toBe(true);
    await u.click(screen.getByRole("button", { name: "Show all invoices" }));
    await screen.findByText("No invoices yet");
    expect(calls.at(-1)).not.toMatch(/status=/);
  });
  it("ignores a status it doesn't know", async () => {
    render(<MemoryRouter initialEntries={["/invoices?status=anything"]}><InvoicesHub /></MemoryRouter>);
    await screen.findByText("No invoices yet");
    expect(calls.every((x) => !x.includes("status="))).toBe(true);
  });
});
