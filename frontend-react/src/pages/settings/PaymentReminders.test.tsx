// Settings › Payment reminders card: lists the starter rules, stages edits, saves per section,
// and adds the B2B net-30 set.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import PaymentReminders from "./PaymentReminders";

type Call = { url: string; method: string; body: any };
let calls: Call[] = [];
let routes: Record<string, (body: any) => unknown> = {};
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

const rule = (o: Partial<any> = {}) => ({
  id: o.id || "r0", offset_days: 0, channel: "email", active: true, preset: null,
  send_time_of_day: "09:00", min_balance_threshold: 0, suppress_on_partial: true,
  offset_label: "On the due date", has_custom: false,
  subject: "Invoice due today", body: "Hi {First Name}, pay {Invoice Link}",
  default_subject: "Invoice due today", default_body: "Hi {First Name}, pay {Invoice Link}", ...o,
});
const STARTERS = [
  rule({ id: "r0", offset_days: 0, offset_label: "On the due date" }),
  rule({ id: "r3", offset_days: 3, offset_label: "3 days after it's due" }),
  rule({ id: "r7", offset_days: 7, offset_label: "7 days after it's due" }),
  rule({ id: "r14", offset_days: 14, offset_label: "14 days after it's due" }),
];

beforeEach(() => {
  calls = [];
  routes = { "GET /api/notifications/invoice-reminders": () => ({ items: STARTERS, has_b2b_preset: false }) };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const key = Object.keys(routes).find((k) => { const [m, p] = k.split(" "); return m === method && url.split("?")[0] === p; });
    return reply(key ? routes[key](body) : {});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const patched = (id: string) => calls.filter((c) => c.method === "PATCH" && c.url === `/api/notifications/invoice-reminders/${id}`);

describe("PaymentReminders", () => {
  it("lists the four starter reminders and does not save until something changes", async () => {
    render(<PaymentReminders flash={() => {}} />);
    expect(await screen.findByText("On the due date")).toBeTruthy();
    expect(screen.getByText("3 days after it's due")).toBeTruthy();
    expect(screen.getByText("14 days after it's due")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("stages a toggle and saves it per section", async () => {
    const u = userEvent.setup();
    routes["PATCH /api/notifications/invoice-reminders/r0"] = () => rule({ id: "r0", active: false });
    render(<PaymentReminders flash={() => {}} />);
    await screen.findByText("On the due date");
    const first = screen.getByRole("switch", { name: /On the due date reminder/ });
    await u.click(first);                                   // staged, not sent yet
    expect(patched("r0")).toHaveLength(0);
    const save = screen.getByRole("button", { name: "Save" });
    expect((save as HTMLButtonElement).disabled).toBe(false);
    await u.click(save);
    await vi.waitFor(() => expect(patched("r0")[0]?.body).toMatchObject({ active: false }));
  });

  it("lets the owner write their own wording and sends it", async () => {
    const u = userEvent.setup();
    routes["PATCH /api/notifications/invoice-reminders/r0"] = () => rule({ id: "r0", has_custom: true });
    render(<PaymentReminders flash={() => {}} />);
    await screen.findByText("On the due date");
    await u.click(screen.getAllByRole("button", { name: "Edit wording" })[0]);
    await u.click(screen.getByRole("button", { name: "Write your own wording" }));
    const body = screen.getByLabelText("Message") as HTMLTextAreaElement;
    await u.clear(body); await u.type(body, "Please settle this invoice soon.");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(patched("r0")[0]?.body).toMatchObject({ body: "Please settle this invoice soon." }));
  });

  it("adds the net-30 set on request", async () => {
    const u = userEvent.setup();
    routes["POST /api/notifications/invoice-reminders/b2b-preset"] = () => ({
      items: [...STARTERS, rule({ id: "b30", offset_days: 30, preset: "b2b_net30", active: false, offset_label: "30 days after it's due" })],
      has_b2b_preset: true,
    });
    render(<PaymentReminders flash={() => {}} />);
    await screen.findByText("On the due date");
    await u.click(screen.getByRole("button", { name: /Add a net-30 set/ }));
    await vi.waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/b2b-preset"))).toBe(true));
    expect(await screen.findByText("Net-30 accounts")).toBeTruthy();
  });
});
