// F1 scan-to-cart: a keyboard-wedge burst or Enter in the search box adds the exact match,
// several matches open a picker, and no match says so.
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, createEvent, act, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/scanner", async (orig) => ({ ...(await orig<typeof import("../../lib/scanner")>()), scanBeep: vi.fn() }));
// The card reader dialog is its own component: here it only approves or declines.
vi.mock("../../components/ReaderCharge", () => ({ default: ({ onApproved, onClose }: any) => (
  <div role="dialog" aria-label="Card reader">
    <button onClick={() => { onApproved({ status: "succeeded" }); onClose({ status: "succeeded" }); }}>Approve card</button>
    <button onClick={() => onClose({ status: "declined" })}>Decline card</button>
  </div>) }));

// Card readers are switched off by default (CARD_READERS_ENABLED); the reader tests below run with
// them on, and "card readers off" checks that no reader UI shows.
const readers = vi.hoisted(() => ({ on: true }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => readers.on }));

import { MemoryRouter } from "react-router-dom";
import SalesPOS, { ReturnSheet } from "./SalesPOS";
import { scanBeep } from "../../lib/scanner";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const CABLE = { id: "p1", name: "USB-C cable", sku: "USB-C-1M", barcode: "0123456789012", sell_price: 9.5, qty_available: 4 };
let lookups: string[] = [];
let lookupItems: Record<string, unknown[]> = {};
let products: unknown[] = [CABLE];
type Call = { method: string; path: string; body: any };
let calls: Call[] = [];
let accounts: unknown[] = [];
let receiptPaid = true;
let saleDetail: unknown = null;   // GET /api/sales/s9 (the return sheet)
// B5: the server prices the cart; by default a plain sum with no tax or rewards.
const plainQuote = (b: any): Record<string, unknown> => {
  const sub = b.lines.reduce((s: number, l: any) => s + l.unit_price * l.qty, 0);
  const total = Math.max(sub - (b.discount || 0), 0);
  return { subtotal: sub, discount: b.discount || 0, coupon: 0, loyalty: 0, discount_total: b.discount || 0, taxes: [], tax_total: 0,
    tax_included: 0, total, gift_card: 0, due: total, cash_tendered: b.cash_tendered ?? null,
    change_due: b.cash_tendered == null ? null : Math.max(b.cash_tendered - total, 0), problems: {} };
};
let quote = plainQuote;

// jsdom parses its whole default (UA) stylesheet the first time anything calls getComputedStyle
// (~200ms of CPU when idle, several times that on a loaded machine). ByRole queries and every
// user-event pointer action call it, so that one-off cost used to land inside whichever test's
// first findBy/waitFor window (1000ms) came first. Pay it here, outside any assertion timeout.
beforeAll(() => { getComputedStyle(document.body); });

