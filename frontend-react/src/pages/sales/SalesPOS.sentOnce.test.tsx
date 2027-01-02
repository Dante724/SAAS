// A cart becomes one sale, whatever happens to the connection, the page or the tab. The server here keeps
// its once-only keys for real: the same key gives the first sale again, and a key it gave up is refused.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, createEvent, act, within, cleanup, type RenderResult } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/scanner", async (orig) => ({ ...(await orig<typeof import("../../lib/scanner")>()), scanBeep: vi.fn() }));
vi.mock("../../components/ReaderCharge", () => ({ default: ({ onClose }: any) => <div role="dialog" aria-label="Card reader">
  <button onClick={() => onClose({ status: "succeeded" })}>Approve card</button><button onClick={() => onClose({ status: "declined" })}>Decline card</button></div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => true }));
import { MemoryRouter } from "react-router-dom";
import SalesPOS from "./SalesPOS";
import { scanBeep } from "../../lib/scanner";

const reply = (b: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => b, text: async () => JSON.stringify(b) }) as Response;
const ACC = [{ id: "c1", name: "Till", payment_option: "cash" }, { id: "c2", name: "Card", payment_option: "card" }];
const lost = () => { throw new TypeError("Failed to fetch"); };
let goods: Record<string, any>, places: any[], sales: any[], keys: Record<string, any>, posts: { key: string; body: any }[], paid: any, asked: string[];
/** drop: the next sale is made but its answer gets lost; late: it hasn't reached the server yet; hang: the answer waits. */
let net: { drop?: boolean; offline?: boolean; late?: { key: string; body: any }[]; hang?: Promise<void>; running?: boolean; till?: string; clients?: "slow" | "fail"; dropPay?: boolean; gift?: number };
const priced = (b: any) => { const sub = b.lines.reduce((s: number, l: any) => s + l.qty * l.unit_price, 0), gift = b.gift_card_code ? net.gift || 0 : 0;
  return { subtotal: sub, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: sub, gift_card: gift, due: sub - gift, problems: {}, list_prices: b.lines.map(() => null) }; };
