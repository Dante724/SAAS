// The page loads only what the open tab shows: one page of products, searched, sorted and filtered on
// the server, and the record lists find a document whatever its age.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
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

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ALL = Array.from({ length: 120 }, (_, i) => ({ id: `p${i}`, name: `Part ${String(i).padStart(3, "0")}`, sku: `S${i}`, qty_available: 1, sell_price: 10, cost_price: 5 }));
const DOCS = Array.from({ length: 300 }, (_, i) => ({ id: `t${i}`, transfer_number: `T-${i}`, status: "completed", created_at: "2026-01-02T10:00:00", lines: [] }));
let urls: string[] = [];
beforeEach(() => {
  urls = []; perms.deny = new Set(); localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (u: string) => {
    const url = new URL(String(u), "http://x"), path = url.pathname.replace("/api", ""), q = url.searchParams;
    urls.push(path + url.search);
    const page = (rows: any[]) => reply({ items: rows.slice(Number(q.get("skip") || 0), Number(q.get("skip") || 0) + Number(q.get("limit") || 1e9)), total: rows.length, matches: rows.length });
    if (path === "/catalog/products") {
      const rows = ALL.filter((p) => !q.get("search") || p.name.includes(q.get("search")!));
      if (q.get("ids")) return reply({ items: ALL.filter((p) => q.get("ids")!.split(",").includes(p.id)) });
      return q.get("ids_only") ? reply({ ids: rows.map((p) => p.id), total: rows.length }) : page(rows);
    }
    if (path === "/transfers") return page(DOCS.filter((t) => !q.get("search") || t.transfer_number === q.get("search")));
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const hub = async (to = "/inventory") => { render(<MemoryRouter initialEntries={[to]}><InventoryHub /></MemoryRouter>); };
const products = () => urls.filter((u) => u.startsWith("/catalog/products"));

describe("stock", () => {
  it("never asks for the whole catalog: one page, in order, and the next page on its own", async () => {
    await hub(); await screen.findByText("Part 000");
    expect(screen.queryByText("Part 050")).toBeNull();
    expect(screen.getByText(/^Showing/)).toHaveTextContent("of 120 products");
    expect(products().every((u) => u.includes("limit=50"))).toBe(true);
    expect(products().at(-1)).toMatch(/avail=in/);
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    await screen.findByText("Part 050");
    await userEvent.click(screen.getByText("Sell price"));
    await waitFor(() => expect(products().at(-1)).toMatch(/sort=sell_price/));
    expect(products().at(-1)).toMatch(/skip=0/);
  });
  it("Select all takes every product of the list, and a change reaches the ones on other pages too", async () => {
    await hub(); await screen.findByText("Part 000");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    await screen.findByText("120 selected");
    await userEvent.click(screen.getByRole("button", { name: /Adjust qty/ }));
    expect(await within(await screen.findByRole("dialog")).findByText("Part 119")).toBeInTheDocument();
  });
  it("opening purchase orders loads no products, and a form's picker asks for a few and searches on the server", async () => {
    await hub("/inventory?tab=purchase-orders"); await screen.findByText("No purchase orders yet.");
    const before = products().length;
    await userEvent.click(screen.getByRole("button", { name: "New purchase order" }));
    await screen.findByRole("option", { name: /Part 000/ });
    expect(products().slice(before).every((u) => u.includes("limit="))).toBe(true);
  });
});

describe("records", () => {
  it("search asks the server, so a transfer older than the newest page is found, and its tab opens from a link", async () => {
    await hub("/inventory?tab=transfers");
    await screen.findByText("T-0");
    expect(screen.getByText(/^Showing/)).toHaveTextContent("of 300 transfers");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search transfers" }), "T-299");
    await waitFor(() => expect(screen.queryByText("T-0")).toBeNull());
    expect(await screen.findByText("T-299")).toBeInTheDocument();
    expect(urls.filter((u) => u.startsWith("/catalog/products"))).toEqual([]);      // the stock list isn't on screen
    expect(urls.some((u) => u.startsWith("/transfers") && u.includes("search=T-299"))).toBe(true);
  });
});

it("purchase orders aren't offered to a role the server refuses", async () => {
  perms.deny = new Set(["can_manage_inventory", "can_create_purchase_orders", "can_approve_purchase_orders"]);
  await hub(); await screen.findByText("Part 000");
  expect(screen.queryByRole("tab", { name: "Purchase orders" })).toBeNull();
  expect(screen.queryByRole("button", { name: /On its way/ })).toBeNull();
});

it("a role that can't see costs gets no margin, not 100%", async () => {
  perms.deny = new Set(["can_view_purchase_price"]);
  await hub(); await screen.findByText("Part 000");
  expect(screen.getByText("Sell price")).toBeInTheDocument();
  expect(screen.queryByText("Margin")).toBeNull();
  expect(screen.queryByTestId("margin")).toBeNull();
});
