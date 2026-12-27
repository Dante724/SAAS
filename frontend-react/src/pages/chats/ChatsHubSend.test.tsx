// QA 12-13 bug 18 / W6: a double-click on Send sent twice; a reply with no provider read "Sent";
// and there was no way to start a conversation.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
let deny = new Set<string>();
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !deny.has(c), me: null, loading: false }) }));

import ChatsHub, { notDeliveredText } from "./ChatsHub";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ana = { id: "t1", channel: "sms", contact_phone: "+1555", contact_name: "Ana", status: "new", is_spam: false, last_body: "hi" };
let calls: { method: string; url: string; body?: any; key?: string | null }[] = [];
let msgs: any[] = [];
let releaseSend: () => void = () => {};

beforeEach(() => {
  calls = []; deny = new Set(); ana.channel = "sms";
  msgs = [{ id: "m1", direction: "in", body: "hi", status: "received" }];
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const key = new Headers(init?.headers as any).get("Idempotency-Key");
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined, key });
    if (method === "POST" && url.endsWith("/send")) {
      await new Promise<void>((r) => { releaseSend = r; });
      msgs = [...msgs, { id: "m2", direction: "out", body: "On our way", status: "not_delivered" }];
      return reply({ id: "m2", status: "not_delivered", simulated: true, thread_status: "new" }, 201);
    }
    if (method === "POST" && url === "/api/chats/threads") return reply({ id: "t9", channel: "sms", contact_phone: "+1777", contact_name: "Cy", status: "new" }, 201);
    if (url.includes("/messages")) return reply({ items: msgs });
    if (url.startsWith("/api/chats/threads")) return reply({ items: [ana], counts: { all: 1 } });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

const sends = () => calls.filter((c) => c.method === "POST" && c.url.endsWith("/send"));

describe("Chat send", () => {
  it("a double-click sends once, with an idempotency key, and Send waits", async () => {
    const u = userEvent.setup();
    render(<ChatsHub />);
    await u.type(await screen.findByPlaceholderText("Message…"), "On our way");
    await u.dblClick(screen.getByRole("button", { name: /send/i }));
    expect(sends()).toHaveLength(1);
    expect(sends()[0].key).toBeTruthy();
    expect(screen.getByRole("button", { name: /sending/i })).toBeDisabled();
    releaseSend();
    expect(await screen.findByText(/not delivered/i)).toBeInTheDocument();
    expect(sends()).toHaveLength(1);
  });

  it("names what isn't set up for the thread's channel", async () => {
    expect(notDeliveredText("sms")).toMatch(/no texting service is set up/);
    expect(notDeliveredText("whatsapp")).toMatch(/no texting service is set up/);
    expect(notDeliveredText("email")).toMatch(/no email service is set up/);
    expect(notDeliveredText("facebook")).toMatch(/this channel isn't connected/);
    expect(notDeliveredText("instagram")).not.toMatch(/texting/);
    ana.channel = "email";
    msgs = [...msgs, { id: "m4", direction: "out", body: "Invoice attached", status: "not_delivered" }];
    render(<ChatsHub />);
    expect(await screen.findByText(/not delivered: no email service is set up/i)).toBeInTheDocument();
    expect(screen.queryByText(/texting service/i)).toBeNull();
  });

  it("says plainly when a reply wasn't delivered", async () => {
    msgs = [...msgs, { id: "m3", direction: "out", body: "Ready", status: "not_delivered" }];
    render(<ChatsHub />);
    expect(await screen.findByText(/not delivered: no texting service is set up/i)).toBeInTheDocument();
  });
});

describe("New chat", () => {
  it("starts a conversation from the toolbar", async () => {
    const u = userEvent.setup();
    render(<ChatsHub />);
    await u.click(await screen.findByRole("button", { name: "New chat" }));
    await u.type(screen.getByLabelText("Phone number"), "+1777");
    await u.type(screen.getByLabelText("Name (optional)"), "Cy");
    await u.click(screen.getByRole("button", { name: "Start chat" }));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/chats/threads");
    expect(post?.body).toEqual(expect.objectContaining({ channel: "sms", contact_phone: "+1777", contact_name: "Cy" }));
  });

  // QA Dec 2026 (low #9): the placeholder was a US number in an Indian shop. No country's number.
  it("asks for the number without suggesting any one country's", async () => {
    const u = userEvent.setup();
    render(<ChatsHub />);
    await u.click(await screen.findByRole("button", { name: "New chat" }));
    const ph = screen.getByLabelText("Phone number").getAttribute("placeholder") || "";
    expect(ph).not.toMatch(/\d/);
    expect(ph).toMatch(/country code/i);
  });

  it("is hidden for someone who can't reply to customers", async () => {
    deny = new Set(["can_reply_customer"]);
    render(<ChatsHub />);
    await screen.findByRole("button", { name: "List" });
    expect(screen.queryByRole("button", { name: "New chat" })).toBeNull();
  });

  it("is shown and enabled for someone who can reply to customers", async () => {
    render(<ChatsHub />);
    expect(await screen.findByRole("button", { name: "New chat" })).toBeEnabled();
  });
});
