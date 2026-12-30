// Re-check 24 Dec 2026: "New campaign" and "Send" showed to roles the server refuses
// (campaigns need "Manage company settings"). Hidden, like every right a role lacks.
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
vi.mock("../../api/client", () => ({ api: { get: vi.fn(async (url: string) => (url.includes("campaign")
  ? { items: [{ id: "c1", name: "Spring promo", channel: "sms", segment: "all", status: "draft", recipients: 5 }] } : { items: [] })), post: vi.fn() } }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  const me = { is_owner: false, permissions: { can_manage_settings: false } };
  return { ...real, useMe: () => ({ me, loading: false, can: (c?: string) => real.canPerm(me, c), fmt: String, refresh: async () => {} }) };
});
import MarketingHub from "./MarketingHub";

describe("Marketing without Manage company settings", () => {
  it("lists campaigns but offers no New campaign or Send", async () => {
    render(<MemoryRouter><MarketingHub /></MemoryRouter>);
    expect(await screen.findByText("Spring promo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New campaign/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
  });
});