beforeEach(() => {
  lookups = [];
  try { localStorage.clear(); } catch { /* ignore */ }   // the cart is kept on the device
  calls = [];
  accounts = [];
  receiptPaid = true;
  quote = plainQuote;
  products = [CABLE];
  lookupItems = { "0123456789012": [CABLE], "555": [{ ...CABLE, id: "p2", name: "Case red" }, { ...CABLE, id: "p3", name: "Case blue" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x");
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method, path: u.pathname, body });
    if (u.pathname === "/api/sales/quote") return reply(quote(body));
    if (u.pathname === "/api/cash/accounts" && method === "POST") { accounts = [{ id: "new-till", ...body }]; return reply(accounts[0], 201); }
    if (u.pathname === "/api/cash/accounts") return reply({ items: accounts });
    if (u.pathname === "/api/sales/till") return reply({ location: { id: "l1", name: "Main" }, branches: [{ id: "l1", name: "Main" }], accounts, account_id: (accounts[0] as any)?.id || null, take_payments: true, services: true, today: null });
    if (u.pathname === "/api/sales" && method === "POST") {
      const q = quote(body);
      return reply({ id: "s1", sale_number: "S-1", total: q.total, due: q.due, paid: !!body.account_id, redeemed: {}, change_due: q.change_due }, 201);
    }
    if (u.pathname === "/api/sales/s9") return reply(saleDetail);
    if (u.pathname === "/api/sales/s9/returns") return reply({ return_id: "r1", refunded: 50, gift_card: 0 }, 201);
    if (u.pathname === "/api/sales/s1/pay") return reply({ id: "s1", paid: true, due: 20, change_due: null });
    if (u.pathname === "/api/sales/s1/receipt") return reply({ sale_number: "S-1", shop_name: "Shop", total: 20, paid: receiptPaid, lines: [], text: "" });
    if (u.pathname === "/api/sales/lookup") {
      const code = u.searchParams.get("code") || "";
      lookups.push(code);
      return reply({ code, items: lookupItems[code] || [] });
    }
    if (u.pathname === "/api/sales/items") {
      const ids = u.searchParams.get("ids")?.split(",");      // a cart read again: the items it holds, wherever they were found
      const all = ids ? [...products, ...Object.values(lookupItems).flat()].filter((x: any, i, a) => ids.includes(x.id) && a.findIndex((y: any) => y.id === x.id) === i) : products;
      return reply({ items: all, total: all.length });
    }
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.mocked(scanBeep).mockClear(); });

// The wedge detector compares each key's event.timeStamp with the previous one (max 50ms gap).
// jsdom stamps events with the wall clock, so a GC pause or a descheduled worker on a loaded
// machine could split one "scan" into two slow bursts and the scan was silently dropped. The
// scanner's keys are stamped explicitly instead, 5ms apart: a burst is a burst however busy the CPU.
// The clock starts at "now" (jsdom stamps real events with Date.now()) and only moves forward, so a
// scan never looks like it came before, or glued onto, a real keypress.
let scanClock = 0;
function scanKey(key: string) {
  const ev = createEvent.keyDown(window, { key });
  Object.defineProperty(ev, "timeStamp", { value: (scanClock += 5) });
  fireEvent(window, ev);
}
function wedge(code: string) {
  // A scanner types every key within a few milliseconds, then Enter.
  scanClock = Math.max(scanClock, Date.now());
  for (const ch of code) scanKey(ch);
  scanKey("Enter");
}

const nameOf = (id: string) => (accounts as any[]).find((a) => a.id === id).name as string;
const radio = (id: string) => new RegExp(`(^|, )${nameOf(id)}$`);
const cartLines = () => screen.queryAllByTestId("cart-line");
// Polling uses Testing Library's waitFor, not vi.waitFor: every failed getByRole() poll inside
// vi.waitFor built the full "Here are the accessible roles" + DOM dump error (60-100ms of CPU per
// poll, every 50ms, while waiting out the 150ms quote debounce), starving the very render it was
// waiting for under load. RTL's waitFor skips those diagnostics while polling and runs in act().

describe("SalesPOS scan-to-cart", () => {
  it("a wedge scan of an exact barcode adds the product, and a second scan adds one more", async () => {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("0123456789012"));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    expect(within(cartLines()[0]).getByText("USB-C cable")).toBeInTheDocument();
    expect(scanBeep).toHaveBeenCalledWith(true);
    await act(async () => wedge("0123456789012"));
    await waitFor(() => expect(within(cartLines()[0]).getByLabelText(/^Quantity of/)).toHaveValue(2));
    expect(cartLines()).toHaveLength(1);
    expect(lookups).toEqual(["0123456789012", "0123456789012"]);
  });

  it("several matches open a picker; picking one adds it", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("555"));
    expect(lookups).toEqual([]);                    // too short for a scanner burst (min 4)
    const search = screen.getByLabelText("Search or scan");
    await u.type(search, "555{Enter}");
    const dlg = await screen.findByRole("dialog", { name: "Choose a product" });
    await u.click(within(dlg).getByText("Case blue"));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    expect(within(cartLines()[0]).getByText("Case blue")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Choose a product" })).not.toBeInTheDocument();
  });

  it("no match beeps low, adds nothing and says so", async () => {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("NOPE-404"));
    expect(await screen.findByText('Nothing here has the code "NOPE-404"')).toBeInTheDocument();
    expect(scanBeep).toHaveBeenCalledWith(false);
    expect(cartLines()).toHaveLength(0);
  });

  it("typing in a field never triggers a scan", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.type(screen.getByLabelText("Customer"), "0123456789012{Enter}");
    expect(lookups).toEqual([]);
  });
});

describe("SalesPOS look", () => {
  it("shows stock as a quiet count, amber only when low or out", async () => {
    products = [
      { ...CABLE, id: "a", name: "Plenty", qty_available: 12, low_stock: false },
      { ...CABLE, id: "b", name: "Running low", qty_available: 2, low_stock: true },
      { ...CABLE, id: "c", name: "Gone", qty_available: 0, low_stock: false },
    ];
    render(<SalesPOS />, { wrapper: MemoryRouter });
    const chipOf = async (name: string) => within((await screen.findByText(name)).closest("button")!).getByTestId("stock-chip");
    const plenty = await chipOf("Plenty");
    expect(plenty).toHaveTextContent("12 in stock");
    expect(plenty).toHaveAttribute("data-warn", "false");
    expect(plenty.className).not.toMatch(/amber/);
    const low = await chipOf("Running low");
    expect(low).toHaveTextContent("2 left");
    expect(low.className).toMatch(/amber/);
    const gone = await chipOf("Gone");
    expect(gone).toHaveTextContent("Out of stock");
    expect(gone).toHaveAttribute("data-warn", "true");
  });

  it("cart lines have touch-sized quantity and remove buttons", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    const line = cartLines()[0];
    const remove = within(line).getByRole("button", { name: "Remove item" });
    const less = within(line).getByRole("button", { name: "Decrease quantity" });
    const more = within(line).getByRole("button", { name: "Increase quantity" });
    for (const b of [remove, less, more]) expect(b.className).toMatch(/max-sm:h-11.*max-sm:w-11/);   // 44px on a phone
    expect(less).toBeDisabled();                                   // already at 1
    await u.click(more);
    expect(within(line).getByLabelText(/^Quantity of/)).toHaveValue(2);
    expect(less).toBeEnabled();
    await u.click(remove);
    expect(cartLines()).toHaveLength(0);
  });

  it("money inputs use the shared field style, not mono", async () => {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    const u = userEvent.setup();
    await u.click(await screen.findByText("USB-C cable"));
    await u.click(screen.getByRole("button", { name: "Discount" }));
    const discount = screen.getByLabelText(/Discount/);
    expect(discount.className).toMatch(/glass-input.*tabular-nums/);
    expect(discount.className).not.toMatch(/font-mono/);
  });
});

