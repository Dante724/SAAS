// Re-check 24 Dec 2026: "New campaign" and "Send" showed to roles the server refuses. Owner 24 Dec
// 2026: campaigns have their own right, "Run marketing campaigns" (can_manage_campaigns). Without it
// the buttons are hidden, like every right a role lacks; "Manage company settings" alone isn't it.
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async (url: string) => (url.includes("campaign")
  ? { items: [{ id: "c1", name: "Spring promo", channel: "sms", segment: "all", status: "draft", recipients: 5 }] } : { items: [] })), post: vi.fn() } }));
const perms = vi.hoisted(() => ({ current: {} as Record<string, boolean> }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  const me = () => ({ is_owner: false, permissions: perms.current });
  return { ...real, useMe: () => ({ me: me(), loading: false, can: (c?: string) => real.canPerm(me(), c), fmt: String, refresh: async () => {} }) };
});
import MarketingHub from "./MarketingHub";

describe("Marketing and the Run marketing campaigns right", () => {
  it("lists campaigns but offers no New campaign or Send without the right", async () => {
    perms.current = { can_manage_settings: true, can_manage_campaigns: false };
    render(<MemoryRouter><MarketingHub /></MemoryRouter>);
    expect(await screen.findByText("Spring promo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New campaign/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
  });

  it("offers New campaign and Send with the right alone", async () => {
    perms.current = { can_manage_settings: false, can_manage_campaigns: true };
    render(<MemoryRouter><MarketingHub /></MemoryRouter>);
    expect(await screen.findByText("Spring promo")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /New campaign/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });
});
