// One device, several people: each has a cart and a key of their own, and what is left behind by an
// expired session names nobody. The server here knows who is asking by the sign-in of the request.
import { it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, within, cleanup, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/scanner", async (orig) => ({ ...(await orig<typeof import("../../lib/scanner")>()), scanBeep: vi.fn() }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
import SalesPOS from "./SalesPOS";
import { MeProvider } from "../../context/Me";
import { api } from "../../api/client";

const reply = (b: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => b, text: async () => JSON.stringify(b) }) as Response;
const lost = () => { throw new TypeError("Failed to fetch"); };
const pass = (id: string) => `h.${btoa(JSON.stringify({ sub: id }))}.s`;
const signIn = (id: string) => localStorage.setItem("ros_tok", pass(id));
const NAMES: Record<string, string> = { ana: "Ana", ben: "Ben" };
const CABLE = { id: "a", kind: "product", name: "Cable", sku: "A1", sell_price: 10, qty_available: 9 }, CASE = { ...CABLE, id: "b", name: "Case", sku: "B1", sell_price: 20 };
let sales: { key: string; by: string; lines: string[]; client: string | null; sale: any }[], keys: Record<string, any>, posts: string[], net: { drop?: boolean; offline?: boolean; expired?: boolean; noClient?: boolean };

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear(); sales = []; keys = {}; posts = []; net = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const p = new URL(url, "http://x").pathname, m = init?.method || "GET", b = init?.body ? JSON.parse(String(init.body)) : null, head = (init?.headers || {}) as Record<string, string>;
    if (net.offline) lost();
    const who = Object.keys(NAMES).find((id) => head.Authorization === `Bearer ${pass(id)}`);
    if (!who || net.expired) return reply({ detail: "Sign in" }, 401);
    if (p === "/api/auth/me") return reply({ id: who, name: NAMES[who], is_owner: true });
    if (p === "/api/sales/till") return reply({ location: { id: "l1", name: "Main" }, branches: [], accounts: [{ id: "c1", name: "Card", payment_option: "card" }], account_id: "c1", take_payments: true, services: true, today: null });
    if (p === "/api/sales/quote") { const t = b.lines.reduce((s: number, l: any) => s + l.qty * l.unit_price, 0); return reply({ subtotal: t, discount: 0, coupon: 0, loyalty: 0, discount_total: 0, taxes: [], tax_total: 0, tax_included: 0, total: t, gift_card: 0, due: t, problems: {}, list_prices: b.lines.map(() => null) }); }
    if (p === "/api/sales/items") return reply({ items: [CABLE, CASE], total: 2 });
    if (p.startsWith("/api/sales/sent/")) {
      const k = p.split("/").pop()!, made = sales.find((s) => s.key === k);
      if (!made) { keys[k] = "given up"; return reply({ state: "none" }); }
      return reply(made.by === who ? { state: "done", sale: made.sale, deleted: false } : { state: "other" });
    }
    if (p === "/api/sales" && m === "POST") {
      const key = head["Idempotency-Key"]; posts.push(key);
      if (keys[key]) return reply({ detail: "given up" }, 409);
      const n = sales.length + 1, sale = { id: `s${n}`, sale_number: `S-${n}`, total: 10, due: 10, paid: true, change_due: null };
      sales.push({ key, by: who, lines: b.lines.map((l: any) => l.description), client: b.client_id, sale });
      if (net.drop) { net.drop = false; net.offline = true; lost(); }
      return reply(sale, 201);
    }
    if (p === "/api/clients") return reply({ items: [{ id: "k1", name: "Maria Lopez", phone: "555-0142" }] });
    if (p === "/api/clients/k1") return net.noClient ? reply({ detail: "no" }, 403) : reply({ id: "k1", name: "Maria Lopez", phone: "555-0142" });
    return reply({ items: [] });
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const rest = (ms = 350) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const open = async () => { cleanup(); render(<MeProvider><SalesPOS /></MeProvider>, { wrapper: MemoryRouter }); await rest(500); };
const click = async (name: RegExp | string) => { await act(async () => { fireEvent.click(screen.getByRole("button", { name })); }); await rest(); };
const put = async (name: string) => { await act(async () => { fireEvent.click(within(screen.getByRole("region", { name: "Items" })).getByRole("button", { name: new RegExp(name) })); }); await rest(); };
const lines = () => screen.queryAllByTestId("cart-line").map((l) => l.querySelector("span[title]")!.textContent);
const cart = (who: string) => JSON.parse(localStorage.getItem(`pos_cart_now_${who}`) || "null");
const pick = async () => { await act(async () => { fireEvent.focus(screen.getByLabelText("Customer")); fireEvent.change(screen.getByLabelText("Customer"), { target: { value: "Mar" } }); }); await rest(600); await click(/Maria Lopez/); };
const stored = () => Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i)!).filter((k) => k.startsWith("pos_cart")).map((k) => localStorage.getItem(k)).join("\n");
const CHARGE = /^Charge/;
const charge = async () => { await waitFor(() => expect(screen.getByRole("button", { name: CHARGE })).toBeEnabled()); await click(CHARGE); };

