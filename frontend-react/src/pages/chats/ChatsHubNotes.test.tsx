// P2-12 (D12): team notes in the chat timeline. Yellow, a lock, "Team note · Name"; the composer
// keeps its one Send button (no second "add a team note" button).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));

import ChatsHub from "./ChatsHub";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ana = { id: "t1", channel: "sms", contact_phone: "+1555", contact_name: "Ana", status: "new", is_spam: false, last_body: "hi", order_id: "o1" };
const counts = { all: 1, new: 1, reply_needed: 0, replied: 0, completed: 0, spam: 0 };

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/messages")) return reply({ items: [
      { id: "m1", kind: "message", direction: "in", body: "Is it ready?", status: "received", created_at: "2026-12-10T09:00:00" },
      { id: "n1", kind: "note", internal: true, direction: "note", body: "Customer is VIP, call before 5pm", status: "note", author: "Kim", created_at: "2026-12-10T09:05:00" },
    ] });
    if (url.startsWith("/api/chats/threads")) return reply({ items: [ana], counts });
    return reply({});
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("ChatsHub team notes", () => {
  it("shows a team note as an internal entry with a lock, an amber label and the author", async () => {
    render(<ChatsHub />);
    const note = await screen.findByTestId("team-note");
    expect(note).toHaveTextContent("Team note · Kim");
    expect(note).toHaveTextContent("Customer is VIP, call before 5pm");
    // marked internal by the lock and the amber "Team note" label, not by a yellow box
    expect(screen.getByText("Team note · Kim").parentElement!.className).toContain("text-amber-700");
    expect(note.querySelector('[data-icon="lock"]')).not.toBeNull();
    // the customer's message is still a plain bubble, not a note
    expect(screen.getByText("Is it ready?").closest('[data-testid="team-note"]')).toBeNull();
  });

  it("keeps one Send button and no team-note button in the composer", async () => {
    render(<ChatsHub />);
    await screen.findByTestId("team-note");
    expect(screen.getAllByRole("button", { name: /^Send/ })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /note/i })).toBeNull();   // no add, and no delete in the timeline
  });
});
