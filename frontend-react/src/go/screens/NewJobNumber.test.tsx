// A number the shop already has can't be added again from the phone either: the job goes on that item.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", name: "Sam" }, can: () => true }) }));
import NewJob from "./NewJob";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers({ "Content-Type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body), clone() { return this; } }) as unknown as Response;
let bodies: any[] = [];
beforeEach(() => {
  bodies = [];
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/orders") {
      const b = JSON.parse(String(init.body)); bodies.push(b);
      return b.device_id ? reply({ id: "o1", order_number: "WO-1" })
        : reply({ detail: { code: "number_taken", asset_id: "d7", message: "That number is already on file: Yamaha GTX, owned by Bob. Pick it from the list to use it on this job." } }, 409);
    }
    if (url.startsWith("/api/clients")) return reply({ items: [{ id: "c1", name: "Ana", devices: [] }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("New job item number", () => {
  it("offers the item on file, and won't save an empty new device", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter initialEntries={["/new"]}><NewJob /></MemoryRouter>);
    await u.type(screen.getAllByRole("textbox")[0], "Ana");
    await u.click(await screen.findByRole("button", { name: /^Ana/ }));
    const create = () => screen.getAllByRole("button", { name: /^Create/ })[0];
    await u.click(create());
    expect(bodies).toHaveLength(0);
    await u.type(screen.getByLabelText("Serial number"), "SN1");
    await u.click(create());
    expect(await screen.findByText(/owned by Bob\.$/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Use this item" }));
    await u.click(create());
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({ client_id: "c1", device_id: "d7" });
  });
  it("lets you type letters in an IMEI, and the phone leaves the numbers as typed", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter initialEntries={["/new"]}><NewJob /></MemoryRouter>);
    await u.type(screen.getAllByRole("textbox")[0], "Ana");
    await u.click(await screen.findByRole("button", { name: /^Ana/ }));
    for (const name of ["IMEI", "Serial number"]) {
      const box = screen.getByLabelText(name);
      expect(box).not.toHaveAttribute("inputmode", "numeric");       // that keypad has no letters
      expect(box).toHaveAttribute("autocapitalize", "characters");
      expect(box).toHaveAttribute("autocorrect", "off");
    }
    await u.type(screen.getByLabelText("IMEI"), "A10000092968F2");
    await u.click(screen.getAllByRole("button", { name: /^Create/ })[0]);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ client_id: "c1", asset_imei: "A10000092968F2" });
  });
});
