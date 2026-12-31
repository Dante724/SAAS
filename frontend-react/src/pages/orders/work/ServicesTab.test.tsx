// Work & parts: work, parts and kits in one set of columns; what the stock and order records say about
// each part; and nothing a role may not see or do.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

let denied: string[] = [];
vi.mock("../../../context/Me", async (orig) => ({ ...(await orig<object>()), useMe: () => ({ me: {}, can: (c: string) => !denied.includes(c) }) }));
vi.mock("../../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../memberships/WOPlan", () => ({ PlanBanner: () => null }));
vi.mock("../../../components/sense/Sense", () => ({ DeferredWork: () => null, MarginNote: () => null, ServiceDue: () => null, TogetherChips: () => null }));
vi.mock("../RecommendationsPanel", () => ({ default: () => null }));
vi.mock("../../../lib/dialog", () => ({ confirmDialog: async () => true, promptDialog: async () => null }));

import ServicesTab from "./ServicesTab";
import { hoursText, isLabour, isPart } from "./line";
import { partWords } from "./partState";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: { m: string; url: string; body?: any }[] = [];
let states: Record<string, unknown> = {};
let items: any = {};
beforeEach(() => {
  denied = []; calls = []; states = {}; items = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ m: init?.method || "GET", url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return reply(url.includes("/part-states") ? { items: states } : url.endsWith("/orders/o1/items") ? items : {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const emps = [{ id: "p", name: "Priya Patel" }, { id: "r", name: "Rahul Verma" }];
const work = { id: "w1", description: "Keyboard replacement labour", kind: "custom", line_type: "labour", qty: 1, unit_price: 500, total: 500, technician_id: "p", booked_hours: 1 };
const part = { id: "p1", description: "Keyboard assembly", kind: "product", line_type: "part", qty: 1, unit_price: 6500, total: 6500 };
const kitLine = { id: "k1", description: "Glass (Screen Kit)", kind: "product", line_type: "part", qty: 1, unit_price: 90, total: 90, bundle_group_id: "g", bundle_name: "Screen Kit" };
const show = (lines: any[], props: any = {}) => render(<ServicesTab orderId="o1" lines={lines} total={lines.reduce((s, l) => s + l.total, 0)} emps={emps} onFlash={() => {}} canBuy onOpenParts={() => {}} {...props} />);
const section = (name: string) => screen.queryByRole("region", { name });

describe("Work & parts", () => {
  it("puts work, parts and kits in their own sections, with the total under them", () => {
    show([part, work, kitLine]);
    expect(within(section("Work")!).getByRole("heading", { name: "Keyboard replacement labour" })).toBeInTheDocument();
    expect(within(section("Parts")!).getByRole("heading", { name: "Keyboard assembly" })).toBeInTheDocument();
    expect(within(section("Kits")!).getByRole("heading", { name: "Glass" })).toBeInTheDocument();
    expect(within(section("Parts")!).queryByText(/Glass/)).toBeNull();
    expect(screen.getByText("Subtotal")).toBeInTheDocument();
    expect(screen.getByText("Total", { selector: ".font-semibold" })).toBeInTheDocument();
  });

  it("a one-off line of work has a technician and booked hours; a part has neither", () => {
    show([part, work]);
    expect(screen.getByRole("button", { name: "Technician for Keyboard replacement labour: Priya Patel" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Booked 1 h for/ })).toHaveTextContent("1 h booked");
    expect(within(section("Parts")!).queryByRole("button", { name: /Technician|booked/i })).toBeNull();
  });

  it("empty: says so, and shows a price agreed at check-in as the quoted price", () => {
    show([], { total: 0 });
    expect(screen.getByRole("heading", { name: "No work or parts yet" })).toBeInTheDocument();
    expect(screen.queryByText("Quoted price")).toBeNull();
    show([], { total: 900 });
    expect(screen.getByText("Quoted price")).toBeInTheDocument();
  });

  it("a role without prices sees no price, total or discount", () => {
    denied = ["can_view_item_prices"];
    show([{ ...part, unit_price: undefined, total: undefined, discount: 10, discount_type: "pct" }], { total: 15840 });
    expect(screen.getByText("Qty", { selector: ".text-label" })).toBeInTheDocument();
    for (const t of ["Price", "Total", "Subtotal", "10% off"]) expect(screen.queryByText(t)).toBeNull();
    expect(document.body.textContent).not.toMatch(/15,840/);
  });

  it("removing follows the server's right: products need one, everything else the other", () => {
    denied = ["can_add_products"];
    show([part, work]);
    expect(screen.queryByRole("button", { name: "Remove Keyboard assembly" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove Keyboard replacement labour" })).toBeInTheDocument();
  });

  it("by technician: a section per person with its subtotal, nobody's lines last", async () => {
    show([part, work]);
    await userEvent.click(screen.getByRole("button", { name: "By technician" }));
    expect(screen.getAllByRole("region").map((s) => s.getAttribute("aria-label"))).toEqual(["Priya Patel", "Unassigned"]);
    expect(within(section("Priya Patel")!).getByText("Subtotal")).toBeInTheDocument();
  });

  it("picks a technician, and splits the work with a second one", async () => {
    show([work]);
    await userEvent.click(screen.getByRole("button", { name: /^Technician for/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Split the work" }));
    await userEvent.click(screen.getByRole("button", { name: "70%" }));
    await userEvent.click(screen.getByRole("button", { name: /\+ Rahul Verma/ }));
    await waitFor(() => expect(calls.find((c) => c.m === "PATCH")?.body).toEqual({ co_technicians: [{ employee_id: "p", share: 0.7 }, { employee_id: "r", share: 0.3 }] }));
  });

  it("locked: the reason, and nothing to change", async () => {
    show([part, work], { locked: true, lockNote: "This job is closed." });
    expect(screen.getByText("This job is closed.")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["By technician"]);
  });

  it("several items on the job: each line and the next one say which it is for", async () => {
    items = { enabled: true, items: [{ id: "a", label: "Laptop" }, { id: "b", label: "Phone" }] };
    show([work, kitLine]);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Which item Keyboard replacement labour is for" }), "b");
    await waitFor(() => expect(calls.find((c) => c.m === "PATCH")?.body).toEqual({ order_item_id: "b" }));
    expect(screen.getByRole("combobox", { name: "Which item new lines are for" })).toBeInTheDocument();
    expect(within(section("Kits")!).getByText("For: whole job")).toBeInTheDocument();      // a kit's lines stay with the kit
  });
});

describe("where a part is", () => {
  it("ordered: the date, and the order for those who may open it", async () => {
    const open = vi.fn();
    states = { p1: { missing: 1, short: 0, from: [{ state: "ordered", qty: 1, expected_at: null, po_id: "x", po_number: "PO-00012" }] } };
    show([part], { onOpenParts: open });
    expect(await screen.findByText("Ordered, no date yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "PO-00012, the order for Keyboard assembly" }));
    expect(open).toHaveBeenCalled();
  });
  it("not in stock: 'Order it' only for those who can order, and not on a locked job", async () => {
    states = { p1: { missing: 1, short: 1, from: [] } };
    const { unmount } = show([part]);
    expect(await screen.findByRole("button", { name: "Order Keyboard assembly" })).toBeInTheDocument();
    unmount();
    const second = show([part], { canBuy: false });
    await screen.findByText("Not in stock");
    expect(screen.queryByRole("button", { name: /^Order / })).toBeNull();
    second.unmount();
    show([part], { locked: true });
    await screen.findByText("Not in stock");
    expect(screen.queryByRole("button", { name: /^Order / })).toBeNull();
  });
  it("on the shelf: it can be taken for the job", async () => {
    states = { p1: { missing: 1, short: 0, from: [{ state: "shelf", qty: 1 }] } };
    show([part]);
    await userEvent.click(await screen.findByRole("button", { name: "Use Keyboard assembly from stock" }));
    await waitFor(() => expect(calls.some((c) => c.m === "POST" && c.url.endsWith("/orders/o1/lines/p1/receive-stock"))).toBe(true));
  });
  it("ordered in part: says each amount in one line, keeps the order and 'Order it' for the rest", async () => {
    states = { p1: { missing: 3, short: 2, from: [{ state: "ordered", qty: 1, expected_at: null, po_number: "PO-1" }] } };
    show([{ ...part, qty: 3 }]);
    expect(await screen.findByText("1 of 3 ordered, no date yet. 2 not in stock")).toHaveClass("text-amber-800");
    expect(screen.getByRole("button", { name: "PO-1, the order for Keyboard assembly" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Order 2 × Keyboard assembly" })).toBeInTheDocument();
  });
  it("an estimate asks nothing: it takes no stock", async () => {
    show([part], { isEstimate: true });
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.some((c) => c.url.includes("/part-states"))).toBe(false);
  });
  it("says only what the records say, and how much of the quantity it is about", () => {
    const w = (s: any, qty = 1, closed = false) => partWords(s, qty, closed).text;
    expect(w({ missing: 0 })).toBe("In stock, kept for this job");
    expect(w({ missing: 0, arrived: true })).toBe("Part arrived, kept for this job");
    expect(w({ missing: 0 }, 1, true)).toBe("Taken from stock");
    expect(w({ missing: 2, short: 2, from: [] }, 3)).toBe("2 of 3 not in stock");
    expect(w({ missing: 1, from: [{ state: "arrived", qty: 1 }] })).toBe("Part arrived");
    expect(w({ missing: 1, from: [{ state: "draft", qty: 1 }] })).toBe("Order not sent yet");
    expect(partWords({ missing: 1, from: [{ state: "ordered", qty: 1, expected_at: "2020-01-02T12:00:00" }] }, 1, false)).toEqual({ tone: "warn", text: "Ordered, was due Jan 2, 2020" });
  });
  it("is green only when all of it is here", () => {
    const p = (from: any[], short: number, qty = 3) => partWords({ missing: 3, from, short }, qty, false);
    const held = { state: "held", qty: 1 }, late = "2020-01-02T12:00:00";
    expect(p([held, { state: "ordered", qty: 1, expected_at: null }], 1)).toEqual({ tone: "warn", text: "1 of 3 in stock, held for this job. 1\u00a0ordered, no date yet. 1\u00a0not in stock" });
    expect(p([held, { state: "ordered", qty: 2, expected_at: null }], 0)).toEqual({ tone: "plain", text: "1 of 3 in stock, held for this job. 2\u00a0ordered, no date yet" });
    expect(p([{ state: "arrived", qty: 1 }, { ...held, qty: 2 }], 0).tone).toBe("good");
    expect(p([{ state: "ordered", qty: 1, expected_at: late }, { state: "ordered", qty: 2, expected_at: null }], 0).text).toBe("Ordered, first was due Jan 2, 2020");
  });
});

it("sorts lines by what they are, and reads hours in words", () => {
  expect(isPart({ id: "1", kind: "custom", line_type: "part" })).toBe(true);
  expect(isPart({ id: "1", kind: "custom", line_type: "labour" })).toBe(false);
  expect(isLabour({ id: "1", kind: "membership", line_type: "labour" })).toBe(false);
  expect([hoursText(1), hoursText(0.5), hoursText(1.5)]).toEqual(["1 h", "30 min", "1 h 30 min"]);
});