function make(key: string, b: any): Response {
  if (keys[key] === "given up") return reply({ detail: "This request was given up" }, 409);
  if (!keys[key]) { const q = priced(b), n = sales.length + 1; keys[key] = { id: `s${n}`, sale_number: `S-${n}`, total: q.total, due: q.due, paid: !!(b.account_id || b.payments), change_due: null }; sales.push({ ...keys[key], lines: b.lines.map((l: any) => `${l.qty} ${l.description}`) }); }
  return reply(keys[key], 201);
}
beforeEach(() => {
  localStorage.clear(); sessionStorage.clear(); vi.mocked(scanBeep).mockClear();
  goods = { A1: { id: "a", kind: "product", name: "Cable", sku: "A1", sell_price: 10, qty_available: 9 }, B1: { id: "b", kind: "product", name: "Case", sku: "B1", sell_price: 20, qty_available: 9 } };
  places = [{ id: "l1", name: "Main" }]; sales = []; keys = {}; posts = []; net = {}; paid = null; asked = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"), m = init?.method || "GET", b = init?.body ? JSON.parse(String(init.body)) : null, p = u.pathname, at = u.searchParams.get("location_id");
    asked.push(`${m} ${p}${at ? ` at ${at}` : ""}`);
    if (net.offline) lost();
    if (p === "/api/sales/till") { if (net.till && at === net.till) return reply({ detail: "no" }, 500); const l = places.find((x) => x.id === at) || places[0]; return reply({ location: l, branches: places, accounts: ACC, account_id: "c2", take_payments: true, services: true, today: null }); }
    if (p === "/api/sales/quote") return reply(priced(b));
    if (p === "/api/sales/lookup") { const it = goods[(u.searchParams.get("code") || "").slice(0, 2)]; return reply({ items: it ? [it] : [] }); }
    if (p === "/api/sales/items") { const ids = u.searchParams.get("ids")?.split(","), all = Object.values(goods).filter((x) => !ids || ids.includes(x.id)); return reply({ items: all, total: all.length }); }
    if (p.startsWith("/api/sales/sent/")) {
      const k = p.split("/").pop()!, s = keys[k];
      if (net.running) return reply({ state: "running" });
      if (!s && m === "POST") keys[k] = "given up";
      return reply(s && s !== "given up" ? { state: "done", sale: s, deleted: !!sales.find((x) => x.id === s.id)?.deleted } : { state: "none" });
    }
    if (p === "/api/sales" && m === "POST") {
      const key = (init!.headers as any)["Idempotency-Key"]; posts.push({ key, body: b });
      if (net.late) { net.late.push({ key, body: b }); lost(); }
      if (net.hang) await net.hang;
      const r = make(key, b);
      if (net.drop) { net.drop = false; net.offline = true; lost(); }
      return r;
    }
    if (p.endsWith("/pay")) { if (paid) return reply({ detail: "This sale is already paid" }, 409); paid = b; if (net.dropPay) { net.dropPay = false; net.offline = true; lost(); } return reply({ id: "s1", paid: true, due: sales[0].due, change_due: null }); }
    if (/^\/api\/sales\/s\d+$/.test(p) && m === "GET") return reply({ ...sales.find((x) => x.id === p.split("/").pop()), paid: !!paid, lines: [] });
    if (p.endsWith("/receipt")) return reply({ sale_number: "x", shop_name: "s", total: 1, paid: true, lines: [], text: "" });
    if (p === "/api/clients") return net.clients === "fail" ? reply({ detail: "x" }, 500) : net.clients === "slow" ? new Promise<Response>(() => undefined) : reply({ items: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

let clock = 0;
/** A scanner: every key 5 ms after the last, then Enter; into `box` it also types. */
function wedge(code: string, box?: HTMLInputElement) {
  clock = Math.max(clock + 500, Date.now());
  let first = true;                                            // a tap selects what the box holds, so the first key replaces it
  for (const key of [...code, "Enter"]) {
    const to = box || document.body, ev = createEvent.keyDown(to, { key });
    Object.defineProperty(ev, "timeStamp", { value: (clock += 5) });
    if (fireEvent(to, ev) && box && key.length === 1) { fireEvent.change(box, { target: { value: first ? key : box.value + key } }); first = false; }
  }
}
const rest = (ms = 300) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const open = async () => { const r = render(<SalesPOS />, { wrapper: MemoryRouter }); await rest(450); return r; };
const scan = async (code: string) => { await act(async () => wedge(code)); await rest(); };
const click = async (name: RegExp | string, where: RenderResult | typeof screen = screen) => { await act(async () => { fireEvent.click(where.getByRole("button", { name })); }); await rest(); };
const lines = (where: RenderResult | typeof screen = screen) => where.queryAllByTestId("cart-line").map((l) => `${(within(l).getByLabelText(/^Quantity/) as HTMLInputElement).value} ${l.querySelector("span[title]")!.textContent}`);
const btn = (name: RegExp | string, where: RenderResult | typeof screen = screen) => where.getByRole("button", { name }) as HTMLButtonElement;
const receipt = () => screen.queryByText(/^Sale S-\d+ is paid/)?.textContent;
const made = () => sales.map((s) => s.lines.join(", "));
const CHARGE = /^Charge(?! on)/;
const stored = () => Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i)!).filter((k) => k.startsWith("pos_cart")).map((k) => localStorage.getItem(k)).join("\n");
/** Two tabs of one browser: what one stores, the other is told. */
function tabs() {
  const proto = Object.getPrototypeOf(localStorage), set = proto.setItem;
  vi.spyOn(proto, "setItem").mockImplementation(function (this: Storage, k: any, v: any) { set.call(this, k, v); setTimeout(() => act(() => { window.dispatchEvent(new StorageEvent("storage", { key: k })); }), 0); });
}

describe("a sale whose answer gets lost", () => {
  it("can't be cleared until it is known, and the next cart is a sale of its own", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE);
    expect(btn("Clear")).toBeDisabled();
    net.offline = false; await click("Check now");
    expect(receipt()).toBe("Sale S-1 is paid");
    await scan("A1xx"); await click(CHARGE);
    expect(receipt()).toBe("Sale S-2 is paid");
    expect(made()).toEqual(["1 Cable", "1 Cable"]);
    expect(posts[0].key).not.toBe(posts[1].key);
  });

  it("is asked about after a reload, before anything can be charged", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE);
    cleanup(); await open();                                      // still offline
    expect(lines()).toEqual(["1 Cable"]);
    expect(btn(/^(Charge(?! on)|Save sale)/)).toBeDisabled();
    cleanup(); net.offline = false; await open();
    expect(receipt()).toBe("Sale S-1 is paid");
    expect(lines()).toEqual([]);
    expect(made()).toEqual(["1 Cable"]);
  });

  it("is asked about after Recent sales and back", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE); net.offline = false;
    await act(async () => { fireEvent.click(screen.getByText("Recent sales")); }); await rest();
    await act(async () => { fireEvent.click(screen.getByText("Counter")); }); await rest();
    expect(receipt()).toBe("Sale S-1 is paid");
    expect(made()).toEqual(["1 Cable"]);
  });

  it("is asked about when the page was reloaded while it was being sent", async () => {
    let go!: () => void; net.hang = new Promise((r) => { go = r; });
    await open(); await scan("A1xx"); await click(CHARGE);
    net.running = true; cleanup(); await open();
    expect(screen.queryByRole("button", { name: CHARGE })).toBeDisabled();
    await act(async () => go()); net.running = false; net.hang = undefined; await rest();
    await click("Check now");
    expect(receipt()).toBe("Sale S-1 is paid");
    expect(made()).toEqual(["1 Cable"]);
  });

  it("stores the cart as sent, with its key, before it goes out", async () => {
    let go!: () => void; net.hang = new Promise((r) => { go = r; });
    await open(); await scan("A1xx"); await click(CHARGE);
    const now = JSON.parse(localStorage.getItem("pos_cart_now_me")!);
    expect(now).toMatchObject({ id: posts[0].key, state: "sending", request: { expected_due: 10 } });
    await act(async () => go()); await rest();
    expect(receipt()).toBe("Sale S-1 is paid");
  });

  it("keeps held sales where they are until it is known", async () => {
    await open(); await scan("B1xx"); await click("Hold"); await scan("A1xx"); net.drop = true; await click(CHARGE);
    expect(btn("1 on hold")).toBeDisabled(); expect(btn("Hold")).toBeDisabled();
    net.offline = false; await click("Check now");
    expect(receipt()).toBe("Sale S-1 is paid");
    await click("1 on hold"); await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Open" })); }); await rest();
    expect(lines()).toEqual(["1 Case"]);
  });

  it("that wasn't made can't be made later by the first request", async () => {
    await open(); await scan("A1xx"); net.late = []; await click(CHARGE);
    const late = net.late!; net.late = undefined;
    expect(screen.getByText(/wasn't made/)).toBeInTheDocument();
    await scan("B1xx");                                          // the cart changes before it is charged again
    await click(CHARGE);
    make(late[0].key, late[0].body);                             // now the first one gets there
    expect(made()).toEqual(["1 Cable, 1 Case"]);
  });

  it("and was deleted since says so", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE);
    sales[0].deleted = true; net.offline = false; await click("Check now");
    expect(screen.getByText(/S-1 went through and was deleted since/)).toBeInTheDocument();
    expect(receipt()).toBeUndefined(); expect(lines()).toEqual(["1 Cable"]);
    expect(btn(CHARGE)).toBeEnabled();
  });

  it("asks by itself when the connection is back", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE); net.offline = false;
    await act(async () => { window.dispatchEvent(new Event("online")); }); await rest();
    expect(receipt()).toBe("Sale S-1 is paid");
  });
});

