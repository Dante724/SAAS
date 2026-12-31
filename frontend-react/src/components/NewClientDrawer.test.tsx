// The whole contact form: the shop's fields and rules, whose number it is, and never two contacts from one press.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
vi.mock("./Shell", () => ({ M: () => null }));
import NewClientDrawer from "./NewClientDrawer";
import Drawer from "./Drawer";
import DateField from "./DateField";
import { promptDialog } from "../lib/dialog";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const sys = (key: string, label: string, required = false, visible = true) => ({ ref: `sys:${key}`, kind: "system", key, label, visible, required });
let layout: any[], sent: { body: any; key: string | null }[], answer: () => Promise<Response>, owner: any;
beforeEach(() => {
  layout = [sys("notes", "Notes"), sys("source", "Lead source"), sys("phone", "Phone", true), sys("email", "Email"), sys("address", "Address")]; sent = []; owner = null;
  answer = async () => reply({ id: "n1", name: "Rohan" }, 201);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") { sent.push({ body: JSON.parse(String(init.body)), key: new Headers(init.headers).get("Idempotency-Key") }); return answer(); }
    if (url.startsWith("/api/forms/layout")) return reply({ items: layout });
    if (url.startsWith("/api/clients/by-phone")) return reply({ match: owner, in_use: !!owner });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = (props: any = {}) => {
  const on = { onClose: vi.fn(), onCreated: vi.fn() };
  render(<NewClientDrawer prefillName="Rohan" {...on} {...props} />);
  return { ...on, u: userEvent.setup() };
};
const name = () => screen.getByLabelText(/^Name/), phone = () => screen.getByLabelText(/^Phone/);

describe("the full contact form", () => {
  it("starts in Name, with phone and email next whatever the shop's order, and Enter adds", async () => {
    const { u, onCreated } = show();
    await screen.findByLabelText("Notes");
    expect(name()).toHaveFocus();
    const boxes = screen.getAllByRole("textbox").map((b) => (b as HTMLInputElement).labels?.[0]?.textContent);
    expect(boxes.slice(0, 4)).toEqual(["Name *", "Phone *", "Email", "Notes"]);
    await u.type(phone(), "5550199{Enter}");
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: "n1", name: "Rohan", phone: "5550199", email: null }, { name: "Rohan", phone: "5550199", email: "" }, null));
    expect(sent[0].body).toMatchObject({ name: "Rohan", phone: "5550199", client_type: "person" });
  });
  it("says what the shop requires and sends nothing", async () => {
    layout[1].required = true; const { u } = show(); await screen.findByLabelText("Notes");
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Fill in Lead source, Phone"); expect(sent).toHaveLength(0); expect(phone()).toHaveFocus();
    await u.type(phone(), "5550199"); await u.click(screen.getByRole("button", { name: "Add customer" })); expect(screen.getByRole("dialog").querySelector('[data-part="source"]')).toContainElement(document.activeElement as HTMLElement);
  });
  it("a double press sends one, and trying again sends the same key", async () => {
    let done!: (r: Response) => void; answer = () => new Promise((r) => { done = r; });
    const { u, onCreated } = show({ prefillPhone: "5550199" });
    await u.dblClick(screen.getByRole("button", { name: "Add customer" }));
    expect(sent).toHaveLength(1); done(reply({ detail: "Down." }, 500));
    expect(await screen.findByRole("alert")).toHaveTextContent("Down.");
    answer = async () => reply({ id: "n1" }, 201);
    await u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));
    expect(sent[0].key).toBeTruthy(); expect(sent[1].key).toBe(sent[0].key);
  });
  it("shows whose number it is, and offers them where they can be used", async () => {
    owner = { id: "c3", name: "Rohan Das" }; const onUse = vi.fn(); const { u } = show({ onUse });
    await u.type(phone(), "5550199");
    expect(await screen.findByText("Rohan Das already has this number.")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Use this customer" }));
    expect(onUse).toHaveBeenCalledWith(expect.objectContaining({ id: "c3" })); expect(sent).toHaveLength(0);
  });
  it("can't be closed while it saves, and a reply after it is gone chooses nobody", async () => {
    let done!: (r: Response) => void; answer = () => new Promise((r) => { done = r; });
    const on = { onClose: vi.fn(), onCreated: vi.fn() }, u = userEvent.setup(), { unmount } = render(<NewClientDrawer prefillName="Rohan" prefillPhone="5550199" {...on} />);
    await u.click(screen.getByRole("button", { name: "Add customer" })); expect(sent).toHaveLength(1);
    await u.keyboard("{Escape}"); for (const x of screen.getAllByRole("button", { name: "Close" })) await u.click(x);
    expect(on.onClose).not.toHaveBeenCalled();
    unmount(); done(reply({ id: "n1" }, 201)); await new Promise((r) => setTimeout(r, 20)); expect(on.onCreated).not.toHaveBeenCalled();
  });
  it("where nothing keeps what was typed, closing asks first", async () => {
    const { u, onClose } = show({ asks: true, prefillPhone: "5550199" }); await screen.findByLabelText("Notes");
    await u.type(screen.getByLabelText("Notes"), "Gate 4"); await u.click(screen.getByRole("button", { name: "Cancel" }));
    await u.click(await screen.findByRole("button", { name: "Keep editing" })); expect(onClose).not.toHaveBeenCalled(); expect(screen.getByLabelText("Notes")).toHaveValue("Gate 4");
    await u.keyboard("{Escape}"); await u.click(await screen.findByRole("button", { name: "Discard" })); await waitFor(() => expect(onClose).toHaveBeenCalled());
    cleanup(); const plain = show({ asks: true }); await plain.u.keyboard("{Escape}"); await waitFor(() => expect(plain.onClose).toHaveBeenCalled());
  });
  it("Escape in an open calendar or + Add option closes only that", async () => {
    const { u, onClose } = show(); render(<DateField value="" onChange={() => {}} ariaName="Birthday" />);
    await u.click(screen.getByRole("button", { name: /^Birthday/ })); await u.keyboard("{Escape}"); expect(onClose).not.toHaveBeenCalled();
    const asked = promptDialog("Name", { title: "New option" }); await screen.findByText("New option");
    await u.keyboard("{Escape}"); expect(await asked).toBeNull(); expect(onClose).not.toHaveBeenCalled();
  });
  it("Escape closes only this panel, whichever opened last, and hands back what was typed", async () => {
    const under = vi.fn(), over = vi.fn();
    const both = () => <Drawer label="Job" onClose={() => under()}><NewClientDrawer prefillName="Ro" onClose={(t) => over(t)} onCreated={() => {}} /></Drawer>;
    const { rerender } = render(both()); rerender(both());
    await userEvent.setup().keyboard("han{Escape}");
    expect(over).toHaveBeenCalledWith({ name: "Rohan", phone: "", email: "" }); expect(under).not.toHaveBeenCalled();
  });
});

