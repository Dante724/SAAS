// B-01 hole: Scan to stock must let a never-costed item be received. Price-visible staff get an
// optional cost box and send unit_cost; staff who can't see prices get no box and a message they can
// act on instead of the raw "enter a cost" refusal they can't satisfy.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";

const perms = vi.hoisted(() => ({ denied: new Set<string>() }));
// Capture the latest onScan the component hands the camera button, so a test can fire a camera scan
// the way ScanButton would: ScanStockPanel's onScan does setCode(c) + post(c) in the same step.
const camera = vi.hoisted(() => ({ onScan: null as null | ((c: string) => void) }));
vi.mock("../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Pat" }, can: (c?: string) => !c || !perms.denied.has(c) }),
}));
vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
vi.mock("./Dialog", () => ({ default: ({ children }: any) => <div data-dialog>{children}</div> }));
vi.mock("./ScanButton", () => ({ default: ({ onScan }: any) => { camera.onScan = onScan; return <button type="button">camera</button>; } }));
const fireCamera = (c: string) => act(async () => { camera.onScan!(c); });
vi.mock("./TeklySelect", () => ({
  default: ({ value, onChange, children }: any) => <select value={value} onChange={onChange}>{children}</select>,
}));
vi.mock("../lib/notice", () => ({ loadFailed: () => () => {} }));

import ScanStockPanel from "./ScanStockPanel";

const reply = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, headers: new Headers(),
     json: async () => body, text: async () => JSON.stringify(body) }) as Response;

let posts: { url: string; body: any }[] = [];
function stub(onScan: (body: any) => Response) {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/staff/locations")) return reply({ items: [{ id: "L1", name: "Main" }] });
    if (url.includes("/inventory/scan-adjust")) {
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      posts.push({ url, body });
      return onScan(body);
    }
    return reply({ ok: true });
  }));
}

beforeEach(() => { perms.denied = new Set(); camera.onScan = null; });
afterEach(() => { vi.unstubAllGlobals(); });

async function open() {
  render(<ScanStockPanel onClose={() => {}} />);
  await screen.findByRole("option", { name: "Main" });   // locations loaded, loc defaulted to L1
}