describe("an item scanned at the wrong moment", () => {
  it("while the sale is charged is refused with the error sound, not lost", async () => {
    let go!: () => void; net.hang = new Promise((r) => { go = r; });
    await open(); await scan("A1xx"); await click(CHARGE); vi.mocked(scanBeep).mockClear();
    await scan("B1xx");
    expect(scanBeep).toHaveBeenLastCalledWith(false); expect(scanBeep).not.toHaveBeenCalledWith(true);
    expect(screen.getByRole("status")).toHaveTextContent("Nothing was added to it");
    expect(lines()).toEqual(["1 Cable"]);
    await act(async () => go()); await rest();
    expect(made()).toEqual(["1 Cable"]);
  });

  it("while it isn't known is refused the same way", async () => {
    await open(); await scan("A1xx"); net.drop = true; await click(CHARGE); net.offline = false; net.running = true; vi.mocked(scanBeep).mockClear();
    await scan("B1xx");
    expect(scanBeep).toHaveBeenLastCalledWith(false); expect(lines()).toEqual(["1 Cable"]);
    expect(screen.getByRole("status")).toHaveTextContent("Check the last sale first");
  });

  it("on a saved, unpaid sale doesn't say Added", async () => {
    await open(); await scan("A1xx"); await click("Charge on reader"); await click("Decline card"); vi.mocked(scanBeep).mockClear();
    await scan("B1xx");
    expect(scanBeep).toHaveBeenLastCalledWith(false); expect(scanBeep).not.toHaveBeenCalledWith(true);
    expect(screen.getByRole("status")).toHaveTextContent("Finish or delete the unpaid sale first");
  });

  it("the same IMEI twice says it is there already", async () => {
    goods.S1 = { id: "s", kind: "product", name: "Phone", sku: "S1", sell_price: 5, qty_available: 9, serialized: true, serial: "IM1" };
    await open(); await scan("S1xx"); vi.mocked(scanBeep).mockClear(); await scan("S1xx");
    expect(scanBeep).toHaveBeenLastCalledWith(false); expect(screen.getByRole("status")).toHaveTextContent("IM1 is already in this sale");
    expect(lines()).toEqual(["1 Phone"]);
  });

  it("into a quantity leaves the line's IMEIs as they were", async () => {
    goods.S1 = { id: "s", kind: "product", name: "Phone", sku: "S1", sell_price: 5, qty_available: 9, serialized: true, serial: "IM1" };
    await open(); await scan("S1xx"); goods.S1 = { ...goods.S1, serial: "IM2" }; await scan("S1xy");
    const box = screen.getByLabelText("Quantity of Phone") as HTMLInputElement;
    await act(async () => wedge("012345678905", box)); await rest();
    const line = JSON.parse(localStorage.getItem("pos_cart_now_me")!).lines[0];
    expect(line).toMatchObject({ qty: 2, serials: ["IM1", "IM2"] });
    expect(box).toHaveValue(2);
  });

  it("into a quantity leaves the bins chosen by hand", async () => {
    localStorage.setItem("pos_cart_now_me", JSON.stringify({ id: "k1", state: "open", at: Date.now(), client: null, discount: 0, coupon: "", points: 0, lines: [
      { key: "x", kind: "product", ref_id: "a", description: "Cable", unit_price: 10, qty: 2, discount: 0, stock: 9, held: [{ bin_id: "b1", bin: "B1", qty: 5 }, { bin_id: "b2", bin: "B2", qty: 5 }], picks: [{ bin_id: "b2", qty: 2 }] }] }));
    goods.A1.bins = [{ bin_id: "b1", bin: "B1", qty: 5 }, { bin_id: "b2", bin: "B2", qty: 5 }];
    await open();
    await act(async () => wedge("412345678905", screen.getByLabelText("Quantity of Cable") as HTMLInputElement)); await rest();
    expect(JSON.parse(localStorage.getItem("pos_cart_now_me")!).lines[0]).toMatchObject({ qty: 2, picks: [{ bin_id: "b2", qty: 2 }] });
  });
});

