// Ordering parts from a job: the panel says what really happened to the supplier's email, what was
// added to the catalog, and which parts can't be held; a retry reuses its Idempotency-Key.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1" }, can: (c: string) => !denied.codes.has(c) }) }));
vi.mock("../../components/TeklySelect", () => ({ default: ({ children, ...p }: any) => <select {...p}>{children}</select> }));

import PartsPOPanel, { raisedText } from "./PartsPOPanel";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const raised = { po_number: "PO-00007", line_count: 1, created_parts: [], linked_parts: [], delivery: null };
let posts: { url: string; key: string | null; body: any }[] = [];
let answers: Response[] = [];

beforeEach(() => {
  posts = []; answers = []; denied.codes = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts.push({ url, key: new Headers(init.headers).get("Idempotency-Key"), body: JSON.parse(String(init.body)) });
      return answers.shift()!;
    }
    if (url.includes("/suppliers")) return reply({ items: [{ id: "s1", name: "Acme" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const open = async () => {
  render(<PartsPOPanel orderId="o1" lines={[]} canBuy isEstimate={false} onClose={() => {}} onChanged={() => {}} />);
  await screen.findByRole("option", { name: "Acme" });
  await userEvent.selectOptions(screen.getByLabelText("Supplier"), "s1");
};
const raise = () => userEvent.click(screen.getByRole("button", { name: "Raise PO" }));

describe("raisedText", () => {
  const with_ = (status: any, message: string) => raisedText({ ...raised, delivery: { status, message } });
  it("only sounds like a success when the email went out", () => {
    expect(with_("sent", "Emailed to a@b.co.")).toEqual({ text: "PO-00007 raised for 1 part and marked ordered. Emailed to a@b.co.", tone: undefined });
    for (const s of ["no_contact", "not_set_up", "failed"]) expect(with_(s, "Nothing was sent.")).toEqual({ text: "PO-00007 raised for 1 part and marked ordered. Nothing was sent.", tone: "warn" });
  });
  it("doesn't call an order waiting for approval ordered", () => {
    const m = with_("needs_approval", "It's a draft until a manager approves it.");
    expect(m.text).not.toContain("marked ordered");
    expect(m.tone).toBe("warn");
  });
  it("names what was added to or matched with the catalog", () => {
    expect(raisedText({ ...raised, line_count: 2, created_parts: [{ id: "1", name: "Hinge" }], linked_parts: [{ id: "2", name: "Fan" }] }).text)
      .toBe("PO-00007 raised for 2 parts. Added to your catalog: Hinge. Matched to your catalog: Fan.");
    expect(raisedText({ po_number: null, line_count: 0, linked_parts: [{ id: "2", name: "Fan" }] }).text)
      .toBe("Matched to your catalog: Fan. Nothing to order: it's in stock or already on order.");
  });
});

describe("PartsPOPanel", () => {
  it("shows the delivery result from the server", async () => {
    answers = [reply({ ...raised, sent: true, delivery: { status: "no_contact", message: "Nothing was sent: Acme has no email address." } })];
    await open();
    await userEvent.click(screen.getByLabelText("Mark ordered and email the supplier"));
    await raise();
    const msg = await screen.findByRole("status");
    expect(msg).toHaveTextContent("Nothing was sent: Acme has no email address.");
    expect(msg.className).toContain("amber");
    expect(posts[0].body).toEqual({ supplier_id: "s1", only_shortfall: true, auto_send: true });
  });

  it("reuses the key on a retry and takes a new one after it went through", async () => {
    answers = [reply({ detail: "The same request is still being processed." }, 409), reply(raised), reply(raised)];
    await open();
    await raise(); await screen.findByText(/still being processed/);
    await raise(); await screen.findByText(/PO-00007 raised/);
    await raise(); await waitFor(() => expect(posts).toHaveLength(3));
    expect(posts[0].key).toBeTruthy();
    expect(posts[1].key).toBe(posts[0].key);
    expect(posts[2].key).not.toBe(posts[0].key);
  });

  it("says which parts can't be held", async () => {
    answers = [reply({ reserved: [], short: [], hold_days: 7, not_in_catalog: ["Ribbon cable"] })];
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Hold stock" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Not in the catalog, so there's no stock to hold: Ribbon cable. Order it instead.");
  });

  it("hides the email choice from a role that can't create purchase orders", async () => {
    denied.codes = new Set(["can_create_purchase_orders"]);
    await open();
    expect(screen.queryByLabelText("Mark ordered and email the supplier")).not.toBeInTheDocument();
  });
});