describe("Scan to stock — cost for never-costed items", () => {
  it("shows the cost box to a price-visible role and sends unit_cost", async () => {
    stub(() => reply({ part_name: "Widget", qty_available: 5 }));
    await open();
    const costBox = screen.getByPlaceholderText("avg");
    fireEvent.change(costBox, { target: { value: "12" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 5 on hand/);
    expect(posts).toHaveLength(1);
    expect(posts[0].body.unit_cost).toBe(12);
    expect(posts[0].body.code).toBe("ABC");
  });

  it("hides the cost box from a no-price role and never sends unit_cost", async () => {
    perms.denied = new Set(["can_view_purchase_price"]);
    stub(() => reply({ part_name: "Widget", qty_available: 3 }));
    await open();
    expect(screen.queryByPlaceholderText("avg")).toBeNull();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 3 on hand/);
    expect(posts[0].body).not.toHaveProperty("unit_cost");
  });

  it("turns the no-earlier-cost refusal into a message a no-price role can act on", async () => {
    perms.denied = new Set(["can_view_purchase_price"]);
    stub(() => reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    const msg = await screen.findByText(/Ask someone who can set prices/i);
    expect(msg).toBeTruthy();
    // the raw refusal (and its "enter 0 on purpose" wording) is not shown to this role
    expect(screen.queryByText(/enter 0 on purpose/i)).toBeNull();
  });

  it("tells a price-visible role to type a cost on the same refusal", async () => {
    stub(() => reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/type a unit cost above/i);
  });

  it("clears the cost after a successful scan so the next item isn't booked at it (#1)", async () => {
    stub(() => reply({ part_name: "Widget", qty_available: 5 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "12.5" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 5 on hand/);
    // the cost box is cleared back to blank after a success
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("");
    // a second scan with nothing typed must NOT inherit 12.5
    fireEvent.change(code, { target: { value: "DEF" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0].body.unit_cost).toBe(12.5);
    expect(posts[1].body.code).toBe("DEF");
    expect(posts[1].body).not.toHaveProperty("unit_cost");
  });

  it("keeps the code and cost after a refusal, so a second scan retries with them (#3)", async () => {
    let n = 0;
    stub(() => (++n === 1)
      ? reply({ detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." }, 422)
      : reply({ part_name: "Widget", qty_available: 2 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "9" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/type a unit cost above/i);     // refused
    // code and cost stay put — no need to re-scan or re-type
    expect((screen.getByPlaceholderText("SKU / barcode") as HTMLInputElement).value).toBe("ABC");
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("9");
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Widget → 2 on hand/);
    expect(posts).toHaveLength(2);
    expect(posts[1].body.code).toBe("ABC");
    expect(posts[1].body.unit_cost).toBe(9);
  });
});

// PR 390 retest: a refused scan keeps its code/cost/serial ONLY for the SAME code re-scanned. A
// different code (the common case: the person moves on to the next item) must not inherit them.
describe("Scan to stock — a refused scan belongs to its own code", () => {
  const REFUSE = { detail: "Enter a cost for \u201cWidget\u201d: it has no earlier cost to fall back on. For free stock, enter 0 on purpose." };

  async function typeAndEnter(code: string) {
    const box = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(box, { target: { value: code } });   // a USB scan replaces the (selected) box text
    fireEvent.keyDown(box, { key: "Enter" });
  }

  it("USB: refuse, type a cost, re-scan the SAME code → booked at that cost", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Widget", qty_available: 2 }));
    await open();
    await typeAndEnter("ABC");                              // refused, no cost yet
    await screen.findByText(/type a unit cost above/i);
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "15" } });
    fireEvent.keyDown(screen.getByPlaceholderText("SKU / barcode"), { key: "Enter" });   // same code ABC
    await screen.findByText(/Widget → 2 on hand/);
    expect(posts).toHaveLength(2);
    expect(posts[1].body.code).toBe("ABC");
    expect(posts[1].body.unit_cost).toBe(15);
  });

  it("USB: refuse with a cost+serial, then scan a DIFFERENT code → its own average, no serial", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Gadget", qty_available: 7 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "77" } });
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-1" } });
    await typeAndEnter("ABC");                              // refused — keeps cost 77 and serial IMEI-1
    await screen.findByText(/type a unit cost above/i);
    await typeAndEnter("DEF");                              // a different product
    await screen.findByText(/Gadget → 7 on hand/);
    expect(posts).toHaveLength(2);
    expect(posts[1].body.code).toBe("DEF");
    expect(posts[1].body).not.toHaveProperty("unit_cost");  // 77 did not ride onto the next product
    expect(posts[1].body).not.toHaveProperty("serials");    // nor did the IMEI
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("");   // boxes cleared
  });

  it("camera: refuse, type a cost, re-scan the SAME code → booked at that cost", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Widget", qty_available: 2 }));
    await open();
    await fireCamera("ABC");                                // refused
    await screen.findByText(/type a unit cost above/i);
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "15" } });
    await fireCamera("ABC");                                // same code via camera
    await screen.findByText(/Widget → 2 on hand/);
    expect(posts[1].body.code).toBe("ABC");
    expect(posts[1].body.unit_cost).toBe(15);
  });

  it("camera: refuse with a cost+serial, then scan a DIFFERENT code → its own average, no serial", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Gadget", qty_available: 7 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "77" } });
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-1" } });
    await fireCamera("ABC");                                // refused — camera set code + posted in one step
    await screen.findByText(/type a unit cost above/i);
    await fireCamera("DEF");                                // different product via camera
    await screen.findByText(/Gadget → 7 on hand/);
    expect(posts[1].body.code).toBe("DEF");
    expect(posts[1].body).not.toHaveProperty("unit_cost");  // the camera path no longer carries 77 over
    expect(posts[1].body).not.toHaveProperty("serials");    // nor the refused product's IMEI
  });

  it("USB: after a refusal, clicking back into the code box selects its text so the scan replaces it (gap 1)", async () => {
    stub(() => reply(REFUSE, 422));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode") as HTMLInputElement;
    fireEvent.change(code, { target: { value: "D-N3" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refused — code kept
    await screen.findByText(/type a unit cost above/i);
    // the person clicks the cost box, then clicks back into the code box to scan the next item
    fireEvent.click(screen.getByPlaceholderText("avg"));
    fireEvent.focus(code);
    fireEvent.click(code);
    // the whole code is selected, so the scanner overwrites it instead of appending ("D-N3D-N3")
    expect(code.selectionStart).toBe(0);
    expect(code.selectionEnd).toBe("D-N3".length);
  });

  it("USB: Enter in the cost box posts the refused code with the new cost (gap 1)", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Widget", qty_available: 2 }));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "ABC" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refused
    await screen.findByText(/type a unit cost above/i);
    const costBox = screen.getByPlaceholderText("avg");
    fireEvent.change(costBox, { target: { value: "15" } });
    fireEvent.keyDown(costBox, { key: "Enter" });          // Enter in the COST box, not the code box
    await screen.findByText(/Widget → 2 on hand/);
    expect(posts).toHaveLength(2);
    expect(posts[1].body.code).toBe("ABC");
    expect(posts[1].body.unit_cost).toBe(15);
  });

  it("USB: refuse A, hand-type code B and B's cost, Enter → B is booked at that cost (gap 2)", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Bravo", qty_available: 3 }));
    await open();
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "A" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refuse A
    await screen.findByText(/type a unit cost above/i);
    // hand-type a DIFFERENT code B, then a cost for B
    fireEvent.change(code, { target: { value: "B" } });
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "9" } });
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Bravo → 3 on hand/);
    expect(posts[1].body.code).toBe("B");
    expect(posts[1].body.unit_cost).toBe(9);               // the 9 belongs to B — not dropped as A's
  });

  it("USB: refuse S1 with an IMEI, hand-type S2 and a cost → S2 at the cost, S1's IMEI dropped (gap 2)", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Phone2", qty_available: 1 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-S1" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "S1" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refuse S1 — keeps IMEI-S1, owned by S1
    await screen.findByText(/type a unit cost above/i);
    fireEvent.change(code, { target: { value: "S2" } });   // a DIFFERENT phone, typed by hand
    fireEvent.blur(code);                                  // leaving the box clears the stale S1 IMEI
    // the kept S1 IMEI leaves the screen, so nobody thinks it will be sent
    expect((screen.getByPlaceholderText(/Fill in before scanning/i) as HTMLInputElement).value).toBe("");
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "100" } });   // a cost for S2
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Phone2 → 1 on hand/);
    expect(posts[1].body.code).toBe("S2");
    expect(posts[1].body.unit_cost).toBe(100);
    expect(posts[1].body).not.toHaveProperty("serials");   // the cost did not carry S1's IMEI across
  });

  it("USB: refuse P1 with a cost, hand-type P2 and a serial → P2 with the serial, P1's cost dropped (gap 2)", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Phone2", qty_available: 1 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "50" } });    // a cost before scanning
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "P1" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refuse P1 — keeps cost 50, owned by P1
    await screen.findByText(/type a unit cost above/i);
    fireEvent.change(code, { target: { value: "P2" } });   // a different phone
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-P2" } });  // its serial
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Phone2 → 1 on hand/);
    expect(posts[1].body.code).toBe("P2");
    expect(posts[1].body.serials).toEqual(["IMEI-P2"]);
    expect(posts[1].body).not.toHaveProperty("unit_cost"); // the serial did not carry P1's cost across
    expect((screen.getByPlaceholderText("avg") as HTMLInputElement).value).toBe("");   // P1's cost left the box
  });

  it("USB: a kept serial survives re-typing the SAME code letter by letter, then Enter sends it (gap 1 follow-up)", async () => {
    let n = 0;
    stub(() => (++n === 1) ? reply(REFUSE, 422) : reply({ part_name: "Phone", qty_available: 1 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-1" } });
    const code = screen.getByPlaceholderText("SKU / barcode");
    fireEvent.change(code, { target: { value: "N5" } });
    fireEvent.keyDown(code, { key: "Enter" });             // refuse N5 — keeps IMEI-1, owned by N5
    await screen.findByText(/type a unit cost above/i);
    fireEvent.change(screen.getByPlaceholderText("avg"), { target: { value: "20" } });
    // a USB wedge re-types the SAME code one letter at a time — the kept serial must NOT be wiped
    fireEvent.change(code, { target: { value: "N" } });
    fireEvent.change(code, { target: { value: "N5" } });
    expect((screen.getByPlaceholderText(/Fill in before scanning/i) as HTMLInputElement).value).toBe("IMEI-1");
    fireEvent.keyDown(code, { key: "Enter" });
    await screen.findByText(/Phone → 1 on hand/);
    expect(posts[1].body.serials).toEqual(["IMEI-1"]);     // the serial is still sent
    expect(posts[1].body.unit_cost).toBe(20);
  });

  it("changing the mode clears the serial, so Write off sends no hidden serial", async () => {
    stub(() => reply({ part_name: "Battery", qty_available: 4 }));
    await open();
    fireEvent.change(screen.getByPlaceholderText(/Fill in before scanning/i), { target: { value: "IMEI-9" } });
    const action = screen.getAllByRole("combobox")[1];     // [0] Location, [1] Action
    fireEvent.change(action, { target: { value: "writeoff" } });
    await typeAndEnter("ABC");
    await screen.findByText(/Battery → 4 on hand/);
    expect(posts[0].body).not.toHaveProperty("serials");    // the stale serial was cleared on mode change
    expect(posts[0].body.qty).toBe(1);
  });
});
