// The job's Activity panel, state by state, against the shape GET /orders/{id}/activity returns.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/AuthedImage", () => ({ default: ({ src }: { src: string }) => <img alt="" data-src={src} /> }));

import ActivityPanel, { READ_AFTER_MS } from "./ActivityPanel";
import type { Activity, ActivityEntry } from "./activity";

type Call = { url: string; method: string; body: any };
let calls: Call[] = [];
let routes: Record<string, (body: any) => unknown> = {};
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const LIST = "GET /api/orders/o1/activity?limit=30";

beforeEach(() => {
  calls = []; routes = {};
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const h = routes[`${method} ${url}`];
    if (!h) return reply({ ok: true });
    const out = h(body) as any;
    return out && out.__status ? reply(out.body, out.__status) : reply(out);
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

const sent = (path: string) => calls.filter((c) => c.method !== "GET" && c.url === `/api${path}`);
// The shop's day: with no zone set the shop is on UTC, whatever clock the machine running this has.
const today = (h: number, m: number) => { const d = new Date(); d.setUTCHours(h, m, 0, 0); return d.toISOString().replace(/\.\d+Z$/, "Z"); };
const e = (id: string, kind: ActivityEntry["kind"], at: string, more: Partial<ActivityEntry> = {}): ActivityEntry =>
  ({ id, kind, at, who: "Priya Patel", by: "staff", text: null, ...more });

const REPLY = e("feed:in", "message_in", today(12, 5), { who: "Ananya Iyer", by: "customer", text: "Yes, please go ahead.", channel: "online" });
const TEXT = e("feed:out", "message_out", today(11, 50), { text: "Your MacBook needs a new keyboard.", channel: "sms", delivery: { status: "sent" } });
const NOTE = e("feed:note", "note", today(11, 42), { text: "Liquid under the top row.", audience: "team",
  attachments: [{ url: "/api/feed/media/p1", name: "keyboard-1.png", image: true }, { url: "/api/feed/media/d1", name: "quote.pdf", image: false }] });
const STATUS = e("status:1", "status", today(11, 40), { status: { from: "new", from_name: "New", to: "diagnosed", to_name: "Diagnosed" } });

function activity(more: Partial<Activity> = {}): Activity {
  return {
    items: [REPLY, TEXT, NOTE, STATUS], next_cursor: null, total: 4,
    counts: { messages: 2, notes: 1, status: 1, payments: 0, files: 1 },
    waiting: { on: "us", since: REPLY.at, text: REPLY.text, who: "Ananya Iyer", direction: "in", channel: "online", delivered: null },
    unread: 0, customer: { id: "c1", name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: "+91-9777888999" },
    can: { see_messages: true, message: true, note: true, mark_read: true }, ...more,
  };
}
const show = (a: Activity, props: Partial<Parameters<typeof ActivityPanel>[0]> = {}) => {
  routes[LIST] = () => a;
  return render(<ActivityPanel orderId="o1" layout="rail" {...props} />);
};

describe("ActivityPanel", () => {
  it("says it is loading, then shows who is waiting, the buttons and the day's entries", async () => {
    show(activity());
    expect(screen.getByRole("status", { name: "Loading activity" })).toBeInTheDocument();
    expect(await screen.findByText("Waiting for us")).toBeInTheDocument();
    expect(screen.getByText("“Yes, please go ahead.”")).toBeInTheDocument();
    expect(screen.getByText("Ananya replied online. Nothing sent since.")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button").map((b) => b.textContent);
    expect(buttons.indexOf("Text Ananya")).toBeLessThan(buttons.indexOf("Add note"));
    expect(screen.getByRole("heading", { name: /Today/ })).toBeInTheDocument();
    expect(screen.getByText("Your MacBook needs a new keyboard.")).toBeInTheDocument();
    expect(screen.getByText("Diagnosed")).toBeInTheDocument();
    // the reply is in the Waiting block, so the list doesn't repeat it
    expect(screen.getAllByText(/Yes, please go ahead/)).toHaveLength(1);
  });

  it("waits for the customer after our message, and marks one that wasn't delivered", async () => {
    const failed = { ...TEXT, delivery: { status: "failed" as const, reason: "No provider set up" } };
    show(activity({ items: [failed, e("feed:old", "message_out", today(9, 0), { text: "Earlier text", channel: "sms", delivery: { status: "failed", reason: "No provider set up" } })],
      waiting: { on: "us", since: TEXT.at, text: TEXT.text, who: "Priya Patel", direction: "out", channel: "sms", delivered: false } }));
    expect(await screen.findByText("Text by Priya Patel was not delivered.")).toBeInTheDocument();
    expect(screen.getByText("Not delivered")).toBeInTheDocument();
    expect(screen.getByText(/No provider set up/)).toBeInTheDocument();
  });

  it("names the customer it waits for", async () => {
    show(activity({ items: [TEXT], waiting: { on: "customer", since: TEXT.at, text: TEXT.text, who: "Priya Patel", direction: "out", channel: "sms", delivered: true } }));
    expect(await screen.findByText("Waiting for Ananya")).toBeInTheDocument();
    expect(screen.getByText("Text sent by Priya Patel. No reply yet.")).toBeInTheDocument();
  });

  it("with no customer, says so and offers no Text button", async () => {
    show(activity({ customer: null, waiting: null, items: [STATUS], can: { see_messages: true, message: false, note: true, mark_read: false } }));
    expect(await screen.findByText("No customer yet, so there's nobody to text. Add one to send updates and the estimate.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Text/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Add note" })).toBeInTheDocument();
  });

  it("a fresh job with a customer invites the first message", async () => {
    show(activity({ items: [], waiting: null, counts: { messages: 0, notes: 0, status: 0, payments: 0, files: 0 } }));
    expect(await screen.findByText(/No messages yet\. Text Ananya, or leave a note/)).toBeInTheDocument();
    expect(screen.getByText("Nothing has happened on this job yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Show:/ })).toBeNull();
  });

  it("hides the customer's side from a role that can't see messages or reply", async () => {
    show(activity({ items: [NOTE, STATUS], waiting: null, can: { see_messages: false, message: false, note: true, mark_read: false } }));
    expect(await screen.findByText("Liquid under the top row.")).toBeInTheDocument();
    expect(screen.queryByText(/Waiting for/)).toBeNull();
    expect(screen.queryByText(/No messages yet/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Text/ })).toBeNull();
  });

  it("when loading fails, says so and loads again on Try again", async () => {
    routes[LIST] = () => ({ __status: 500, body: {} });
    render(<ActivityPanel orderId="o1" layout="rail" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The activity for this job didn't load.");
    routes[LIST] = () => activity();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Waiting for us")).toBeInTheDocument();
  });

  it("filters by the groups that have entries", async () => {
    const u = userEvent.setup();
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Show: All" }));
    const menu = screen.getAllByRole("menuitemradio");
    expect(menu.map((m) => m.textContent)).toEqual(["All", "Messages2", "Notes1", "Status changes1", "Files1"]);
    routes["GET /api/orders/o1/activity?limit=30&only=notes"] = () => activity({ items: [NOTE] });
    await u.click(screen.getByRole("menuitemradio", { name: /Notes/ }));
    expect(await screen.findByRole("button", { name: "Show: Notes" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Your MacBook needs a new keyboard.")).toBeNull());
    expect(screen.getByText("Liquid under the top row.")).toBeInTheDocument();
  });

  it("loads older entries under the ones on screen", async () => {
    show(activity({ next_cursor: "abc" }));
    routes["GET /api/orders/o1/activity?limit=30&cursor=abc"] = () => activity({ items: [NOTE, e("feed:older", "note", today(8, 0), { text: "Older note", audience: "team" })] });
    await userEvent.click(await screen.findByRole("button", { name: "Show older activity" }));
    expect(await screen.findByText("Older note")).toBeInTheDocument();
    expect(screen.getAllByText("Liquid under the top row.")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Show older activity" })).toBeNull();
  });

  it("says when older entries didn't load", async () => {
    show(activity({ next_cursor: "abc" }));
    routes["GET /api/orders/o1/activity?limit=30&cursor=abc"] = () => ({ __status: 500, body: {} });
    await userEvent.click(await screen.findByRole("button", { name: "Show older activity" }));
    expect(await screen.findByText("Older activity didn't load. Try again.")).toBeInTheDocument();
  });

  it("opens a long note in place", async () => {
    const long = "Found it. ".repeat(60).trim();
    show(activity({ items: [{ ...NOTE, text: long, attachments: [] }], waiting: null }));
    const more = await screen.findByRole("button", { name: "Show all" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(more);
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  it("shows a note's photos and files as buttons with names", async () => {
    show(activity());
    expect(await screen.findByRole("button", { name: "Open keyboard-1.png from Priya Patel" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "quote.pdf" })).toBeInTheDocument();
  });

  it("folds a run of changes into one line that opens", async () => {
    const run = [3, 2, 1, 0].map((i) => e(`ev${i}`, "event", today(9, 10 + i), { text: `Priority change ${i}`, who: null }));
    show(activity({ items: run, waiting: null }));
    const open = await screen.findByRole("button", { name: "Show all 4 changes" });
    expect(screen.queryByText("Priority change 3")).toBeNull();
    await userEvent.click(open);
    expect(screen.getByText("Priority change 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide these changes" })).toHaveAttribute("aria-expanded", "true");
  });

  it("adds a team note with a photo, then loads the list again", async () => {
    const u = userEvent.setup();
    const onChanged = vi.fn();
    show(activity(), { onChanged });
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    const box = screen.getByRole("textbox", { name: "Only your team sees this" });
    expect(box).toHaveFocus();
    const save = screen.getByRole("button", { name: "Add note" });
    expect(save).toBeDisabled();
    await u.type(box, "Order the keyboard today");
    await u.upload(screen.getByLabelText("Attach photo or file"), new File([new Uint8Array([137, 80, 78, 71])], "top-row.png", { type: "image/png" }));
    expect(screen.getByText("top-row.png")).toBeInTheDocument();
    const before = calls.filter((c) => c.method === "GET").length;
    await u.click(save);
    await waitFor(() => expect(sent("/feed/order/o1")).toHaveLength(2));
    expect(sent("/feed/order/o1")[0].body).toEqual({ item_type: "comment", body: "Order the keyboard today", visibility: "private" });
    expect(sent("/feed/order/o1")[1].body).toMatchObject({ item_type: "photo", media_name: "top-row.png", visibility: "private" });
    await waitFor(() => expect(calls.filter((c) => c.method === "GET").length).toBeGreaterThan(before));
    expect(onChanged).toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("Cancel and Escape close the note box and return to the button", async () => {
    const u = userEvent.setup();
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    await u.type(screen.getByRole("textbox"), " ");
    await u.keyboard("{Escape}");
    expect(screen.queryByRole("textbox")).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add note" })).toHaveFocus());
    await u.click(screen.getByRole("button", { name: "Text Ananya" }));
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(sent("/orders/o1/thread")).toHaveLength(0);
  });

  it("texts the customer, saying who will see it and where it goes", async () => {
    const u = userEvent.setup();
    routes["POST /api/orders/o1/thread"] = () => ({ id: "m1", delivery: { status: "sent", channel: "sms", message: "" } });
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    expect(screen.getByText("Ananya Iyer will see this")).toBeInTheDocument();
    expect(screen.getByText("Text to +91-9777888999")).toBeInTheDocument();
    expect(screen.getByText("If they text back, the reply goes to Chats.")).toBeInTheDocument();
    await u.type(screen.getByRole("textbox"), "On it");
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    await waitFor(() => expect(sent("/orders/o1/thread")).toHaveLength(1));
    expect(sent("/orders/o1/thread")[0].body).toEqual({ body: "On it", channel: "auto", client_id: "c1" });
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("lets staff choose email or text, only when the customer has both", async () => {
    const u = userEvent.setup();
    const person = { id: "c1", name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: "+91-9777888999" };
    const text = { channel: "sms", address: "+91-9777888999" }, email = { channel: "email", address: "ananya@example.com" };
    routes["POST /api/orders/o1/thread"] = () => ({ id: "m1", delivery: { status: "sent" } });
    const one = show(activity({ customer: { ...person, channels: [text] } }));
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    expect(screen.queryByRole("button", { name: /instead$/ })).toBeNull();
    one.unmount();
    show(activity({ customer: { ...person, channels: [text, email] } }));
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    await u.type(screen.getByRole("textbox"), "Your invoice");
    await u.click(screen.getByRole("button", { name: "Email instead" }));
    expect(screen.getByText("Email to ananya@example.com")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Text instead" }));
    expect(screen.getByText("Text to +91-9777888999")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Email instead" }));
    await u.click(screen.getByRole("button", { name: "Send email to Ananya" }));
    await waitFor(() => expect(sent("/orders/o1/thread")).toHaveLength(1));
    expect(sent("/orders/o1/thread")[0].body).toEqual({ body: "Your invoice", channel: "email", client_id: "c1" });
  });

  it("attaches any file to a team note, seen by the team only", async () => {
    const u = userEvent.setup();
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    expect(screen.getByText("Photo or file")).toBeInTheDocument();
    await u.upload(screen.getByLabelText("Attach photo or file"), new File(["%PDF-1.4"], "quote.pdf", { type: "application/pdf" }));
    await u.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(sent("/feed/order/o1")).toHaveLength(1));
    expect(sent("/feed/order/o1")[0].body).toMatchObject({ item_type: "file", media_name: "quote.pdf", media_mime: "application/pdf", visibility: "private" });
  });

  it("shows the server's sentence when a message was saved but not sent", async () => {
    const u = userEvent.setup();
    const msg = "Saved on the job, but not sent: set up text messages in Settings.";
    routes["POST /api/orders/o1/thread"] = () => ({ id: "m1", delivery: { status: "not_set_up", channel: null, message: msg } });
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    await u.type(screen.getByRole("textbox"), "On it");
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    expect(await screen.findByRole("status")).toHaveTextContent(msg);
  });

  it("keeps the words and says why when sending fails", async () => {
    const u = userEvent.setup();
    routes["POST /api/orders/o1/thread"] = () => ({ __status: 403, body: { detail: "You can't message customers." } });
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    await u.type(screen.getByRole("textbox"), "On it");
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("On it");
  });

  it("lights up only while the customer waits for us, folded too", async () => {
    const u = userEvent.setup();
    const lit = (c: HTMLElement) => c.querySelector(".side-panel-turn");
    const ours = show(activity());
    await screen.findByText("Waiting for us");
    expect(lit(ours.container)).not.toBeNull();
    await u.click(screen.getByRole("button", { name: "Fold activity away" }));
    expect(lit(ours.container)).toHaveAccessibleName("Activity");
    await u.click(screen.getByRole("button", { name: /^Open activity/ }));
    ours.unmount();
    const theirs = show(activity({ items: [TEXT], waiting: { on: "customer", since: TEXT.at, text: TEXT.text, who: "Priya Patel", direction: "out", channel: "sms", delivered: true } }));
    await screen.findByText("Waiting for Ananya");
    expect(lit(theirs.container)).toBeNull();
  });

  it("folds to a narrow rail, remembers it, and opens again", async () => {
    const u = userEvent.setup();
    const first = show(activity());
    await u.click(await screen.findByRole("button", { name: "Fold activity away" }));
    const rail = screen.getByRole("button", { name: /^Open activity/ });
    expect(rail).toHaveAttribute("aria-expanded", "false");
    expect(within(rail).getByText(/Waiting for us since/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add note" })).toBeNull();
    first.unmount();
    show(activity());
    await u.click(await screen.findByRole("button", { name: /^Open activity/ }));
    expect(await screen.findByRole("button", { name: "Add note" })).toBeInTheDocument();
    first.unmount();
  });

  it("as a tab on a phone it has no heading, filter or fold, and its buttons are 44px", async () => {
    show(activity(), { layout: "tab" });
    const add = await screen.findByRole("button", { name: "Add note" });
    expect(add.className).toContain("h-11");
    expect(screen.queryByRole("heading", { name: "Activity" })).toBeNull();
    expect(screen.getByRole("button", { name: /^Show:/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Fold activity away" })).toBeNull();
  });
});

describe("late answers and retries", () => {
  it("a text still sending when the next job opens never shows the first job there", async () => {
    const u = userEvent.setup();
    const other = activity({ customer: { name: "Bruno Diaz", first_name: "Bruno", channel: "sms", address: "+1 555 0100" } });
    routes["GET /api/orders/o2/activity?limit=30"] = () => other;
    let finish!: (v: unknown) => void;
    const view = show(activity());
    routes["POST /api/orders/o1/thread"] = () => new Promise((r) => { finish = r; });
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    await u.type(screen.getByRole("textbox"), "Ready at 5");
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    view.rerender(<ActivityPanel orderId="o2" />);
    expect(await screen.findByRole("button", { name: "Text Bruno" })).toBeInTheDocument();
    await act(async () => { finish({ id: "m1", delivery: { status: "sent" } }); await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByRole("button", { name: "Text Ananya" })).toBeNull();
    expect(screen.getByRole("button", { name: "Text Bruno" })).toBeInTheDocument();
  });

  it("a photo that fails keeps the photo, not the note, for the next try", async () => {
    const u = userEvent.setup();
    let photos = 0;
    show(activity());
    routes["POST /api/feed/order/o1"] = (b: any) => (b.item_type === "photo" && ++photos === 1 ? { __status: 413, body: { detail: "That file is too large." } } : { id: "x" });
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    await u.type(screen.getByRole("textbox"), "Liquid damage");
    await u.upload(screen.getByLabelText("Attach photo or file"), new File(["x"], "a.png", { type: "image/png" }));
    await u.click(screen.getByRole("button", { name: "Add note" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your note is saved, but not every file. That file is too large.");
    await u.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(photos).toBe(2));
    expect(sent("/feed/order/o1").filter((c) => c.body.item_type === "comment")).toHaveLength(1);
  });

  it("Escape closes an empty box and keeps what was typed", async () => {
    const u = userEvent.setup();
    show(activity());
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    await u.type(screen.getByRole("textbox"), "Half{Escape}");
    expect(screen.getByRole("textbox")).toHaveValue("Half");
    await u.clear(screen.getByRole("textbox"));
    await u.keyboard("{Escape}");
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});

describe("marking the customer's messages as read", () => {
  const settle = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };

  it("is its own call, made once the open panel has shown them for a moment", async () => {
    vi.useFakeTimers();
    const onChanged = vi.fn();
    show(activity({ unread: 2 }), { onChanged });
    await settle(0);                       // the list has loaded: the moment starts now
    expect(screen.getByText("Waiting for us")).toBeInTheDocument();
    await settle(READ_AFTER_MS - 200);
    expect(sent("/orders/o1/activity/read")).toHaveLength(0);
    await settle(400);
    expect(sent("/orders/o1/activity/read")).toHaveLength(1);
    expect(sent("/orders/o1/activity/read")[0].body).toEqual({ up_to: REPLY.at });
    expect(onChanged).toHaveBeenCalled();
    await settle(READ_AFTER_MS * 2);
    expect(sent("/orders/o1/activity/read")).toHaveLength(1);
  });

  it("is not made while folded, with nothing unread, or without the right", async () => {
    vi.useFakeTimers();
    localStorage.setItem("tekly:activity-folded:me", "1");
    const folded = show(activity({ unread: 2 }));
    await settle(READ_AFTER_MS * 2);
    folded.unmount();
    localStorage.clear();
    const none = show(activity({ unread: 0 }));
    await settle(READ_AFTER_MS * 2);
    none.unmount();
    show(activity({ unread: 2, can: { see_messages: true, message: false, note: true, mark_read: false } }));
    await settle(READ_AFTER_MS * 2);
    expect(sent("/orders/o1/activity/read")).toHaveLength(0);
  });
});

describe("a message belongs to the customer it was written for", () => {
  const bina = { id: "c2", name: "Bina Shah", first_name: "Bina", channel: "sms", address: "+1 202 555 0199" };
  const begin = async () => {
    const u = userEvent.setup();
    const view = show(activity());
    await u.click(await screen.findByRole("button", { name: "Text Ananya" }));
    await u.type(screen.getByRole("textbox"), "Hi Ananya");
    let n = 0;
    return { u, change: (a: Activity) => { routes[LIST] = () => a; view.rerender(<ActivityPanel orderId="o1" layout="rail" refreshKey={++n} />); } };
  };

  it("keeps the words when the job gets another customer, and sends only after a deliberate choice", async () => {
    routes["POST /api/orders/o1/thread"] = () => ({ id: "m1", delivery: { status: "sent" } });
    const { u, change } = await begin();
    change(activity({ customer: bina }));
    expect(await screen.findByText("Written for Ananya Iyer")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("Hi Ananya");
    expect(screen.queryByRole("button", { name: /^Send/ })).toBeNull();
    expect(screen.queryByText(/will see this|Only your team/)).toBeNull();
    await u.click(screen.getByRole("button", { name: "Write to Bina instead" }));
    expect(screen.getByText("Bina Shah will see this")).toBeInTheDocument();
    expect(sent("/orders/o1/thread")).toHaveLength(0);
    await u.click(screen.getByRole("button", { name: "Send text to Bina" }));
    await waitFor(() => expect(sent("/orders/o1/thread")).toHaveLength(1));
    expect(sent("/orders/o1/thread")[0].body).toEqual({ body: "Hi Ananya", channel: "auto", client_id: "c2" });
  });

  it("a refused send loads who the job is for now and keeps the words", async () => {
    const { u } = await begin();
    routes["POST /api/orders/o1/thread"] = () => ({ __status: 409, body: { detail: "This job is for a different customer now, so your message wasn't sent." } });
    routes[LIST] = () => activity({ customer: bina });
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    expect(await screen.findByText("Written for Ananya Iyer")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("Hi Ananya");
  });

  it("stays a message when the job loses its customer, and never becomes a team note", async () => {
    const { u, change } = await begin();
    change(activity({ customer: null, can: { see_messages: true, message: false, note: true, mark_read: true } }));
    expect(await screen.findByText("Written for Ananya Iyer")).toBeInTheDocument();
    expect(screen.queryByText("Only your team sees this")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add note" })).toBeNull();
    expect(screen.queryByLabelText("Attach photo or file")).toBeNull();
    await u.type(screen.getByRole("textbox"), "!");
    expect(calls.filter((c) => c.method === "POST" && !c.url.includes("/activity/read"))).toEqual([]);
    change(activity());
    await waitFor(() => expect(screen.getByRole("button", { name: "Send text to Ananya" })).toBeEnabled());
    expect(screen.getByRole("textbox")).toHaveValue("Hi Ananya!");
  });

  it("a team note stays a team note whoever the job is for", async () => {
    const u = userEvent.setup();
    const view = show(activity({ customer: null, can: { see_messages: true, message: false, note: true, mark_read: true } }));
    await u.click(await screen.findByRole("button", { name: "Add note" }));
    await u.type(screen.getByRole("textbox"), "Hinge is loose");
    routes[LIST] = () => activity({ customer: bina });
    view.rerender(<ActivityPanel orderId="o1" layout="rail" refreshKey={2} />);
    await waitFor(() => expect(calls.filter((c) => c.url.includes("/activity?"))).toHaveLength(2));
    expect(screen.getByText("Only your team sees this")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("Hinge is loose");
  });

  it("someone who wants no texts or emails is only offered the job page", async () => {
    const u = userEvent.setup();
    show(activity({ customer: { ...bina, channel: null, address: null, channels: [], opted_out: true } }));
    await u.click(await screen.findByRole("button", { name: "Message Bina" }));
    expect(screen.getByText(/^Shown on their job page/)).toHaveTextContent("Shown on their job page. They asked not to get texts or emails.");
    expect(screen.queryByText(/Text to|Email to|on file/)).toBeNull();
  });
});
