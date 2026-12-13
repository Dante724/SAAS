// QA H4: a row on the Transfers tab opens the transfer; a step taken there refreshes the
// transfers list and the stock (before, rows did nothing and transfers stayed in Draft).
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

let calls: { method: string; url: string; body?: any }[] = [];
let status = "draft";
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const TR = () => ({ id: "t1", transfer_number: "TR-0007", status, from_location: "Main shop", to_location: "Back store",
  from_location_id: "locA", to_location_id: "locB", created_at: "2026-12-01T10:00:00", events: [],
  lines: [{ id: "l1", line_id: "l1", part_id: "p1", part_name: "Screen", qty: 4, qty_received: null, serials: [] }] });

beforeEach(() => {
  calls = []; status = "draft";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url: String(url), body });
    if (url === "/api/transfers" && method === "GET") return reply({ items: [TR()] });
    if (url === "/api/transfers/t1" && method === "GET") return reply(TR());
    if (url === "/api/transfers/t1/status") { status = body.status; return reply({ ok: true, status }); }
    if (/\/catalog\/products(\?|$)/.test(String(url))) return reply({ items: [], total: 0 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const gets = (re: RegExp) => calls.filter((c) => c.method === "GET" && re.test(c.url)).length;

describe("Inventory › Transfers tab", () => {
  it("opens a transfer from its row and refreshes the list and stock after a step", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><InventoryHub /></MemoryRouter>);
    await u.click(await screen.findByRole("button", { name: /More/ }));
    await u.click(screen.getByRole("menuitem", { name: /Transfers/ }));
    await u.click(await screen.findByText("Main shop"));
    expect(await screen.findByRole("dialog", { name: "Transfer TR-0007" })).toBeInTheDocument();
    const lists = gets(/^\/api\/transfers$/), stock = gets(/\/catalog\/products(\?|$)/);
    await u.click(await screen.findByRole("button", { name: /Mark ready to send/ }));
    await vi.waitFor(() => expect(gets(/^\/api\/transfers$/)).toBe(lists + 1));
    expect(gets(/\/catalog\/products(\?|$)/)).toBeGreaterThan(stock);
    await vi.waitFor(() => expect(screen.getAllByRole("row").some((r) =>        // the list row shows the new status
      /Main shop/.test(r.textContent || "") && /Ready/.test(r.textContent || ""))).toBe(true));
  });
});
