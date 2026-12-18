// QA low #10: the Today page asked for the agents' drafts before it knew the person's role, so a
// role without "Approve automatic customer messages" got a 403 nobody saw. It now waits for the role.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { AgentDraftsCard } from "./Sense";
import { MeProvider } from "../../context/Me";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let urls: string[] = [];
let canApprove = false;
beforeEach(() => {
  urls = []; canApprove = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    if (url.includes("/auth/me")) return reply({ id: "e2", name: "Desk", is_shop_owner: false, permissions: { can_approve_agent_sends: canApprove } });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Agent drafts card", () => {
  it("never asks for the drafts for a role without the right", async () => {
    render(<MeProvider><AgentDraftsCard /></MeProvider>);
    await waitFor(() => expect(urls.some((u) => u.includes("/auth/me"))).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    expect(urls.filter((u) => u.includes("/sense/agents/drafts"))).toEqual([]);
  });

  it("asks once the role allows it", async () => {
    canApprove = true;
    render(<MeProvider><AgentDraftsCard /></MeProvider>);
    await waitFor(() => expect(urls.some((u) => u.includes("/sense/agents/drafts"))).toBe(true));
  });
});
