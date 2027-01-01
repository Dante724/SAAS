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
