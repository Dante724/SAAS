// A scan opens its product or bin even when Inventory is already the page on screen.
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, hasFeature: () => true, useMe: () => ({ me: { is_owner: true }, loading: false, can: () => true, fmt: String, refresh: async () => {} }) };
});
import InventoryHub from "./InventoryHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let urls: string[] = [];
beforeEach(() => {
  urls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    if (url === "/api/bins") return reply({ items: [{ id: "b1", name: "Shelf A", location_id: "l1" }] });
    if (url === "/api/catalog/products/p1") return reply({ product: { id: "p1", name: "Screen", sku: "S-1", uom: "pcs", cost_price: 1, sell_price: 2, qty_available: 1 } });
    if (url.startsWith("/api/bundles/print-warning")) return reply({ warning: null });
    if (url.startsWith("/api/forms/layout")) return reply({});
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

it("opens a bin, then a product, scanned while on the page", async () => {
  const Go = () => { const nav = useNavigate(); return <><button onClick={() => nav("/inventory?tab=bins&open=b1")}>bin</button><button onClick={() => nav("/inventory?open=p1")}>product</button></>; };
  render(<MemoryRouter initialEntries={["/inventory"]}><Go /><InventoryHub /></MemoryRouter>);
  fireEvent.click(screen.getByText("bin"));
  expect(await screen.findByText("Storage bins")).toBeInTheDocument();
  await waitFor(() => expect(urls).toContain("/api/bins/b1/contents"));
  fireEvent.click(screen.getByText("product"));
  await waitFor(() => expect(urls.some((u) => u.startsWith("/api/catalog/products/p1"))).toBe(true));
});
