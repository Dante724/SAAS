// The counter's pictures: tiles or list, the card beside an item, and where the sale is made.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, cleanup } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
import { MemoryRouter } from "react-router-dom";
import SalesPOS from "./SalesPOS";

const THUMB = "data:image/jpeg;base64,c21hbGw=", FULL = "data:image/jpeg;base64,d2hvbGU=", SHARP = "data:image/jpeg;base64,c2hhcnA=";
const reply = (b: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => b, text: async () => JSON.stringify(b) }) as Response;
let goods: any[], places: any[], accounts: any[], asked: string[], cantSell: Record<string, any>, elsewhere: Record<string, any>, listPrice: number | null, stored: Record<string, any>;
beforeEach(() => {
  localStorage.clear(); sessionStorage.clear(); asked = []; cantSell = {}; elsewhere = {}; listPrice = null; stored = {};
  goods = [{ id: "a", kind: "product", name: "iPhone 13 Battery", category: "Batteries", sku: "A1", sell_price: 10, qty_available: 9 },
    { id: "b", kind: "product", name: "Blue thing", sku: "B1", sell_price: 20, qty_available: 9, image_data: THUMB },
    { id: "c", kind: "product", name: "iPad Screen", sku: "C1", sell_price: 30, qty_available: 0 }, { id: "d", kind: "service", name: "Data recovery", sell_price: null }];
  places = [{ id: "l1", name: "Main" }]; accounts = [{ id: "c1", name: "Till", payment_option: "cash" }, { id: "c2", name: "Terminal", payment_option: "card" }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"), p = u.pathname, at = u.searchParams.get("location_id"), b = init?.body ? JSON.parse(String(init.body)) : null;
    asked.push(`${init?.method || "GET"} ${p}${at ? ` at ${at}` : ""}`);
    if (p === "/api/sales/till") return reply({ location: places.find((x) => x.id === at) || places[0], branches: places, not_here: (at && cantSell[at]) || null, accounts, account_id: "c1", take_payments: true, services: true, today: null });
    if (p === "/api/sales/items/photos") return reply({ photos: Object.fromEntries((u.searchParams.get("ids") || "").split(",").map((id) => [id, SHARP])) });
    if (p === "/api/settings/industry-template") return reply({ current: "small_engine", describe: {} });
    if (p.endsWith("/photo")) return reply({ image_data: FULL });
    if (p === "/api/sales/items") { const ids = u.searchParams.get("ids")?.split(","), all = goods.filter((x) => !ids || ids.includes(x.id)).map((x) => (at === "l2" && elsewhere[x.id] ? { ...x, ...elsewhere[x.id] } : x)); return reply({ items: all, total: all.length }); }
    if (p === "/api/sales/quote") { const t = b.lines.reduce((s: number, l: any) => s + l.qty * l.unit_price, 0); return reply({ subtotal: t, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: t, gift_card: 0, due: t, problems: {}, list_prices: b.lines.map(() => (b.location_id === "l2" ? listPrice : null)) }); }
    if (p.startsWith("/api/prefs/")) { if (b) stored[p] = b; return reply({ value: null }); }
    return reply({ items: [], tree: [] });
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const rest = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const open = async (top = "") => { if (top) localStorage.setItem("ros_loc", top); render(<SalesPOS />, { wrapper: MemoryRouter }); await rest(450); };
const item = (name: string) => screen.getAllByText(name).map((x) => x.closest("[data-item]")).find(Boolean) as HTMLElement;
const button = (name: string) => item(name).querySelector("button")!;
const card = () => screen.queryByTestId("picture-card");
let px = 0;
const over = (name: string) => act(async () => { fireEvent(item(name), new MouseEvent("pointermove", { bubbles: true, clientX: (px += 3), clientY: 5 }) as any); });
// jsdom has no PointerEvent: a plain event with the fields the card reads
const touch = (type: string, el: Element, x = 5) => act(async () => { const e: any = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: 5, detail: 1 }); Object.defineProperty(e, "pointerType", { value: "touch" }); fireEvent(el, e); });
const mouse = () => { Object.defineProperty(MouseEvent.prototype, "pointerType", { value: "mouse", configurable: true }); };
beforeEach(mouse);
afterEach(() => { delete (MouseEvent.prototype as any).pointerType; });
const quiet = () => asked.filter((x) => x.endsWith("/photo")).length;
const put = async (name: string) => { await act(async () => { fireEvent.click(button(name)); }); await rest(300); };

describe("the picture card", () => {
  it("opens after a short rest, goes along to the next item, and closes when the cursor leaves", async () => {
    await open(); await over("iPhone 13 Battery"); expect(card()).toBeNull();
    await rest(160); expect(card()).toHaveTextContent("iPhone 13 Battery$109 in stockMain"); expect(card()!.querySelector("[data-symbol=battery]")).toBeTruthy();
    await over("Blue thing"); await rest(20); expect(card()).toHaveTextContent("Blue thing");
    await act(async () => { fireEvent(item("Blue thing").parentElement!.parentElement!, new MouseEvent("pointerout", { bubbles: true, clientX: 900, clientY: 900, relatedTarget: document.body }) as any); });
    await rest(150); expect(card()).toBeNull();
  });
  it("shows an item that is out of stock too, and no price where there is none to see", async () => {
    await open(); await over("iPad Screen"); await rest(160); expect(button("iPad Screen")).toBeDisabled(); expect(card()).toHaveTextContent("Out of stock");
    await over("Data recovery"); await rest(20); expect(card()!.textContent).toBe("Data recoveryService");
  });
  it("closes with Escape and when the list scrolls", async () => {
    await open(); await over("Blue thing"); await rest(160); await act(async () => { fireEvent.keyDown(document.body, { key: "Escape" }); }); expect(card()).toBeNull();
    await over("iPhone 13 Battery"); await rest(160); expect(card()).toBeTruthy(); await act(async () => { fireEvent.scroll(item("Blue thing").closest(".overflow-y-auto")!); }); expect(card()).toBeNull();
  });
  it("fetches the whole photo once, when the card shows it, and never for the list", async () => {
    const small = THUMB.replace("c21h", "b25l"); goods[1].image_data = small; await open(); expect(quiet()).toBe(0);
    await over("iPhone 13 Battery"); await rest(350); expect(quiet()).toBe(0);
    await over("Blue thing"); await rest(20); expect(card()!.querySelector("img")).toHaveAttribute("src", small);
    await rest(300); expect(quiet()).toBe(1); expect(card()!.querySelector("img")).toHaveAttribute("src", FULL);
    await over("iPad Screen"); await rest(20); await over("Blue thing"); await rest(300); expect(quiet()).toBe(1);
  });
  it("opens with a long press that adds nothing; a tap adds", async () => {
    await open(); const b = button("Blue thing");
    await touch("pointerdown", b); await rest(500); expect(card()).toHaveTextContent("Blue thing"); await touch("pointerup", b);
    await act(async () => { fireEvent.click(b, { detail: 1 }); }); expect(screen.queryAllByTestId("cart-line")).toHaveLength(0);
    await touch("pointerdown", b); expect(card()).toBeNull(); await touch("pointerup", b); await act(async () => { fireEvent.click(b, { detail: 1 }); });
    expect(screen.getAllByTestId("cart-line")).toHaveLength(1); await rest(500); expect(card()).toBeNull();
  });
  it("a finger that moves is scrolling, not pressing", async () => {
    await open(); const b = button("Blue thing"); await touch("pointerdown", b); await touch("pointermove", b, 40); await rest(500); expect(card()).toBeNull();
  });
});

describe("items", () => {
  it("stand beside their line in the sale, and photos are never stored with it", async () => {
    await open(); await put("Blue thing"); await put("iPhone 13 Battery");
    const [x, y] = screen.getAllByTestId("cart-line"); expect(x.querySelector("img")).toHaveAttribute("src", THUMB); expect(y.querySelector("[data-symbol=battery]")).toBeTruthy();
    expect(JSON.stringify({ ...localStorage })).not.toContain(THUMB);
  });
  it("are tiles first, and the list once it is picked", async () => {
    await open(); expect(screen.getByRole("button", { name: "Tiles" })).toHaveAttribute("aria-pressed", "true");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "List" })); }); cleanup(); await open();
    expect(screen.getByRole("button", { name: "List" })).toHaveAttribute("aria-pressed", "true"); expect(item("Blue thing")).toHaveTextContent("B1, 9 in stock");
  });
});