// B5: Charge is enabled once the server has priced the cart (POST /sales/quote).
const chargeBtn = () => screen.getByRole("button", { name: /^(Charge [^o]|Save sale)/ });

describe("SalesPOS charge", () => {
  // The answer to a charge can get lost on the way. The till asks the server what became of it.
  function lostAnswer(state: () => any) {
    const keys: (string | undefined)[] = [];
    let lose = true;
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url: any, init?: RequestInit) => {
      const path = new URL(url, "http://x").pathname;
      if (path.startsWith("/api/sales/sent/")) { expect(path).toContain(keys.at(-1)!); return reply(state()); }
      if (init?.method === "POST" && path === "/api/sales") {
        keys.push((init.headers as Record<string, string>)["Idempotency-Key"]);
        if (lose) { lose = false; return reply({ detail: "timeout" }, 504); }
        return reply({ id: "s1", sale_number: "S-1", total: 9.5, paid: true, redeemed: {} }, 201);
      }
      return base(url, init);
    });
    return keys;
  }
  async function chargeOnce(u: ReturnType<typeof userEvent.setup>) {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("0123456789012"));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    await u.click(chargeBtn());
  }

  it("a lost answer: the sale went through, so its receipt shows and nothing is charged twice", async () => {
    const keys = lostAnswer(() => ({ state: "done", sale: { id: "s1", sale_number: "S-1", total: 9.5, due: 9.5, paid: true } }));
    await chargeOnce(userEvent.setup());
    expect(await screen.findByText("Sale S-1 is paid")).toBeInTheDocument();
    expect(keys).toHaveLength(1);
    expect(cartLines()).toHaveLength(0);
  });

  it("a lost answer: the sale wasn't made, so the cart stays and can be charged", async () => {
    const keys = lostAnswer(() => ({ state: "none" }));
    const u = userEvent.setup();
    await chargeOnce(u);
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    expect(cartLines()).toHaveLength(1);
    await u.click(chargeBtn());
    await waitFor(() => expect(keys).toHaveLength(2));
    await waitFor(() => expect(cartLines()).toHaveLength(0));
  });

  it("a lost answer nobody can tell about yet blocks the charge until it is checked", async () => {
    let state: any = { state: "running" };
    const keys = lostAnswer(() => state);
    const u = userEvent.setup();
    await chargeOnce(u);
    expect(await screen.findByText(/may have gone through/)).toBeInTheDocument();
    expect(chargeBtn()).toBeDisabled();
    state = { state: "done", sale: { id: "s1", sale_number: "S-1", total: 9.5, due: 9.5, paid: true } };
    await u.click(screen.getByRole("button", { name: "Check now" }));
    expect(await screen.findByText("Sale S-1 is paid")).toBeInTheDocument();
    expect(keys).toHaveLength(1);
  });

  it("a double click on Charge makes one sale", async () => {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("0123456789012"));
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    const b = chargeBtn();
    fireEvent.click(b); fireEvent.click(b);
    await waitFor(() => expect(cartLines()).toHaveLength(0));
    expect(calls.filter((c) => c.path === "/api/sales" && c.method === "POST")).toHaveLength(1);
  });
});

