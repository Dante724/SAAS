// Invoice drawer › payment-reminder panel: shown only to a role that can manage payment reminders,
// shows the next reminder, and the holds post to the reminders endpoint.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
vi.mock("../../components/BulkPrintDialog", () => ({ default: () => null }));
const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false }) }));
vi.mock("../../lib/dialog", () => ({ confirmDialog: vi.fn(async () => true), alertDialog: vi.fn(async () => {}) }));

import InvoiceDrawer from "./InvoiceDrawer";
import type { InvoiceDetail } from "./billing";

type Call = { url: string; method: string; body: any };
let calls: Call[] = [];
let routes: Record<string, (body: any) => unknown> = {};
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

const REMINDERS = { opted_out: false, paused_until: null, promise_date: null, count_sent: 1, last_sent_at: "2026-12-20T09:00:00", next_at: "2027-01-03T09:00:00", next_subject: "Invoice INV-9 is a week overdue" };
const detail = (o: Partial<InvoiceDetail> = {}): InvoiceDetail => ({
  id: "i1", invoice_number: "INV-9", status: "issued", total: 100, amount_paid: 0, credited: 0, balance_due: 100,
  due_at: "2026-12-27T00:00:00", client_id: "c1", customer: { id: "c1", name: "Ravi" }, display_mode: "detailed",
  lines: [{ description: "Screen", qty: 1, unit_price: 100, total: 100 }], payments: [], credit_notes: [],
  reminders: REMINDERS, ...o,
});

beforeEach(() => {
  calls = []; perms.deny = new Set();
  routes = { "GET /api/finance/invoices/i1": () => detail() };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const key = Object.keys(routes).find((k) => { const [m, p] = k.split(" "); return m === method && url.split("?")[0] === p; });
    return reply(key ? routes[key](body) : {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const held = () => calls.filter((c) => c.method === "PATCH" && c.url === "/api/finance/invoices/i1/reminders");

describe("ReminderPanel", () => {
  it("shows the panel and the next reminder for a manager", async () => {
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    expect(await screen.findByText("Payment reminders")).toBeTruthy();
    expect(screen.getByText(/Next reminder on/)).toBeTruthy();
    expect(screen.getByText(/1 sent/)).toBeTruthy();
  });

  it("stops reminders for the invoice", async () => {
    const u = userEvent.setup();
    routes["PATCH /api/finance/invoices/i1/reminders"] = () => detail({ reminders: { ...REMINDERS, opted_out: true } });
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByText("Payment reminders");
    await u.click(screen.getByRole("button", { name: "Stop reminders" }));
    await vi.waitFor(() => expect(held()[0]?.body).toMatchObject({ opted_out: true }));
  });

  it("is hidden from a role that cannot manage payment reminders", async () => {
    perms.deny = new Set(["can_manage_payment_reminders"]);
    render(<InvoiceDrawer id="i1" onClose={() => {}} onChanged={() => {}} />);
    await screen.findByText("Statement");
    expect(screen.queryByText("Payment reminders")).toBeNull();
  });
});