describe("two tabs", () => {
  it("make one sale of the same cart", async () => {
    tabs();
    const a = await open(); await act(async () => { fireEvent.click(a.getAllByRole("button", { name: /Cable/ })[0]); }); await rest();
    const b = await open();
    const one = within(a.container as HTMLElement) as any, two = within(b.container as HTMLElement) as any;
    expect(lines(two)).toEqual(["1 Cable"]);
    await act(async () => { fireEvent.click(btn(CHARGE, one)); fireEvent.click(btn(CHARGE, two)); }); await rest(400);
    expect(made()).toEqual(["1 Cable"]);
    expect(lines(one)).toEqual([]); expect(lines(two)).toEqual([]);
  });

  it("make one sale even when the second was not told that the first is charging", async () => {
    const a = await open(); await act(async () => { fireEvent.click(a.getAllByRole("button", { name: /Cable/ })[0]); }); await rest();
    const b = await open();
    const one = within(a.container as HTMLElement) as any, two = within(b.container as HTMLElement) as any;
    await act(async () => { fireEvent.click(btn(CHARGE, one)); }); await rest();
    await act(async () => { fireEvent.click(btn(CHARGE, two)); }); await rest();
    expect(made()).toEqual(["1 Cable"]);
  });

  it("open a held sale once, and keep each other's", async () => {
    const a = await open(), b = await open();
    const one = within(a.container as HTMLElement) as any, two = within(b.container as HTMLElement) as any;
    await act(async () => { fireEvent.click(one.getAllByRole("button", { name: /Cable/ })[0]); }); await rest(); await click("Hold", one);
    await act(async () => { fireEvent.click(two.getAllByRole("button", { name: /Case/ })[0]); }); await rest(); await click("Hold", two);
    const held = () => JSON.parse(localStorage.getItem("pos_cart_held_me") || "[]").map((h: any) => h.lines[0].description);
    expect(held()).toEqual(["Cable", "Case"]);
    const take = async (tab: any) => { await act(async () => { fireEvent.click(tab.getByRole("button", { name: /on hold/ })); }); await rest(); await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getAllByRole("button", { name: "Open" })[0]); }); await rest(); };
    await take(one);
    expect(held()).toEqual(["Case"]);
    await act(async () => { fireEvent.click(two.getByRole("button", { name: /on hold/ })); }); await rest();
    for (const o of within(screen.getByRole("dialog")).getAllByRole("button", { name: "Open" }).slice(0, 1)) await act(async () => { fireEvent.click(o); });
    await rest();
    expect([...held(), ...JSON.parse(localStorage.getItem("pos_cart_now_me")!).lines.map((l: any) => l.description)].sort()).toEqual(["Cable", "Case"]);
  });
});

