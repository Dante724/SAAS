// Counting by typing: a bin's name picks the bin, and "Register unknown" is only ever ticked by hand.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import StocktakeDrawer from "./StocktakeDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let on = true;
let scans: any[] = [];

beforeEach(() => {
  on = true; scans = []; localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const p = new URL(url, "http://x").pathname.replace("/api", "");
    if (p === "/staff/inventory-settings") return reply({ enable_bins: on });
    if (p === "/stocktake/st1/lines") return reply({ id: "st1", status: "draft", kind: "partial", blind: false, by_bin: false, items: [], summary: { total: 0, counted: 0, uncounted: 0 } });
    if (p === "/stocktake/st1/scan") {
      const body = JSON.parse(String(init?.body)); scans.push(body);
      if (on && body.code === "A2") return reply({ ok: true, bin: { id: "b2", name: "A2" }, by_bin: true });
      if (body.register_unknown) return reply({ ok: true, part_id: "p", part_name: `Unknown item ${body.code}`, counted_qty: 1, is_unknown: true });
      return reply({ detail: `Nothing matches “${body.code}”. Tick “register unknown” to add it as a new product.` }, 404);
    }
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const open = async () => { render(<StocktakeDrawer id="st1" onClose={() => {}} onDone={() => {}} />); return screen.findByLabelText("Code to count"); };
const tick = () => screen.getByRole("checkbox", { name: /Register unknown/ });

it("never ticks Register unknown itself, so Enter twice creates nothing", async () => {
  const box = await open();
  await userEvent.type(box, "NOPE{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("Nothing matches");
  expect(tick()).not.toBeChecked();
  await userEvent.type(box, "{Enter}");            // the box is empty again: nothing to count
  await userEvent.type(box, "NOPE{Enter}");
  await waitFor(() => expect(scans).toHaveLength(2));
  expect(scans.map((s) => s.register_unknown)).toEqual([false, false]);
});

it("registers an unknown code once the person ticks it", async () => {
  const box = await open();
  await userEvent.click(tick());
  await userEvent.type(box, "NOPE{Enter}");
  expect(await screen.findByText(/Unknown item NOPE: 1 counted/)).toBeInTheDocument();
  expect(scans[0].register_unknown).toBe(true);
});

it("counts the next scans in the bin whose name was typed", async () => {
  const box = await open();
  await userEvent.type(box, "A2{Enter}");
  expect(await screen.findByText("In bin A2")).toBeInTheDocument();
  await userEvent.type(box, "SKU-1{Enter}");
  await waitFor(() => expect(scans[1]).toMatchObject({ code: "SKU-1", bin_id: "b2" }));
});

it("says nothing about bins when the shop doesn't use them", async () => {
  on = false;
  const box = await open();
  await userEvent.type(box, "A2{Enter}");
  await screen.findByRole("alert");
  expect(document.body.textContent).not.toMatch(/\bbins?\b/i);
});

/* A shop with one product, CABLE, and a server that does what `plan` says with each scan in turn. */
type Line = { id: string; part_id: string; part_name: string; system_qty: number; counted_qty: number | null; variance: number | null };
function shelf(plan: (() => Promise<Response> | Response)[], { lines = [], patch }: { lines?: Line[]; patch?: () => Response } = {}) {
  const at = { scans: [] as { body: any; key: string | null }[], posts: [] as any[] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const p = new URL(url, "http://x").pathname.replace("/api", "");
    if (p === "/stocktake/st1/lines") return reply({ id: "st1", status: "draft", kind: "full", blind: false, by_bin: false, items: lines, summary: {} });
    if (p === "/stocktake/st1/scan") {
      at.scans.push({ body: JSON.parse(String(init?.body)), key: new Headers(init?.headers).get("Idempotency-Key") });
      return plan.length ? plan.shift()!() : reply({ ok: true, part_id: "p", part_name: "Cable", counted_qty: 1 });
    }
    if (p.startsWith("/stocktake/st1/lines/") && patch) return patch();
    if (p === "/stocktake/st1/post") { at.posts.push(JSON.parse(String(init?.body))); return reply({ ok: true }); }
    return reply({ items: [] });
  }));
  return at;
}
const counts = (n: number) => () => reply({ ok: true, part_id: "p", part_name: "Cable", counted_qty: n });
const lost = () => { throw new TypeError("Failed to fetch"); };
const CABLE: Line = { id: "l1", part_id: "p", part_name: "Cable", system_qty: 3, counted_qty: 3, variance: 0 };
const btn = (name: string | RegExp) => screen.getByRole("button", { name });

it("keeps a failed scan on the screen when the next one of the same code counts, until it is tried again", async () => {
  const at = shelf([counts(1), lost, counts(2), counts(3)]);
  const box = await open();
  await userEvent.type(box, "CABLE{Enter}CABLE{Enter}CABLE{Enter}");
  expect(await screen.findByText(/Cable: 2 counted/)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("CABLE wasn't counted");
  await userEvent.click(btn("Try CABLE again"));
  expect(await screen.findByText(/Cable: 3 counted/)).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(at.scans).toHaveLength(4);
  expect(at.scans[3].key).toBe(at.scans[1].key);         // its answer was lost: the server must not count it twice
  expect(new Set(at.scans.map((s) => s.key)).size).toBe(3);
});

it("lists two failed scans of one code as two, and clears them one by one", async () => {
  shelf([lost, lost]);
  const box = await open();
  await userEvent.type(box, "CABLE{Enter}CABLE{Enter}");
  await waitFor(() => expect(screen.getAllByText("CABLE wasn't counted.")).toHaveLength(2));
  await userEvent.click(screen.getAllByRole("button", { name: "Clear CABLE" })[0]);
  expect(screen.getAllByText("CABLE wasn't counted.")).toHaveLength(1);
});

it("waits for the scans on their way before the count can be posted", async () => {
  let arrive = (_r: Response) => {};
  const at = shelf([() => new Promise<Response>((ok) => { arrive = ok; })], { lines: [CABLE] });
  const box = await open();
  await userEvent.type(box, "CABLE{Enter}");
  await userEvent.click(btn("Post count…"));
  expect(screen.queryByText(/Every line was counted/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Post and adjust stock" })).toBeNull();
  arrive(counts(4)());
  await userEvent.click(await screen.findByRole("button", { name: "Post and adjust stock" }));
  await waitFor(() => expect(at.posts).toHaveLength(1));
});

it("says on the post page which scans and typed counts are missing, and asks", async () => {
  const at = shelf([lost], { lines: [CABLE], patch: () => reply({ detail: "Someone is posting this count." }, 409) });
  const box = await open();
  await userEvent.type(box, "CABLE{Enter}");
  await screen.findByRole("alert");
  await userEvent.clear(screen.getByLabelText("Counted Cable"));
  await userEvent.type(screen.getByLabelText("Counted Cable"), "7");
  await userEvent.click(btn("Post count…"));
  const page = await screen.findByRole("group", { name: "Post this count" });
  await waitFor(() => expect(page).toHaveTextContent("CABLE wasn't counted"));
  expect(page).toHaveTextContent("Cable: your 7 isn't saved");
  expect(page).not.toHaveTextContent("Every line was counted");
  expect(screen.queryByRole("button", { name: "Post and adjust stock" })).toBeNull();
  expect(at.posts).toHaveLength(0);
  await userEvent.click(btn("Post without them"));
  await waitFor(() => expect(at.posts).toHaveLength(1));
});

/* A new count: the locations arrive when the test says so. */
function opening(places: (() => Promise<Response> | Response)[]) {
  const posts: any[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const p = new URL(url, "http://x").pathname.replace("/api", "");
    if (p === "/staff/locations") return places.length > 1 ? places.shift()!() : places[0]();
    if (p === "/stocktake" && init?.method === "POST") { posts.push(JSON.parse(String(init.body))); return reply({ id: "st1" }, 201); }
    if (p === "/stocktake/st1/lines") return reply({ id: "st1", status: "draft", kind: "full", blind: false, by_bin: false, items: [], summary: {} });
    return reply({ items: [] });
  }));
  render(<StocktakeDrawer onClose={() => {}} onDone={() => {}} />);
  return posts;
}
const SHOPS = () => reply({ items: [{ id: "a", name: "Main Shop" }] });

it("lets nobody start a count before the locations are there", async () => {
  let arrive = (_r: Response) => {};
  const posts = opening([() => new Promise<Response>((ok) => { arrive = ok; })]);
  expect(btn("Start count")).toBeDisabled();
  arrive(SHOPS());
  await waitFor(() => expect(btn("Start count")).toBeEnabled());
  await userEvent.click(btn("Start count"));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].location_id).toBe("a");
  expect(screen.queryByText("Pick a location.")).toBeNull();
});

it("says when the locations didn't load, and tries again", async () => {
  opening([() => reply({ detail: "down" }, 500), SHOPS]);
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load your locations.");
  expect(btn("Start count")).toBeDisabled();
  await userEvent.click(btn("Try again"));
  await waitFor(() => expect(btn("Start count")).toBeEnabled());
  expect(screen.queryByRole("alert")).toBeNull();
});
