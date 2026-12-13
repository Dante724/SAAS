// The customer drawer: new work order and new estimate both start from here, money actions are
// gated by the same permissions the server checks, and work order rows open the work order.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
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

// The client form's built-ins as Settings › Forms lists them, all shown.
const LAYOUT = ["phone", "email", "source", "loyalty_tier", "discount_card", "address", "notes"]
  .map((key) => ({ kind: "system", key, ref: key, label: key, visible: true, required: false }));
let patchReply: Response | null = null;
let holdClient = false;   // the client GET never answers (still loading)
let calls: { url: string; method: string; body: any }[] = [];
const patches = () => calls.filter((c) => c.method === "PATCH" && /\/clients\/c1$/.test(c.url)).map((c) => c.body);

function open(extra: Record<string, unknown> = {}) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: (init?.method || "GET").toUpperCase(), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (init?.method?.toUpperCase() === "PATCH" && patchReply) return patchReply;
    if (/\/clients\/c1$/.test(url) && holdClient) return new Promise<Response>(() => {});
    if (/\/clients\/c1$/.test(url)) return reply({ id: "c1", name: "Ana Diaz", balance: 0, order_count: 1, ...extra });
    if (url.includes("/forms/layout")) return reply({ items: LAYOUT });
    if (url.includes("/orders?client_id=c1")) return reply({ items: [{ id: "o9", order_number: "WO-00009", status: "in_repair", total: 50 }] });
    return reply({ items: [] });
  }));
  const onClose = vi.fn();
  render(<MemoryRouter initialEntries={["/clients"]}><Routes><Route path="*" element={<><ClientDrawer clientId="c1" onClose={onClose} /><Where /></>} /></Routes></MemoryRouter>);
  return onClose;
}

afterEach(() => { vi.unstubAllGlobals(); denied = []; patchReply = null; holdClient = false; });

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

  // QA H2: name, phone, email, loyalty tier, discount card and notes were shown read-only.
  const PROFILE = { name: "Ana Diaz", phone: "555-0100", email: "ana@shop.test", loyalty_tier: "silver", discount_card: "CARD-1", notes: "Prefers texts" };

  it("edits the customer's name, phone, email, tier, card and notes in one save", async () => {
    open(PROFILE);
    const name = await screen.findByRole("textbox", { name: "Name" });
    expect(name).toHaveValue("Ana Diaz");
    expect(screen.getByRole("textbox", { name: "Phone number" })).toHaveValue("555-0100");
    expect(screen.getByRole("textbox", { name: "Email address" })).toHaveValue("ana@shop.test");
    expect(screen.getByRole("combobox", { name: "Loyalty tier" })).toHaveValue("silver");
    expect(screen.getByRole("textbox", { name: "Discount card or member ID" })).toHaveValue("CARD-1");
    expect(screen.getByRole("textbox", { name: "Notes" })).toHaveValue("Prefers texts");
    fireEvent.change(name, { target: { value: "Ana María Díaz" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Phone number" }), { target: { value: "555-0199" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Loyalty tier" }), { target: { value: "gold" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Notes" }), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    const body = patches()[0];
    expect(body).toMatchObject({ name: "Ana María Díaz", phone: "555-0199", loyalty_tier: "gold", notes: null });
    // untouched fields are not written back
    expect(body).not.toHaveProperty("email");
    expect(body).not.toHaveProperty("discount_card");
  });

  it("an unrelated save sends none of the profile fields", async () => {
    open(PROFILE);
    await screen.findByRole("textbox", { name: "Name" });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    for (const k of Object.keys(PROFILE)) expect(patches()[0]).not.toHaveProperty(k);
  });

  it("won't save a blank name", async () => {
    open(PROFILE);
    fireEvent.change(await screen.findByRole("textbox", { name: "Name" }), { target: { value: "  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Name is required")).toBeInTheDocument();
    expect(patches()).toHaveLength(0);
  });

  it("shows the profile read-only without the right to edit customers", async () => {
    denied = ["can_create_clients"];
    open({ ...PROFILE, tax_id: "GB123" });
    expect(await screen.findByText("555-0100")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Name" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Phone number" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Loyalty tier" })).toBeNull();
    // nothing to save: no Save button, and billing, discounts and roles can't be changed
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.getByDisplayValue("GB123")).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "Services and labour discount" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Supplier" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();   // nothing to cancel: the footer just closes
  });

  it("keeps a stored tier the list doesn't have instead of showing Standard", async () => {
    open({ ...PROFILE, loyalty_tier: "platinum" });
    const tier = await screen.findByRole("combobox", { name: "Loyalty tier" });
    expect(tier).toHaveValue("platinum");
    expect(within(tier).getByRole("option", { name: "Platinum" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).not.toHaveProperty("loyalty_tier");
  });

  it("reads a stored tier without case", async () => {
    open({ ...PROFILE, loyalty_tier: "Gold" });
    expect(await screen.findByRole("combobox", { name: "Loyalty tier" })).toHaveValue("gold");
  });

  it("Save waits until the customer has loaded", async () => {
    holdClient = true;
    open();
    expect(await screen.findByRole("button", { name: "Save" })).toBeDisabled();
    expect(screen.queryByText("Name is required")).toBeNull();
  });

  it("after a save that stays open, the saved (trimmed) values are the new baseline", async () => {
    open(PROFILE);
    fireEvent.change(await screen.findByRole("textbox", { name: "Name" }), { target: { value: "  Ana B  " } });
    fireEvent.click(screen.getByRole("button", { name: "Supplier" }));   // turning on Supplier keeps the drawer open
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).toMatchObject({ name: "Ana B" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Ana B");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()[1]).not.toHaveProperty("name");
  });

  it("shows the shop's no-duplicate refusal and stays open", async () => {
    patchReply = { ok: false, status: 409, headers: new Headers(), json: async () => ({ detail: { message: "Ben Lee already has this number." } }),
      text: async () => JSON.stringify({ detail: { message: "Ben Lee already has this number." } }) } as Response;
    const onClose = open(PROFILE);
    fireEvent.change(await screen.findByRole("textbox", { name: "Phone number" }), { target: { value: "555-0199" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Ben Lee already has this number.")).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 800));
    expect(onClose).not.toHaveBeenCalled();
  });
});
