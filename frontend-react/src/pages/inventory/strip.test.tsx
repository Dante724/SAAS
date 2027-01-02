// The strip's figures open the list they count; the product list the documents pick from stays whole.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import InventoryHub from "./InventoryHub";

const SUMMARY = { low: 1, out: 0, orders: { open: 2, late: 1, draft: 0 }, worth: { value: 900, products: 2 } };
const LATE = { id: "a", po_number: "PO-1", supplier_name: "Acme", status: "ordered", late: true, expected_at: "2026-01-02", total: 20, line_count: 1 };

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const LOW = { id: "p1", name: "Screen", qty_available: 1, min_stock: 5, low_stock: true, sell_price: 10 };
const OK = { id: "p2", name: "Battery", qty_available: 9, sell_price: 5 };
let urls: string[] = [], down = false, ownPlaces = false;
beforeEach(() => {
  urls = []; down = false; ownPlaces = false; perms.deny = new Set();
  vi.stubGlobal("fetch", vi.fn(async (u: string) => {
    const url = String(u); urls.push(url);
    if (url.includes("/inventory/summary")) return down ? reply({ detail: "no" }, 500) : reply({ ...SUMMARY, own_places: ownPlaces });
    if (/\/inventory\/po(\?|$)/.test(url)) return reply({ items: url.includes("show=late") ? [LATE] : [LATE, { ...LATE, id: "b", po_number: "PO-2", late: false }], total: url.includes("show=late") ? 1 : 2 });
    if (/\/catalog\/products(\?|$)/.test(url)) return reply(url.includes("low") ? { items: [LOW], total: 1 } : { items: [LOW, OK], total: 2 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const hub = async () => { render(<MemoryRouter initialEntries={["/inventory"]}><InventoryHub /></MemoryRouter>); await screen.findByText("Battery"); };
const figure = (name: RegExp) => screen.getByRole("button", { name });

describe("Inventory strip", () => {
  it("marks the chosen number, puts nothing between it and the table, and a second click shows all again", async () => {
    await hub();
    expect(figure(/Running out/)).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(figure(/Running out/));
    await waitFor(() => expect(screen.queryByText("Battery")).toBeNull());
    expect(figure(/Running out/)).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/Showing only/)).toBeNull();
    await userEvent.click(figure(/Running out/));
    expect(await screen.findByText("Battery")).toBeInTheDocument();
  });
  it("keeps Scan to stock, Reorder suggestions and Cockpit in view, and a PO number is a link", async () => {
    await hub();
    expect(screen.getByRole("button", { name: "Scan to stock" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Purchase orders" }));
    for (const name of ["Reorder suggestions", "Cockpit"]) expect(screen.getByRole("button", { name })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "PO-1" })).toBeInTheDocument();
  });
  it("Running out lists only what is low, and a write-off still offers every product", async () => {
    await hub();
    await userEvent.click(figure(/Running out/));
    await waitFor(() => expect(screen.queryByText("Battery")).toBeNull());
    expect(screen.getByText("Screen")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Actions" }));
    await userEvent.click(screen.getByRole("button", { name: /Write off damaged stock/ }));
    expect(await within(await screen.findByRole("dialog")).findByRole("option", { name: /Battery/ })).toBeInTheDocument();
  });
  it("says the list is for the person's own locations when their role is limited to some", async () => {
    ownPlaces = true;
    await hub();
    await userEvent.click(figure(/Running out/));
    expect(await screen.findByText(/product in your locations/)).toBeInTheDocument();
  });
  it("On its way opens purchase orders, and Late lists the late ones", async () => {
    await hub();
    await userEvent.click(figure(/On its way/));
    expect(await screen.findByRole("tab", { name: "Purchase orders", selected: true })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: /^Late/ }));
    await waitFor(() => expect(urls.some((u) => u.includes("show=late"))).toBe(true));
  });
  it("shows no worth to a role without purchase prices, and no zero when the figures fail", async () => {
    perms.deny = new Set(["can_view_purchase_price"]); down = true;
    await hub();
    expect(screen.queryByRole("button", { name: /Stock worth/ })).toBeNull();
    await waitFor(() => expect(figure(/Running out/)).toHaveTextContent("—"));
    expect(figure(/Running out/)).toHaveTextContent("Didn't load");
  });
  it("On its way keeps its place between Stock and Purchase orders, also for a role without the worth", async () => {
    // jsdom has no layout: the third of the strip a figure starts in
    const thirdOf = (name: RegExp) => { const el = figure(name), strip = el.parentElement!; expect(strip.className).toContain("grid-cols-3"); return [...strip.children].indexOf(el); };
    for (const deny of [[], ["can_view_purchase_price"]]) {
      perms.deny = new Set(deny);
      await hub();
      expect(thirdOf(/On its way/)).toBe(1);
      await userEvent.click(screen.getByRole("tab", { name: "Purchase orders" }));
      expect(thirdOf(/On its way/)).toBe(1);
      expect([...figure(/On its way/).parentElement!.children].map((c) => c.textContent)).toEqual([expect.stringMatching(/^Late/), expect.stringMatching(/^On its way/), expect.stringMatching(/^Drafts/)]);
      cleanup();
    }
  });
});
