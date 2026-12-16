// QA 12-13 P3/P4: Settings, Finance, Cash and Reports opened by typing the address for staff whose
// role lacks them (only the menu hid them), then showed Save buttons that failed. They now show a
// plain no-access page that names the permission.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("./Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children, title }: any) => <div data-title={title}>{children}</div> }));
let state: { me: any; loading: boolean; deny: Set<string> } = { me: { id: "e1" }, loading: false, deny: new Set() };
vi.mock("../context/Me", async (orig) => ({
  ...(await orig<any>()),
  useMe: () => ({ me: state.me, loading: state.loading, can: (c?: string) => !c || !state.deny.has(c) }),
}));

import RequirePermission from "./RequirePermission";

const at = (path: string) => render(<MemoryRouter><RequirePermission path={path}><div>The page</div></RequirePermission></MemoryRouter>);
beforeEach(() => { state = { me: { id: "e1" }, loading: false, deny: new Set() }; });

describe("RequirePermission", () => {
  it("shows the page to someone allowed", () => {
    at("/settings");
    expect(screen.getByText("The page")).toBeInTheDocument();
  });

  it.each([
    ["/settings", "can_manage_settings", "Settings", "“Manage company settings”"],
    ["/finance", "can_view_finance", "Finance", "“Use finance: invoices, payments, cash shifts”"],
    ["/cash", "can_view_finance", "Cash", "“Use finance: invoices, payments, cash shifts”"],
    ["/reports", "can_view_reports", "Reports", "“Run and export reports (incl. custom reports)”"],
  ])("%s without %s shows a no-access page, not the page", (path, code, area, perm) => {
    state.deny = new Set([code]);
    at(path);
    expect(screen.queryByText("The page")).toBeNull();
    expect(screen.getByRole("heading", { name: `You don't have access to ${area}` })).toBeInTheDocument();
    expect(screen.getByText((t) => t.includes(perm))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Home" })).toHaveAttribute("href", "/");
  });

  it("waits for who's signed in before deciding (no flash of a page that then 403s)", () => {
    state = { me: null, loading: true, deny: new Set(["can_manage_settings"]) };
    at("/settings");
    expect(screen.queryByText("The page")).toBeNull();
    expect(screen.queryByRole("heading")).toBeNull();
  });
});
