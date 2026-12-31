// What to know before starting a job (back soon after an earlier one, notes on the customer and the
// item) is pinned in its Activity, and marked where the Activity is folded or behind a tab.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const denied = vi.hoisted(() => ({ codes: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: [] }, can: (c?: string) => !denied.codes.has(c || ""), fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let order: any, comeback: any, sent: { method: string; url: string; body: any }[], asked: string[], width = 1440;
const watchers = new Set<() => void>();
const fits = (q: string) => (/min-width: (\d+)/.test(q) ? width >= Number(RegExp.$1) : /max-width: (\d+)/.test(q) ? width <= Number(RegExp.$1) : false);

beforeEach(() => {
  denied.codes = new Set(); sent = []; asked = []; width = 1440; watchers.clear(); localStorage.clear();
  order = { id: "o1", order_number: "WO-00012", status: "in_work", total: 100, lines: [], client: { id: "c1", name: "Ananya Iyer", watch_out: "Prefers a text, not a call." }, device: { id: "d1", brand: "Apple", model: "MacBook" } };
  comeback = { is_comeback: true, count: 1, days_since: 4, prior_order_id: "o0", prior_order_number: "WO-00003" };
  vi.stubGlobal("matchMedia", (q: string) => ({ get matches() { return fits(q); }, addEventListener: (_: string, f: () => void) => watchers.add(f), removeEventListener: (_: string, f: () => void) => watchers.delete(f) }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") { sent.push({ method: init.method, url, body: JSON.parse(String(init.body || "{}")) }); return reply({ ok: true }); }
    asked.push(url);
    if (url.endsWith("/comeback")) return reply(comeback);
    if (url.includes("/activity?")) return reply({ items: [
      { id: "n1", kind: "note", at: "2026-12-30T10:00:00Z", who: "Priya", by: "staff", text: "Liquid under the keys." }], counts: { messages: 1, notes: 1, status: 0, payments: 0, files: 0 }, unread: 0, next_cursor: null, waiting: null,
      can: { note: true, message: true, see_messages: true }, customer: { id: "c1", name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: "+91" } });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const Where = () => <output data-testid="where">{useLocation().search}</output>;
function open(px = 1440) {
  width = px;
  const onClose = vi.fn();
  render(<MemoryRouter><WODrawer order={{ ...order }} onClose={onClose} /><Where /></MemoryRouter>);
  return { u: userEvent.setup(), onClose };
}
const known = () => screen.findByRole("region", { name: "To know about this job" });
const COMEBACK = /Back after 4 days\. Check the earlier fix first\./;

describe("what to know about a job", () => {
  it("is pinned under the buttons and above the first day, not above the tabs", async () => {
    open();
    const notes = await known();
    await within(notes).findByText(COMEBACK);
    const panel = screen.getByRole("complementary", { name: "Activity" });
    expect(panel).toContainElement(notes);
    expect(within(notes).getByText("Prefers a text, not a call.")).toBeInTheDocument();
    expect(screen.queryByText(/Possible comeback/)).toBeNull();
    expect(within(notes).queryByText(/About the customer/)).toBeNull();          // only one note: no need to say whose
    const after = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(after(within(panel).getByRole("button", { name: "Add note" }), notes)).toBe(true);
    expect(after(notes, await within(panel).findByText("Liquid under the keys."))).toBe(true);
  });

  it("stays when the list is filtered", async () => {
    const { u } = open();
    await known();
    await u.click(await screen.findByRole("button", { name: "Show: All" }));
    await u.click(screen.getByRole("menuitemradio", { name: /Notes/ }));
    await waitFor(() => expect(asked.some((x) => x.includes("only=notes"))).toBe(true));
    expect(await screen.findByText(COMEBACK)).toBeInTheDocument();
  });

  it("says whose note it is when the customer and the item both have one", async () => {
    order.device.watch_out = "Battery swollen.";
    open();
    const notes = await known();
    expect(await within(notes).findByText("About the customer")).toBeInTheDocument();
    expect(within(notes).getByText("About this asset")).toBeInTheDocument();
  });

  it("opens the earlier job, after asking about unsaved words", async () => {
    const { u, onClose } = open();
    await u.click(await screen.findByRole("button", { name: "Edit the note about the customer" }));
    await u.type(screen.getByLabelText("About the customer"), " Mornings only.");
    await u.click(screen.getByRole("button", { name: /Open WO-00003/ }));
    await u.click(within(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).getByRole("button", { name: "Cancel" }));
    expect(onClose).not.toHaveBeenCalled();
    await u.click(screen.getByRole("button", { name: /Open WO-00003/ }));
    await u.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("?open=o0"));
    expect(onClose).toHaveBeenCalled();
    expect(sent).toEqual([]);
  });

  it("names the earlier job without a link when it may not be opened", async () => {
    comeback.prior_order_id = null;
    open();
    expect(within(await known()).getByText(/Prefers/)).toBeInTheDocument();
    expect(await screen.findByText("WO-00003")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /WO-00003/ })).toBeNull();
  });

  it("saves an edit on the customer, and keeps the words through a fold", async () => {
    const { u } = open();
    await u.click(await screen.findByRole("button", { name: "Edit the note about the customer" }));
    const box = screen.getByLabelText("About the customer");
    expect(box).toHaveFocus();
    await u.clear(box); await u.type(box, "Call after 5");
    await u.click(screen.getByRole("button", { name: "Fold activity away" }));
    await u.click(screen.getByRole("button", { name: /^Open activity/ }));
    expect(screen.getByLabelText("About the customer")).toHaveValue("Call after 5");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent).toEqual([{ method: "PATCH", url: "/api/clients/c1", body: { watch_out: "Call after 5" } }]));
  });

  it("Save and close saves it too", async () => {
    const { u, onClose } = open();
    await u.click(await screen.findByRole("button", { name: "Edit the note about the customer" }));
    await u.type(screen.getByLabelText("About this asset"), "Handle with care");
    await u.click(screen.getByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent).toEqual([{ method: "PUT", url: "/api/assets/d1", body: { watch_out: "Handle with care" } }]);
  });

  it("folded, the strip says how many there are; adding from the menu unfolds it", async () => {
    localStorage.setItem("tekly:activity-folded:e1", "1");
    const { u } = open();
    expect(await screen.findByRole("button", { name: /^Open activity.*2 to know about this job/ })).toHaveTextContent("2 to know");
    await u.click(screen.getByRole("button", { name: "More actions" }));
    await u.click(screen.getByRole("menuitem", { name: /Edit watch-outs/ }));
    expect(await screen.findByLabelText("About this asset")).toBeInTheDocument();
    expect(localStorage.getItem("tekly:activity-folded:e1")).toBe("1");        // their own choice is kept
  });

  it.each([390, 800])("at %ipx it is said after the tags and not again on the tab; pressing it opens the Activity", async (px) => {
    const { u } = open(px);
    const mark = await screen.findByRole("button", { name: "2 to know about this job. Open activity" });
    expect(mark).toHaveTextContent(/^2 to know$/);
    expect(screen.getByRole("tab", { name: /Activity/ })).not.toHaveTextContent("to know");
    await u.click(mark);
    expect(await screen.findByText(COMEBACK)).toBeInTheDocument();
    const tab = screen.getByRole("tab", { name: /Activity.*2 to know about this job/ });
    expect(tab).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(tab).toHaveFocus());
    expect(screen.queryByRole("button", { name: /to know about this job/ })).toBeNull();
  });

  it("beside the job there is no mark after the tags", async () => {
    open();
    await known();
    expect(screen.queryByRole("button", { name: /to know about this job/ })).toBeNull();
  });

  it("behind a tab, adding from the menu opens the tab", async () => {
    comeback = { is_comeback: false };
    const { u } = open(390);
    expect(await screen.findByRole("button", { name: /1 to know about this job/ })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "More actions" }));
    await u.click(screen.getByRole("menuitem", { name: /Edit watch-outs/ }));
    expect(await screen.findByLabelText("About the customer")).toHaveFocus();
    expect(screen.getByRole("tab", { name: /Activity/ })).toHaveAttribute("aria-selected", "true");
  });

  it("a view-only role reads it and can't edit; a role without the comeback right isn't told", async () => {
    denied.codes = new Set(["can_edit_tickets", "can_view_comeback_alerts"]);
    open();
    const notes = await known();
    expect(within(notes).getByText("Prefers a text, not a call.")).toBeInTheDocument();
    expect(within(notes).queryByRole("button")).toBeNull();
    expect(asked.some((x) => x.endsWith("/comeback"))).toBe(false);
    expect(screen.queryByText(COMEBACK)).toBeNull();
  });

  it("nothing to know: no section and no mark", async () => {
    comeback = { is_comeback: false }; order.client.watch_out = null;
    open(390);
    const tab = await screen.findByRole("tab", { name: /Activity/ });
    await act(async () => { await Promise.resolve(); });
    expect(tab).not.toHaveTextContent("to know");
    expect(screen.queryByRole("button", { name: /to know/ })).toBeNull();
  });
});
