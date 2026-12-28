// A unit's history names bins only while the shop uses them.
import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("./Shell", () => ({ M: () => null }));
vi.mock("../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ me: null, can: () => true }) }));
import SerialPassport from "./SerialPassport";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
afterEach(() => vi.unstubAllGlobals());

it.each([true, false])("a move between bins names them only with bins on (%s)", async (on) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(url.includes("/inventory-settings") ? { enable_bins: on } : {
    serial_number: "SN1", status: "in_stock", status_label: "In stock", product: { name: "Phone" }, where: {},
    history: [{ kind: "moved", at: null, label: "A1 → B1", ref_type: "bin_transfer" }, { kind: "received", at: null, label: "PO-7", ref_type: "po" }] })));
  render(<SerialPassport unitId="u1" onClose={() => {}} />);
  expect(await screen.findByText("Moved")).toBeInTheDocument();
  expect(screen.getByText(/PO-7/)).toBeInTheDocument();
  if (on) expect(await screen.findByText(/A1 → B1/)).toBeInTheDocument();
  else expect(screen.queryByText(/A1 → B1/)).toBeNull();
});
