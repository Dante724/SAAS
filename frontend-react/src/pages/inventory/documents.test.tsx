// Purchase orders, write-offs, returns and stock takes on screen: what is typed stays, and the page says what really happened.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: { location_id: "L1" }, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
vi.mock("../../lib/dialog", async (orig) => ({ ...(await orig<any>()), confirmDialog: async () => true }));

import NewPODrawer from "./NewPODrawer";
import PODrawer from "./PODrawer";
import DocDrawer from "./DocDrawer";
import SupplierReturnModal from "./SupplierReturnModal";
import StocktakeDrawer from "./StocktakeDrawer";
import History from "./history";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const P = { id: "p1", name: "Screen", sku: "S", cost_price: 40, qty_available: 3 };
const PO = { id: "po1", po_number: "PO-1", status: "ordered", editable: true, location_id: "L1", supplier: "Acme", subtotal: 20, total: 30, charges: [{ label: "Shipping", amount: 10 }], charges_to_cost: true, alloc_basis: "value",
  lines: [{ id: "l1", part_id: "p1", part: "Screen", qty_ordered: 2, qty_received: 0, unit_cost: 10 }] };
type Call = { method: string; path: string; body: any };
let calls: Call[] = [], sendAnswer: any, doc: any;
const sent = (method: string, path: string) => calls.find((c) => c.method === method && c.path === path)?.body;
beforeEach(() => {
  calls = []; perms.deny = new Set(); localStorage.clear();
  sendAnswer = { status: "failed", message: "The supplier has no email address." };
  doc = { id: "w1", number: "WO-7", status: "posted", reason: "Broken", note: "", location_name: "Main Shop", total_cost: 20, lines: [{ id: "x1", part_id: "p1", part_name: "Screen", qty: 2, unit_cost: 10 }] };
  vi.stubGlobal("fetch", vi.fn(async (u: string, init?: RequestInit) => {
    const url = new URL(String(u), "http://x"), path = url.pathname.replace("/api", ""), method = init?.method || "GET";
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path === "/staff/locations") return reply({ items: [{ id: "L1", name: "Main Shop" }, { id: "L2", name: "Andheri" }] });
    if (path === "/suppliers") return reply({ items: [{ id: "s1", name: "Acme" }] });
    if (path === "/catalog/products") return reply({ items: [P] });
    if (path === "/settings/warehouses") return reply({ items: [{ id: "w-1", name: "Main stock", location_id: "L1", is_default: true }, { id: "w-2", name: "Main stock", location_id: "L2", is_default: true }, { id: "w-3", name: "Main stock", location_id: "L9" }] });
    if (path === "/inventory/po/po1/send") return reply(sendAnswer);
    if (path === "/inventory/po/po1" && method === "GET") return reply(PO);
    if (path === "/stock-docs/write-offs/w1" && method === "GET") return reply(doc);
    if (path === "/stocktake/st1/lines") return reply({ id: "st1", status: "draft", blind: false, by_bin: false, items: [{ id: "c1", part_id: "p1", part_name: "Screen", system_qty: 3, counted_qty: 1, variance: -2 }], summary: {} });
    if (path === "/transfers") return reply({ detail: "no" }, 500);
    return reply({ items: [], id: "new", ok: true });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("purchase orders", () => {
  it("keeps a cost typed before the product is chosen", async () => {
    render(<MemoryRouter><NewPODrawer products={[]} onClose={() => {}} onCreated={() => {}} {...({} as any)} /></MemoryRouter>);
    const product = (await screen.findByRole("option", { name: /Screen/ })).closest("select")!;
    const cost = screen.getByLabelText(/cost/i);
    fireEvent.change(cost, { target: { value: "55" } });
    fireEvent.change(product, { target: { value: "p1" } });
    expect(screen.getByLabelText(/cost/i)).toHaveValue(55);
  });
  const open = async () => { render(<MemoryRouter><PODrawer poId="po1" onClose={() => {}} onChanged={() => {}} {...({} as any)} /></MemoryRouter>); await screen.findByText("Screen"); };
  const send = async () => {
    await userEvent.click(screen.getByRole("button", { name: /Send to supplier/ }));
    await userEvent.click(await screen.findByRole("button", { name: /email/i }));
  };
  it("says an email didn't go out, and lets it be sent again", async () => {
    await open(); await send();
    expect(await screen.findByRole("alert")).toHaveTextContent("The supplier has no email address.");
    expect(screen.queryByText(/^Sent/)).toBeNull();
    sendAnswer = { status: "sent", to: "a@b.example" };
    await send();
    expect(await screen.findByText(/Sent to the supplier/)).toBeInTheDocument();
  });
  it("shows no charges to a role without prices, and leaves them as they are", async () => {
    perms.deny.add("can_view_purchase_price");
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Edit PO" }));
    expect(screen.queryByDisplayValue("Shipping")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(sent("PATCH", "/inventory/po/po1")).toBeTruthy());
    const body = sent("PATCH", "/inventory/po/po1");
    expect(body).not.toHaveProperty("charges");
    expect(body.lines[0]).not.toHaveProperty("unit_cost");
  });
});

describe("receiving", () => {
  it("offers Receive all only while less than everything is typed", async () => {
    render(<MemoryRouter><PODrawer poId="po1" onClose={() => {}} onChanged={() => {}} {...({} as any)} /></MemoryRouter>);
    const qty = await screen.findByLabelText("Receive now: Screen");
    expect(await screen.findByRole("button", { name: "Receive 2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Receive all" })).toBeNull();
    fireEvent.change(qty, { target: { value: "1" } });
    expect(screen.getByRole("button", { name: "Receive 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Receive all" })).toBeInTheDocument();
  });
});

describe("write-offs and returns", () => {
  it("corrects a write-off's quantity and reason", async () => {
    render(<DocDrawer kind="write-off" id="w1" onClose={() => {}} onChanged={() => {}} />);
    fireEvent.change(await screen.findByLabelText("Quantity of Screen"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Lost" } });
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(sent("PATCH", "/stock-docs/write-offs/w1/lines/x1")).toEqual({ qty: 1 }));
    expect(sent("PATCH", "/stock-docs/write-offs/w1")).toMatchObject({ reason: "Lost" });
  });
  it("undoes a write-off", async () => {
    const done = vi.fn();
    render(<DocDrawer kind="write-off" id="w1" onClose={() => {}} onChanged={done} />);
    await userEvent.click(await screen.findByRole("button", { name: "Undo write-off" }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/stock-docs/write-offs/w1")).toBe(true);
  });
  it("names the location of each warehouse, and leaves out one the person can't reach", async () => {
    render(<SupplierReturnModal products={[P as any]} preselected={[]} onClose={() => {}} onDone={() => {}} />);
    const from = within(await screen.findByLabelText("From"));
    await waitFor(() => expect(from.getAllByRole("option").map((o) => o.textContent)).toEqual(["Main Shop", "Andheri"]));
  });
  it("offers a cash refund only to a role that may record income", async () => {
    perms.deny.add("can_create_incomes");
    render(<SupplierReturnModal products={[P as any]} preselected={[]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("From");
    expect(screen.queryByRole("radio", { name: /refunds us now/ })).toBeNull();
  });
});

it("an emptied count is saved as not counted, never as zero", async () => {
  render(<StocktakeDrawer id="st1" onClose={() => {}} onDone={() => {}} />);
  const box = await screen.findByLabelText("Counted Screen");
  fireEvent.change(box, { target: { value: "" } });
  expect(sent("PATCH", "/stocktake/st1/lines/c1")).toBeUndefined();
  fireEvent.blur(box);
  await waitFor(() => expect(sent("PATCH", "/stocktake/st1/lines/c1")).toEqual({ counted_qty: null }));
});

it("a list that didn't load says so and can be tried again", async () => {
  render(<History tab="transfers" refresh={0} bins={false} costs onOpen={() => undefined} {...({} as any)} />);
  expect(await screen.findByRole("button", { name: /Try again/ })).toBeInTheDocument();
});
