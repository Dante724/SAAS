// B-01 hole: Scan to stock must let a never-costed item be received. Price-visible staff get an
// optional cost box and send unit_cost; staff who can't see prices get no box and a message they can
// act on instead of the raw "enter a cost" refusal they can't satisfy.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const perms = vi.hoisted(() => ({ denied: new Set<string>() }));
vi.mock("../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Pat" }, can: (c?: string) => !c || !perms.denied.has(c) }),
}));
vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
vi.mock("./Dialog", () => ({ default: ({ children }: any) => <div data-dialog>{children}</div> }));
vi.mock("./ScanButton", () => ({ default: () => <button type="button">camera</button> }));
vi.mock("./TeklySelect", () => ({
  default: ({ value, onChange, children }: any) => <select value={value} onChange={onChange}>{children}</select>,
}));
vi.mock("../lib/notice", () => ({ loadFailed: () => () => {} }));

import ScanStockPanel from "./ScanStockPanel";

const reply = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, headers: new Headers(),
     json: async () => body, text: async () => JSON.stringify(body) }) as Response;

let posts: { url: string; body: any }[] = [];
function stub(onScan: (body: any) => Response) {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/staff/locations")) return reply({ items: [{ id: "L1", name: "Main" }] });
    if (url.includes("/inventory/scan-adjust")) {
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      posts.push({ url, body });
      return onScan(body);
    }
    return reply({ ok: true });
  }));
}

beforeEach(() => { perms.denied = new Set(); });
afterEach(() => { vi.unstubAllGlobals(); });

async function open() {
  render(<ScanStockPanel onClose={() => {}} />);
  await screen.findByRole("option", { name: "Main" });   // locations loaded, loc defaulted to L1
}

describe("Scan to stock — cost for never-costed items", () => {
  it("shows the cost box to a price-visible role and sends unit_cost", async () => {
    stub(() => reply({ part_name: "Widget", qty_available: 5 }));
    await open();
    const costBox = screen.getByPlaceholderText("avg");
    fireEvent.change(costBox, { target: { value: "12" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 5 on hand/);
    expect(posts).toHaveLength(1);
    expect(posts[0].body.unit_cost).toBe(12);
    expect(posts[0].body.code).toBe("ABC");
  });

  it("hides the cost box from a no-price role and never sends unit_cost", async () => {
    perms.denied = new Set(["can_view_purchase_price"]);
    stub(() => reply({ part_name: "Widget", qty_available: 3 }));
    await open();
    expect(screen.queryByPlaceholderText("avg")).toBeNull();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 3 on hand/);
    expect(posts[0].body).not.toHaveProperty("unit_cost");
  });

  it("turns the no-earlier-cost refusal into a message a no-price role can act on", async () => {
    perms.denied = new Set(["can_view_purchase_price"]);
    stub(() => reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    const msg = await screen.findByText(/Ask someone who can set prices/i);
    expect(msg).toBeTruthy();
    // the raw refusal (and its "enter 0 on purpose" wording) is not shown to this role
    expect(screen.queryByText(/enter 0 on purpose/i)).toBeNull();
  });

  it("tells a price-visible role to type a cost on the same refusal", async () => {
    stub(() => reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/type a unit cost above/i);
  });

  it("clears the cost after a successful scan so the next item isn't booked at it (#1)", async () => {
    stub(() => reply({ part_name: "Widget", qty_available: 5 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "12.5" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 5 on hand/);
    // the cost box is cleared back to blank after a success
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("");
    // a second scan with nothing typed must NOT inherit 12.5
    fireEvent.change(code, { target: { value: "DEF" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0].body.unit_cost).toBe(12.5);
    expect(posts[1].body.code).toBe("DEF");
    expect(posts[1].body).not.toHaveProperty("unit_cost");
  });

  it("keeps the code and cost after a refusal, so a second scan retries with them (#3)", async () => {
    let n = 0;
    stub(() => (++n === 1)
      ? reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422)
      : reply({ part_name: "Widget", qty_available: 2 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "9" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/type a unit cost above/i);     // refused
    // code and cost stay put — no need to re-scan or re-type
    expect((screen.getByPlaceholderText("SKU / barcode") as HTMLInputElement).value).toBe("ABC");
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("9");
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 2 on hand/);
    expect(posts).toHaveLength(2);
    expect(posts[1].body.code).toBe("ABC");
    expect(posts[1].body.unit_cost).toBe(9);
  });
});
