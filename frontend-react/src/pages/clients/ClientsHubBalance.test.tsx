// 392 B1/B2: a supplier debt must not surface as ₹0 to a role without the supplier-money right.
// Contacts list shows "—" for a null (withheld) balance; the Suppliers list drops the Balance column.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({
  useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }),
  hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  M: () => null,
}));
// @zxing isn't installed in this worktree's node_modules (optional dep); stub the camera scanner so
// ClientsHub's transitive import of it doesn't break collection.
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));

import ClientsHub, { balanceText } from "./ClientsHub";

const reply = (body: unknown, type = "application/json") => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": type }), json: async () => body, text: async () => JSON.stringify(body), blob: async () => new Blob(["x"]) }) as Response;
// phone + email set on both so the only "—" in a row is the balance cell (empty fields show a dash too).
// phone/email/tier all set so the only "—" in a row is the balance cell (empty fields show a dash too).
const CLIENTS = [
  { id: "s", name: "SupCo", client_number: 11, phone: "111", email: "s@x.co", loyalty_tier: "gold", balance: null },
  { id: "c", name: "Cust", client_number: 12, phone: "222", email: "c@x.co", loyalty_tier: "gold", balance: 500 },
];
const SUPPLIERS = [{ id: "sup1", name: "Acme Parts", balance: 9200, lead_days: 3 }];

beforeEach(() => {
  perms.deny = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = String(url);
    if (u.includes("/suppliers")) return reply({ items: SUPPLIERS });
    if (/\/clients(\?|$)/.test(u)) return reply({ items: CLIENTS, total: CLIENTS.length });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function openSuppliers() {
  await userEvent.click(screen.getByRole("button", { name: "Suppliers" }));
  return screen.findByText("Acme Parts");
}

describe("Contacts/Suppliers balance redaction (B1/B2)", () => {
  it("Contacts list shows a dash, not ₹0, for a withheld balance", async () => {
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    const supRow = (await screen.findByText("SupCo")).closest("tr")!;
    expect(within(supRow).getByText("—")).toBeTruthy();         // null balance → dash
    const custRow = screen.getByText("Cust").closest("tr")!;
    expect(within(custRow).queryByText("—")).toBeNull();        // a real balance still shows
    expect(within(custRow).getByText(/500/)).toBeTruthy();
  });

  it("Suppliers list hides the Balance column without the supplier-money right", async () => {
    perms.deny = new Set(["can_view_purchase_price", "can_view_finance"]);
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await openSuppliers();
    expect(screen.queryByText("Balance")).toBeNull();           // no Balance header at all
    expect(screen.queryByText(/9,?200/)).toBeNull();            // and no figure leaks
  });

  it("Suppliers list keeps the Balance column with the finance right", async () => {
    perms.deny = new Set(["can_view_purchase_price"]);          // finance still allowed
    render(<MemoryRouter><ClientsHub /></MemoryRouter>);
    await openSuppliers();
    expect(screen.getByText("Balance")).toBeTruthy();
  });
});

// 392: the merge preview's combined balance. A withheld (null) total shows a neutral dash — never
// "Nothing owed", which would be false — while real figures read as owed / credit / nothing owed.
describe("balanceText", () => {
  it("shows a dash for a withheld (null) total", () => {
    expect(balanceText(null)).toBe("—");
    expect(balanceText(undefined)).toBe("—");
  });
  it("words real totals", () => {
    expect(balanceText(9200)).toContain("owed");
    expect(balanceText(-50)).toContain("credit");
    expect(balanceText(0)).toBe("Nothing owed");
  });
});
