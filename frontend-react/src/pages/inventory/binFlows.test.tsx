// The bin picker in every flow where stock leaves or comes back: what each screen shows and sends,
// and that nothing about bins shows when the shop's bin setting is off.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ me: { id: "me", location_id: "L1" }, can: () => true }), hasFeature: () => true }));
vi.mock("../memberships/WOPlan", () => ({ PlanBanner: () => null, CheckoutOffer: () => null }));
vi.mock("../../components/sense/Sense", () => ({ DeferredWork: () => null, MarginNote: () => null, ReadyWhy: () => null, ServiceDue: () => null, TogetherChips: () => null }));
vi.mock("../orders/RecommendationsPanel", () => ({ default: () => null }));
vi.mock("../../components/CatalogPicker", () => ({
  default: ({ onPick }: any) => <button onClick={() => onPick({ kind: "product", ref_id: "p1", name: "Screen", price: 40 })}>pick Screen</button>,
}));
vi.mock("../../lib/scanner", async (orig) => ({ ...(await orig<any>()), scanBeep: vi.fn() }));

import SalesPOS, { ReturnSheet } from "../sales/SalesPOS";
import ServicesTab from "../orders/work/ServicesTab";
import InventoryHub from "./InventoryHub";
import InventoryDrawer from "./InventoryDrawer";
import SupplierReturnModal from "./SupplierReturnModal";
import TransferDrawer from "./TransferDrawer";
import PODrawer from "./PODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const row = (bin_id: string | null, bin: string | null, available: number) => ({ location: "Main", location_id: "L1", bin_id, bin, available, reserved: 0, value: 0 });
const TWO = [row("s1", "Shelf 1", 5), row("s2", "Shelf 2", 2)];
const P1 = { id: "p1", name: "Screen", sku: "SCR", barcode: "111222333444", sell_price: 50, cost_price: 20, qty_available: 7, uom: "pcs", bins: TWO };
let on = true;
let now = TWO;            // what the bins hold when the till looks again
let units: any[] = [];    // recorded serials
let into: string | null = null;   // the bin planned for the transfer line
let bounceAs = 409;
let bounce = "";          // this path refuses once: s1 was emptied meanwhile
let draft = false, loose = false;
let refuse = false;       // the next sale finds its bin short
let stock: any = { items: TWO };
let writes: { method: string; path: string; body: any }[] = [];
const sent = (path: string) => writes.find((w) => w.path === path)?.body;

