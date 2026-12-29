// The customer drawer: new work order and new estimate both start from here, money actions are
// gated by the same permissions the server checks, and work order rows open the work order.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
// @zxing is an optional dep absent from this worktree's node_modules; stub the scanner so the drawer's
// transitive import of it doesn't break test collection.
vi.mock("../../lib/cameraScan", () => ({ nativeDetector: async () => null, startCameraScan: async () => () => {} }));
vi.mock("./CreateOrderDrawer", () => ({ default: ({ isEstimate }: { isEstimate?: boolean }) => <div data-testid="create">{isEstimate ? "estimate" : "work order"}</div> }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: null }) }));

import ClientDrawer from "./ClientDrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

function Where() { const l = useLocation(); return <div data-testid="where">{l.pathname + l.search}</div>; }

function open(extra: Record<string, unknown> = {}) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (/\/clients\/c1$/.test(url)) return reply({ id: "c1", name: "Ana Diaz", balance: 0, order_count: 1, ...extra });
    if (url.includes("/orders?client_id=c1")) return reply({ items: [{ id: "o9", order_number: "WO-00009", status: "in_repair", total: 50 }] });
    return reply({ items: [] });
  }));
  const onClose = vi.fn();
  render(<MemoryRouter initialEntries={["/clients"]}><Routes><Route path="*" element={<><ClientDrawer clientId="c1" onClose={onClose} /><Where /></>} /></Routes></MemoryRouter>);
  return onClose;
}

afterEach(() => { vi.unstubAllGlobals(); denied = []; });

describe("ClientDrawer", () => {
  // 392 B3: a supplier-linked contact's balance is supplier money; the server sends null for a viewer
  // without the right. The Info tab hides the Account balance figure instead of reading null as ₹0.
  it("hides Account balance when it is withheld (null)", async () => {
    open({ balance: null, is_supplier: true });
    await screen.findByText("Ana Diaz");
    expect(screen.queryByText("Account balance")).toBeNull();
  });

  it("shows Account balance for an ordinary contact", async () => {
    open({ balance: 0 });
    expect(await screen.findByText("Account balance")).toBeInTheDocument();
  });

  it("says a contact was created from a call from created_from, not the lead source", async () => {
    open({ created_from: "call", source: "Yelp" });
    expect(await screen.findByText("Created from call")).toBeInTheDocument();
  });

  it("lets staff without Create tickets record a first lead source", async () => {
    denied = ["can_create_tickets"];
    open({ marketing: { source: null, campaign: null, medium: null } });
    expect(await screen.findByRole("button", { name: "Edit source" })).toBeEnabled();
  });

  it("offers a new estimate next to a new work order", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: /New estimate/ }));
    expect(screen.getByTestId("create")).toHaveTextContent("estimate");
  });

  it("hides actions the role can't use", async () => {
    denied = ["can_create_tickets", "can_create_estimates", "can_make_client_payments"];
    open();
    await screen.findByText("Ana Diaz");
    expect(screen.queryByRole("button", { name: /New work order/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /New estimate/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add credit" })).toBeNull();
  });

  it("a work order row opens that work order", async () => {
    const onClose = open();
    fireEvent.click(await screen.findByRole("tab", { name: /Work orders/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Open work order WO-00009" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/orders?open=o9");
    expect(onClose).toHaveBeenCalled();
  });
});
