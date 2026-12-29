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
  const more = within(bar).queryByRole("button", { name: "More bulk actions" });   // gone when every item in it is
  if (more) await userEvent.click(more);
  return bar;
}

describe("Products › bulk actions", () => {
  it("export selected posts the ids to the server", async () => {
    await selectBoth();
    await userEvent.click(screen.getByRole("menuitem", { name: /Export/ }));
    const post = calls.find((c) => c.url.includes("/catalog/products/export"));
    expect(post).toMatchObject({ method: "POST", body: { ids: ["p1", "p2"] } });
  });

  // Owner rule (22 Dec 2026, like Orderry): what a role can't do is left out, not greyed with a note.
  it("export and archive are hidden without the rights", async () => {
    perms.deny = new Set(["can_export_products", "can_delete_products"]);
    const bar = await selectBoth();
    expect(screen.queryByRole("menuitem", { name: /Export/ })).toBeNull();
    expect(screen.getByRole("menuitem", { name: /Add barcodes/ })).not.toBeDisabled();
    expect(within(bar).queryByRole("button", { name: /Archive/ })).toBeNull();
    expect(screen.queryByTestId("products-bulk-denied")).toBeNull();
    expect(screen.queryByText(/permission/i)).toBeNull();
  });

  it("Adjust qty, Adjust price, Add barcodes and Archive are hidden without Manage inventory", async () => {
    perms.deny = new Set(["can_manage_inventory"]);
    const bar = await selectBoth();
    for (const name of [/Adjust qty/, /Adjust price/, /Archive/])
      expect(within(bar).queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: /Add barcodes/ })).toBeNull();
    expect(screen.getByRole("menuitem", { name: /Export/ })).not.toBeDisabled();
    expect(within(bar).getByRole("button", { name: /Print labels/ })).not.toBeDisabled();
    expect(screen.queryByTestId("products-bulk-denied")).toBeNull();
  });

  it("drops the More menu when every item in it is hidden, and Merge without its right", async () => {
    perms.deny = new Set(["can_manage_inventory", "can_export_products", "can_merge_products"]);
    const bar = await selectBoth();
    expect(within(bar).queryByRole("button", { name: "More bulk actions" })).toBeNull();
    expect(within(bar).queryByRole("button", { name: /Merge/ })).toBeNull();
    expect(within(bar).getByRole("button", { name: /Print labels/ })).toBeTruthy();
  });

  it("no lock note for a role with every permission", async () => {
    const bar = await selectBoth();
    for (const name of [/Adjust qty/, /Adjust price/, /Archive/])
      expect(within(bar).getByRole("button", { name })).not.toBeDisabled();
    expect(within(bar).getByRole("button", { name: /Merge/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /Export/ })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Add barcodes/ })).not.toBeDisabled();
    expect(screen.queryByTestId("products-bulk-denied")).toBeNull();
  });
});

// Polish: Stock posting and Write off damaged stock call routes that need "Manage inventory"
// (POST /inventory/postings/*, POST /stock-docs/write-offs). Without it they're left out of the
// menu (owner rule 22 Dec 2026, like Orderry), and so is the Reorder list, which needs it too.
describe("Products › Actions menu", () => {
  const openActions = async () => {
    render(<MemoryRouter><InventoryHub /></MemoryRouter>);
    await screen.findByText("Screen");
    await userEvent.click(screen.getByRole("button", { name: "Actions" }));
  };

  it("hides stock posting, write-off and the reorder list without Manage inventory", async () => {
    // Orderry parity (9145981): write-off has its own right now; deny it too so it's hidden.
    perms.deny = new Set(["can_manage_inventory", "can_create_write_offs"]);
    await openActions();
    for (const name of [/^Stock posting$/, /Write off damaged stock/, /Reorder list/])
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByText(/Manage inventory/)).toBeNull();
    expect(screen.getByRole("button", { name: /Products to order for jobs/ })).not.toBeDisabled();
  });

  it("leaves them usable with the right", async () => {
    await openActions();
    for (const name of [/^Stock posting$/, /Write off damaged stock/]) {
      const item = screen.getByRole("button", { name });
      expect(item).not.toBeDisabled();
      expect(item).not.toHaveAttribute("title");
    }
  });
});
