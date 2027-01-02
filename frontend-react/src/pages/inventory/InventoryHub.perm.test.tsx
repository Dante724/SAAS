// Re-check 24 Dec 2026: a payroll-only role saw New product, Scan to stock, New purchase order and the
// other "New …" buttons on Inventory, and the server refused every one ("Manage inventory"). Opening a
// product or job kit offered Save too. Hidden, like every right a role lacks; the drawer reads as values.
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
// cameraScan pulls the optional @zxing camera libs; nothing here scans, so stub it out so the module
// graph resolves without those deps installed.
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));
const state = vi.hoisted(() => ({ me: null as any }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, hasFeature: () => true,
    useMe: () => ({ me: state.me, loading: false, can: (c?: string) => real.canPerm(state.me, c), fmt: String, refresh: async () => {} }) };
});
import InventoryHub from "./InventoryHub";
import InventoryDrawer from "./InventoryDrawer";

const PAYROLL_ONLY = { is_owner: false, permissions: { can_manage_inventory: false, can_manage_bundles: false, can_manage_settings: false,
  can_create_products: false, can_edit_products: false, can_create_purchase_orders: false, can_convert_asset_to_product: false } };
const STOCK_KEEPER = { is_owner: false, permissions: { can_manage_inventory: true, can_manage_bundles: true, can_manage_settings: true } };
const PROD = { id: "p1", name: "Screen", sku: "S-1", barcode: "5901234123457", uom: "pcs", cost_price: 40, sell_price: 100, min_stock: 1, qty_available: 3 };
const KIT = { id: "k1", name: "Screen swap", price_mode: "sum", components: [{ ref_type: "product", ref_id: "p1", name: "Screen", qty: 1, std_price: 100 }] };
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/catalog/products/p1") return reply({ product: PROD });
    if (url.endsWith("/barcodes")) return reply({ items: [{ id: "b1", barcode: PROD.barcode, is_main: true }] });
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    if (url.startsWith("/api/forms/layout")) return reply({});
    if (url.startsWith("/api/bundles/print-warning")) return reply({ warning: null });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const hub = () => render(<MemoryRouter initialEntries={["/inventory"]}><InventoryHub /></MemoryRouter>);

