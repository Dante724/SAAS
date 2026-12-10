// F18: the Products list exports the selection through the server (ids in the body), so the
// "Export products" right, the activity row and the owner alert apply; without a right the button
// is greyed with the reason (owner rule: grey, don't hide).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  M: () => null,
}));

import InventoryHub from "./InventoryHub";

type Call = { method: string; url: string; body?: any };
let calls: Call[] = [];
const reply = (body: unknown, type = "application/json") => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": type }), json: async () => body, text: async () => JSON.stringify(body), blob: async () => new Blob(["x"]) }) as Response;
const PRODUCTS = [{ id: "p1", name: "Screen", qty_available: 2, sell_price: 10 }, { id: "p2", name: "Battery", qty_available: 1, sell_price: 5 }];

beforeEach(() => {
  calls = []; perms.deny = new Set();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (String(url).includes("/catalog/products/export")) return reply("x", "application/octet-stream");
    if (/\/catalog\/products(\?|$)/.test(String(url))) return reply({ items: PRODUCTS, total: 2 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function selectBoth() {
  render(<MemoryRouter><InventoryHub /></MemoryRouter>);
  await screen.findByText("Screen");
  await userEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
  const bar = screen.getByText("2 selected").parentElement!;
  await userEvent.click(within(bar).getByRole("button", { name: "More bulk actions" }));
  return bar;
}

describe("Products › bulk actions", () => {
  it("export selected posts the ids to the server", async () => {
    await selectBoth();
    await userEvent.click(screen.getByRole("menuitem", { name: /Export/ }));
    const post = calls.find((c) => c.url.includes("/catalog/products/export"));
    expect(post).toMatchObject({ method: "POST", body: { ids: ["p1", "p2"] } });
  });

  it("export and archive are greyed with the reason without the rights", async () => {
    perms.deny = new Set(["can_export_products", "can_delete_products"]);
    const bar = await selectBoth();
    const exp = screen.getByRole("menuitem", { name: /Export/ });
    expect(exp).toBeDisabled();
    expect(exp).toHaveAttribute("title", expect.stringContaining("Export products"));
    const archive = within(bar).getByRole("button", { name: /Archive/ });
    expect(archive).toBeDisabled();
    expect(archive).toHaveAttribute("title", expect.stringContaining("Delete products"));
    // visible reasons, not only tooltips: a sub-line on the menu item and one note under the bar
    expect(exp).toHaveTextContent("Needs “Export products”");
    const note = screen.getByTestId("products-bulk-denied");
    expect(note).toHaveTextContent("“Export products”");
    expect(note).toHaveTextContent("“Delete products”");
  });

  it("Adjust qty, Adjust price, Add barcodes and Archive are greyed without Manage inventory, with a visible reason", async () => {
    perms.deny = new Set(["can_manage_inventory"]);
    const bar = await selectBoth();
    for (const name of [/Adjust qty/, /Adjust price/, /Archive/]) {
      const b = within(bar).getByRole("button", { name });
      expect(b).toBeDisabled();
      expect(b).toHaveAttribute("title", expect.stringContaining("“Manage inventory”"));
    }
    expect(screen.getByRole("menuitem", { name: /Add barcodes/ })).toBeDisabled();
    expect(screen.getByTestId("products-bulk-denied")).toHaveTextContent(
      "Adjust qty, Adjust price, Add barcodes and Archive need the “Manage inventory” permission. Ask the owner to add it to your role.");
  });

  it("names Archive once when it needs two permissions", async () => {
    perms.deny = new Set(["can_manage_inventory", "can_delete_products"]);
    await selectBoth();
    expect(screen.getByTestId("products-bulk-denied").textContent).toBe(
      "Adjust qty, Adjust price, Add barcodes and Archive need the “Manage inventory” permission; Archive also needs “Delete products”. Ask the owner to add them to your role.");
  });

  it("no lock note for a role with every permission", async () => {
    const bar = await selectBoth();
    expect(within(bar).getByRole("button", { name: /Adjust qty/ })).not.toBeDisabled();
    expect(screen.queryByTestId("products-bulk-denied")).toBeNull();
  });
});

// Polish: New stock posting and Write off damaged stock call routes that need "Manage inventory"
// (POST /inventory/postings/*, POST /stock-docs/write-offs). Without it they're greyed, with the
// reason in visible text in the menu, not only a hover tooltip.
describe("Products › Actions menu", () => {
  const openActions = async () => {
    render(<MemoryRouter><InventoryHub /></MemoryRouter>);
    await screen.findByText("Screen");
    await userEvent.click(screen.getByRole("button", { name: "Actions" }));
  };

  it("greys stock posting and write-off without Manage inventory, and says why", async () => {
    perms.deny = new Set(["can_manage_inventory"]);
    await openActions();
    for (const name of [/New stock posting/, /Write off damaged stock/]) {
      const item = screen.getByRole("button", { name });
      expect(item).toBeDisabled();
      expect(item).toHaveAttribute("title", expect.stringContaining("Manage inventory"));
      expect(item).toHaveTextContent("Needs “Manage inventory”");
    }
    expect(screen.getByRole("button", { name: /Products to order for jobs/ })).not.toBeDisabled();
  });

  it("leaves them usable with the right", async () => {
    await openActions();
    for (const name of [/New stock posting/, /Write off damaged stock/]) {
      const item = screen.getByRole("button", { name });
      expect(item).not.toBeDisabled();
      expect(item).not.toHaveAttribute("title");
    }
  });
});
