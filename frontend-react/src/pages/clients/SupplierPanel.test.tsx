// 392 B4: the supplier statement is supplier money / the finance ledger. A viewer without the
// supplier-money right sees no statement card; Record payment needs the expenses right; a failed
// ledger load says so rather than "Nothing here yet".
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  M: () => null,
}));

import SupplierPanel from "./SupplierPanel";

const reply = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 403, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let ledgerFails = false;
const ENTRIES = [{ id: "e1", entry_type: "po", amount: -9200, note: "PO on credit", created_at: "2026-12-01" }];

beforeEach(() => {
  perms.deny = new Set();
  ledgerFails = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = String(url);
    if (u.includes("/ledger")) return ledgerFails ? Promise.reject(new Error("network")) : reply({ supplier_balance: 9200, entries: ENTRIES });
    if (u.includes("/performance")) return reply({ total_pos: 0 });
    if (u.includes("/cash/accounts")) return reply({ items: [] });
    if (u.endsWith("/suppliers")) return reply({ items: [{ id: "sup1", name: "Acme Parts", balance: 9200 }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("SupplierPanel statement gating (B4)", () => {
  it("hides the whole statement card without the supplier-money right", async () => {
    perms.deny = new Set(["can_view_purchase_price", "can_view_finance"]);
    render(<SupplierPanel supplierId="sup1" />);
    await screen.findByText("Contact person");                    // panel mounted
    expect(screen.queryByText(/Statement/)).toBeNull();
    expect(screen.queryByText("Record payment")).toBeNull();
    expect(screen.queryByText(/Nothing here yet/)).toBeNull();
  });

  it("shows the statement and Record payment for a finance role that can record expenses", async () => {
    render(<SupplierPanel supplierId="sup1" />);
    expect(await screen.findByText("Statement: what we owe")).toBeTruthy();
    expect(screen.getByText("Record payment")).toBeTruthy();
    expect(await screen.findByText("PO on credit")).toBeTruthy();  // the ledger entry
  });

  it("hides Record payment when the role can't record expenses", async () => {
    perms.deny = new Set(["can_create_expenses"]);
    render(<SupplierPanel supplierId="sup1" />);
    expect(await screen.findByText("Statement: what we owe")).toBeTruthy();
    expect(screen.queryByText("Record payment")).toBeNull();
  });

  it("says the statement couldn't load on a network error, not 'Nothing here yet'", async () => {
    ledgerFails = true;
    render(<SupplierPanel supplierId="sup1" />);
    expect(await screen.findByText(/Couldn't load the statement/)).toBeTruthy();
    expect(screen.queryByText(/Nothing here yet/)).toBeNull();
  });
});
