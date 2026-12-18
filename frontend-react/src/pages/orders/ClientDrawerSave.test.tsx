// The customer drawer's Save sends only the fields that were loaded and then changed, so a field the
// server didn't return (or hid from this role) is never written back as blank.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: null }) }));

import ClientDrawer from "./ClientDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

const STORED = {
  id: "c1", name: "Ana Diaz", phone: "+1 647 555 0101", email: "ana@example.test", balance: 12, order_count: 1,
  tax_id: "TX-1", reg_no: "REG-1", billing_address: "1 Ledger Way", birthday: "1990-04-02",
  disc_services_mode: "pct", disc_services_value: 5, disc_materials_mode: "none", disc_materials_value: 0,
  custom_data: { colour: "red" }, client_info_hidden: false,
};

let patches: any[] = [];
function open(client: Record<string, unknown> | null) {
  patches = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (/\/clients\/c1$/.test(url)) {
      if (init?.method === "PATCH") { patches.push(JSON.parse(String(init.body))); return reply({ ok: true }); }
      return client ? reply(client) : reply({ detail: "boom" }, 500);
    }
    return reply({ items: [] });
  }));
  render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);
}

afterEach(() => { vi.unstubAllGlobals(); denied = []; });

describe("ClientDrawer save", () => {
  it("sends only the field that was edited", async () => {
    open(STORED);
    const tax = await screen.findByDisplayValue("TX-1");
    fireEvent.change(tax, { target: { value: "TX-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ tax_id: "TX-2" });
  });

  it("a save with no edits writes nothing", async () => {
    open(STORED);
    await screen.findByDisplayValue("TX-1");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Nothing to save");
    expect(patches).toHaveLength(0);
  });

  it("keeps fields the server did not return", async () => {
    const { tax_id: _t, reg_no: _r, billing_address: _b, ...older } = STORED;
    open(older);
    await screen.findByText("Ana Diaz");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Nothing to save");
    expect(patches).toHaveLength(0);
  });

  it("can't save when the customer didn't load", async () => {
    open(null);
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeDisabled());
    expect(patches).toHaveLength(0);
  });

  it("without the client info right, the details are greyed with the reason and never sent", async () => {
    denied = ["can_view_client_info"];
    open({ ...STORED, phone: null, email: null, tax_id: null, reg_no: null, billing_address: null, birthday: null,
      balance: null, disc_services_mode: null, disc_services_value: null, custom_data: null, client_info_hidden: true });
    await screen.findByText("Ana Diaz");
    expect(screen.getByLabelText("Tax ID")).toBeDisabled();
    expect(screen.getByLabelText("Registration number")).toBeDisabled();
    expect(screen.getAllByTestId("client-info-denied").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/View the contact info/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Nothing to save");
    expect(patches).toHaveLength(0);
  });
});