describe("Inventory → Stock without Manage inventory", () => {
  it("shows no New product or Scan to stock, keeps Actions, and the empty state offers nothing to add", async () => {
    state.me = PAYROLL_ONLY;
    hub();
    expect(await screen.findByText("No stock yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New product/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Scan to stock/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Stock posting$/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Add your first product/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Actions/ }));
    expect(screen.getByRole("button", { name: /Products to order for jobs/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Write off damaged stock/ })).not.toBeInTheDocument();
  });
  it("shows no New purchase order on the Purchase orders tab", async () => {
    state.me = PAYROLL_ONLY;
    hub();
    fireEvent.click(await screen.findByRole("button", { name: "Purchase orders" }));
    expect(await screen.findByText("No purchase orders yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New purchase order/ })).not.toBeInTheDocument();
  });
  it("keeps New product, Scan to stock and the empty-state buttons for a role with the right", async () => {
    state.me = STOCK_KEEPER;
    hub();
    expect(await screen.findByText("No stock yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /New product/ })).toHaveLength(2);
    expect(screen.getByRole("button", { name: /Scan to stock/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Stock posting$/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Purchase orders" }));
    expect(await screen.findByRole("button", { name: /New purchase order/ })).toBeInTheDocument();
  });
});

describe("PO list total follows the purchase-price right", () => {
  const PO = { id: "po1", po_number: "PO-1", supplier_id: null, expected_at: null, total: 500, status: "draft" };
  const withPO = (me: any) => {
    state.me = me;
    vi.stubGlobal("fetch", vi.fn(async (url: string) =>
      url === "/api/inventory/po" ? reply({ items: [PO] }) : reply({ items: [] })));
    return render(<MemoryRouter initialEntries={["/inventory"]}><InventoryHub /></MemoryRouter>);
  };
  const NO_PRICE = { is_owner: false, permissions: { can_manage_inventory: true, can_create_purchase_orders: true, can_view_purchase_price: false } };
  const PRICES = { is_owner: false, permissions: { can_manage_inventory: true, can_create_purchase_orders: true, can_view_purchase_price: true } };

  it("hides the total (shows —, not ₹0) for a role without the price right", async () => {
    withPO(NO_PRICE);
    fireEvent.click(await screen.findByRole("button", { name: "Purchase orders" }));
    const row = (await screen.findByText("PO-1")).closest("tr")!;
    expect(within(row).queryByText(/500/)).toBeNull();     // the total is not shown
    expect(within(row).queryByText(/0\.00|₹0|\$0/)).toBeNull();   // and never a zero
  });
  it("shows the total for a role with the price right", async () => {
    withPO(PRICES);
    fireEvent.click(await screen.findByRole("button", { name: "Purchase orders" }));
    const row = (await screen.findByText("PO-1")).closest("tr")!;
    expect(within(row).getByText(/500/)).toBeInTheDocument();
  });
});

describe("Right-click on selected products", () => {
  const labels = async (me: any) => {
    state.me = me;
    const base = fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (/catalog\/products(\?|$)|inventory\/parts/.test(url) ? reply({ items: [PROD] }) : base(url))));
    hub();
    const row = (await screen.findByText("Screen")).closest("tr")!;
    fireEvent.click(within(row).getByRole("checkbox"));
    fireEvent.contextMenu(row);
    return within(await screen.findByRole("menu")).getAllByRole("button").map((b) => b.textContent);
  };
  it("leaves out stock and price changes without Manage inventory", async () => {
    const l = await labels(PAYROLL_ONLY);
    expect(l).toContain("Print labels");
    for (const no of ["Adjust qty", "Adjust price", "Add barcodes", "Write off", "Archive"]) expect(l).not.toContain(no);
  });
  it("offers them with it", async () => {
    expect(await labels(STOCK_KEEPER)).toEqual(expect.arrayContaining(["Adjust qty", "Adjust price", "Add barcodes", "Write off"]));
  });
});

describe("Opening a product or job kit the role can't save", () => {
  it("product: one Close button, no Save, no editable field", async () => {
    state.me = PAYROLL_ONLY;
    render(<InventoryDrawer kind="product" id="p1" onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByDisplayValue("Screen")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /Save|Create/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Close" }).length).toBeGreaterThan(0);
    for (const el of [...screen.queryAllByRole("textbox"), ...screen.queryAllByRole("spinbutton")]) expect(el).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Generate barcode|Generate QR/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Add a photo/)).not.toBeInTheDocument();
  });
  it("product: Edit products alone saves it, but leaves stock and barcodes to Manage inventory", async () => {
    state.me = { is_owner: false, permissions: { can_edit_products: true, can_manage_inventory: false } };
    render(<InventoryDrawer kind="product" id="p1" onClose={vi.fn()} />);
    expect(await screen.findByDisplayValue("Screen")).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Generate barcode|Generate QR/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Add a barcode")).not.toBeInTheDocument();
  });
  it("product: no Adjust stock on the Stock tab", async () => {
    state.me = PAYROLL_ONLY;
    render(<InventoryDrawer kind="product" id="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Stock" }));
    await screen.findByText(/No stock at any location yet/);
    expect(screen.queryByRole("button", { name: /Adjust stock/ })).not.toBeInTheDocument();
  });
  it("job kit: one Close button, no Save, no editable field or picker", async () => {
    state.me = PAYROLL_ONLY;
    render(<InventoryDrawer kind="bundle" id="k1" initial={KIT} onClose={vi.fn()} />);
    expect(screen.getByDisplayValue("Screen swap")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save|Create/ })).not.toBeInTheDocument();
    for (const el of [...screen.queryAllByRole("textbox"), ...screen.queryAllByRole("spinbutton")]) expect(el).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Remove line" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });
  it("a role that can save sees Save changes and Cancel as before", async () => {
    state.me = STOCK_KEEPER;
    render(<InventoryDrawer kind="product" id="p1" onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByDisplayValue("Screen")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Save changes" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(screen.getByDisplayValue("Screen")).not.toBeDisabled();
  });
});

describe("Inventory → Stock without View prices", () => {
  it("has no price or margin column, and no Adjust price among the bulk buttons", async () => {
    state.me = { is_owner: false, permissions: { can_manage_inventory: true, can_view_item_prices: false, can_create_sales: false } };
    hub();
    expect(await screen.findByRole("columnheader", { name: /In stock/ })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /Sell price|Margin/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Adjust price" })).toBeNull();
  });
});