describe("closed without adding", () => {
  const CARRIER = { id: "f1", field_key: "vat", field_label: "VAT group", field_type: "text", required: false };
  beforeEach(() => {
    layout.push({ ref: "cf:f1", kind: "custom", key: "vat", label: "VAT group", visible: true, required: false, field: CARRIER });
    const was = fetch as any;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => url.startsWith("/api/forms/entity-fields") ? reply({ items: [CARRIER] })
      : url.startsWith("/api/forms/autofill") ? reply({ values: { vat: "Standard" } }) : was(url, init)));
  });
  it("hands back every detail by name, and opens with it again", async () => {
    const { u, onClose } = show({ prefillPhone: "5550199" });
    await waitFor(() => expect(screen.getByLabelText("VAT group")).toHaveValue("Standard"));
    await u.type(screen.getByLabelText("Notes"), "Gate 4"); await u.type(screen.getByLabelText("City"), "Pune"); await u.click(screen.getByRole("radio", { name: "Company" }));
    await u.clear(screen.getByLabelText("VAT group")); await u.keyboard("{Escape}");
    const [typed, draft] = onClose.mock.calls[0];
    expect(typed).toEqual({ name: "Rohan", phone: "5550199", email: "" });
    expect(draft.typed).toEqual(["Company", "Address", "Notes"]);
    cleanup(); const again = show({ prefillName: "Rohan Co", prefillPhone: "5550199", draft });
    expect(await screen.findByLabelText("Notes")).toHaveValue("Gate 4"); expect(screen.getByLabelText("City")).toHaveValue("Pune");
    expect(screen.getByRole("radio", { name: "Company" })).toBeChecked(); expect(screen.getByLabelText(/^Company name/)).toHaveValue("Rohan Co");
    await new Promise((r) => setTimeout(r, 20)); expect(screen.getByLabelText("VAT group")).toHaveValue("");      // cleared by hand stays cleared
    await again.u.click(screen.getByRole("button", { name: "Add customer" }));
    await waitFor(() => expect(sent[0]?.body).toMatchObject({ name: "Rohan Co", client_type: "company", notes: "Gate 4", addr_city: "Pune" }));
  });
  it("what the shop's rules filled in is not something typed", async () => {
    const { u, onClose } = show(); await waitFor(() => expect(screen.getByLabelText("VAT group")).toHaveValue("Standard"));
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledWith({ name: "Rohan", phone: "", email: "" }, null);
  });
});