// QA F2: a serialized phone needs its IMEI before the till charges, and the sale carries it.
describe("SalesPOS serialized items", () => {
  const PHONE = { id: "ph", name: "iPhone 13", sku: "IP13", barcode: "1900000000001", sell_price: 400, qty_available: 2, serialized: true };
  const IMEI = "352841012345067";
  function catchSales() {
    const bodies: any[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url: any, init?: RequestInit) => {
      const path = new URL(url, "http://x").pathname;
      if (init?.method === "POST" && path === "/api/sales") {
        bodies.push(JSON.parse(String(init.body)));
        return reply({ id: "s1", sale_number: "S-1", total: 400, paid: true, redeemed: {} }, 201);
      }
      if (path === "/api/serials") return reply({ items: [{ serial_number: IMEI, status: "in_stock" }] });
      return base(url, init);
    });
    return bodies;
  }

  it("asks for the IMEI before charging, then sends it with the line", async () => {
    lookupItems["1900000000001"] = [PHONE];
    const bodies = catchSales();
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("1900000000001"));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    await u.click(chargeBtn());
    await waitFor(() => expect(screen.getByText(/Scan the IMEI \/ serial of each iPhone 13/)).toBeInTheDocument());
    expect(bodies).toHaveLength(0);                              // nothing sold without the unit
    const box = screen.getByLabelText("IMEI or serial for iPhone 13");
    await u.type(box, `${IMEI}{Enter}`);
    expect(within(cartLines()[0]).getByText(IMEI)).toBeInTheDocument();
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    await u.click(chargeBtn());
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].lines[0]).toMatchObject({ ref_id: "ph", qty: 1, serials: [IMEI] });
  });

  it("scanning the phone's IMEI puts that unit on the line", async () => {
    lookupItems[IMEI] = [{ ...PHONE, matched_on: "serial", serial: IMEI }];
    const bodies = catchSales();
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge(IMEI));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    expect(within(cartLines()[0]).getByText(IMEI)).toBeInTheDocument();
    expect(screen.queryByLabelText("IMEI or serial for iPhone 13")).toBeNull();
    await act(async () => wedge(IMEI));                       // the same phone scanned again: still one
    expect(within(cartLines()[0]).getByLabelText(/^Quantity of/)).toHaveValue(1);
    await waitFor(() => expect(chargeBtn()).toBeEnabled());
    await u.click(chargeBtn());
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].lines[0].serials).toEqual([IMEI]);
  });

  it("tapping the phone, then scanning its IMEI, fills the line instead of adding a second phone", async () => {
    products = [PHONE];
    lookupItems[IMEI] = [{ ...PHONE, matched_on: "serial", serial: IMEI }];
    catchSales();
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByRole("button", { name: /iPhone 13/ }));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    await act(async () => wedge(IMEI));
    await waitFor(() => expect(within(cartLines()[0]).getByText(IMEI)).toBeInTheDocument());
    expect(within(cartLines()[0]).getByLabelText(/^Quantity of/)).toHaveValue(1);
  });
});

