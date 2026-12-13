// The customer drawer: new work order and new estimate both start from here, money actions are
// gated by the same permissions the server checks, and work order rows open the work order.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./CreateOrderDrawer", () => ({ default: ({ isEstimate }: { isEstimate?: boolean }) => <div data-testid="create">{isEstimate ? "estimate" : "work order"}</div> }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: null }) }));

import ClientDrawer from "./ClientDrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

function Where() { const l = useLocation(); return <div data-testid="where">{l.pathname + l.search}</div>; }

let calls: { url: string; method: string; body: any }[] = [];
const patches = () => calls.filter((c) => c.method === "PATCH" && /\/clients\/c1$/.test(c.url)).map((c) => c.body);

function open(extra: Record<string, unknown> = {}) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: (init?.method || "GET").toUpperCase(), body: init?.body ? JSON.parse(String(init.body)) : undefined });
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

  // QA H1: the billing details were loaded blank and an unrelated save sent them as null.
  it("shows the saved billing details and an unrelated save leaves them alone", async () => {
    open({ tax_id: "GB123", reg_no: "0987", billing_address: "1 Ledger Lane" });
    expect(await screen.findByDisplayValue("GB123")).toBeInTheDocument();
    expect(screen.getByDisplayValue("0987")).toBeInTheDocument();
    expect(screen.getByDisplayValue("1 Ledger Lane")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    const body = patches()[0];
    expect(body).not.toHaveProperty("tax_id");
    expect(body).not.toHaveProperty("reg_no");
    expect(body).not.toHaveProperty("billing_address");
  });

  it("sends a billing detail once it is changed, and null once it is cleared", async () => {
    open({ tax_id: "GB123", reg_no: "0987" });
    fireEvent.change(await screen.findByDisplayValue("GB123"), { target: { value: "GB999" } });
    fireEvent.change(screen.getByDisplayValue("0987"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).toMatchObject({ tax_id: "GB999", reg_no: null });
    expect(patches()[0]).not.toHaveProperty("billing_address");
  });
});
