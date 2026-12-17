// QA 12-13 bug 5 / W3: a double-click on the create button made two products (or two job kits);
// and "Create product & add stock" added no stock, so it now says what it does.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: null, loading: false, can: () => true, fmt: (n: number) => `${n}`, refresh: async () => {} }),
  hasFeature: () => true,
}));

import InventoryDrawer from "./InventoryDrawer";

let posts: { url: string; key: string | null }[] = [];
let release: () => void = () => {};
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if ((init?.method || "GET") === "POST") {
      posts.push({ url, key: new Headers(init?.headers as any).get("Idempotency-Key") });
      await new Promise<void>((r) => { release = r; });
      return reply({ id: "new1" }, 201);
    }
    if (url.startsWith("/api/catalog/categories")) return reply({ tree: [] });
    if (url.startsWith("/api/forms/layout")) return reply({}, 500);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Create once", () => {
  it("a new product's button says Create product, and a double-click posts once with a key", async () => {
    const u = userEvent.setup();
    const onClose = vi.fn();
    render(<InventoryDrawer kind="product" initial={{ name: "Screen" }} onClose={onClose} />);
    expect(screen.queryByRole("button", { name: /add stock/i })).toBeNull();
    await u.dblClick(await screen.findByRole("button", { name: "Create product" }));
    expect(posts.map((p) => p.url)).toEqual(["/api/catalog/products"]);
    expect(posts[0].key).toBeTruthy();
    expect(screen.getByRole("button", { name: "Creating…" })).toBeDisabled();
    release();
    await vi.waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(posts).toHaveLength(1);
  });

  it("a double-click on Create job kit posts once with a key", async () => {
    const u = userEvent.setup();
    render(<InventoryDrawer kind="bundle" initial={{ name: "Kit", components: [{ ref_type: "service", ref_id: "s1", name: "Labour", qty: 1 }] }} onClose={() => {}} />);
    await u.dblClick(await screen.findByRole("button", { name: "Create job kit" }));
    expect(posts.map((p) => p.url)).toEqual(["/api/bundles"]);
    expect(posts[0].key).toBeTruthy();
    release();
  });

  it("a retry after a failure reuses the form's key", async () => {
    const u = userEvent.setup();
    let n = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if ((init?.method || "GET") === "POST") { posts.push({ url, key: new Headers(init?.headers as any).get("Idempotency-Key") }); n++; return n === 1 ? reply({ detail: "Server busy" }, 503) : reply({ id: "p" }, 201); }
      if (url.startsWith("/api/forms/layout")) return reply({}, 500);
      return reply({ items: [], tree: [] });
    }));
    render(<InventoryDrawer kind="product" initial={{ name: "Screen" }} onClose={() => {}} />);
    await u.click(await screen.findByRole("button", { name: "Create product" }));
    await screen.findByRole("button", { name: "Create product" });
    await u.click(screen.getByRole("button", { name: "Create product" }));
    await vi.waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0].key).toBe(posts[1].key);
  });
});