describe("SalesPOS charges what the button says (B5)", () => {
  const CASE = { id: "p68", name: "Phone case", sku: "CASE", sell_price: 68, qty_available: 9 };
  const charge = () => screen.getByRole("button", { name: /^(Charge (?!on reader)|Save sale)/ });
  const lastQuote = () => [...calls].reverse().find((c) => c.path === "/api/sales/quote")!.body;

  it("the reviewer's case: ₹68, ₹3 off and SAVE10 charges the server's 58.20, not 65", async () => {
    products = [CASE];
    quote = (b: any) => ({ subtotal: 68, discount: b.discount, coupon: b.coupon_code ? 6.8 : 0, loyalty: 0, discount_total: 0, taxes: [],
      tax_total: 0, tax_included: 0, total: 68 - b.discount - (b.coupon_code ? 6.8 : 0), gift_card: 0,
      due: 68 - b.discount - (b.coupon_code ? 6.8 : 0), cash_tendered: null, change_due: null, problems: {} });
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Phone case"));
    await u.click(screen.getByRole("button", { name: "Discount" }));
    const discount = screen.getByLabelText(/Discount/);
    await u.clear(discount); await u.type(discount, "3");
    await u.click(screen.getByRole("button", { name: /^Coupon, gift card/ }));
    await u.type(screen.getByLabelText("Coupon code"), "save10");
    await waitFor(() => expect(charge()).toHaveTextContent("$58.20"));
    expect(charge()).toBeEnabled();
    expect(lastQuote()).toMatchObject({ discount: 3, coupon_code: "SAVE10" });
    expect(screen.getByText("Coupon")).toBeInTheDocument();
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    const sent = calls.find((c) => c.path === "/api/sales" && c.method === "POST")!.body;
    expect(sent.expected_due).toBeCloseTo(58.2);    // the server refuses to save any other amount
  });

  it("shows tax from the server and a gift card as a payment, charging only what is left", async () => {
    products = [CASE];
    quote = (b: any) => ({ subtotal: 68, discount: 0, coupon: 0, loyalty: 0, discount_total: 0,
      taxes: [{ name: "VAT", rate: 10, mode: "imposed", amount: 6.8 }], tax_total: 6.8, tax_included: 0, total: 74.8,
      gift_card: b.gift_card_code ? 30 : 0, due: b.gift_card_code ? 44.8 : 74.8, cash_tendered: null, change_due: null, problems: {} });
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Phone case"));
    await waitFor(() => expect(charge()).toHaveTextContent("$74.80"));
    expect(screen.getByText("VAT 10%")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /^Coupon, gift card/ }));
    await u.type(screen.getByLabelText("Gift card"), "gc-1");
    await waitFor(() => expect(charge()).toHaveTextContent("$44.80"));
    expect(screen.getByText("Gift card pays")).toBeInTheDocument();
  });

  it("a bad code is shown under its field and priced without it", async () => {
    quote = (b: any) => ({ subtotal: 9.5, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0,
      total: 9.5, gift_card: 0, due: 9.5, cash_tendered: null, change_due: null,
      problems: b.coupon_code ? { coupon: "Coupon not found or inactive" } : {} });
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await u.click(screen.getByRole("button", { name: /^Coupon, gift card/ }));
    await u.type(screen.getByLabelText("Coupon code"), "NOPE");
    expect(await screen.findByText("Coupon not found or inactive")).toBeInTheDocument();
    expect(charge()).toBeDisabled();
  });

  it("cash: change due is shown, and too little cash can't be charged", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    const given = await screen.findByLabelText("Cash received");
    await u.type(given, "5");
    await waitFor(() => expect(charge()).toBeDisabled());
    expect(screen.getByText(/less than the total/)).toBeInTheDocument();
    await u.clear(given); await u.type(given, "20");
    await waitFor(() => expect(screen.getByTestId("change-due")).toHaveTextContent("$10.50"));
    expect(charge()).toBeEnabled();
  });

  it("a declined card keeps the cart and lets the cashier take payment another way", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await waitFor(() => expect(charge()).toBeEnabled());
    await u.click(screen.getByRole("button", { name: /Charge on reader/ }));
    await u.click(await screen.findByText("Decline card"));
    expect(cartLines()).toHaveLength(1);                         // nothing lost
    const box = await screen.findByTestId("pending-sale");
    expect(within(box).getByText(/S-1 isn't paid yet/)).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Try the card again" })).toBeInTheDocument();
    await u.click(within(box).getByRole("button", { name: /Take payment/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales/s1/pay")).toBe(true));
    expect(calls.find((c) => c.path === "/api/sales/s1/pay")!.body).toMatchObject({ account_id: "till" });
    await waitFor(() => expect(cartLines()).toHaveLength(0));
  });

  it("an approved card clears the cart only once it is paid", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await waitFor(() => expect(charge()).toBeEnabled());
    await u.click(screen.getByRole("button", { name: /Charge on reader/ }));
    await screen.findByRole("dialog", { name: "Card reader" });
    expect(cartLines()).toHaveLength(1);
    await u.click(screen.getByText("Approve card"));
    await waitFor(() => expect(cartLines()).toHaveLength(0));
  });
});

// Launch B2: the after-sale dialog says "Sale complete" only when money was taken, and a shop with
// no cashbox can set one up right in the checkout instead of only parking the sale.
describe("SalesPOS pay dialog", () => {
  const chargeNow = () => screen.getByRole("button", { name: /^(Charge (?!on reader)|Save sale)/ });

  it("a sale saved to pay later never says Sale complete", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    receiptPaid = false;
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await vi.waitFor(() => expect(chargeNow()).toBeEnabled());
    await u.click(screen.getByRole("button", { name: "Pay later" }));
    const dlg = (await screen.findByRole("heading", { name: "Receipt" })).closest("aside")!;
    expect(calls.find((c) => c.path === "/api/sales" && c.method === "POST")!.body.account_id).toBeNull();
    expect(within(dlg).getByText("Sale S-1 is saved, not paid")).toBeInTheDocument();
    expect(within(dlg).queryByText("Sale S-1 is paid")).not.toBeInTheDocument();
    expect(within(dlg).getByTestId("receipt-unpaid")).toHaveTextContent("Nothing was charged");
  });

  it("a paid sale says Sale complete", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await vi.waitFor(() => expect(chargeNow()).toBeEnabled());
    expect(chargeNow()).toHaveTextContent(/^Charge /);
    await u.click(chargeNow());
    const dlg = (await screen.findByRole("heading", { name: "Receipt" })).closest("aside")!;
    expect(within(dlg).getByText("Sale S-1 is paid")).toBeInTheDocument();
    expect(within(dlg).queryByTestId("receipt-unpaid")).not.toBeInTheDocument();
  });

  it("with no cashbox, the checkout sets one up inline and charges into it", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await u.click(await screen.findByRole("button", { name: "Set up a cashbox" }));
    await vi.waitFor(() => expect(calls.some((c) => c.path === "/api/cash/accounts" && c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.path === "/api/cash/accounts" && c.method === "POST")!.body).toMatchObject({ name: "Cash drawer", payment_option: "cash" });
    await vi.waitFor(() => expect(screen.queryByRole("button", { name: "Set up a cashbox" })).not.toBeInTheDocument());
    expect(await screen.findByRole("radio", { name: /Cash drawer$/ })).toBeChecked();
    await vi.waitFor(() => expect(chargeNow()).toBeEnabled());
    await u.click(chargeNow());
    await vi.waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.path === "/api/sales" && c.method === "POST")!.body.account_id).toBe("new-till");
  });

  it("an unpaid sale with no cashbox offers the inline setup instead of a dead end", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await vi.waitFor(() => expect(chargeNow()).toBeEnabled());
    await u.click(screen.getByRole("button", { name: /Charge on reader/ }));
    await u.click(await screen.findByText("Decline card"));
    const box = await screen.findByTestId("pending-sale");
    expect(within(box).queryByText("No cashbox set up")).not.toBeInTheDocument();
    await u.click(within(box).getByRole("button", { name: "Set up a cashbox" }));
    await u.click(await within(box).findByRole("button", { name: /Take payment/ }));
    await vi.waitFor(() => expect(calls.some((c) => c.path === "/api/sales/s1/pay")).toBe(true));
    expect(calls.find((c) => c.path === "/api/sales/s1/pay")!.body).toMatchObject({ account_id: "new-till" });
  });
});

