// A selection never outlives the rows it was made on: searching, filtering or paging clears it.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./WODrawer", () => ({ default: ({ order }: any) => <div data-testid="drawer">{order.id}</div> }));
vi.mock("./CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("./JobLabels", () => ({ JobLabelsButton: ({ label }: any) => <button>{label}</button> }));
const perms = vi.hoisted(() => ({ deny: new Set<string>() }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<typeof import("../../context/Me")>();
  return { ...real, useMe: () => ({ ...real.useMe(), can: (c?: string) => !c || !perms.deny.has(c) }) };
});

import WorkOrdersHub from "./WorkOrdersHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const rows = [
  { id: "o1", order_number: "WO-00001", status: "new", total: 10, client: { name: "Ann" } },
  { id: "o2", order_number: "WO-00002", status: "new", total: 20, client: { name: "Bo" } },
];

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/orders/quick-counts")) return reply({ open: 2, unassigned: 1, urgent: 1, same_day: 0, late: 0, due_today: 0, owed: 30, owed_jobs: 2, owed_on_jobs: 30, owed_finished: 10, late_week: 0, oldest_late_days: null, open_statuses: { new: 2 } });
    if (url.includes("/orders?")) return reply({ items: rows, total: 2, status_counts: { new: 2 }, assignees: [], open_jobs: 2 });
    if (url.includes("/statuses")) return reply({ items: [{ id: "s1", key: "new", name: "New" }] });
    if (url.includes("/bulk/preview")) return reply({ will_change: 0, total: 2, skipped: [], skipped_by_reason: [], summary: "", messages: { customers: 0, by_channel: {}, text: "" }, undoable: true, needs_confirm_count: false });
    if (url.includes("/filters/saved")) return reply({ items: [] });
    return reply({ items: {} });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); perms.deny = new Set(); });

describe("WorkOrdersHub selection", () => {
  it("clears the selection when the search changes", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await u.click(await screen.findByRole("checkbox", { name: "Select WO-00001" }));
    expect(screen.getByRole("region", { name: "Selected work orders" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Selected work orders" })).getByText("1 selected")).toBeTruthy();
    await u.type(screen.getByRole("textbox", { name: "Search work orders" }), "Ann");
    expect(screen.queryByRole("region", { name: "Selected work orders" })).toBeNull();
  });

  it("has no Waiting to start tile: the New chip already says it (design audit 22 Dec 2026)", async () => {
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await screen.findByText("Open jobs");
    expect(screen.queryByText("Waiting to start")).toBeNull();
  });

  it("shows status chips as a label with a quiet count", async () => {
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    const all = await screen.findByRole("button", { name: "All 2" });
    expect(all.getAttribute("aria-pressed")).toBe("true");
  });
});

// 22 Dec 2026 (owner, like Orderry): a bulk action the role can't do is left out of the bar, not greyed.
describe("WorkOrdersHub bulk bar rights", () => {
  const bar = () => screen.getByRole("region", { name: "Selected work orders" });
  it("leaves out Assign, Priority, Invoice and Archive for a role without those rights, with no note", async () => {
    perms.deny = new Set(["can_assign_staff", "can_create_tickets", "can_create_invoices", "can_delete_orders"]);
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await u.click(await screen.findByRole("checkbox", { name: "Select WO-00001" }));
    for (const name of [/Assign/, /Priority/, /^Invoice$/, /Archive/]) expect(within(bar()).queryByRole("button", { name })).toBeNull();
    expect(screen.queryByText(/permission/)).toBeNull();
    await u.click(within(bar()).getByRole("button", { name: /More/ }));
    expect(screen.queryByRole("button", { name: /One invoice per customer/ })).toBeNull();
  });

  it("shows them, enabled, for a role with the rights", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await u.click(await screen.findByRole("checkbox", { name: "Select WO-00001" }));
    for (const name of [/Assign/, /Priority/, /^Invoice$/, /Archive/]) expect(within(bar()).getByRole("button", { name })).toBeEnabled();
  });
});

// Changing many jobs always goes through the preview, wherever it starts (P2-04): it shows what will
// change and which customers get a message, and leaves an Undo.
describe("WorkOrdersHub bulk shortcuts in the table", () => {
  it("asks first when a selected row's status is clicked", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await u.click(await screen.findByRole("checkbox", { name: "Select all work orders" }));
    await u.click(screen.getAllByTitle("Set all 2 selected to New")[0]);
    expect(await screen.findByRole("dialog", { name: /Set status to New/ })).toBeTruthy();
    expect((fetch as any).mock.calls.some(([url]: [string]) => url.endsWith("/orders/bulk"))).toBe(false);
  });

  it("leaves out of the right-click menu what the role can't do", async () => {
    perms.deny = new Set(["can_assign_staff", "can_delete_orders"]);
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await u.click(await screen.findByRole("checkbox", { name: "Select WO-00001" }));
    await u.pointer({ keys: "[MouseRight]", target: screen.getByRole("checkbox", { name: "Select WO-00001" }) });
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("button", { name: "Change status" })).toBeTruthy();
    expect(within(menu).getByRole("button", { name: "Print receipts" })).toBeTruthy();
    expect(within(menu).queryByRole("button", { name: "Assign" })).toBeNull();
    expect(within(menu).queryByRole("button", { name: "Archive" })).toBeNull();
  });
});

