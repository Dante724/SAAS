// What is typed on an open job stays until it is saved, sent or knowingly thrown away: through a tab
// change, a fold and a narrower window. Closing asks first, and never sends a customer message.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$", features: [] }, can: () => true, fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const order: any = { id: "o1", order_number: "WO-00012", status: "in_work", total: 100, lines: [], client: { id: "c1", name: "Ananya Iyer" } };
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let sent: { method: string; url: string; body: any }[] = [];
let hold: Promise<void> | null = null;
let width = 1440;
const watchers = new Set<() => void>();
const fits = (q: string) => (/min-width: (\d+)/.test(q) ? width >= Number(RegExp.$1) : /max-width: (\d+)/.test(q) ? width <= Number(RegExp.$1) : false);
const resize = (px: number) => act(() => { width = px; watchers.forEach((f) => f()); });

beforeEach(() => {
  sent = []; hold = null; watchers.clear(); localStorage.clear();
  vi.stubGlobal("matchMedia", (q: string) => ({ get matches() { return fits(q); }, addEventListener: (_: string, f: () => void) => watchers.add(f), removeEventListener: (_: string, f: () => void) => watchers.delete(f) }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") {
      if (!url.includes("/activity/read")) sent.push({ method: init.method, url, body: JSON.parse(String(init.body || "{}")) });
      if (hold) await hold;
      return reply({ ok: true, delivery: { status: "sent" } });
    }
    if (url.includes("/activity?")) return reply({ items: [], counts: {}, unread: 0, next_cursor: null, waiting: null, can: { note: true, message: true, see_messages: true },
      customer: { id: "c1", name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: "+91 97778", channels: [{ channel: "sms", address: "+91 97778" }, { channel: "email", address: "a@b.co" }] } });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function open(px: number) {
  width = px;
  const onClose = vi.fn();
  render(<MemoryRouter><WODrawer order={order} onClose={onClose} /></MemoryRouter>);
  return { u: userEvent.setup(), onClose };
}
const tab = (name: RegExp) => screen.findByRole("tab", { name });
const NOTE = "Only your team sees this", MESSAGE = /^Ananya Iyer will see this/;
async function write(u: ReturnType<typeof userEvent.setup>, button: string, box: string | RegExp, words: string) {
  await u.click(await screen.findByRole("button", { name: button }));
  await u.type(screen.getByRole("textbox", { name: box }), words);
}

describe("what is typed on an open job", () => {
  it("stays in the Activity tab when another tab is opened", async () => {
    const { u } = open(390);
    await u.click(await tab(/Activity/));
    await write(u, "Add note", NOTE, "Hinge is loose");
    await u.click(await tab(/Details/));
    expect(screen.queryByRole("textbox", { name: NOTE })).toBeNull();
    await u.click(await tab(/Activity/));
    expect(await screen.findByRole("textbox", { name: NOTE })).toHaveValue("Hinge is loose");
  });

  it("stays when the panel is folded, and when the window gets too narrow for it", async () => {
    const { u } = open(1440);
    await write(u, "Text Ananya", MESSAGE, "Ready at 5");
    await u.click(screen.getByRole("button", { name: "Fold activity away" }));
    await u.click(screen.getByRole("button", { name: /^Open activity/ }));
    expect(await screen.findByRole("textbox", { name: MESSAGE })).toHaveValue("Ready at 5");
    resize(900);
    await u.click(await tab(/Activity/));
    expect(await screen.findByRole("textbox", { name: MESSAGE })).toHaveValue("Ready at 5");
    resize(1440);
    expect(within(await screen.findByRole("complementary", { name: "Activity" })).getByDisplayValue("Ready at 5")).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it("keeps bench notes, the conclusion and a team note through a tab change, and Save and close still saves the bench notes", async () => {
    const { u, onClose } = open(1440);
    await u.type(await screen.findByLabelText("Technician working notes"), "Reflowed");
    await u.type(screen.getByLabelText("Conclusion the customer sees"), "Works again");
    await u.type(screen.getByLabelText("Team note"), "Call first");
    await u.click(await tab(/Checklists/));
    await u.click(await tab(/Details/));
    expect(screen.getByLabelText("Technician working notes")).toHaveValue("Reflowed");
    expect(screen.getByLabelText("Conclusion the customer sees")).toHaveValue("Works again");
    expect(screen.getByLabelText("Team note")).toHaveValue("Call first");
    await u.clear(screen.getByLabelText("Team note"));
    await u.click(await tab(/Checklists/));
    await u.click(screen.getByRole("button", { name: /Save and close/ }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent).toEqual([{ method: "PATCH", url: "/api/orders/o1/notes", body: expect.objectContaining({ tech_notes: "Reflowed", conclusion: "Works again" }) }]);
  });

  it.each([["Close", "Close"], ["Save and close", "Save and close"]])("%s asks before dropping a message, and never sends it", async (_n, name) => {
    const { u, onClose } = open(1440);
    await write(u, "Text Ananya", MESSAGE, "Ready at 5");
    const press = () => u.click(screen.getAllByRole("button", { name }).at(-1)!);
    await press();
    expect(await screen.findByText(/hasn't been sent/)).toBeInTheDocument();
    await u.click(screen.getAllByRole("button", { name: "Cancel" }).at(-1)!);
    await waitFor(() => expect(screen.queryByText(/hasn't been sent/)).toBeNull());
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: MESSAGE })).toHaveValue("Ready at 5");
    await press();
    await u.click(await screen.findByRole("button", { name: "Close without sending" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent).toEqual([]);
  });

  it.each(["activity", "team"])("asks before dropping a note (%s)", async (where) => {
    const { u, onClose } = open(1440);
    if (where === "activity") await write(u, "Add note", NOTE, "Hinge is loose");
    else await u.type(await screen.findByLabelText("Team note"), "Hinge is loose");
    await u.click(screen.getByRole("button", { name: /Save and close/ }));
    await u.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent).toEqual([]);
  });

  it("a message still on its way when the tab changes is sent once and is gone on return", async () => {
    const { u } = open(390);
    let arrive!: () => void;
    await u.click(await tab(/Activity/));
    await write(u, "Text Ananya", MESSAGE, "Ready at 5");
    hold = new Promise((r) => { arrive = r; });
    await u.click(screen.getByRole("button", { name: "Send text to Ananya" }));
    await u.click(await tab(/Details/));
    await u.click(await tab(/Activity/));
    expect(await screen.findByRole("textbox", { name: MESSAGE })).toHaveValue("Ready at 5");
    await u.click(screen.getByRole("button", { name: /^Send text to Ananya/ }));
    await act(async () => { arrive(); await hold; });
    expect(await screen.findByRole("button", { name: "Text Ananya" })).toBeInTheDocument();
    expect(sent.filter((s) => s.url.endsWith("/thread"))).toHaveLength(1);
  });

  it.each([["message", "Close"], ["message", "Save and close"], ["note", "Close"]])("a %s still on its way is said to be on its way (%s)", async (what, name) => {
    const { u, onClose } = open(1440);
    let arrive!: () => void;
    if (what === "message") await write(u, "Text Ananya", MESSAGE, "Ready at 5"); else await write(u, "Add note", NOTE, "Hinge is loose");
    hold = new Promise((r) => { arrive = r; });
    await u.click(screen.getByRole("button", { name: what === "message" ? "Send text to Ananya" : "Add note" }));
    await u.click(screen.getAllByRole("button", { name }).at(-1)!);
    expect(await screen.findByText(what === "message" ? /is still being sent/ : /is still being saved/)).toBeInTheDocument();
    expect(screen.queryByText(/hasn't been sent|isn't saved yet/)).toBeNull();
    await u.click(screen.getAllByRole("button", { name: "Cancel" }).at(-1)!);
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => { arrive(); await hold; });
    await screen.findByRole("button", { name: "Text Ananya" });
    await u.click(screen.getAllByRole("button", { name }).at(-1)!);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("bench notes saved while another tab is open leave nothing to ask about", async () => {
    const { u, onClose } = open(1440);
    let arrive!: () => void;
    await u.type(await screen.findByLabelText("Technician working notes"), "Reflowed");
    hold = new Promise((r) => { arrive = r; });
    await u.click(screen.getByRole("button", { name: "Save notes" }));
    await u.click(await tab(/Checklists/));
    await act(async () => { arrive(); await hold; });
    hold = null;
    await screen.findByText("Notes saved");
    await u.click(screen.getAllByRole("button", { name: "Close" }).at(-1)!);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryByText(/aren't saved yet/)).toBeNull();
    expect(sent.filter((s) => s.url.endsWith("/notes"))).toHaveLength(1);
  });

  it("names its two note buttons apart, and the booked time", async () => {
    open(1440);
    await screen.findByRole("button", { name: "Text Ananya" });
    expect(screen.getAllByRole("button", { name: "Add note" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Add note for your team" })).toHaveLength(1);
    expect(screen.getByRole("button", { name: /^Booked for: / })).toBeInTheDocument();
  });
});
