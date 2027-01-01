// The item panel and the plan editor: nothing typed is lost or overwritten, and a list that
// didn't load is never shown as empty.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ M: () => null, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));
const state = vi.hoisted(() => ({ me: { is_owner: true, permissions: {} } as any, ask: vi.fn(async (..._a: any[]) => false) }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, hasFeature: () => true, useMe: () => ({ me: state.me, loading: false, can: (c?: string) => real.canPerm(state.me, c), fmt: String, refresh: async () => {} }) };
});
vi.mock("../../lib/dialog", async (orig) => ({ ...(await orig() as object), confirmDialog: state.ask }));
import InventoryDrawer from "./InventoryDrawer";
import PlansTab from "../memberships/PlansTab";

const PROD = { id: "p1", name: "Screen", sku: "S-1", uom: "pcs", cost_price: 40, sell_price: 100, qty_available: 3 };
const KIT = { id: "k1", name: "Screen swap", price_mode: "fixed", price: 120, components: [{ ref_type: "product", ref_id: "p1", name: "Screen", qty: 2, std_price: 100 }] };
const PLAN = { id: "m1", name: "Phone Care", price_monthly: 299, price_yearly: null, active: true, color: "#0059ba", term: "rolling", members: 3, items: [] };
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let down: Set<string>, sent: { url: string; method: string; body: any }[];

beforeEach(() => {
  down = new Set(); sent = []; state.me = { is_owner: true, permissions: {} }; state.ask.mockReset().mockResolvedValue(false);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    if (method !== "GET") { sent.push({ url, method, body: JSON.parse(String(init?.body || "null")) }); return reply({ id: "x" }); }
    if ([...down].some((d) => url.includes(d))) return reply({ detail: "Server error" }, 500);
    if (url === "/api/catalog/products/p1") return reply({ product: PROD });
    if (url.includes("/stock")) return reply({ items: [{ location: "Main Shop", location_id: "l1", reserved: 0, available: 3, value: 120 }], total_available: 3, total_reserved: 0, total_value: 120 });
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    if (url.startsWith("/api/memberships/plans")) return reply({ items: [PLAN] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

it("the product's fields wait for the whole product, and say so when it can't be loaded", async () => {
  down.add("/products/p1");
  render(<InventoryDrawer kind="product" id="p1" initial={{ id: "p1", name: "Screen" } as any} onClose={vi.fn()} />);
  const again = await screen.findByRole("button", { name: /Try again/ });
  expect(screen.queryByLabelText(/^Name/)).toBeNull();
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  down.clear(); fireEvent.click(again);
  expect(await screen.findByDisplayValue("Screen")).toBeInTheDocument();
});

it("stock that didn't load is never shown as no stock", async () => {
  down.add("/stock");
  render(<InventoryDrawer kind="product" id="p1" onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Stock" }));
  const again = await screen.findByRole("button", { name: /Try again/ });
  expect(screen.queryByText(/No stock at any location/)).toBeNull();
  down.clear(); fireEvent.click(again);
  expect(await screen.findByText("Main Shop")).toBeInTheDocument();
});

it("closing with something changed asks first; closing untouched doesn't", async () => {
  const onClose = vi.fn();
  render(<InventoryDrawer kind="product" id="p1" onClose={onClose} />);
  const name = await screen.findByDisplayValue("Screen");
  fireEvent.pointerDown(name); fireEvent.change(name, { target: { value: "Screen 2" } });
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(state.ask).toHaveBeenCalledTimes(1));
  expect(onClose).not.toHaveBeenCalled();
  state.ask.mockResolvedValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

it("an untouched panel closes straight away", async () => {
  const onClose = vi.fn();
  render(<InventoryDrawer kind="product" id="p1" onClose={onClose} />);
  await screen.findByDisplayValue("Screen");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(state.ask).not.toHaveBeenCalled();
});

it("a fixed-price kit shows what the customer saves; a role without View prices sees no price", async () => {
  const { unmount } = render(<InventoryDrawer kind="bundle" id="k1" initial={KIT as any} onClose={vi.fn()} />);
  expect(screen.getByText("Customer saves").parentElement).toHaveTextContent("80");
  unmount();
  state.me = { is_owner: false, permissions: { can_view_item_prices: false } };
  render(<InventoryDrawer kind="bundle" id="k1" initial={KIT as any} onClose={vi.fn()} />);
  expect(screen.getByDisplayValue("Screen swap")).toBeInTheDocument();
  expect(screen.queryByText("Customer saves")).toBeNull();
  expect(screen.queryByLabelText(/Kit price/)).toBeNull();
});

it("a plan's price keeps its decimals, and current members are named before it is saved", async () => {
  render(<MemoryRouter><PlansTab /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Phone Care"));
  const panel = await screen.findByRole("dialog");
  fireEvent.change(within(panel).getByLabelText("Monthly price"), { target: { value: "299.50" } });
  fireEvent.click(within(panel).getByRole("button", { name: "Save plan" }));
  await waitFor(() => expect(state.ask).toHaveBeenCalled());
  expect(state.ask.mock.calls[0][0]).toContain("3 customers are on this plan");
  expect(sent).toHaveLength(0);
  state.ask.mockResolvedValue(true);
  fireEvent.click(within(panel).getByRole("button", { name: "Save plan" }));
  await waitFor(() => expect(sent[0]?.body.price_monthly).toBe(299.5));
});
