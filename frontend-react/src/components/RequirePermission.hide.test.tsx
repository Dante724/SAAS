// Re-check 24 Dec 2026: Contacts, Assets, Invoices, Inquiries, Chats and Sales opened by typing
// their address even when the menu hid them. The route guard shows a plain "no access" page.
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("./Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
vi.mock("../context/Me", async (orig) => {
  const real: any = await orig();
  const me = { is_owner: false, permissions: { can_view_client_info: false, can_view_leads: false, can_view_chats: false, can_create_sales: false, can_view_invoices: false, can_view_asset_info: false } };
  return { ...real, useMe: () => ({ me, loading: false, can: (c?: string) => real.canPerm(me, c), fmt: String, refresh: async () => {} }) };
});
import RequirePermission from "./RequirePermission";

describe("RequirePermission", () => {
  it.each([["/clients", "Contacts"], ["/assets", "Assets"], ["/invoices", "Invoices"], ["/inquiries", "Inquiries"], ["/chats", "Chats"], ["/sales", "Sales"]])(
    "%s shows no access instead of the page", (path, area) => {
      render(<MemoryRouter><RequirePermission path={path}><p>secret page</p></RequirePermission></MemoryRouter>);
      expect(screen.queryByText("secret page")).not.toBeInTheDocument();
      expect(screen.getByText(`You don't have access to ${area}`)).toBeInTheDocument();
    });
});