beforeEach(() => {
  on = true; now = TWO; refuse = false; bounceAs = 409; bounce = ""; draft = false; loose = false; into = null; units = [{ id: "u1", serial_number: "IMEI-1", status: "in_stock", bin: "Shelf 2", bin_id: "s2", location_id: "L1" }]; stock = { items: TWO, total_available: 7 }; writes = []; localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"); const p = u.pathname.replace("/api", ""); const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (method !== "GET" && p !== "/sales/quote") writes.push({ method, path: p, body });
    if (method !== "GET" && bounce === p) { bounce = ""; stock = { items: [row("s1", "Shelf 1", 0), row("s2", "Shelf 2", 6)] }; return reply({ detail: "Only 0 of “Screen” in bin Shelf 1, not 1." }, bounceAs); }
    if (p === "/transfers/t1" && draft) return reply({ id: "t1", status: "draft", from_location: "Main", from_location_id: "L1", to_location: "Annex", to_location_id: "L2",
      lines: [{ id: "tl", part_id: "p1", part_name: "Screen", qty: 2, serials: [], bins: [{ bin_id: "s1", bin: "Shelf 1", qty: 2 }], to_bin_id: null }] });
    if (p === "/staff/inventory-settings") return reply({ enable_bins: on });
    if (p === "/staff/locations") return reply({ items: [{ id: "L1", name: "Main" }, { id: "L2", name: "Annex" }] });
    if (p === "/settings/warehouses") return reply({ items: [{ id: "W1", name: "Main", location_id: "L1", is_default: true }] });
    if (p === "/suppliers") return reply({ items: [{ id: "sup", name: "Parts Co" }] });
    if (p === "/bins") {
      const all = [{ id: "s1", name: "Shelf 1", location_id: "L1", is_default: true }, { id: "s2", name: "Shelf 2", location_id: "L1" }, { id: "n1", name: "N1", location_id: "L2", is_default: true }, { id: "n2", name: "N2", location_id: "L2" }];
      const loc = u.searchParams.get("location_id");
      return reply({ items: all.filter((b) => !loc || b.location_id === loc) });
    }
    if (p === "/inventory/parts/p1/stock") return reply(stock);
    if (p === "/serials") return reply({ items: units });
    if (p === "/catalog/products/p1") return reply({ product: P1 });
    if (p === "/catalog/products") return reply({ items: [{ ...P1, bins: on ? now : [] }] });
    if (p === "/sales/items") return reply({ items: [{ ...P1, kind: "product", bins: on ? now : [] }], total: 1 });
    if (p.startsWith("/sales/sent/")) return reply({ state: "none" });
    if (p === "/sales/till") return reply({ location: { id: "L1", name: "Main" }, branches: [{ id: "L1", name: "Main" }], accounts: [{ id: "till", name: "Till", payment_option: "cash" }], account_id: "till", take_payments: true, services: true, today: null });
    if (p === "/sales/lookup") return reply({ items: [{ ...P1, bins: TWO }] });
    if (p === "/sales/quote") { const t = body.lines.reduce((s: number, l: any) => s + l.qty * l.unit_price, 0); return reply({ subtotal: t, discount: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: t, due: t, gift_card: 0, cash_tendered: null, change_due: null, problems: {} }); }
    if (p === "/sales" && refuse) { refuse = false; now = [row("s1", "Shelf 1", 0), row("s2", "Shelf 2", 2)]; return reply({ detail: "Only 0 of “Screen” in bin Shelf 1, not 1." }, 409); }
    if (p === "/sales" && method === "POST") return reply({ id: "s", sale_number: "S-1", total: 50, due: 50, paid: true }, 201);
    if (p === "/cash/accounts") return reply({ items: [{ id: "till", name: "Till", payment_option: "cash" }] });
    if (p === "/inventory/parts/p1/movements") return reply([{ type: "transfer", qty: -1, ref_type: "bin_transfer", ref_id: "s2abcdefgh", location: "Main" }]);
    if (p === "/sales/s9") return reply({ id: "s9", sale_number: "S-9", total: 50, gift_card: 0, account_id: "till", location_id: "L1",
      lines: [{ id: "l1", kind: "product", description: "Screen", qty: 1, total: 50, returnable: 1, sold_from: ["Shelf 2"], sold_loose: loose }] });
    if (p === "/sales/s9/returns") return reply({ refunded: 50, gift_card: 0 }, 201);
    if (p === "/transfers/t1") return reply({ id: "t1", status: "in_transit", from_location: "Main", to_location: "Annex", to_location_id: "L2",
      lines: [{ id: "tl", part_id: "p1", part_name: "Screen", qty: 2, serials: [], bins: [{ bin_id: "s2", bin: "Shelf 2", qty: 2 }], to_bin_id: into }] });
    if (p === "/inventory/po/po1") return reply({ id: "po1", po_number: "PO-1", status: "ordered", location_id: "L1", subtotal: 20, total: 20,
      lines: [{ id: "pl", part_id: "p1", part: "Screen", qty_ordered: 2, qty_received: 0, unit_cost: 10 }] });
    // The real preview tells each row whether the product has a last/avg cost to fall back on, so a
    // blank-cost row needn't block the post (B-01). Without it every blank row would read as "needs a
    // cost" and the "Post stock" button would stay greyed.
    if (p === "/inventory/postings/preview") return reply({ rows: body.rows.map((r: any, index: number) => {
      // Code "AMB" = a similar ("unsure") name with two candidates the user must choose between.
      if ((r.code || r.name) === "AMB") return { ...r, index, match_status: "unsure", part_id: null, part_name: "AMB", sku: null,
        candidates: [{ id: "pa", name: "Screen A", sku: "SCA", has_last_cost: true, last_cost: 10 }, { id: "pb", name: "Screen B", sku: "SCB", has_last_cost: true, last_cost: 20 }] };
      return { ...r, index, match_status: "matched", part_id: "p1", part_name: r.name || "Screen", sku: "SCR", candidates: [], has_last_cost: true, last_cost: 10 };
    }) });
    if (method === "POST") return reply({ ok: true, line_id: "x", status: "received" });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const set = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("till", () => {
  const till = () => render(<MemoryRouter><SalesPOS /></MemoryRouter>);
  it("prefills the bin, lets the seller change it, and sells from exactly that one", async () => {
    till();
    await userEvent.click(await screen.findByRole("button", { name: /Screen/ }));
    expect(await screen.findByText("Shelf 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    set("Screen from Shelf 1", ""); set("Screen from Shelf 2", "1");
    await waitFor(() => expect(screen.getByRole("button", { name: /^Charge/ })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: /^Charge/ }));
    await waitFor(() => expect(sent("/sales")).toBeTruthy());
    expect(sent("/sales").lines[0]).toMatchObject({ qty: 1, bins: [{ bin_id: "s2", qty: 1 }] });
  });
  it("a scan adds the item with its bin and asks nothing", async () => {
    till();
    const box = await screen.findByPlaceholderText(/scan/i);
    await userEvent.type(box, "111222333444{Enter}");
    expect(await screen.findByText("Shelf 1")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton", { name: /Screen from/ })).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("a bin the till filled in is marked so, and doesn't stop the sale", async () => {
    till();
    await userEvent.click(await screen.findByRole("button", { name: /Screen/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Charge/ })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: /^Charge/ }));
    await waitFor(() => expect(sent("/sales")?.lines[0].bins).toEqual([{ bin_id: "s1", qty: 1, auto: true }]));
  });
  it("the chosen bin emptied meanwhile: another one is offered on the same screen", async () => {
    refuse = true; till();
    await userEvent.click(await screen.findByRole("button", { name: /Screen/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Change" }));
    set("Screen from Shelf 1", "2"); set("Screen from Shelf 1", "1");
    await waitFor(() => expect(screen.getByRole("button", { name: /^Charge/ })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: /^Charge/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The bin you chose is empty now.");
    await userEvent.click(await screen.findByRole("button", { name: "Take 1 from Shelf 2" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Charge/ })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: /^Charge/ }));
    await waitFor(() => expect(writes.filter((w) => w.path === "/sales")).toHaveLength(2));
    expect(writes.filter((w) => w.path === "/sales")[1].body.lines[0].bins).toEqual([{ bin_id: "s2", qty: 1 }]);
  });
  it("setting off: no bin on the line, none sent", async () => {
    on = false; till();
    await userEvent.click(await screen.findByRole("button", { name: /Screen/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Charge/ })).toBeEnabled());
    expect(screen.queryByText("Shelf 1")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /^Charge/ }));
    await waitFor(() => expect(sent("/sales")).toBeTruthy());
    expect(sent("/sales").lines[0].bins).toBeUndefined();
  });
  it("customer return: says where the unit sold from outside a bin goes", async () => {
    loose = true;
    render(<ReturnSheet saleId="s9" accounts={[{ id: "till", name: "Till", payment_option: "cash" } as any]} onClose={() => {}} onDone={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: /Return one more/ }));
    expect(await screen.findByText("What wasn't sold from a bin goes in Shelf 1.")).toBeInTheDocument();
  });
  it("customer return: goes back where it was sold from unless another bin is chosen", async () => {
    render(<ReturnSheet saleId="s9" accounts={[{ id: "till", name: "Till" }]} onClose={() => {}} onDone={() => {}} {...({} as any)} />);
    await userEvent.click(await screen.findByRole("button", { name: "Return one more Screen" }));
    const sel = await screen.findByLabelText("Put Screen back in");
    expect(within(sel).getAllByRole("option")[0]).toHaveTextContent("Shelf 2 (sold from here)");
    fireEvent.change(sel, { target: { value: "s1" } });
    await userEvent.click(screen.getByRole("button", { name: /^(Refund|Return)(?! one)/ }));
    await waitFor(() => expect(sent("/sales/s9/returns")).toBeTruthy());
    expect(sent("/sales/s9/returns").lines).toEqual([expect.objectContaining({ line_id: "l1", qty: 1, bin_id: "s1" })]);
  });
});

describe("job parts", () => {
  const job = async (lines: any[] = []) => {
    render(<ServicesTab orderId="o1" locationId="L1" lines={lines} total={0} onFlash={() => {}} />);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/staff/inventory-settings"), expect.anything()));
    await new Promise((r) => setTimeout(r, 0));
  };
  const add = () => userEvent.click(screen.getByRole("button", { name: "pick Screen" }));
  it("one bin: added at once, naming the bin", async () => {
    stock = { items: [TWO[0]] };
    await job(); await add();
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 1, bins: [{ bin_id: "s1", qty: 1 }] }));
  });
  it("several bins: asks, and takes what is typed", async () => {
    await job(); await add();
    await screen.findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 2", "2");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 3, bins: [{ bin_id: "s1", qty: 1 }, { bin_id: "s2", qty: 2 }] }));
  });
  it("serialized: asks for the unit and shows its bin", async () => {
    stock = { items: [TWO[1]], serialized: true };
    await job(); await add();
    await userEvent.type(await screen.findByLabelText("IMEI or serial for Screen"), "IMEI-1{Enter}");
    expect(await screen.findByText("from Shelf 2")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 1, serial_number: "IMEI-1" }));
  });
  it("the chosen bin emptied meanwhile: the job shows what is there now and offers it", async () => {
    await job(); await add();
    await screen.findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 1", "2"); bounce = "/orders/o1/lines";
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await userEvent.click(await screen.findByRole("button", { name: "Take 2 from Shelf 2" }));
    writes = [];
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }));
  });
  it("less than one in stock: the line is still for 1", async () => {
    stock = { items: [row("s1", "Shelf 1", 0.5)] };
    await job(); await add();
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 1 }));
    expect(sent("/orders/o1/lines").bins).toBeUndefined();
  });
  it("serialized with no serial recorded here: added like any product", async () => {
    stock = { items: [TWO[0]], serialized: true };
    units = [{ id: "u9", serial_number: "FAR-1", status: "in_stock", location_id: "L2" }];
    await job(); await add();
    await waitFor(() => expect(sent("/orders/o1/lines")).toMatchObject({ qty: 1, bins: [{ bin_id: "s1", qty: 1 }] }));
  });
  it("serialized: offers only this location's units", async () => {
    stock = { items: [row("s1", "Shelf 1", 1)], serialized: true };
    units = [...units, { id: "u9", serial_number: "FAR-1", status: "in_stock", location_id: "L2" }];
    await job(); await add();
    await screen.findByLabelText("IMEI or serial for Screen");
    await waitFor(() => expect(document.querySelector('option[value="IMEI-1"]')).toBeTruthy());
    expect(document.querySelector('option[value="FAR-1"]')).toBeNull();
  });
  it("the added line shows its bin", async () => {
    await job([{ id: "l1", kind: "product", description: "Screen", qty: 1, unit_price: 40, bins: ["Shelf 1"] }]);
    expect(await screen.findByText(/From Shelf 1/)).toBeInTheDocument();
  });
  it("setting off: added without a question", async () => {
    on = false; await job(); await add();
    await waitFor(() => expect(sent("/orders/o1/lines")).toBeTruthy());
    expect(sent("/orders/o1/lines").bins).toBeUndefined();
  });
});

