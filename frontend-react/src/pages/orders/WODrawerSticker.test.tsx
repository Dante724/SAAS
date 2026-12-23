// QA 21 Dec 2026 (L5): the bench sticker printed the status as its raw key ("in repair") and "—" for
// an empty complaint. It prints the status by name, leaves empty fields out, and carries the job's
// barcode so scanning the sticker on the shelf opens the job.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const printed: string[] = [];
vi.mock("../../lib/safeHtml", async (orig) => ({ ...(await orig<any>()), printHtmlInFrame: (h: string) => { printed.push(h); } }));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [{ id: "s1", key: "in_repair", name: "In repair", status_group: "in_progress", color: "#2563eb", sort_order: 1 }];
let barcodeFails = false;
const order: any = { id: "o1", order_number: "WO-00012", status: "in_repair", client: { name: "Dana", phone: "+1 555" }, lines: [], total: 40, complaint: "" };

beforeEach(() => {
  printed.length = 0; barcodeFails = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.includes("/documents/order-barcode/o1")) return barcodeFails ? reply({ detail: "x" }, 500) : reply({ code: "WO-00012", svg: "<svg data-bc='1'></svg>" });
    if (url.endsWith("/orders/o1")) return reply(order);
    if (url.includes("/orders/o1/items")) return reply({ enabled: false, items: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function printSticker() {
  const u = userEvent.setup();
  render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
  await u.click((await screen.findAllByRole("button", { name: "Print sticker" }))[0]);
  await vi.waitFor(() => expect(printed).toHaveLength(1));
  return printed[0];
}

describe("WODrawer bench sticker", () => {
  it("prints the status by name, leaves empty fields out, and carries the job's barcode", async () => {
    const html = await printSticker();
    expect(html).toContain(">In repair<");
    expect(html).not.toContain("in repair");
    expect(html).not.toContain("—");
    expect(html).not.toContain("Complaint");             // nothing to say: no label either
    expect(html).not.toContain("No device");
    expect(html).toContain("<svg data-bc='1'></svg>");
  });
  it("still prints when the barcode can't be fetched", async () => {
    barcodeFails = true;
    const html = await printSticker();
    expect(html).toContain("WO-00012");
    expect(html).not.toContain("<svg");
  });
});
