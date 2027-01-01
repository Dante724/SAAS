// Money back: each way of paying has its own amount, and the button says what the server gives back.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: () => true }) }));
import SaleDrawer, { PaySale } from "./SaleDrawer";
import { returnWorth, type SaleDetail } from "./types";

const reply = (b: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => b, text: async () => JSON.stringify(b) }) as Response;
const CASH = { id: "c1", name: "Till", payment_option: "cash" }, CARD = { id: "c2", name: "Card", payment_option: "card" };
let sale: any, refunds: any[], boxes: "ok" | "fail", payFails = false, asked: string[] = [], open_boxes: any[] = [], returned: any;
beforeEach(() => {
  localStorage.clear(); open_boxes = [CASH, CARD]; returned = null; refunds = []; boxes = "ok"; payFails = false; asked = [];
  sale = { id: "s9", sale_number: "S-9", total: 100, paid: true, gift_card: 0, account_id: null, location_id: "l1", kinds: ["cash", "card"],
    payments: [{ account_id: "c1", account_name: "Till", amount: 60, room: 60 }, { account_id: "c2", account_name: "Card", amount: 40, room: 40 }],
    returns: [{ id: "r1", amount: 50, to_pay: 50, refunds: [], to_pay_by: [{ account_id: "c1", account_name: "Till", amount: 30, room: 60 }, { account_id: "c2", account_name: "Card", amount: 20, room: 40 }] }],
    lines: [{ id: "x", kind: "product", description: "Cable", qty: 2, total: 100, returnable: 1 }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = new URL(url, "http://x"), p = u.pathname, b = init?.body ? JSON.parse(String(init.body)) : null;
    asked.push(p + u.search);
    if (p === "/api/cash/accounts") return boxes === "fail" ? reply({ detail: "x" }, 500) : reply({ items: open_boxes });
    if (p === "/api/sales/s9/returns") { returned = b; return reply({ refunded: 50, gift_card: 0 }, 201); }
    if (p === "/api/returns/refunds") {
      refunds.push(b);
      const r = sale.returns[0];
      sale = { ...sale, returns: [{ ...r, to_pay: r.to_pay - b.amount, to_pay_by: r.to_pay_by.filter((x: any) => x.account_id !== b.account_id) }] };
      return reply({ id: "f", amount: b.amount }, 201);
    }
    if (p === "/api/sales/s9/pay") { if (payFails) { sale = { ...sale, paid: true }; return reply({ detail: "This sale is already paid" }, 409); } return reply({ due: 1, change_due: null }); }
    if (p === "/api/sales/till") return reply({ location: { id: "l1", name: "Main" }, branches: [], accounts: [CASH], account_id: "c1", take_payments: true, services: true, today: null });
    if (p === "/api/sales/s9") return reply(sale);
    return reply({ items: [] });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const open = () => render(<SaleDrawer id="s9" onClose={() => undefined} onChanged={() => undefined} onFlash={() => undefined} />);

describe("giving back money whose refund was deleted", () => {
  it("a split payment has a row for each way it was paid, each with its own amount", async () => {
    const u = userEvent.setup(); open();
    await u.click(await screen.findByRole("button", { name: "Give it back" }));
    expect(screen.queryByLabelText("Refund from")).toBeNull();
    await u.click(screen.getByRole("button", { name: "Give back $30" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Give back $30" })).toBeNull());
    await u.click(screen.getByRole("button", { name: "Give back $20" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Give the money back" })).toBeNull());
    expect(refunds.map((r) => [r.account_id, r.amount, r.return_id])).toEqual([["c1", 30, "r1"], ["c2", 20, "r1"]]);
  });

  it("what a closed cashbox took comes out of an open one, of any branch", async () => {
    sale = { ...sale, refund_anywhere: true, payments: [sale.payments[0], { ...sale.payments[1], payment_option: "card", closed: true }],
      returns: [{ ...sale.returns[0], to_pay_by: [sale.returns[0].to_pay_by[0], { ...sale.returns[0].to_pay_by[1], closed: true }] }] };
    open_boxes = [CASH, { id: "c3", name: "Main card", payment_option: "card" }];
    localStorage.setItem("ros_loc", "l7");                       // the branch picked at the top must not narrow it
    const u = userEvent.setup(); open();
    await u.click(await screen.findByRole("button", { name: "Give it back" }));
    expect(asked).toContain("/api/cash/accounts?location_id=");
    expect(screen.getByText("Card is closed. Its part comes from")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Give back $20" }));
    await waitFor(() => expect(refunds.map((r) => [r.account_id, r.amount])).toEqual([["c3", 20]]));
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    await u.click(screen.getByRole("button", { name: "Return items" }));
    await u.click(await screen.findByRole("button", { name: "Return one more Cable" }));
    expect(screen.getByText("Card is closed. Its part comes from")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /^Return and refund/ }));
    await waitFor(() => expect(returned).toMatchObject({ account_id: "c3" }));
  });

  it("cashboxes that couldn't be loaded are not shown as none", async () => {
    boxes = "fail"; const u = userEvent.setup(); open();
    expect(await screen.findByText(/Couldn't load the cashboxes/)).toBeInTheDocument();
    boxes = "ok"; await u.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Give it back" })).toBeInTheDocument();
  });
});

it("a saved sale that turns out to be paid shows as paid, and its own branch's cashboxes are asked for", async () => {
  sale = { ...sale, paid: false, due: 100 }; payFails = true; const done = vi.fn(), u = userEvent.setup();
  render(<PaySale sale={sale} onClose={() => undefined} onPaid={done} />);
  await waitFor(() => expect(screen.getByRole("button", { name: /^Take payment/ })).toBeEnabled());
  expect(asked).toContain("/api/sales/till?for_sale=s9");
  await u.click(screen.getByRole("button", { name: /^Take payment/ }));
  await waitFor(() => expect(done).toHaveBeenCalledWith("Sale S-9 is paid", null));
});

describe("what a return gives back", () => {
  const of = (o: Partial<SaleDetail>, qty: number) => returnWorth({ id: "s", sale_number: "S", paid: true, gift_card: 0, total: 0, lines: [{ id: "x", kind: "product", description: "Cable", qty: 3, total: 899, returnable: 3 }], ...o } as SaleDetail, { x: qty });
  it("is a whole amount in a currency without decimals", () => {
    expect(of({ total: 899, whole_units: true, left: { value: 899, gift_card: 0, money: 899 } }, 1)).toEqual({ refund: 300, gift: 0 });
    expect(of({ total: 899, left: { value: 899, gift_card: 0, money: 899 } }, 1)).toEqual({ refund: 299.67, gift: 0 });
  });
  it("is never more than is left, and the last items take all of it", () => {
    expect(of({ total: 10, left: { value: 3.34, gift_card: 0, money: 3.34 }, lines: [{ id: "x", kind: "product", description: "Cable", qty: 3, total: 10, returnable: 1 }] }, 1)).toEqual({ refund: 3.34, gift: 0 });
    expect(of({ total: 6, gift_card: 6, whole_units: true, left: { value: 0, gift_card: 0, money: 0 }, lines: [{ id: "x", kind: "product", description: "Cable", qty: 10, total: 6, returnable: 4 }] }, 1)).toEqual({ refund: 0, gift: 0 });
  });
});
