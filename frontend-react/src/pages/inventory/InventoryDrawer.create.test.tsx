// QA H5: a double click on "Create product & add stock" / "Create job kit" sends one create,
// carrying an Idempotency-Key; a retry after a failure reuses that key so the server can't
// make a second one.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: null, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
  hasFeature: () => true,
}));

import InventoryDrawer from "./InventoryDrawer";

let calls: { method: string; url: string; key?: string }[] = [];
let release: ((ok: boolean) => void) | null = null;
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; release = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, key: (init?.headers as Record<string, string> | undefined)?.["Idempotency-Key"] });
    if (method === "POST" && (url === "/api/catalog/products" || url === "/api/bundles")) {
      const ok = await new Promise<boolean>((r) => { release = r; });     // in flight while the second click lands
      return ok ? reply({ id: "new1" }, 201) : reply({ detail: "Server hiccup" }, 500);
    }
    if (url.startsWith("/api/forms/layout")) return reply({}, 500);
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const creates = (url: string) => calls.filter((c) => c.method === "POST" && c.url === url);

describe("Creating from the inventory drawer", () => {
  it("a double click on Create product & add stock sends one create with a key", async () => {
    const u = userEvent.setup();
    const closed = vi.fn();
    render(<InventoryDrawer kind="product" initial={{ name: "New screen", sell_price: 10 }} onClose={closed} />);
    const btn = await screen.findByRole("button", { name: "Create product & add stock" });
    await u.dblClick(btn);
    expect(creates("/api/catalog/products")).toHaveLength(1);
    expect(creates("/api/catalog/products")[0].key).toMatch(/^web-/);
    expect(btn).toBeDisabled();
    release!(true);
    await vi.waitFor(() => expect(closed).toHaveBeenCalledTimes(1));
    expect(creates("/api/catalog/products")).toHaveLength(1);
  });

  it("a retry after a failed product create reuses the same key", async () => {
    const u = userEvent.setup();
    render(<InventoryDrawer kind="product" initial={{ name: "New screen", sell_price: 10 }} onClose={() => {}} />);
    const btn = await screen.findByRole("button", { name: "Create product & add stock" });
    await u.click(btn);
    release!(false);
    await vi.waitFor(() => expect(btn).not.toBeDisabled());
    await u.click(btn);
    release!(true);
    const sent = creates("/api/catalog/products");
    expect(sent).toHaveLength(2);
    expect(sent[0].key).toMatch(/^web-/);
    expect(sent[1].key).toBe(sent[0].key);
  });

  it("a double click on Create job kit sends one create with a key", async () => {
    const u = userEvent.setup();
    const closed = vi.fn();
    render(<InventoryDrawer kind="bundle" onClose={closed}
      initial={{ name: "Screen kit", price_mode: "sum", components: [{ ref_type: "service", ref_id: "s1", qty: 1, name: "Labour", price: 30 }] }} />);
    const btn = await screen.findByRole("button", { name: "Create job kit" });
    await u.dblClick(btn);
    expect(creates("/api/bundles")).toHaveLength(1);
    expect(creates("/api/bundles")[0].key).toMatch(/^web-/);
    release!(true);
    await vi.waitFor(() => expect(closed).toHaveBeenCalledTimes(1));
    expect(creates("/api/bundles")).toHaveLength(1);
  });
});
