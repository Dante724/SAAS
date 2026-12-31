// Several items on one new job: each filled item becomes a row, every one goes with the job in one
// request, and what the server refuses opens the item it is about. With the setting off, none of it shows.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const shop = vi.hoisted(() => ({ several: true }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => true, me: { several_items: shop.several } }), hasFeature: () => false }));
vi.mock("../../components/sense/Sense", () => ({ JobSuggestions: () => null }));
vi.mock("../../lib/autoPrint", () => ({ autoPrintForJob: async () => {} }));
vi.mock("../../components/AutoPrintPicker", () => ({ default: () => null }));
const sticker = vi.hoisted(() => ({ one: vi.fn(async () => true), all: vi.fn(async () => 1) }));
vi.mock("../../lib/itemSticker", () => ({ autoPrintSticker: sticker.one, autoPrintLabels: sticker.all }));

import CreateOrderDrawer from "./CreateOrderDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ANA = { id: "c1", name: "Ana" };
const OLD = { id: "d1", brand: "Nokia", model: "3310", serial: "N-1", client: ANA, owner_type: "client", same_client: true, exact: false, jobs: 1, recent_jobs: [] };
let bodies: any[] = [], given = 0, refuse: any = null, waitForNumber: Promise<void> | null = null;

beforeEach(() => {
  shop.several = true; bodies = []; given = 0; refuse = null; waitForNumber = null; sticker.one.mockClear(); sticker.all.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/orders") {
      bodies.push(JSON.parse(String(init.body)));
      return refuse ? reply({ detail: refuse }, 409) : reply({ id: "o1", order_number: "WO-1", device: { id: "d9", is_generated_serial: true } });
    }
    if (url === "/api/assets/generate-serial") { const n = ++given; if (waitForNumber) await waitForNumber; return reply({ serial: `PHO-00000${n}` }); }
    if (url.startsWith("/api/assets/lookup")) return reply({ items: new URL(url, "http://x").searchParams.get("q") ? [] : [OLD], more: false });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const start = () => { const u = userEvent.setup(); render(<MemoryRouter><CreateOrderDrawer prefillClient={ANA} onClose={() => {}} onCreated={() => {}} /></MemoryRouter>); return u; };
type U = ReturnType<typeof userEvent.setup>;
const box = () => document.getElementById("item-number") as HTMLInputElement;
const another = (u: U) => u.click(screen.getByRole("button", { name: /^Another/ }));
const generate = async (u: U, model: string) => {
  const n = given + 1;
  await u.click(screen.getByRole("button", { name: "Generate" })); await waitFor(() => expect(box()).toHaveValue(`PHO-00000${n}`));
  await u.type(screen.getByLabelText("Model"), model);
};
const save = (u: U) => u.click(screen.getByRole("button", { name: "Save and create another" }));

describe("several items on a new job", () => {
  it("each filled item becomes a row, and all go in one request with a number each", async () => {
    const u = start();
    expect(screen.queryByLabelText("What's wrong with it")).toBeNull();       // one item: the job's own complaint says it
    for (let i = 1; i <= 6; i++) {
      await generate(u, `Phone ${i}`);
      if (i > 1) await u.type(screen.getByLabelText("What's wrong with it"), `Fault ${i}`);
      if (i < 6) await another(u);
    }
    expect(screen.getByText("6 on this job")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Edit item 1, Phone 1, PHO-000001" }));     // back to the first, nothing lost
    expect(box()).toHaveValue("PHO-000001");
    await u.type(screen.getByLabelText("What's wrong with it"), "Fault 1");
    await save(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    const [b] = bodies, all = [b, ...b.more_items];
    expect(all.map((x) => x.asset_serial)).toEqual([1, 2, 3, 4, 5, 6].map((n) => `PHO-00000${n}`));
    expect(all.every((x) => x.asset_generate)).toBe(true);
    expect([b.item_complaint, ...b.more_items.map((x: any) => x.complaint)]).toEqual([1, 2, 3, 4, 5, 6].map((n) => `Fault ${n}`));
    await waitFor(() => expect(sticker.all).toHaveBeenCalledWith("o1", [0, 1, 2, 3, 4, 5]));      // one print, all six
    expect(sticker.one).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText(/^\d+ on this job/)).toBeNull());       // the next job starts with one
    expect(box()).toHaveValue("");
  }, 30000);

  it("an item needs its number before the next, and the same number twice is refused", async () => {
    const u = start();
    await another(u);
    expect(await screen.findByRole("alert")).toHaveTextContent("or tap Generate if it has none");
    await u.type(box(), "ab-12"); await another(u);
    expect(screen.queryByRole("alert")).toBeNull();
    await u.type(box(), "AB 12"); await another(u);
    expect(await screen.findByRole("alert")).toHaveTextContent("Item 1 on this work order has the same number");
    await save(u);
    expect(bodies).toHaveLength(0);
  });

  it("an item left empty is not sent", async () => {
    const u = start();
    await generate(u, "A"); await another(u); await save(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].more_items).toBeUndefined();
    await waitFor(() => expect(sticker.one).toHaveBeenCalledWith("d9"));
  });

  it("an item on file goes on once, and is not given a sticker by itself", async () => {
    const u = start();
    await generate(u, "A"); await another(u);
    await u.click(box()); await u.click(await screen.findByRole("option", { name: /Nokia 3310/ }));
    await another(u);
    await u.click(box()); await u.click(await screen.findByRole("option", { name: /Nokia 3310/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Nokia 3310 is already item 2");
    await save(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].client_id).toBe("c1");
    expect(bodies[0].more_items).toHaveLength(1);
    expect(bodies[0].more_items[0].device_id).toBe("d1");
    await waitFor(() => expect(sticker.all).toHaveBeenCalledWith("o1", [0]));
  });

  it("a refusal opens the item it is about", async () => {
    refuse = { message: "This number is taken.", item: 0 };
    const u = start();
    await generate(u, "A"); await another(u); await generate(u, "B"); await save(u);
    expect(await screen.findByRole("alert")).toHaveTextContent("Item 1: This number is taken.");
    expect(box()).toHaveValue("PHO-000001");
    expect(screen.getByRole("button", { name: /Edit item 2, B/ })).toBeInTheDocument();
  });

  it("removing one keeps the others; removing down to one is a plain form again", async () => {
    const u = start();
    await generate(u, "A"); await another(u); await generate(u, "B");
    await u.click(screen.getByRole("button", { name: "Remove item 2, B" }));
    expect(box()).toHaveValue("PHO-000001");
    expect(screen.queryByText(/^\d+ on this job/)).toBeNull();
  });

  it("a number that arrives late lands on the item it was asked for", async () => {
    const u = start();
    await generate(u, "A"); await another(u);
    let go = () => {}; waitForNumber = new Promise((r) => { go = r; });
    await u.type(screen.getByLabelText("Model"), "B");
    await u.click(screen.getByRole("button", { name: "Generate" }));
    await u.click(screen.getByRole("button", { name: /Edit item 1, A/ }));
    go();
    expect(await screen.findByRole("button", { name: "Edit item 2, B, PHO-000002" })).toBeInTheDocument();
    expect(box()).toHaveValue("PHO-000001");
  });

  it("with the setting off the form has none of it", async () => {
    shop.several = false;
    const u = start();
    await generate(u, "A");
    expect(screen.queryByRole("button", { name: /^Another/ })).toBeNull();
    await save(u);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(Object.keys(bodies[0])).not.toEqual(expect.arrayContaining(["more_items"]));
    expect(bodies[0]).not.toHaveProperty("item_complaint");
    expect(within(document.body).queryByText("What's wrong with it")).toBeNull();
  });
});
