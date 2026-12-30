// The number box on a new job: it lists the customer's items, finds any item by number, fills in the
// customer from the item, and never lets an item go on a job without a number.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const perms = vi.hoisted(() => ({ manage: true }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (p: string) => p !== "can_manage_inventory" || perms.manage, me: null }), hasFeature: () => false }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));
const sticker = vi.hoisted(() => ({ auto: vi.fn(async () => true) }));
vi.mock("../../lib/itemSticker", () => ({ autoPrintSticker: sticker.auto }));

import CreateOrderDrawer from "./CreateOrderDrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const item = (id: string, brand: string, vin: string, owner: { id: string; name: string }, me: string | null, exact = false) => ({
  id, brand, model: "GTX", vin, client: owner, owner_type: "client", same_client: owner.id === me, exact, jobs: 1,
  recent_jobs: [{ id: "o9", order_number: "WO-9", status: "done", created_at: "2026-01-02T00:00:00" }] });
const ANA = { id: "c1", name: "Ana" }, BOB = { id: "c2", name: "Bob" };
let bodies: any[] = [], given = 0, lookups: string[] = [], down = false;

beforeEach(() => {
  bodies = []; given = 0; lookups = []; down = false; perms.manage = true; sticker.auto.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/orders") {
      const b = JSON.parse(String(init.body)); bodies.push(b);
      return reply({ id: "o1", order_number: "WO-1", device: { id: "d9", is_generated_serial: !!b.asset_generate } });
    }
    if (url === "/api/assets/generate-serial") return down ? ({ ok: false, status: 500, headers: new Headers(), json: async () => ({}), text: async () => "" }) as Response : reply({ serial: `DEV-00000${++given}` });
    if (url.startsWith("/api/assets/lookup")) {
      lookups.push(url);
      const p = new URL(url, "http://x").searchParams, me = p.get("client_id"), q = p.get("q");
      if (q === "VIN2") return reply({ items: [item("d2", "Honda", "VIN2", BOB, me, true)], more: false });
      return reply({ items: q ? [] : me === "c1" ? [item("d1", "Yamaha", "VIN1", ANA, me)] : [], more: false });
    }
    if (url.startsWith("/api/clients")) return reply({ items: [{ id: "c3", name: "Cy" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const open = (client: typeof ANA | null) => render(<MemoryRouter><CreateOrderDrawer prefillClient={client} onClose={() => {}} onCreated={() => {}} /></MemoryRouter>);
const box = () => document.getElementById("item-number") as HTMLInputElement;
const save = async (u: ReturnType<typeof userEvent.setup>) => {
  await u.click(screen.getByRole("button", { name: "Save and create another" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
};

describe("CreateOrderDrawer item number box", () => {
  it("lists the chosen customer's items and puts the job on the one picked", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.click(box());
    await u.click(await screen.findByRole("option", { name: /Yamaha GTX/ }));
    expect(screen.getByText("Yamaha GTX is on file, 1 past job.")).toBeInTheDocument();
    expect(box()).toHaveValue("VIN1");
    expect(screen.getByLabelText("Brand")).toHaveAttribute("readonly");      // an item on file is changed on the item
    await save(u);
    expect(bodies[0].device_id).toBe("d1");
    expect(bodies[0].asset_generate).toBeUndefined();
    expect(sticker.auto).not.toHaveBeenCalled();
  });

  it("choosing an item first fills in its customer", async () => {
    const u = userEvent.setup(); open(null);
    await u.type(box(), "VIN2");
    await u.click(await screen.findByRole("option", { name: /Honda GTX/ }));
    await save(u);
    expect(bodies[0]).toMatchObject({ client_id: "c2", device_id: "d2" });
  });

  it("another customer's item says whose it is; the owner changes only when ticked", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.type(box(), "VIN2");
    await u.click(await screen.findByRole("option", { name: /Bob/ }));
    expect(screen.getByText(/Owner: Bob/)).toBeInTheDocument();
    await u.click(screen.getByRole("checkbox", { name: "Ana is the new owner" }));
    await save(u);
    expect(bodies[0]).toMatchObject({ client_id: "c1", device_id: "d2", asset_new_owner: true });
  });

  it("staff without the permission can't change the owner", async () => {
    perms.manage = false;
    const u = userEvent.setup(); open(ANA);
    await u.type(box(), "VIN2");
    await u.click(await screen.findByRole("option", { name: /Bob/ }));
    expect(screen.queryByRole("checkbox", { name: /new owner/ })).toBeNull();
    await save(u);
    expect(bodies[0].asset_new_owner).toBeUndefined();
  });

  it("needs a number; Generate gives one and prints its sticker", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.click(screen.getByRole("button", { name: "Create work order" }));
    expect(bodies).toHaveLength(0);
    expect(screen.getByRole("alert")).toHaveTextContent(/tap Generate/);
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(box()).toHaveValue("DEV-000001"));
    await save(u);
    expect(bodies[0]).toMatchObject({ asset_generate: true, asset_serial: "DEV-000001", device_id: null });
    expect(sticker.auto).toHaveBeenCalledWith("d9");
  });

  it("Generate shows the number at once, and another tap gives a different one", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(box()).toHaveValue("DEV-000001"));
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(box()).toHaveValue("DEV-000002"));
    expect(lookups.filter((l) => l.includes("DEV"))).toEqual([]);     // it's new: nothing to look for
    await save(u);
    expect(bodies[0]).toMatchObject({ asset_generate: true, asset_serial: "DEV-000002" });
  });

  it("typing over a generated number makes it the item's own", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(box()).toHaveValue("DEV-000001"));
    await u.clear(box()); await u.type(box(), "SN77"); await u.tab();
    expect(await screen.findByText(/New item\. Number:/)).toBeInTheDocument();
    await save(u);
    expect(bodies[0]).toMatchObject({ asset_serial: "SN77" });
    expect(bodies[0].asset_generate).toBeUndefined();
  });

  it("says so when no number could be fetched, and keeps what was typed", async () => {
    down = true;
    const u = userEvent.setup(); open(null);
    await u.type(box(), "SN77"); await u.click(screen.getByRole("button", { name: "Generate" }));
    expect(await screen.findByText(/Couldn't get a number/)).toBeInTheDocument();
    expect(box()).toHaveValue("SN77");
  });

  it("leaving the box before the answer arrives still uses the item on file, and only for that exact text", async () => {
    const u = userEvent.setup(); open(null);
    await u.type(box(), "VIN2"); await u.tab();
    expect(await screen.findByText(/Honda GTX is on file/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Clear" }));
    // now the start of the same text is on file but what was typed is not
    await u.type(box(), "VIN2"); await screen.findByText("Already on file");
    await u.type(box(), "7"); await u.tab();
    expect(await screen.findByText(/New item\. Number:/)).toBeInTheDocument();
    expect(screen.queryByText(/is on file/)).toBeNull();
  });

  it("the customer an item brought leaves with it; one staff chose stays", async () => {
    const u = userEvent.setup(); open(null);
    await u.type(box(), "VIN2");
    await u.click(await screen.findByRole("option", { name: /Honda GTX/ }));
    expect(screen.getAllByText("Bob").length).toBeGreaterThan(0);
    await u.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.queryByText("Bob")).toBeNull();
    expect(screen.getByRole("combobox", { name: "Find a customer" })).toBeInTheDocument();
  });

  it("changing the customer after picking says whose item it is", async () => {
    const u = userEvent.setup(); open(ANA);
    await u.click(box());
    await u.click(await screen.findByRole("option", { name: /Yamaha GTX/ }));
    await u.click(screen.getByRole("button", { name: "Change" }));
    await u.type(screen.getByRole("combobox", { name: "Find a customer" }), "Cy");
    await u.click(await screen.findByRole("option", { name: /^Cy/ }));
    expect(screen.getByText(/Owner: Ana/)).toBeInTheDocument();
  });
});
