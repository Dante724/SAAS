// The customer drawer's Info tab edits the name, phone, email and notes after the customer exists:
// name required, the server's duplicate message shown as is, greyed with the reason without the edit right.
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
const STORED = { id: "c1", name: "Ana Diaz", phone: "+1 647 555 0101", email: "ana@example.test", notes: "Text first", balance: 0, order_count: 0, client_info_hidden: false };

let patches: any[] = [];
function open(client: Record<string, unknown> = STORED, patchReply?: () => Response) {
  patches = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (/\/clients\/c1$/.test(url)) {
      if (init?.method === "PATCH") { patches.push(JSON.parse(String(init.body))); return patchReply ? patchReply() : reply({ ok: true }); }
      return reply(client);
    }
    if (url.includes("/forms/layout")) return reply({ detail: "Not found" }, 404);   // default field order
    return reply({ items: [] });
  }));
  render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);
}

afterEach(() => { vi.unstubAllGlobals(); denied = []; });

describe("ClientDrawer edit fields", () => {
  it("edits the name, phone, email and notes and sends only those", async () => {
    open();
    fireEvent.change(await screen.findByLabelText(/^Name/), { target: { value: "Ana Ruiz" } });
    fireEvent.change(screen.getByLabelText("Phone number"), { target: { value: "+1 647 555 0202" } });
    fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "ana.ruiz@example.test" } });
    fireEvent.change(screen.getByLabelText("Notes"), { target: { value: "Call first" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ name: "Ana Ruiz", phone: "+1 647 555 0202", email: "ana.ruiz@example.test", notes: "Call first" });
  });

  it("a cleared phone is sent as empty, not left as it was", async () => {
    open();
    fireEvent.change(await screen.findByLabelText("Phone number"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ phone: null });
  });

  it("the name is required", async () => {
    open();
    fireEvent.change(await screen.findByLabelText(/^Name/), { target: { value: "  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter the customer's name")).toBeInTheDocument();
    expect(patches).toHaveLength(0);
  });

  it("shows the server's duplicate message as is", async () => {
    open(STORED, () => reply({ detail: { message: "Sam Ortiz already has this number.", hint: "Settings › Contacts › No duplicate phone numbers is on" } }, 409));
    fireEvent.change(await screen.findByLabelText("Phone number"), { target: { value: "+1 647 555 0199" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sam Ortiz already has this number.")).toBeInTheDocument();
  });

  it("without the edit right the details show as plain values, not fields, with no note", async () => {
    denied = ["can_create_clients"];
    open();
    await screen.findByText("Name");
    expect(screen.queryByLabelText(/^Name/)).toBeNull();
    expect(screen.queryByLabelText("Phone number")).toBeNull();
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(screen.queryByLabelText("Notes")).toBeNull();
    expect(screen.queryByText(/Create and edit contacts/)).toBeNull();
  });

  it("without the client info right, contact details stay hidden and the name stays editable", async () => {
    denied = ["can_view_client_info"];
    open({ ...STORED, phone: null, email: null, notes: null, client_info_hidden: true });
    expect(await screen.findByLabelText(/^Name/)).toBeEnabled();
    expect(screen.queryByLabelText("Phone number")).toBeNull();
    expect(screen.queryByText("Phone number")).toBeNull();
    expect(screen.queryByText("Email address")).toBeNull();
    expect(screen.queryByText("Hidden")).toBeNull();
  });
});
