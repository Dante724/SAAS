// Track inventory off: the product has no quantity anywhere, never a zero or a red "Out of stock".
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: null, loading: false, can: () => true, fmt: (n: number) => `$${n}`, refresh: async () => {} }), hasFeature: () => true,
}));
import CatalogPicker from "../../components/CatalogPicker";
import { Part } from "../../go/screens/PartAsset";
import { partWords } from "../orders/work/partState";
import { stockChip } from "../sales/SalesPOS";
import InventoryDrawer from "./InventoryDrawer";
import InventoryHub from "./InventoryHub";

const GLUE = { id: "g1", name: "Glue", sku: "GLUE", uom: "pcs", cost_price: 4, unit_cost: 4, sell_price: 10, min_stock: 5, qty_available: 0, low_stock: false, track_inventory: false };
const CASE = { ...GLUE, id: "c1", name: "Case", sku: "CASE", min_stock: 0, track_inventory: true };
const REFUSAL = "Track inventory can't be turned off for “Case”: 2 still in stock. Sell or write them off first.";
let puts: any[] = [];
let refuse = false;
let served: any = GLUE;
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  puts = []; refuse = false; served = GLUE;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT") { puts.push(JSON.parse(String(init.body))); return refuse ? reply({ detail: REFUSAL }, 409) : reply({ ok: true }); }
    if (/\/catalog\/products\/\w+$/.test(url)) return reply({ product: served });
    if (url.includes("/catalog/search")) return reply({ items: [{ kind: "product", ref_id: "g1", name: "Glue", price: 10, available: null, track_inventory: false }] });
    if (url.includes("/catalog/products")) {         // the server's own filter: a product without a quantity is always there to use
      const items = url.includes("avail=in") ? [GLUE] : url.includes("avail=out") ? [CASE] : url.includes("low_stock") ? [] : [GLUE, CASE];
      return reply({ items, total: items.length, matches: 2 });
    }
    if (url.includes("/forms/layout")) return reply({}, 500);
    if (url.includes("/staff/locations")) return reply({ items: [{ id: "L1", name: "Main" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("product card", () => {
  it("hides serials, expiry, min stock and the stock tabs", async () => {
    render(<InventoryDrawer kind="product" id="g1" initial={GLUE} onClose={() => {}} />);
    expect(await screen.findByText("Not tracked")).toBeInTheDocument();
    for (const l of ["Serial-number tracking", "Expiration tracking"]) expect(screen.queryByRole("switch", { name: l })).toBeNull();
    expect(screen.queryByLabelText("Min stock")).toBeNull();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Details", "Movements", "Purchasing"]);
  });

  it("switching off sends it, and says why when the shop can't yet", async () => {
    served = { ...CASE, qty_available: 2, expiry_tracking: true }; refuse = true;
    const u = userEvent.setup();
    render(<InventoryDrawer kind="product" id="c1" initial={served} onClose={() => {}} />);
    expect(await screen.findByLabelText("Min stock")).toBeInTheDocument();
    await u.click(await screen.findByRole("switch", { name: "Track inventory" }));
    expect(screen.queryByLabelText("Min stock")).toBeNull();
    expect(screen.getByRole("tab", { name: "Stock" })).toBeInTheDocument();      // not saved yet: its stock is still there to clear
    await u.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText(/2 still in stock. Sell or write them off first/)).toBeInTheDocument();
    expect(puts[0]).toMatchObject({ track_inventory: false, expiry_tracking: false });
  });
});

it("the product list says Not tracked and leaves it out of a quantity change", async () => {
  const u = userEvent.setup();
  render(<MemoryRouter><InventoryHub /></MemoryRouter>);
  const rowOf = async (name: string) => (await screen.findByText(name)).closest("tr")!;
  expect(within(await rowOf("Glue")).getByText("Not tracked")).toBeInTheDocument();
  expect(within(await rowOf("Glue")).queryByText("Out of stock")).toBeNull();
  expect(screen.getByText(/^Showing/)).toHaveTextContent("Showing 1–1 of 1 product");
  const show = (v: string) => u.selectOptions(screen.getByLabelText("Availability"), v);
  for (const v of ["low", "out"]) { await show(v); await waitFor(() => expect(screen.queryByText("Glue")).toBeNull()); }
  await show("all");
  expect(within(await rowOf("Case")).getByText("Out of stock")).toBeInTheDocument();
  for (const n of ["Glue", "Case"]) await u.click(within(await rowOf(n)).getByRole("checkbox"));
  await u.click(screen.getAllByRole("button", { name: /Adjust qty/ })[0]);
  expect(await screen.findByText("1 selected product isn't tracked in stock, so it was left out.")).toBeInTheDocument();
  expect(await screen.findByLabelText("New quantity for Case")).toBeInTheDocument();
  expect(screen.queryByLabelText("New quantity for Glue")).toBeNull();
});

it("a picker, the till and a job line show no quantity", async () => {
  const u = userEvent.setup();
  render(<CatalogPicker type="product" onPick={() => {}} />);
  await u.type(screen.getByRole("combobox"), "glue");
  expect(await screen.findByText("Not tracked")).toBeInTheDocument();
  expect(stockChip(0, true, false)).toEqual({ label: "Not tracked", warn: false });
  expect(partWords({ missing: 0, untracked: true }, 3, false)).toEqual({ tone: "plain", text: "Not tracked in stock" });
});

it("the phone app's part screen shows no quantity", async () => {
  render(<MemoryRouter initialEntries={["/p/g1"]}><Routes><Route path="/p/:id" element={<Part />} /></Routes></MemoryRouter>);
  expect(await screen.findByText("Not tracked in stock")).toBeInTheDocument();
  expect(screen.queryByText("In stock")).toBeNull();
  expect(screen.queryByText("Reorder at")).toBeNull();
});
