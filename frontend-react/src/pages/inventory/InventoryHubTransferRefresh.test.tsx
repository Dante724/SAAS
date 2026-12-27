// Creating a transfer while on the Transfers tab shows it in the list at once: the tab doesn't
// change, so the list is reloaded by the create itself (before, it sat on its loading rows).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: () => true, me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  M: () => null,
}));

import InventoryHub from "./InventoryHub";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const PRODUCTS = [{ id: "p1", name: "Thermal Paste", sku: "TP", qty_available: 5, sell_price: 10 }];
const LOCS = [{ id: "l1", name: "Main Shop" }, { id: "l2", name: "Andheri Branch" }];
let created = false;

beforeEach(() => {
  created = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url), method = init?.method || "GET";
    if (u.includes("/transfers") && method === "POST") { created = true; return reply({ id: "t1", transfer_number: "T-00001", status: "draft" }); }
    if (/\/transfers(\?|$)/.test(u)) return reply({ items: created ? [{ id: "t1", status: "draft", created_at: "2026-12-16T10:00:00", from_location_name: "Main Shop", to_location_name: "Andheri Branch", item_count: 1 }] : [] });
    if (/\/catalog\/products(\?|$)/.test(u)) return reply({ items: PRODUCTS, total: 1 });
    if (u.includes("/staff/locations")) return reply({ items: LOCS });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Transfers › create while on the tab", () => {
  it("shows the new transfer without leaving the tab", async () => {
    render(<MemoryRouter initialEntries={["/inventory?tab=transfers"]}><InventoryHub /></MemoryRouter>);
    await userEvent.click(await screen.findByRole("button", { name: "More" }));
    await userEvent.click(await screen.findByText("Transfers"));
    await userEvent.click(await screen.findByRole("button", { name: /New transfer/ }));
    const pick = (await screen.findByText("Select product…")).closest("select")!;
    await userEvent.selectOptions(pick, "p1");
    await userEvent.click(screen.getByRole("button", { name: "Create stock transfer" }));
    expect(await screen.findByText("Draft")).toBeInTheDocument();
  });
});
