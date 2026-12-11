// P2-12 (D12): the job / customer note box writes internal team notes, with one hint line.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import TeamNotes, { TEAM_NOTE_HINT } from "./TeamNotes";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: { method: string; url: string; body?: any }[] = [];

beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });
    if (method === "POST") return reply({ id: "n2", kind: "note", body: body.body, author: "Kim", created_at: "2026-12-10T10:00:00" }, 201);
    return reply({ items: [{ id: "n1", kind: "note", body: "Waiting on the screen", author: "Lee", created_at: "2026-12-09T10:00:00" }] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("TeamNotes", () => {
  it("shows the hint line and the job's notes", async () => {
    render(<TeamNotes orderId="o1" />);
    expect(screen.getByText(TEAM_NOTE_HINT)).toBeInTheDocument();
    expect(TEAM_NOTE_HINT).toBe("Team notes can be shown to the customer if they ask for their data.");
    expect(await screen.findByText("Waiting on the screen")).toBeInTheDocument();
    expect(screen.getByText("Team note · Lee")).toBeInTheDocument();
    expect(calls[0].url).toBe("/api/chats/notes?order_id=o1");
  });

  it("adds a note to the job through the notes route only, never a send route", async () => {
    const u = userEvent.setup();
    render(<TeamNotes orderId="o1" />);
    await screen.findByText("Waiting on the screen");
    await u.type(screen.getByLabelText("Team note"), "Ordered the part");
    await u.click(screen.getByRole("button", { name: "Add note" }));
    expect(await screen.findByText("Ordered the part")).toBeInTheDocument();
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts).toEqual([{ method: "POST", url: "/api/chats/notes", body: { order_id: "o1", body: "Ordered the part" } }]);
    expect(screen.getByLabelText("Team note")).toHaveValue("");
  });

  it("writes a customer note with the customer's id", async () => {
    const u = userEvent.setup();
    render(<TeamNotes clientId="c1" />);
    await u.type(screen.getByLabelText("Team note"), "Prefers email");
    await u.click(screen.getByRole("button", { name: "Add note" }));
    await screen.findByText("Prefers email");
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ client_id: "c1", body: "Prefers email" });
    expect(calls[0].url).toBe("/api/chats/notes?client_id=c1");
  });

  it("can't add an empty note", async () => {
    render(<TeamNotes orderId="o1" />);
    expect(screen.getByRole("button", { name: "Add note" })).toBeDisabled();
  });
});