describe("SalesPOS with card readers off", () => {
  beforeEach(() => { readers.on = false; });
  afterEach(() => { readers.on = true; });

  it("shows no reader button or reader payments list; cash still charges", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    const charge = () => screen.getByRole("button", { name: /^Charge/ });
    await waitFor(() => expect(charge()).toBeEnabled());
    expect(screen.queryByRole("button", { name: /on reader/i })).toBeNull();
    expect(screen.queryByText("Card reader payments")).toBeNull();
    expect(calls.some((c) => c.path.startsWith("/api/payments/terminal"))).toBe(false);
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/sales")).toBe(true));
  });
});

// Owner 2026-12-17: one sale paid by several methods (cash + card). A one-method sale works as before;
// cash short of the total, with a card account set up, offers the rest by card in the same Charge.
describe("SalesPOS split payment", () => {
  const PHONE = { id: "p50", name: "Screen protector", sku: "SP", sell_price: 50, qty_available: 9 };
  const TILL = { id: "till", name: "Till", payment_option: "cash" };
  const CARD = { id: "card", name: "Card", payment_option: "card" };
  const CARD2 = { id: "card2", name: "Card 2", payment_option: "card" };
  const charge = () => screen.getByRole("button", { name: /^(Charge (?!on reader)|Save sale)/ });
  const sent = () => calls.find((c) => c.path === "/api/sales" && c.method === "POST")!.body;
  beforeEach(() => { products = [PHONE]; try { localStorage.clear(); } catch { /* ignore */ } });

  it("a one-method sale is sent exactly as before", async () => {
    accounts = [TILL, CARD];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.type(await screen.findByLabelText("Cash received"), "60");
    await waitFor(() => expect(screen.getByTestId("change-due")).toHaveTextContent("$10"));
    expect(screen.queryByTestId("split-auto")).toBeNull();
    await waitFor(() => expect(charge()).toBeEnabled());
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    expect(sent()).toMatchObject({ account_id: "till", cash_tendered: 60 });
    expect(sent().payments).toBeUndefined();
  });

  it("cash short of the total offers the rest by card, and one Charge takes both", async () => {
    accounts = [TILL, CARD];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.type(await screen.findByLabelText("Cash received"), "20");
    const row = await screen.findByTestId("split-auto");
    expect(row).toHaveTextContent("$30 left, paid by");
    expect(screen.getByLabelText("Pay the rest by")).toHaveValue("card");
    expect(screen.queryByText(/less than the total/)).toBeNull();
    await waitFor(() => expect(charge()).toBeEnabled());
    expect(screen.getByRole("button", { name: /Charge on reader/ })).toBeDisabled();
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    expect(sent().account_id).toBeNull();
    expect(sent().cash_tendered).toBeNull();
    expect(sent().payments).toEqual([{ account_id: "till", amount: 20, cash_tendered: 20 }, { account_id: "card", amount: 30 }]);
  });

  it("an added payment starts on a card account, and Cash received hints the cash part", async () => {
    accounts = [{ id: "bank", name: "Bank", payment_option: "cashless" }, CARD, TILL];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("till") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    expect(screen.getByLabelText("Also paid by")).toHaveValue("card");
    await u.type(screen.getByLabelText("Amount of this payment"), "15");
    await waitFor(() => expect(screen.getByLabelText("Cash received")).toHaveAttribute("placeholder", "$35"));
  });

  it("Clear drops the split payments with the items", async () => {
    accounts = [CARD, CARD2];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("card") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    await u.type(screen.getByLabelText("Amount of this payment"), "15");
    await u.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(screen.queryByLabelText("Amount of this payment")).toBeNull());
  });

  it("the rest goes to a card account before a bank account", async () => {
    accounts = [TILL, { id: "bank", name: "Bank", payment_option: "cashless" }, CARD];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.type(await screen.findByLabelText("Cash received"), "20");
    await screen.findByTestId("split-auto");
    expect(screen.getByLabelText("Pay the rest by")).toHaveValue("card");
  });

  it("a cash-only shop still can't charge too little cash", async () => {
    accounts = [TILL];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.type(await screen.findByLabelText("Cash received"), "20");
    await waitFor(() => expect(charge()).toBeDisabled());
    expect(screen.queryByTestId("split-auto")).toBeNull();
    expect(screen.getByText(/less than the total/)).toBeInTheDocument();
  });

  it("Split payment adds a payment; the chosen account takes the rest", async () => {
    accounts = [CARD, CARD2, TILL];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("card") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    const amount = screen.getByLabelText("Amount of this payment");
    await waitFor(() => expect(charge()).toBeDisabled());          // no amount yet
    await u.selectOptions(screen.getByLabelText("Also paid by"), "card2");
    await u.type(amount, "15");
    await waitFor(() => expect(screen.getByTestId("split-rest")).toHaveTextContent("$35"));
    await waitFor(() => expect(charge()).toBeEnabled());
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    expect(sent().payments).toEqual([{ account_id: "card", amount: 35 }, { account_id: "card2", amount: 15 }]);
  });

  it("a second split row can't pick a cashbox already used, and the button goes once all are used (QA L8)", async () => {
    accounts = [CARD, CARD2, TILL];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("card") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    await u.selectOptions(screen.getByLabelText("Also paid by"), "card2");
    await u.click(screen.getByRole("button", { name: "Add another payment" }));
    const rows = screen.getAllByLabelText("Also paid by") as HTMLSelectElement[];
    const second = [...rows[1].options].map((o) => o.value);
    expect(second).toEqual(["till"]);                              // not card (main) nor card2 (first row)
    expect(rows[1]).toHaveValue("till");
    expect(screen.queryByRole("button", { name: "Add another payment" })).toBeNull();   // nothing left to add
  });

  it("moving the main account onto a split row's account moves that row off it", async () => {
    accounts = [CARD, CARD2, TILL];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("card") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    await u.selectOptions(screen.getByLabelText("Also paid by"), "card2");
    await u.type(screen.getByLabelText("Amount of this payment"), "15");
    await u.click(screen.getByRole("radio", { name: radio("card2") }));
    await waitFor(() => expect(charge()).toBeEnabled());
    const shown = (screen.getByLabelText("Also paid by") as HTMLSelectElement).value;
    expect(shown).not.toBe("card2");
    await u.click(charge());
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(true));
    expect(sent().payments).toEqual([{ account_id: "card2", amount: 35 }, { account_id: shown, amount: 15 }]);
  });

  it("a payment that covers the whole total can't be charged, and says why", async () => {
    accounts = [CARD, CARD2];
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await u.click(await screen.findByRole("radio", { name: radio("card") }));
    await u.click(screen.getByRole("button", { name: "Split payment" }));
    await u.type(screen.getByLabelText("Amount of this payment"), "50");
    await waitFor(() => expect(charge()).toBeDisabled());
    expect(screen.getByText(/already cover the total/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Remove this payment" }));
    await waitFor(() => expect(charge()).toBeEnabled());
  });

  // QA 21 Dec 2026 (H2): a sale left unpaid (a declined card, or Pay later) couldn't be paid with a
  // split: cash short of what's due only greyed "Take payment", with no card row and no reason.
  async function unpaidSale(u: ReturnType<typeof userEvent.setup>) {
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("Screen protector"));
    await waitFor(() => expect(charge()).toBeEnabled());
    await u.click(screen.getByRole("button", { name: /Charge on reader/ }));
    await u.click(await screen.findByText("Decline card"));
    return screen.findByTestId("pending-sale");
  }
  const paidWith = () => calls.find((c) => c.path === "/api/sales/s1/pay")!.body;

  it("an unpaid sale: cash short of what's due offers the rest by card, and one Take payment takes both", async () => {
    accounts = [TILL, CARD];
    const u = userEvent.setup();
    const box = await unpaidSale(u);
    await u.click(within(box).getByRole("radio", { name: radio("till") }));
    await u.type(within(box).getByLabelText("Cash received"), "20");
    expect(await within(box).findByTestId("split-auto")).toHaveTextContent("$30 left, paid by");
    expect(within(box).getByLabelText("Pay the rest by")).toHaveValue("card");
    expect(within(box).queryByText(/less than/)).toBeNull();
    const take = within(box).getByRole("button", { name: /Take payment/ });
    expect(take).toBeEnabled();
    await u.click(take);
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales/s1/pay")).toBe(true));
    expect(paidWith()).toMatchObject({ payments: [{ account_id: "till", amount: 20, cash_tendered: 20 }, { account_id: "card", amount: 30 }] });
  });

  it("an unpaid sale: Split payment adds a payment, the chosen account takes the rest, change only from cash", async () => {
    accounts = [TILL, CARD];
    const u = userEvent.setup();
    const box = await unpaidSale(u);
    await u.click(within(box).getByRole("radio", { name: radio("till") }));
    await u.click(within(box).getByRole("button", { name: "Split payment" }));
    expect(within(box).getByLabelText("Also paid by")).toHaveValue("card");
    await u.type(within(box).getByLabelText("Amount of this payment"), "40");
    await waitFor(() => expect(within(box).getByTestId("split-rest")).toHaveTextContent("$10"));
    await u.type(within(box).getByLabelText("Cash received"), "15");
    expect(within(box).getByText("Change due").parentElement).toHaveTextContent("$5");
    await u.click(within(box).getByRole("button", { name: /Take payment/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales/s1/pay")).toBe(true));
    expect(paidWith()).toMatchObject({ payments: [{ account_id: "till", amount: 10, cash_tendered: 15 }, { account_id: "card", amount: 40 }] });
  });

  it("an unpaid sale: too little cash in a cash-only shop says why", async () => {
    accounts = [TILL];
    const u = userEvent.setup();
    const box = await unpaidSale(u);
    await u.type(within(box).getByLabelText("Cash received"), "20");
    expect(within(box).queryByTestId("split-auto")).toBeNull();
    expect(within(box).getByRole("button", { name: /Take payment/ })).toBeDisabled();
    expect(within(box).getByText(/less than the total/)).toBeInTheDocument();
  });

  it("an unpaid sale paid one way is sent exactly as before", async () => {
    accounts = [TILL, CARD];
    const u = userEvent.setup();
    const box = await unpaidSale(u);
    await u.click(within(box).getByRole("radio", { name: radio("till") }));
    await u.type(within(box).getByLabelText("Cash received"), "60");
    await u.click(within(box).getByRole("button", { name: /Take payment/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/sales/s1/pay")).toBe(true));
    expect(paidWith()).toEqual({ account_id: "till", cash_tendered: 60 });
  });
});

describe("Return of a split sale", () => {
  const LINE = { id: "l1", kind: "product", description: "Screen protector", qty: 1, total: 50, returnable: 1 };
  const base = { id: "s9", sale_number: "S-9", total: 50, gift_card: 0, account_id: "till", lines: [LINE] };
  const accts = [{ id: "till", name: "Till", payment_option: "cash" }, { id: "card", name: "Card", payment_option: "card" }] as any;

  it("goes back the way it was paid, with no account to pick", async () => {
    saleDetail = { ...base, payments: [
      { account_id: "till", account_name: "Till", amount: 20, room: 20 }, { account_id: "card", account_name: "Card", amount: 30, room: 30 }] };
    const u = userEvent.setup();
    const done = vi.fn();
    render(<ReturnSheet saleId="s9" accounts={accts} onClose={() => {}} onDone={done} />);
    expect(await screen.findByText(/Goes back the way it was paid: Till \$20, Card \$30/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Refund from")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Return one more Screen protector" }));
    await u.click(screen.getByRole("button", { name: /Return and refund/ }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    const body = calls.find((c) => c.path === "/api/sales/s9/returns")!.body;
    expect(body.account_id).toBeNull();
  });

  it("a one-method sale still picks the account to refund from", async () => {
    saleDetail = { ...base, payments: [{ account_id: "till", account_name: "Till", amount: 50, room: 50 }] };
    render(<ReturnSheet saleId="s9" accounts={accts} onClose={() => {}} onDone={() => {}} />);
    expect(await screen.findByLabelText("Refund from")).toHaveValue("till");
  });
});


describe("SalesPOS at the counter", () => {
  it("a scan into Cash received adds the product and leaves the amount alone", async () => {
    accounts = [{ id: "till", name: "Till", payment_option: "cash" }];
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await act(async () => wedge("0123456789012"));
    const box = await screen.findByLabelText("Cash received") as HTMLInputElement;
    fireEvent.change(box, { target: { value: "20" } });
    let at = Date.now() + 1000;
    for (const key of [..."0123456789012", "Enter"]) {
      const ev = createEvent.keyDown(box, { key });
      Object.defineProperty(ev, "timeStamp", { value: (at += 5) });
      fireEvent(box, ev);
      if (key !== "Enter") fireEvent.change(box, { target: { value: box.value + key } });
    }
    await waitFor(() => expect(within(cartLines()[0]).getByLabelText(/^Quantity of/)).toHaveValue(2));
    expect(screen.getByLabelText("Cash received")).toHaveValue(20);
    expect(calls.some((c) => c.path === "/api/sales" && c.method === "POST")).toBe(false);
  });

  it("the cart is still there after leaving the page, and Hold puts it aside", async () => {
    const u = userEvent.setup();
    const first = render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await waitFor(() => expect(cartLines()).toHaveLength(1));
    first.unmount();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    expect(cartLines()).toHaveLength(1);
    await u.click(screen.getByRole("button", { name: "Hold" }));
    expect(cartLines()).toHaveLength(0);
    await u.click(screen.getByRole("button", { name: "1 on hold" }));
    await u.click(screen.getByRole("button", { name: "Open" }));
    expect(cartLines()).toHaveLength(1);
    expect(screen.queryByText("1 on hold")).toBeNull();
  });

  it("the price list's price at this quantity is used, a typed price stays", async () => {
    quote = (b: any) => ({ ...plainQuote(b), list_prices: b.lines.map((l: any) => (l.qty >= 2 ? 8 : 9.5)) });
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    await u.click(screen.getByRole("button", { name: "Increase quantity" }));
    await waitFor(() => expect(chargeBtn()).toHaveTextContent("$16"));
    await u.click(screen.getByRole("button", { name: /Change price/ }));
    await u.clear(screen.getByLabelText("Price of USB-C cable")); await u.type(screen.getByLabelText("Price of USB-C cable"), "7");
    await waitFor(() => expect(chargeBtn()).toHaveTextContent("$14"));
  });

  it("more than there is in stock says so and can't be charged", async () => {
    const u = userEvent.setup();
    render(<SalesPOS />, { wrapper: MemoryRouter });
    await u.click(await screen.findByText("USB-C cable"));
    fireEvent.change(screen.getByLabelText("Quantity of USB-C cable"), { target: { value: "5" } });
    expect(await screen.findByText("Only 4 in stock")).toBeInTheDocument();
    expect(chargeBtn()).toBeDisabled();
  });
});
