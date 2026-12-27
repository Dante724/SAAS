// Re-check 24 Dec 2026, design pass: the ⌘K box showed a raw status key ("waiting_parts") under a
// work order, and an empty "Navigate" heading when no page matched what was typed.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ can: () => true, me: { name: "Asha Rao", email: "asha@example.com" }, refresh: vi.fn() }) };
});

import Shell from "./Shell";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = String(url);
    if (u.includes("/orders?q=")) return reply({ items: [{ order_number: "WO-00002", client_name: "Vikram Reddy", status: "waiting_parts" }] });
    if (u.includes("/statuses")) return reply({ items: [{ id: "s1", key: "waiting_parts", name: "Waiting for parts" }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("⌘K search — what it shows", () => {
  it("names the status the way the shop does and drops an empty Navigate heading", async () => {
    const u = userEvent.setup();
    render(<MemoryRouter><Shell title="Home"><p>Body</p></Shell></MemoryRouter>);
    await u.keyboard("{Meta>}k{/Meta}");
    await u.type(await screen.findByPlaceholderText("Search or jump to…"), "Vikram");
    expect(await screen.findByText("WO-00002 · Vikram Reddy")).toBeInTheDocument();
    expect(await screen.findByText("Waiting for parts")).toBeInTheDocument();
    expect(screen.queryByText("waiting_parts")).not.toBeInTheDocument();
    expect(screen.queryByText("Navigate")).not.toBeInTheDocument();
  });
});
