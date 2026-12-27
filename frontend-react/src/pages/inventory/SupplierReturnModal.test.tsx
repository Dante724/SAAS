// Inventory's returns tab is "Return to supplier" (owner decision): it posts the supplier-return
// document (POST /stock-docs/returns) with the supplier, warehouse, settlement (balance credit, or
// a cash refund into an account) and the reason as the note. Serialized units must be in stock.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
let finance = true;
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: (c?: string) => c !== "can_view_finance" || finance }) }));
vi.mock("../../components/UnitSerials", () => ({
  default: ({ status, onChange }: any) => <button data-status={status} onClick={() => onChange(["IMEI-1"])}>pick unit</button>,
}));

import SupplierReturnModal, { supplierReturnBody } from "./SupplierReturnModal";

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: { m: string; url: string; body?: any }[] = [];
const PRODUCTS = [{ id: "p1", name: "USB-C port" }, { id: "p2", name: "iPhone 13", serialized: true }] as any[];

beforeEach(() => {
  calls = []; finance = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const m = init?.method || "GET";
    calls.push({ m, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.startsWith("/api/suppliers")) return reply(200, { items: [{ id: "s1", name: "PartsCo" }] });
    if (url.startsWith("/api/settings/warehouses")) return reply(200, { items: [{ id: "w2", name: "Branch" }, { id: "w1", name: "Main", is_default: true }] });
    if (url.startsWith("/api/cash/accounts")) return reply(200, { items: [{ id: "a1", name: "Till" }, { id: "a2", name: "Bank" }] });
    if (url.startsWith("/api/serials")) return reply(200, { items: [{ id: "u1", serial_number: "IMEI-1", status: "in_stock" }] });
    if (m === "POST") return reply(201, { id: "r1" });
    return reply(404, {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const post = () => calls.find((c) => c.m === "POST");

describe("supplierReturnBody", () => {
  it("joins reason and note into the note; an account only for a cash refund", () => {
    const f = { supplier_id: "s1", warehouse_id: "w1", settlement: "balance" as const, account_id: "a1", reason: "Faulty", note: "RMA 55" };
    expect(supplierReturnBody(f, [])).toMatchObject({ note: "Faulty. RMA 55", account_id: null, settlement: "balance" });
    expect(supplierReturnBody({ ...f, settlement: "cash", reason: " ", note: "" }, [])).toMatchObject({ note: null, account_id: "a1" });
  });
});

describe("Return to supplier form", () => {
  it("credits the supplier's balance by default and posts the supplier-return document", async () => {
    const u = userEvent.setup();
    const done = vi.fn();
    render(<SupplierReturnModal products={PRODUCTS} preselected={["p1"]} onClose={() => {}} onDone={done} />);
    expect(screen.getByRole("dialog", { name: "New return to supplier" })).toBeInTheDocument();
    await screen.findByRole("option", { name: "PartsCo" });
    expect(screen.getByRole("button", { name: "Return to supplier" })).toBeDisabled();   // no supplier yet
    expect(screen.getByText("Choose the supplier it goes back to.")).toBeInTheDocument();
    await u.selectOptions(screen.getByLabelText("Supplier"), "s1");
    await u.type(screen.getByLabelText("Reason"), "Faulty");
    await u.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(post()).toMatchObject({ url: "/api/stock-docs/returns", body: {
      supplier_id: "s1", warehouse_id: "w1", settlement: "balance", account_id: null, note: "Faulty", lines: [{ part_id: "p1", qty: 1 }] } });
  });

  it("a cash refund names the account it goes into", async () => {
    const u = userEvent.setup();
    render(<SupplierReturnModal products={PRODUCTS} preselected={["p1"]} onClose={() => {}} onDone={() => {}} />);
    await u.selectOptions(await screen.findByLabelText("Supplier"), "s1");
    await u.click(screen.getByRole("radio", { name: "The supplier refunds us now" }));
    await u.selectOptions(await screen.findByLabelText("Refund goes into"), "a2");
    await u.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(post()?.body).toMatchObject({ settlement: "cash", account_id: "a2" }));
  });

  it("serialized units are picked from stock (in_stock) and sent one per line by id", async () => {
    const u = userEvent.setup();
    render(<SupplierReturnModal products={PRODUCTS} preselected={["p2"]} onClose={() => {}} onDone={() => {}} />);
    await u.selectOptions(await screen.findByLabelText("Supplier"), "s1");
    const pick = screen.getByRole("button", { name: "pick unit" });
    expect(pick).toHaveAttribute("data-status", "in_stock");
    await u.click(pick);
    await u.click(screen.getByRole("button", { name: "Return to supplier" }));
    await waitFor(() => expect(post()?.body.lines).toEqual([{ part_id: "p2", qty: 1, serialized_item_id: "u1" }]));
    expect(calls.some((c) => c.url.includes("/api/serials?part_id=p2&status=in_stock"))).toBe(true);
  });

  it("without finance rights the cash refund isn't offered, and no permission note", async () => {
    finance = false;
    render(<SupplierReturnModal products={PRODUCTS} preselected={[]} onClose={() => {}} onDone={() => {}} />);
    expect(screen.queryByRole("radio", { name: "The supplier refunds us now" })).toBeNull();
    expect(screen.getByRole("radio", { name: "Credit our balance with the supplier" })).toBeChecked();
    expect(screen.queryByRole("note")).toBeNull();
    expect(calls.some((c) => c.url.startsWith("/api/cash/accounts"))).toBe(false);
  });
});
