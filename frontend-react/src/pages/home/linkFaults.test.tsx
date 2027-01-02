// Links from Home filter the lists: the filter goes to the server, shows on the page, and one
// click clears it. The four quick numbers and the assignee keep using the page's own filters.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../orders/WODrawer", () => ({ default: () => null }));
vi.mock("../orders/CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("../orders/JobLabels", () => ({ JobLabelsButton: () => null }));
vi.mock("../../components/BulkPrintDialog", () => ({ default: () => null }));

import WorkOrdersHub from "../orders/WorkOrdersHub";
import { resetShopTz } from "../../lib/shopTime";
import ReportsHub from "../reports/ReportsHub";
import InventoryHub from "../inventory/InventoryHub";
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: string[] = [], pref: any = {}, low: any[] = [], saved: any[] = [];
const all = [{ id: "p1", name: "Display", sell_price: 1, cost_price: 1, qty_available: 4 }, { id: "p2", name: "Cable", sell_price: 1, cost_price: 1, qty_available: 9 }];
beforeEach(() => {
  calls = []; pref = {}; low = []; saved = []; localStorage.clear(); resetShopTz("UTC", "GB");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url.includes("/orders/quick-counts")) return reply({ open: 2, unassigned: 1, urgent: 1, same_day: 0, late: 1, due_today: 0, owed: 30, owed_jobs: 2, owed_on_jobs: 30, owed_finished: 10, late_week: 0, oldest_late_days: null, open_statuses: { new: 2 } });
    if (url.includes("/orders?")) return reply({ items: [{ id: "o1", order_number: "WO-00001", status: "new", total: 10, client: { name: "Ann" } }], total: 1, status_counts: { new: 1 }, assignees: [], open_jobs: 1 });
    if (url.includes("/statuses")) return reply({ items: [{ id: "s1", key: "new", name: "New" }] });
    if (url.includes("/filters/saved")) return reply({ items: saved });
    if (url.includes("/reports/catalog")) return reply({ tabs: [{ name: "Jobs", reports: [{ key: "a_report", title: "A report" }, { key: "provided_services", title: "Services provided" }] }] });
    if (url.includes("/prefs/")) return reply({ value: pref });
    if (url.includes("/reports/run/")) return reply({ key: "x", title: "X", columns: [], rows: [], row_count: 0 });
    if (url.includes("/staff/locations")) return reply({ items: [{ id: "A", name: "Branch A" }, { id: "B", name: "Branch B" }] });
    if (url.includes("/catalog/products")) return reply({ items: url.includes("low_stock") ? low : all });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const runs = () => calls.filter((u) => u.includes("/reports/run/"));
const lists = () => calls.filter((u) => u.includes("/api/orders?"));
const at = (to: string, el: any) => render(<MemoryRouter initialEntries={[to]}>{el}</MemoryRouter>);
describe("LISTS", () => {
  it("R1 whole-shop number opens the whole shop, not the branch this person last used in Reports", async () => {
    pref = { report: "a_report", locId: "B", filters: {} };
    at("/reports?report=provided_services&from=2027-01-01&to=2027-01-21&basis=earned", <ReportsHub />);
    await waitFor(() => expect(runs().length).toBeGreaterThan(0));
    expect(runs()[0]).not.toContain("location_id=B");
  });
  it("R2 server link without location, picker on branch A: branch A, not the saved B", async () => {
    pref = { report: "a_report", locId: "B", filters: {} }; localStorage.setItem("ros_loc", "A");
    at("/reports?report=provided_services&from=2027-01-01&to=2027-01-21&basis=earned", <ReportsHub />);
    await waitFor(() => expect(runs().length).toBeGreaterThan(0));
    expect(runs()[0]).toContain("location_id=A");
  });
  it("R2b the linked report runs with no filters of the person's own, shows its branch in the location control, and Clear brings theirs back", async () => {
    const u = userEvent.setup();
    pref = { report: "a_report", locId: "B", filters: { movement: "all", hideZero: true, status: "", typeId: "" } }; localStorage.setItem("ros_loc", "A");
    at("/reports?report=provided_services&from=2027-01-01&to=2027-01-21&basis=earned", <ReportsHub />);
    await waitFor(() => expect(runs().length).toBeGreaterThan(0));
    const own = new URLSearchParams(runs()[0].split("?")[1]);
    expect([...own.keys()].sort()).toEqual(["basis", "date_from", "date_to", "location_id"]);
    await waitFor(() => expect((screen.getByDisplayValue("Branch A") as HTMLSelectElement).value).toBe("A"));
    await u.click(await screen.findByRole("button", { name: /Clear the filter/ }));
    await waitFor(() => expect(runs().at(-1)).toContain("/run/a_report"));
    expect(runs().at(-1)).toContain("location_id=B");
    expect((screen.getByDisplayValue("Branch B") as HTMLSelectElement).value).toBe("B");
  });
  it("R3b running the linked report again yourself (new dates) ends the link and its basis together", async () => {
    const u = userEvent.setup(); pref = { report: "a_report", locId: "", filters: {} };
    at("/reports?report=provided_services&from=2027-01-01&to=2027-01-21&basis=earned", <ReportsHub />);
    await screen.findByRole("button", { name: /Clear the filter/ });
    await u.click(screen.getByRole("button", { name: /^(Run|Apply|Update)/ }));
    await waitFor(() => expect(runs().filter((r) => r.includes("date_from=2027-01-01")).length).toBeGreaterThan(1));
    expect(runs().at(-1)).not.toContain("basis=");
    expect(screen.queryByRole("button", { name: /Clear the filter/ })).toBeNull();
  });
  it("R3 clearing the link gives the person's own report without the link's basis", async () => {
    const u = userEvent.setup(); pref = { report: "provided_services", locId: "", filters: {} };
    at("/reports?report=provided_services&from=2027-01-01&to=2027-01-21&basis=earned", <ReportsHub />);
    await u.click(await screen.findByRole("button", { name: /Clear the filter/ }));
    await waitFor(() => expect(runs().length).toBeGreaterThan(1));
    expect(runs().at(-1)).not.toContain("basis=earned");
  });
  it("I1 nothing low: doesn't say the shop has no stock", async () => {
    at("/inventory?avail=low", <InventoryHub />);
    await screen.findByRole("button", { name: /Running out/, pressed: true });
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.queryByText("No stock yet")).toBeNull();
  });
  it("I1b nothing low: it says so in its own words, and the tab still counts all the stock", async () => {
    const u = userEvent.setup();
    at("/inventory?avail=low", <InventoryHub />);
    expect(await screen.findByText("Nothing is low on stock")).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Show all stock" }));
    expect(await screen.findByText("Cable")).toBeTruthy();
  });
  it("I2 stock menu while the low filter is on: a transfer can pick every product", async () => {
    const u = userEvent.setup(); low = [all[0]];
    at("/inventory?avail=low", <InventoryHub />);
    await screen.findByText("Display");
    await u.click(screen.getByRole("button", { name: "Actions" }));
    await u.click(screen.getByRole("button", { name: /Write off damaged stock/ }));
    expect(await within(await screen.findByRole("dialog")).findByRole("option", { name: /Cable/ })).toBeInTheDocument();
  });
  it("I3 a slow low-stock answer after Clear doesn't leave only low items", async () => {
    const u = userEvent.setup(); low = [all[0]];
    const real = globalThis.fetch as any; let go!: () => void; const gate = new Promise<void>((r) => { go = r; });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { if (url.includes("low_stock")) await gate; return real(url); }));
    at("/inventory?avail=low", <InventoryHub />);
    await u.click(await screen.findByRole("button", { name: /Running out/, pressed: true }));
    await screen.findByText("Cable"); go(); await new Promise((r) => setTimeout(r, 200));
    expect(screen.queryByText("Cable")).not.toBeNull();
  });
  it("W1 a quick number clicked while a quick link is on takes effect", async () => {
    const u = userEvent.setup();
    at("/orders?quick=quotes", <WorkOrdersHub />);
    await screen.findAllByText("WO-00001");
    await u.click(screen.getByRole("button", { name: /^Late/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Late/ }).getAttribute("aria-pressed")).toBe("true"));
    await new Promise((r) => setTimeout(r, 200));
    expect(lists().at(-1)).toContain("quick=late");
  });
  it("W2 applying a saved view ends the link's filter", async () => {
    const u = userEvent.setup(); saved = [{ id: "v1", name: "My view", params: { filter: "new" }, mine: true }];
    at("/orders?closed_from=2027-01-01&closed_to=2027-01-21", <WorkOrdersHub />);
    await screen.findAllByText("WO-00001");
    await u.click(screen.getByRole("button", { name: "Saved views" }));
    await u.click(await screen.findByRole("button", { name: "My view" }));
    await new Promise((r) => setTimeout(r, 200));
    expect(lists().at(-1)).not.toContain("closed_from");
  });
  it("W1b the link's other filters stay when a quick number replaces its quick", async () => {
    const u = userEvent.setup();
    at("/orders?quick=quotes&closed_from=2027-01-01&closed_to=2027-01-21", <WorkOrdersHub />);
    await screen.findAllByText("WO-00001");
    await u.click(screen.getByRole("button", { name: /^Late/ }));
    await waitFor(() => expect(lists().at(-1)).toContain("quick=late"));
    expect(lists().at(-1)).toContain("closed_from=2027-01-01");
  });
  it("W3 a view saved while a link filters the list holds that filter, and brings it back when applied", async () => {
    const u = userEvent.setup();
    let posted: any = null; const real = globalThis.fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { if (init?.method === "POST" && url.includes("/filters/saved")) { posted = JSON.parse(String(init.body)); saved = [{ id: "v9", name: posted.name, params: posted.params, mine: true }]; return reply({ id: "v9" }); } return real(url, init); }));
    at("/orders?closed_from=2027-01-01&closed_to=2027-01-21", <WorkOrdersHub />);
    await screen.findAllByText("WO-00001");
    await u.click(screen.getByRole("button", { name: "Saved views" }));
    await u.click(await screen.findByRole("button", { name: /Save current view/ }));
    await u.type(within(await screen.findByRole("dialog", { name: "Name this view:" })).getByRole("textbox"), "Finished in Jan");
    await u.keyboard("{Enter}");
    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted.params.link).toEqual({ closed_from: "2027-01-01", closed_to: "2027-01-21" });
    await u.click(await screen.findByRole("button", { name: /Clear the filter/ }));
    await waitFor(() => expect(lists().at(-1)).not.toContain("closed_from"));
    if (!screen.queryByRole("button", { name: "Finished in Jan" })) await u.click(screen.getByRole("button", { name: "Saved views" }));
    await u.click(await screen.findByRole("button", { name: "Finished in Jan" }));
    await waitFor(() => expect(lists().at(-1)).toContain("closed_from=2027-01-01"));
    expect(await screen.findByRole("button", { name: /Clear the filter/ })).toBeTruthy();
  });
});
