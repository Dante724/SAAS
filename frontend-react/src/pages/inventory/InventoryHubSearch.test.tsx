// The Products search also asks the server, which ignores dashes in a SKU: "scrip12" finds SCR-IP12.
// (e756b270 added it; the move to DataTable lost it.)
import { afterEach, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
import InventoryHub from "./InventoryHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const screenPart = { id: "p1", name: "iPhone 12 display", sku: "SCR-IP12", sell_price: 100, cost_price: 60, qty_available: 4 };
const cable = { id: "p2", name: "USB cable", sku: "CAB-1", sell_price: 10, cost_price: 4, qty_available: 9 };
afterEach(() => vi.unstubAllGlobals());

it("finds SCR-IP12 when someone types scrip12", async () => {
  const fetch = vi.fn(async (url: string) => {
    if (url.includes("/catalog/products?search=")) return reply({ items: [screenPart] });
    if (url.includes("/catalog/products") || url.includes("/inventory/parts")) return reply({ items: [screenPart, cable] });
    return reply({ items: [] });
  });
  vi.stubGlobal("fetch", fetch);
  const u = userEvent.setup();
  render(<MemoryRouter><InventoryHub /></MemoryRouter>);
  await screen.findByText("USB cable");
  await u.type(screen.getAllByRole("searchbox", { name: /search/i })[0], "scrip12");
  await waitFor(() => expect(screen.queryByText("USB cable")).toBeNull());
  await waitFor(() => expect(screen.getByText("iPhone 12 display")).toBeTruthy());
  expect(fetch.mock.calls.some(([url]) => url.includes("search=scrip12"))).toBe(true);
});
