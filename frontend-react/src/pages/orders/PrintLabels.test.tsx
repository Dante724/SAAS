// "Print labels" on a job: a label for each item, as a barcode or a QR code, and what is shown is what prints.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const printed: string[] = [];
vi.mock("../../lib/safeHtml", async (orig) => ({ ...(await orig<any>()), printHtmlInFrame: (h: string) => { printed.push(h); } }));
import PrintLabels from "./PrintLabels";
import { autoPrintLabels } from "../../lib/itemSticker";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const row = (n: number, x: object = {}) => ({ id: `i${n}`, asset_id: `a${n}`, name: `Phone ${n}`, number: `PHO-${n}`, bar: `<p>bar ${n}</p>`, qr: `<p>qr ${n}</p>`, code: "<svg/>", ...x });
let rows: any[], auto: boolean;
beforeEach(() => {
  printed.length = 0; auto = true;
  rows = [row(1), row(2, { bar: null, number: "1HGCM82633A004352" }), row(3, { asset_id: null, number: null, bar: null, qr: null, name: "Charger" })];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/items/i3/number")) { rows = [rows[0], rows[1], row(3, { name: "Charger" })]; return reply({ items: [] }); }
    if (url.includes("inventory-settings")) return reply({ asset_sticker_auto: auto });
    return reply({ items: rows, css: ".lab{}" });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = (canNumber = true) => { const close = vi.fn(), numbered = vi.fn(); render(<PrintLabels orderId="o1" canNumber={canNumber} onClose={close} onNumbered={numbered} />); return { close, numbered, u: userEvent.setup() }; };

describe("Print labels", () => {
  it("prints the ticked items, as many copies as asked, in the kind chosen", async () => {
    const { u, close } = show();
    expect(await screen.findByRole("button", { name: "Print 1 label" })).toBeInTheDocument();       // one fits as a barcode
    expect(screen.getByText(/too long for a barcode/)).toBeInTheDocument();
    await u.click(screen.getByRole("radio", { name: "QR code" }));
    expect(screen.queryByText(/too long/)).toBeNull();
    const copies = screen.getByRole("spinbutton", { name: "Copies of each" });
    await u.clear(copies); await u.type(copies, "3");
    expect(screen.getByRole("button", { name: "Print 6 labels" })).toBeInTheDocument();
    await u.click(screen.getByRole("checkbox", { name: "1. Phone 1" }));
    await u.click(screen.getByRole("button", { name: "Print 3 labels" }));
    expect(printed).toHaveLength(1);
    expect(printed[0].match(/qr 2/g)).toHaveLength(3);
    expect(printed[0]).not.toContain("qr 1");
    expect(close).toHaveBeenCalled();
  });
  it("three labels side by side only where three real-size labels fit", async () => {
    show();
    const list = (await screen.findAllByRole("listitem"))[0].parentElement!;
    expect(list.className).toMatch(/sm:grid-cols-2 md:grid-cols-3/);      // a label is 189px wide; three need 751px
  });
  it("an item that is only a name can be given a number there", async () => {
    const { u, numbered } = show();
    await u.click(await screen.findByRole("button", { name: "Generate" }));
    expect(await screen.findByRole("button", { name: "Print 2 labels" })).toBeInTheDocument();
    expect(numbered).toHaveBeenCalled();
  });
  it("a role that can't add items isn't offered that", async () => {
    show(false);
    expect(await screen.findByText(/no number yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Generate" })).toBeNull();
  });
  it("at intake the new numbers print together, and only while that is switched on", async () => {
    expect(await autoPrintLabels("o1", [0, 1, 2])).toBe(2);
    expect(printed).toHaveLength(1);
    expect(printed[0]).toContain("qr 1"); expect(printed[0]).toContain("qr 2");
    auto = false;
    expect(await autoPrintLabels("o1", [0])).toBe(0);
    await waitFor(() => expect(printed).toHaveLength(1));
  });
});