describe("stock documents", () => {
  it("supplier return names the bins, and a short bin stops it", async () => {
    render(<SupplierReturnModal products={[P1 as any]} preselected={["p1"]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("Screen from Shelf 2");
    set("Supplier", "sup"); set("Screen from Shelf 1", ""); set("Screen from Shelf 2", "3");
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    expect(screen.getAllByRole("alert").map((a) => a.textContent)).toContain("Screen: Only 2 in Shelf 2, not 3.");
    expect(sent("/stock-docs/returns")).toBeUndefined();
    set("Screen from Shelf 2", "2");
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(sent("/stock-docs/returns")?.lines).toEqual([{ part_id: "p1", qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }]));
  });
  it("supplier return refused: looks again and offers the bin that has it", async () => {
    render(<SupplierReturnModal products={[P1 as any]} preselected={["p1"]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("Screen from Shelf 2");
    set("Supplier", "sup"); set("Screen from Shelf 1", "2"); bounce = "/stock-docs/returns";
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    await userEvent.click(await screen.findByRole("button", { name: "Take 2 from Shelf 2" }));
    writes = [];
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(sent("/stock-docs/returns")?.lines).toEqual([{ part_id: "p1", qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }]));
  });
  it.each([["empty", 409], ["deleted", 404]])("a transfer draft whose bin is %s now: pick another on the same screen and send", async (_why, status) => {
    draft = true; bounceAs = status as number; bounce = "/transfers/t1/status";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    expect(await screen.findByText("From Shelf 1")).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/staff/inventory-settings"), expect.anything()));
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("The bin you chose is empty now.")).toBeInTheDocument();
    writes = [];
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(writes).toEqual([]);      // still short: nothing is sent
    await userEvent.click(screen.getByRole("button", { name: "Take 2 from Shelf 2" }));
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(writes.map((w) => w.body)).toEqual([
      { status: "ready", lines: [{ line_id: "tl", bins: [{ bin_id: "s2", qty: 2 }] }] }, { status: "in_transit" }]));
  });
  it("clearing and retyping the quantity keeps the chosen bin", async () => {
    render(<SupplierReturnModal products={[P1 as any]} preselected={["p1"]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("Screen from Shelf 2");
    set("Supplier", "sup"); set("Screen from Shelf 2", "1"); set("Screen from Shelf 1", "");
    set("Quantity 1", ""); set("Quantity 1", "2");
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(sent("/stock-docs/returns")?.lines).toEqual([{ part_id: "p1", qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }]));
  });
  it("removing an earlier line leaves the bins of the next one alone", async () => {
    render(<SupplierReturnModal products={[P1 as any, { ...P1, id: "p2", name: "Cable" } as any]} preselected={["p2", "p1"]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("Screen from Shelf 2");
    set("Supplier", "sup"); set("Screen from Shelf 2", "1"); set("Screen from Shelf 1", "");
    await userEvent.click(screen.getAllByRole("button", { name: "Remove line" })[0]);
    await userEvent.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(sent("/stock-docs/returns")?.lines).toEqual([{ part_id: "p1", qty: 1, bins: [{ bin_id: "s2", qty: 1 }] }]));
  });
  it("offers only the bins of the warehouse it leaves", async () => {
    stock = { items: [{ ...TWO[0], bin_warehouse_id: "W1" }, { ...row("s3", "Shelf 3", 4), bin_warehouse_id: "W1" }, { ...TWO[1], bin_warehouse_id: "W2" }] };
    render(<SupplierReturnModal products={[P1 as any]} preselected={["p1"]} onClose={() => {}} onDone={() => {}} />);
    await screen.findByLabelText("Screen from Shelf 3");
    expect(screen.queryByLabelText("Screen from Shelf 2")).toBeNull();
  });
  it("receiving a transfer: a planned bin can go back to the default one", async () => {
    into = "n2";
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    const bin = await screen.findByLabelText("Bin for Screen");
    expect(bin).toHaveValue("n2");
    fireEvent.change(bin, { target: { value: "" } });
    await userEvent.click(screen.getByRole("button", { name: "Receive" }));
    await waitFor(() => expect(sent("/transfers/t1/receive").lines).toEqual([{ line_id: "tl", qty_received: 2, to_bin_id: "" }]));
  });
  it("receiving a transfer: shows the bins it came from, and each line can go into its own", async () => {
    render(<TransferDrawer id="t1" onClose={() => {}} onChanged={() => {}} />);
    expect(await screen.findByText("From Shelf 2")).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("Bin for Screen"), { target: { value: "n2" } });
    await userEvent.click(screen.getByRole("button", { name: "Receive" }));
    await waitFor(() => expect(sent("/transfers/t1/receive").lines).toEqual([{ line_id: "tl", qty_received: 2, to_bin_id: "n2" }]));
  });
  it("PO receipt: a bin per line", async () => {
    render(<MemoryRouter><PODrawer poId="po1" onClose={() => {}} onChanged={() => {}} {...({ products: [P1], suppliers: [] } as any)} /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Bin for Screen"), { target: { value: "s2" } });
    set("Receive now: Screen", "2");
    await userEvent.click(screen.getByRole("button", { name: "Receive 2" }));
    await waitFor(() => expect(sent("/inventory/po/po1/receive").lines).toEqual([{ po_line_id: "pl", qty: 2, bin_id: "s2" }]));
  });
});

describe("adjust", () => {
  const open = async () => {
    render(<MemoryRouter><InventoryDrawer kind="product" id="p1" onClose={() => {}} onSaved={() => {}} {...({ categories: [], suppliers: [] } as any)} /></MemoryRouter>);
    await userEvent.click(await screen.findByRole("tab", { name: /Stock/ }).catch(() => screen.getByRole("button", { name: /^Stock/ })));
    await userEvent.click(await screen.findByRole("button", { name: /Adjust stock/ }));
  };
  it("stock in: into a chosen bin", async () => {
    await open();
    fireEvent.change(await screen.findByLabelText("Into bin"), { target: { value: "s2" } });
    fireEvent.change(screen.getByPlaceholderText("0"), { target: { value: "4" } });
    await userEvent.click(screen.getByRole("button", { name: "Apply adjustment" }));
    await waitFor(() => expect(sent("/inventory/parts/p1/adjust")).toMatchObject({ qty: 4, movement_type: "receive", bin_id: "s2" }));
  });
  it("stock out: from the bins picked", async () => {
    await open();
    fireEvent.change(screen.getByPlaceholderText("0"), { target: { value: "1" } });
    fireEvent.change(screen.getByDisplayValue("Receive (+)"), { target: { value: "writeoff" } });
    await screen.findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 1", ""); set("Screen from Shelf 2", "2");
    await userEvent.click(screen.getByRole("button", { name: "Apply adjustment" }));
    await waitFor(() => expect(sent("/inventory/parts/p1/adjust")).toMatchObject({ qty: 2, movement_type: "writeoff", bins: [{ bin_id: "s2", qty: 2 }] }));
  });
  it("stock out: clearing and retyping the quantity keeps the chosen bin", async () => {
    await open();
    fireEvent.change(screen.getByPlaceholderText("0"), { target: { value: "1" } });
    fireEvent.change(screen.getByDisplayValue("Receive (+)"), { target: { value: "writeoff" } });
    await screen.findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 2", "1"); set("Screen from Shelf 1", "");
    const qty = () => screen.getAllByPlaceholderText("0")[0];
    fireEvent.change(qty(), { target: { value: "" } }); fireEvent.change(qty(), { target: { value: "2" } });
    await waitFor(() => expect(screen.getByLabelText("Screen from Shelf 2")).toHaveValue(2));
    await userEvent.click(screen.getByRole("button", { name: "Apply adjustment" }));
    await waitFor(() => expect(sent("/inventory/parts/p1/adjust")).toMatchObject({ qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }));
  });
  it.each([true, false])("movements name a bin move only with bins on (%s)", async (yes) => {
    on = yes; await open();
    await waitFor(() => expect(!!screen.queryByText("Stock by location and bin")).toBe(yes));
    await userEvent.click(screen.queryByRole("tab", { name: /Movements/ }) || screen.getByRole("button", { name: /^Movements/ }));
    expect(await screen.findByText("Moved")).toBeInTheDocument();
    expect(!!screen.queryByText(/Bin transfer/i)).toBe(yes);
  });
  it("setting off: stock by location, no bins anywhere", async () => {
    on = false; await open();
    expect(await screen.findByText("Stock by location")).toBeInTheDocument();
    expect(screen.queryByText("Shelf 1")).toBeNull();
    expect(screen.queryByLabelText("Into bin")).toBeNull();
    expect(screen.queryByRole("button", { name: "Move" })).toBeNull();
  });
});

describe("stock list", () => {
  const hub = (path = "/inventory") => render(<MemoryRouter initialEntries={[path]}><InventoryHub /></MemoryRouter>);
  // the bin filter sits behind Filter: its label there says the shop's bins setting has arrived
  const filters = async () => { await userEvent.click(await screen.findByRole("button", { name: /^Filter/ })); };
  const ready = async () => { await filters(); await screen.findByLabelText("Bin"); await filters(); };
  const asked = () => (fetch as any).mock.calls.map((c: any[]) => String(c[0])).filter((u: string) => u.includes("/catalog/products"));
  it("filters by bin", async () => {
    hub(); await filters();
    fireEvent.change(await screen.findByLabelText("Bin"), { target: { value: "s2" } });
    await waitFor(() => expect(asked().some((u: string) => u.includes("bin_id=s2"))).toBe(true));
  });
  it("shows what each bin holds on keyboard focus", async () => {
    hub();
    await ready();
    const cell = await waitFor(() => { const b = screen.getAllByRole("button").find((x) => x.textContent === "7"); expect(b).toBeTruthy(); return b!; });
    fireEvent.focus(cell);
    const tip = await screen.findByRole("tooltip");
    expect(tip).toHaveTextContent("Shelf 15"); expect(tip).toHaveTextContent("Shelf 22");
  });
  it("two locations: each group is headed by its location", async () => {
    now = [TWO[0], { ...row("n1", "N1", 2), location_id: "L2" }]; hub();
    await ready();
    const cell = await waitFor(() => { const b = screen.getAllByRole("button").find((x) => x.textContent === "7"); expect(b).toBeTruthy(); return b!; });
    fireEvent.focus(cell);
    await waitFor(() => { const tip = screen.getByRole("tooltip"); expect(tip).toHaveTextContent("Main"); expect(tip).toHaveTextContent("Annex"); });
  });
  it("setting off: no bin filter", async () => {
    on = false; hub(); await filters();
    await screen.findByLabelText("Availability");
    await screen.findAllByText("Screen");
    expect(screen.queryByLabelText("Bin")).toBeNull();
  });
  it("write-off: the bins picked are the ones it leaves", async () => {
    hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Write off damaged stock/ }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.change(within(dlg).getByDisplayValue("Select product…"), { target: { value: "p1" } });
    await within(dlg).findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 1", ""); set("Screen from Shelf 2", "2");
    await userEvent.click(within(dlg).getByRole("button", { name: "Write off" }));
    await waitFor(() => expect(sent("/stock-docs/write-offs")?.lines).toEqual([{ part_id: "p1", qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }]));
  });
  it("write-off: half a whole piece isn't saved, even from the suggested bins", async () => {
    stock = { items: TWO.map((r) => ({ ...r, whole: true })) }; hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Write off damaged stock/ }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.change(within(dlg).getByDisplayValue("Select product…"), { target: { value: "p1" } });
    await within(dlg).findByLabelText("Screen from Shelf 2");
    fireEvent.change(within(dlg).getAllByRole("spinbutton")[0], { target: { value: "0.5" } });
    expect(await within(dlg).findByText("Whole pieces only, not 0.5.")).toBeInTheDocument();
    await userEvent.click(within(dlg).getByRole("button", { name: "Write off" }));
    expect(await within(dlg).findByText(/Screen: Whole pieces only, not 0.5\./)).toBeInTheDocument();
    expect(sent("/stock-docs/write-offs")).toBeUndefined();
  });
  it("a new transfer sends the bins it leaves and the bin it goes into", async () => {
    hub();
    await ready();
    const tab = () => screen.queryAllByRole("button", { name: /^Transfers/ })[0] || screen.queryAllByRole("menuitem", { name: /^Transfers/ })[0];
    if (!tab()) await userEvent.click(screen.getAllByRole("button", { name: /^More/ })[0]);
    await userEvent.click(tab());
    await userEvent.click(await screen.findByRole("button", { name: "New transfer" }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.change(within(dlg).getByDisplayValue("Select product…"), { target: { value: "p1" } });
    await within(dlg).findByLabelText("Screen from Shelf 2");
    set("Screen from Shelf 1", ""); set("Screen from Shelf 2", "2");
    set("Into bin", "n2");
    await userEvent.click(within(dlg).getByRole("button", { name: "Create transfer" }));
    await waitFor(() => expect(sent("/transfers")).toMatchObject({ to_location_id: "L2", lines: [{ part_id: "p1", qty: 2, bins: [{ bin_id: "s2", qty: 2 }] }], to_bin_id: "n2" }));
  });
  it("stock posting: each row goes into its own bin", async () => {
    hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Stock posting/ }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.change(within(dlg).getAllByLabelText("Code or SKU")[0], { target: { value: "SCR" } });
    fireEvent.change(within(dlg).getAllByRole("spinbutton")[0], { target: { value: "3" } });
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    fireEvent.change(await screen.findByLabelText("Bin for Screen"), { target: { value: "s2" } });
    await userEvent.click(screen.getByRole("button", { name: "Post stock" }));
    await waitFor(() => expect(sent("/inventory/postings/commit")?.rows[0]).toMatchObject({ part_id: "p1", qty: 3, bin_id: "s2" }));
  });
  it("stock posting: removing a row leaves the other rows' bins alone, even for the same product", async () => {
    hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Stock posting/ }));
    const dlg = await screen.findByRole("dialog");
    await userEvent.click(within(dlg).getByRole("button", { name: "+ Add row" })); await userEvent.click(within(dlg).getByRole("button", { name: "+ Add row" }));
    for (const el of within(dlg).getAllByLabelText("Code or SKU")) fireEvent.change(el, { target: { value: "SCR" } });
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    const boxes = await screen.findAllByLabelText("Bin for Screen");
    fireEvent.change(boxes[1], { target: { value: "s2" } });
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await userEvent.click(within(dlg).getAllByRole("button", { name: "Remove line" })[0]);
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    await screen.findAllByLabelText("Bin for Screen");
    await userEvent.click(screen.getByRole("button", { name: "Post stock" }));
    await waitFor(() => expect(sent("/inventory/postings/commit")?.rows.map((r: any) => r.bin_id)).toEqual(["s2", undefined]));
  });
  it("stock posting: an unsure row left unchosen shows the reason on screen and blocks the post (B4)", async () => {
    hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Stock posting/ }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.change(within(dlg).getAllByLabelText("Code or SKU")[0], { target: { value: "AMB" } });
    fireEvent.change(within(dlg).getAllByRole("spinbutton")[0], { target: { value: "1" } });
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    // Not a hover title: the reason is visible text, so a phone shows it too.
    expect(await screen.findByText("Choose a product for 1 row first.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Post stock" })).toBeDisabled();
    // Leaving it unchosen must never post a duplicate: nothing is sent.
    await userEvent.click(screen.getByRole("button", { name: "Post stock" }));
    expect(sent("/inventory/postings/commit")).toBeUndefined();
  });
  it("stock posting: two unsure rows keep their own product after Back, never swapping (B2)", async () => {
    hub();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: /Actions/ }));
    await userEvent.click(await screen.findByRole("button", { name: /Stock posting/ }));
    const dlg = await screen.findByRole("dialog");
    await userEvent.click(within(dlg).getByRole("button", { name: "+ Add row" }));
    for (const el of within(dlg).getAllByLabelText("Code or SKU")) fireEvent.change(el, { target: { value: "AMB" } });
    for (const el of within(dlg).getAllByRole("spinbutton")) fireEvent.change(el, { target: { value: "1" } });
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    let picks = await screen.findAllByLabelText("Product for AMB");
    fireEvent.change(picks[0], { target: { value: "pa" } });
    fireEvent.change(picks[1], { target: { value: "pb" } });
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await userEvent.click(screen.getByRole("button", { name: "Review and match" }));
    picks = await screen.findAllByLabelText("Product for AMB");
    expect((picks[0] as HTMLSelectElement).value).toBe("pa");   // not swapped onto row 1
    expect((picks[1] as HTMLSelectElement).value).toBe("pb");
    await userEvent.click(screen.getByRole("button", { name: "Post stock" }));
    await waitFor(() => expect(sent("/inventory/postings/commit")?.rows.map((r: any) => r.part_id)).toEqual(["pa", "pb"]));
  });
});