describe("what stays on the device", () => {
  const old = Date.now() - 3 * 24 * 3600 * 1000;
  it("no gift card code: it is asked for again after a reload", async () => {
    net.gift = 4; await open(); await scan("A1xx"); await click(/^Coupon, gift card/);
    fireEvent.change(screen.getByLabelText("Gift card"), { target: { value: "GC-ABCD-1234" } }); await rest();
    expect(btn(CHARGE)).toHaveTextContent("Charge $6");
    expect(stored()).not.toContain("GC-ABCD");
    cleanup(); await open();
    // the page still knows it while it is open; a reload starts the page again
    vi.resetModules(); cleanup();
    const again = (await import("./SalesPOS")).default, R = (await import("react-router-dom")).MemoryRouter;
    render(<R>{(await import("react")).createElement(again)}</R>); await rest(450);
    expect(screen.getByText(/Enter the gift card code again/)).toBeInTheDocument();
    expect(btn(CHARGE)).toBeDisabled();
    await click("Go without it");
    expect(btn(CHARGE)).toHaveTextContent("Charge $10"); expect(btn(CHARGE)).toBeEnabled();
  });

  it("nothing out of date, whoever's it is, and no code an older version kept", async () => {
    localStorage.setItem("pos_cart_now_other", JSON.stringify({ lines: [{ description: "Old" }], client: { id: "c", name: "Maria" }, at: old }));
    localStorage.setItem("pos_cart_held_other", JSON.stringify([{ id: "h1", lines: [{ description: "Old" }], client: { id: "c", name: "Maria" }, at: old }, { id: "h2", lines: [], client: null, giftCard: "GC-OLD", at: Date.now() }]));
    await open();
    expect(stored()).not.toMatch(/Maria|GC-OLD/); expect(stored()).toContain("h2");
  });

  it("nothing at all after signing out, but the key of a sale nobody knows about", async () => {
    const { forgetCarts } = await import("./carts");
    await open(); await scan("B1xx"); await click("Hold"); await scan("A1xx"); net.drop = true; await click(CHARGE);
    cleanup(); forgetCarts();
    expect(stored()).toContain(posts[0].key); expect(stored()).not.toMatch(/Cable|Case/);
    expect(localStorage.getItem("pos_cart_held_me")).toBeNull();
    net.offline = false; await open();
    expect(receipt()).toBe("Sale S-1 is paid");
  });

  it("an item archived meanwhile is named in the saved cart", async () => {
    await open(); await scan("A1xx"); await scan("B1xx"); cleanup(); delete goods.A1; await open();
    expect(screen.getByText("No longer sold. Take it off the sale.")).toBeInTheDocument();
    expect(btn(CHARGE)).toBeDisabled();
    fireEvent.click(screen.getAllByRole("button", { name: "Remove item" })[0]); await rest();
    expect(btn(CHARGE)).toBeEnabled();
  });
});

