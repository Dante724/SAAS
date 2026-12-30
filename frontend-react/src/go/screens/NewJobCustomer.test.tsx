// The customer rule on the phone: the job type's own form decides, exactly as on the web.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", name: "Sam" }, can: () => true }) }));
import NewJob from "./NewJob";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "Content-Type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body), clone() { return this; } }) as unknown as Response;
let bodies: any[] = [], required = true, fields: any[] = [];
beforeEach(() => {
  bodies = []; required = true; fields = [];
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/orders") { bodies.push(JSON.parse(String(init.body))); return reply({ id: "o1", order_number: "WO-1" }); }
    if (url === "/api/forms/types") return reply({ items: [{ id: "t1", name: "Repair" }] });
    if (url.startsWith("/api/forms/layout")) return reply({ items: [{ kind: "system", key: "client", visible: true, required }, ...fields] });
    if (url.startsWith("/api/clients")) return reply({ items: [{ id: "c1", name: "Ana", devices: [{ id: "d1", brand: "Apple", model: "iPad" }] }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = () => { render(<MemoryRouter initialEntries={["/new"]}><NewJob /></MemoryRouter>); return userEvent.setup(); };
const create = () => screen.getAllByRole("button", { name: /^Create/ })[0];

describe("New job customer", () => {
  it("asks for one before sending, and goes on once chosen", async () => {
    const u = show();
    expect(await screen.findByText("required")).toBeInTheDocument();
    expect(screen.queryByText(/add the customer later/)).toBeNull();
    await u.click(create());
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a customer first, or add a new one.");
    expect(screen.getByLabelText("Find a customer")).toHaveFocus();
    expect(bodies).toHaveLength(0);
    await u.type(screen.getByLabelText("Find a customer"), "Ana");
    await u.click(await screen.findByRole("button", { name: /^Ana/ }));
    await u.click(create());
    await waitFor(() => expect(bodies[0]).toMatchObject({ client_id: "c1", type_id: "t1" }));
  });

  it("a job type that made it optional can go without", async () => {
    required = false;
    const u = show();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/forms/layout"), expect.anything()));
    expect(screen.getByText("Leave empty to add the customer later.")).toBeInTheDocument();
    await u.click(create());
    await waitFor(() => expect(bodies).toHaveLength(1));
  });
});

describe("New job passcode", () => {
  const pick = async (u: ReturnType<typeof show>) => {
    await u.type(await screen.findByLabelText("Find a customer"), "Ana");
    await u.click(await screen.findByRole("button", { name: /^Ana/ }));
  };
  beforeEach(() => { fields = [{ kind: "custom", key: "passcode", label: "Passcode", visible: true, require: "intake", field: { field_type: "text", locked_code: true } }]; });

  it("is hidden while typed, and goes to the device's locked field", async () => {
    const u = show(); await pick(u);
    const box = await screen.findByLabelText("Passcode");
    expect(box).toHaveAttribute("type", "password"); expect(box).toHaveAttribute("autocomplete", "off");
    expect(screen.getByText("Kept locked on the device. Only staff who are allowed can see it.")).toBeInTheDocument();
    await u.type(box, "4821");
    await u.click(screen.getByRole("button", { name: "Show passcode" })); expect(box).toHaveAttribute("type", "text");
    await u.click(create());
    await waitFor(() => expect(bodies[0]?.device_passcode).toBe("4821"));
    expect(bodies[0].custom_data).toBeUndefined();
  });

  it("a device on file may have one already: the server says if it doesn't", async () => {
    const u = show(); await pick(u); await screen.findByLabelText("Passcode");
    await u.click(create());
    await waitFor(() => expect(bodies).toHaveLength(1));
  });
});