async function unsure() {      // Ana's sale is made, its answer gets lost, and Ben signs in on the device
  signIn("ana"); await open(); await put("Cable"); net.drop = true; await charge();
  net.offline = false; signIn("ben"); await click("Check now");
}

it("somebody else's question leaves an unsure sale as it is, and says whose it is to check", async () => {
  await unsure();
  expect(screen.getByRole("alert")).toHaveTextContent("started by someone else");
  expect(screen.getByRole("button", { name: CHARGE })).toBeDisabled();
  expect(cart("ana")).toMatchObject({ id: posts[0], state: "unsure" });
  expect(sales).toHaveLength(1);
});

it("the other person goes on with a sale of their own, and the first gets their answer when they are back", async () => {
  await unsure(); await click("Start my own sale");
  expect(lines()).toEqual([]); expect(screen.queryByRole("alert")).toBeNull();
  await put("Case"); await charge();
  expect(screen.getByText("Sale S-2 is paid")).toBeInTheDocument();
  expect(sales.map((s) => [s.by, ...s.lines])).toEqual([["ana", "Cable"], ["ben", "Case"]]);
  expect(posts[1]).not.toBe(posts[0]); expect(cart("ana").id).toBe(posts[0]);
  signIn("ana"); await open();
  expect(screen.getByText("Sale S-1 is paid")).toBeInTheDocument();
  expect(sales).toHaveLength(2);
});

it("a cart is never charged under somebody else's sign-in", async () => {
  signIn("ana"); await open(); await put("Cable"); signIn("ben"); await charge();
  expect(sales).toEqual([]); expect(lines()).toEqual([]);
  expect(screen.getByRole("status")).toHaveTextContent("Ben is signed in");
  signIn("ana"); await open();
  expect(lines()).toEqual(["Cable"]);
});

it("an expired session leaves no names, and the same person goes on with items, customer and key", async () => {
  signIn("ana"); await open(); await put("Case"); await pick(); await click("Hold"); await put("Cable"); await pick();
  expect(stored()).toContain("Maria"); const id = cart("ana").id;
  net.expired = true; await act(async () => { await api.get("/sales/till").catch(() => undefined); });
  expect(localStorage.getItem("ros_tok")).toBeNull();
  expect(stored()).not.toMatch(/Maria|555-0142/); expect(stored()).toMatch(/Cable/); expect(stored()).toMatch(/Case/);
  net.expired = false; signIn("ana"); await open();
  expect(lines()).toEqual(["Cable"]); expect(screen.getByText("Maria Lopez")).toBeInTheDocument();
  await click("1 on hold"); expect(within(screen.getByRole("dialog")).getByText("Maria Lopez")).toBeInTheDocument();
  await click("Close"); await charge();
  expect(posts).toEqual([id]); expect(sales[0].client).toBe("k1");
}, 15000);

it("a customer whose name can't be read stays in the sale", async () => {
  signIn("ana"); await open(); await put("Cable"); await pick();
  net.expired = true; await act(async () => { await api.get("/sales/till").catch(() => undefined); });
  net.expired = false; net.noClient = true; signIn("ana"); await open();
  expect(screen.getByRole("button", { name: "Change" })).toBeInTheDocument();
  await charge(); expect(sales[0].client).toBe("k1");
});