describe("where the sale is made", () => {
  const two = () => { places = [{ id: "l1", name: "Main" }, { id: "l2", name: "North" }]; };
  const move = async (to: string) => { await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Change where you sell from" })); }); await act(async () => { fireEvent.click(screen.getByRole("menuitemradio", { name: to })); }); await rest(500); };
  it("says nothing with one branch", async () => { await open(); expect(screen.queryByText(/Selling from/)).toBeNull(); expect(screen.queryByText(/at Main/)).toBeNull(); });
  it("is the top bar's branch, with nothing to pick in the sale", async () => {
    two(); await open("l2"); expect(asked).toContain("GET /api/sales/till at l2"); expect(screen.queryByText(/Selling from/)).toBeNull(); expect(screen.getByText("at North")).toBeInTheDocument();
  });
  it("is a quiet line with Change for all locations", async () => { two(); await open(); expect(screen.getByText("Selling from Main")).toBeInTheDocument(); await move("North"); expect(screen.getByText("Selling from North")).toBeInTheDocument(); });
  it("keeps the sale when it changes, and says what is different", async () => {
    two(); elsewhere = { a: { qty_available: 0 }, b: { qty_available: 0 } }; await open(); await put("Blue thing"); await put("iPhone 13 Battery"); await move("North");
    expect(screen.getAllByTestId("cart-line")).toHaveLength(2); expect(screen.getByText("2 items aren't in stock at North.")).toBeInTheDocument();
  });
  it("says when a price changed", async () => {
    two(); listPrice = 25; await open(); await put("Blue thing"); await move("North"); expect(screen.getByText("1 price changed at North.")).toBeInTheDocument(); expect(screen.getByTestId("sale-total")).toHaveTextContent("25");
  });
  it("says so after the top bar changed it too", async () => {
    two(); elsewhere = { b: { qty_available: 0 } }; await open("l1"); await put("Blue thing"); cleanup(); await open("l2"); await rest(200);
    expect(screen.getAllByTestId("cart-line")).toHaveLength(1); expect(screen.getByText("1 item isn't in stock at North.")).toBeInTheDocument();
  });
  it("says when the top bar's branch can't sell, and offers the others", async () => {
    two(); cantSell = { l9: { id: "l9", name: "Depot", closed: false } }; await open("l9");
    expect(screen.getByRole("alert")).toHaveTextContent("You can't sell at Depot. Selling from Main"); await move("North"); expect(screen.getByText(/Selling from North/)).toBeInTheDocument();
    cleanup(); cantSell.l9.closed = true; await open("l9"); expect(screen.getByRole("alert")).toHaveTextContent("Depot is closed. Selling from North");
  });
});

describe("paying", () => {
  it("has a block for each cashbox up to four, then a list", async () => {
    await open(); await put("Blue thing"); expect(screen.getAllByRole("radio").map((x) => x.textContent)).toEqual(["Cash", "Card"]); cleanup();
    accounts = Array.from({ length: 5 }, (_, i) => ({ id: `x${i}`, name: `Counter drawer number ${i}`, payment_option: "cash" })); await open();
    expect(screen.queryAllByRole("radio")).toHaveLength(0); expect(screen.getByLabelText("Paid by")).toBeInTheDocument();
  });
});

describe("the tiles' photos", () => {
  const asks = () => asked.filter((x) => x.includes("/items/photos")).length;
  it("show the small one at once, then a sharper one, asked for once for all that have a photo", async () => {
    goods[1].image_data = THUMB.replace("c21h", "dGls"); await open(); await rest(100);
    expect(asks()).toBe(1); expect(item("Blue thing").querySelector("img")).toHaveAttribute("src", SHARP);
    await put("Blue thing"); expect(screen.getByTestId("cart-line").querySelector("img")).toHaveAttribute("src", goods[1].image_data);
  });
  it("aren't asked for when nothing has a photo", async () => { goods[1].image_data = null; await open(); await rest(100); expect(asks()).toBe(0); });
});

describe("the sale panel", () => {
  it("counts the items beside the title, and lights up the line just added in blue", async () => {
    await open(); expect(screen.queryByTestId("sale-count")).toBeNull();
    await act(async () => { fireEvent.click(button("iPhone 13 Battery")); }); expect(screen.getByTestId("sale-count").textContent).toBe("1 item");
    expect(screen.getByTestId("cart-line").className).toContain("bg-blue-50"); await rest(1000); expect(screen.getByTestId("cart-line").className).not.toContain("bg-blue-50");
    await put("iPhone 13 Battery"); expect(screen.getByTestId("sale-count").textContent).toBe("2 items"); expect(screen.getByRole("heading", { name: "Sale" })).toBeTruthy();
  });
  it("offers quick amounts of cash: one tap fills it in and shows the change, another takes it out", async () => {
    accounts[0].currency_code = "USD"; goods[0].sell_price = 37.42; await open(); await put("iPhone 13 Battery");
    const quick = screen.getByRole("group", { name: "Cash received, quick amounts" }); expect([...quick.children].map((x) => x.textContent)).toEqual(["$37.42", "$40", "$50"]);
    await act(async () => { fireEvent.click(quick.children[2]); });
    expect(screen.getByLabelText("Cash received", { selector: "input" })).toHaveValue(50); expect(screen.getByTestId("change-due").textContent).toBe("Change$12.58"); expect(quick.children[2]).toHaveAttribute("aria-pressed", "true");
    await act(async () => { fireEvent.click(quick.children[2]); }); expect(screen.queryByTestId("change-due")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("radio", { name: /Card/ })); }); expect(screen.queryByRole("group", { name: "Cash received, quick amounts" })).toBeNull();
  });
  it("a quick amount never charges by itself", async () => {
    await open(); await put("iPhone 13 Battery"); const quick = screen.getByRole("group", { name: "Cash received, quick amounts" });
    for (const b of [...quick.children]) await act(async () => { fireEvent.click(b); fireEvent.keyDown(b, { key: "Enter" }); });
    await rest(300); expect(asked.filter((x) => x.startsWith("POST /api/sales") && !x.startsWith("POST /api/sales/quote"))).toEqual([]);
  });
  it("cash given for the old total is asked for again when the sale changes, and not when it doesn't", async () => {
    await open(); await put("iPhone 13 Battery"); const cash = () => screen.getByLabelText("Cash received", { selector: "input" });
    const give = (v: string) => act(async () => { fireEvent.change(cash(), { target: { value: v } }); });
    await give("10"); await rest(300); expect(cash()).toHaveValue(10);
    await put("iPhone 13 Battery"); expect(cash()).toHaveValue(null); expect(screen.queryByTestId("split-auto")).toBeNull();
    await give("50"); expect(screen.getByTestId("change-due").textContent).toBe("Change$30");
    await act(async () => { fireEvent.click(screen.getByLabelText("Decrease quantity")); }); await rest(300); expect(cash()).toHaveValue(null); expect(screen.queryByTestId("change-due")).toBeNull();
    // typed before the new total is there: it is for that one
    await act(async () => { fireEvent.click(button("iPhone 13 Battery")); }); await give("100"); await rest(400); expect(cash()).toHaveValue(100); expect(screen.getByTestId("change-due").textContent).toBe("Change$80");
    await give("5"); expect(screen.getByTestId("split-auto").textContent).toContain("$15 left");
  });
  it("draws what a word means in the shop's trade", async () => {
    goods[0].name = "Chain"; goods[0].category = null; await open(); await rest(100); expect(item("Chain").querySelector("[data-symbol=sawchain]")).toBeTruthy();
  });
});