it("doesn't say nothing matches while it steps back from a last page that emptied", async () => {
  const u = userEvent.setup(), normal = (fetch as any).getMockImplementation();
  let onTwo = false, first = (_: Response) => {};
  (fetch as any).mockImplementation(async (url: string) => {
    if (!url.includes("/orders?")) return normal(url);
    const list = (items: unknown[], total: number) => reply({ items, total, status_counts: {}, assignees: [], open_jobs: total });
    if (/[?&]offset=(?!0)|[?&]page=(?!1(&|$))|[?&]skip=(?!0)/.test(url)) { onTwo = true; return list([], 50); }
    return onTwo ? new Promise<Response>((r) => { first = r; }) : list(rows, 51);
  });
  render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
  await screen.findByRole("checkbox", { name: "Select WO-00001" });
  await u.click(screen.getByRole("button", { name: "Next page" }));
  await vi.waitFor(() => expect(onTwo).toBe(true));
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.queryByText(/No work orders/)).toBeNull();
  first(reply({ items: rows, total: 50, status_counts: {}, assignees: [], open_jobs: 50 }));
  expect(await screen.findByRole("checkbox", { name: "Select WO-00001" })).toBeTruthy();
});

describe("WorkOrdersHub customer filter", () => {
  it("No customer asks the server for jobs with no customer", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await screen.findByRole("checkbox", { name: "Select WO-00001" });
    await u.click(screen.getByRole("button", { name: "Filter" }));
    const customer = await screen.findByLabelText("Customer");
    expect(within(customer as HTMLElement).getAllByRole("option").map((o) => o.textContent)).toEqual(["Any", "No customer"]);
    await u.selectOptions(customer, "__none");
    const asked = () => (fetch as any).mock.calls.map((c: any[]) => String(c[0])).filter((x: string) => x.includes("/orders?"));
    await vi.waitFor(() => expect(asked().at(-1)).toContain("client_id=__none"));
    expect(asked()[0]).not.toContain("client_id");
  });

  it("a job with no customer reads No customer yet in the list", async () => {
    (fetch as any).mockImplementation(async (url: string) => url.includes("/orders?")
      ? reply({ items: [{ id: "o9", order_number: "WO-00009", status: "new", total: 5, client: null }], total: 1, status_counts: { new: 1 }, assignees: [], open_jobs: 1 })
      : reply({ items: [] }));
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    expect((await screen.findAllByText("No customer yet")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Walk-in")).toBeNull();
  });
});

describe("WorkOrdersHub quick filters", () => {
  const asked = () => (fetch as any).mock.calls.map((c: any[]) => String(c[0])).filter((x: string) => x.includes("/orders?"));
  const box = (name: RegExp) => within(screen.getByRole("group", { name: "Quick filters" })).getByRole("button", { name });

  it("each number filters the list, and a second click shows everything again", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await screen.findByText(/10.* on finished jobs/);
    for (const [name, key] of [[/Open jobs/, "open"], [/Urgent/, "urgent"], [/Late/, "late"], [/To collect/, "owed"]] as const) {
      await u.click(box(name));
      await vi.waitFor(() => expect(asked().at(-1)).toContain(`quick=${key}`));
      expect(box(name).getAttribute("aria-pressed")).toBe("true");
    }
    await u.click(box(/To collect/));
    await vi.waitFor(() => expect(asked().at(-1)).not.toContain("quick="));
  });
  it("leaves To collect out for a role that isn't told what customers owe", async () => {
    const normal = (fetch as any).getMockImplementation();
    (fetch as any).mockImplementation(async (url: string) => url.includes("/quick-counts")
      ? reply({ open: 2, unassigned: 0, urgent: 0, same_day: 0, late: 0, due_today: 0, owed: null, owed_jobs: null, owed_on_jobs: null, owed_finished: null, late_week: 0, oldest_late_days: null, open_statuses: {} }) : normal(url));
    render(<MemoryRouter><WorkOrdersHub /></MemoryRouter>);
    await vi.waitFor(() => expect(screen.queryByText("To collect")).toBeNull());
    expect(box(/Late/)).toBeTruthy();
  });
  it("Home's Late and Urgent links open the same lists", async () => {
    render(<MemoryRouter initialEntries={["/orders?priority=urgent"]}><WorkOrdersHub /></MemoryRouter>);
    await vi.waitFor(() => expect(asked().at(-1)).toContain("quick=urgent"));
  });
});