describe("the branch and the customer", () => {
  beforeEach(() => { places = [{ id: "l1", name: "Main" }, { id: "l2", name: "Airport" }]; });
  const pick = async (name: string) => { await click("Change where you sell from"); await act(async () => { fireEvent.click(screen.getByRole("menuitemradio", { name })); }); await rest(); };

  it("the branch picked is there again after a reload", async () => {
    await open(); await pick("Airport"); await scan("A1xx"); cleanup(); asked = []; await open();
    expect(asked).toContain("GET /api/sales/till at l2"); expect(screen.getByText("Selling from Airport")).toBeInTheDocument();
  });
  it("a branch that can't be opened says so and stays where it was", async () => {
    net.till = "l2"; await open(); await pick("Airport");
    expect(screen.getByRole("status")).toHaveTextContent("Couldn't open that branch"); expect(screen.getByText("Selling from Main")).toBeInTheDocument();
  });
  it("the customer box tells searching, failed and nobody apart", async () => {
    await open(); const box = screen.getByLabelText("Customer");
    net.clients = "slow"; await act(async () => { fireEvent.focus(box); fireEvent.change(box, { target: { value: "Maria" } }); });
    expect(screen.getByText("Searching…")).toBeInTheDocument(); expect(screen.queryByText(/No customer matches/)).toBeNull();
    net.clients = "fail"; await act(async () => { fireEvent.change(box, { target: { value: "Maria L" } }); }); await rest(400);
    expect(screen.getByText(/Couldn't search/)).toBeInTheDocument();
    net.clients = undefined; await click("try again"); await rest();
    expect(screen.getByText('No customer matches "Maria L"')).toBeInTheDocument();
  });
});

describe("a saved sale paid afterwards", () => {
  it("whose payment's answer got lost shows its receipt, not 'isn't paid yet'", async () => {
    await open(); await scan("A1xx"); await click("Charge on reader"); await click("Decline card");
    net.dropPay = true; await click(/^Take payment/);
    expect(screen.getByTestId("pending-sale")).toBeInTheDocument();
    net.offline = false; await act(async () => { fireEvent.click(screen.getByRole("radio", { name: /Till$/ })); });      // another way: a new request
    await click(/^Take payment/);
    expect(receipt()).toBe("Sale S-1 is paid"); expect(lines()).toEqual([]);
  });
  it("with a gift card shows the whole total on its receipt", async () => {
    net.gift = 4; await open(); await scan("A1xx"); await click(/^Coupon, gift card/);
    fireEvent.change(screen.getByLabelText("Gift card"), { target: { value: "GC-1" } }); await rest();
    await click("Charge on reader"); await click("Approve card");
    expect(receipt()).toBe("Sale S-1 is paid"); expect(screen.getByText("Sale S-1 is paid").parentElement).toHaveTextContent("$10");
  });
});
