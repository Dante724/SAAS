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
import { SETTINGS_AREA_PERMS } from "../pages/settings/settingsRegistry";
import { PAYROLL_PERMS } from "../context/Me";

const at = (path: string) => render(<MemoryRouter><RequirePermission path={path}><div>The page</div></RequirePermission></MemoryRouter>);
beforeEach(() => { state = { me: { id: "e1" }, loading: false, deny: new Set() }; });

describe("RequirePermission", () => {
  it("shows the page to someone allowed", () => {
    at("/settings");
    expect(screen.getByText("The page")).toBeInTheDocument();
  });

  it.each([
    ["/settings", "every Settings permission", "Settings", "“Manage company settings”"],
    ["/finance", "can_view_finance and payroll rights", "Finance", "“Use finance: invoices, payments, cash shifts”"],
    ["/cash", "can_view_finance", "Cash", "“Use finance: invoices, payments, cash shifts”"],
    ["/reports", "can_view_reports", "Reports", "“Run and export reports (incl. custom reports)”"],
  ])("%s without %s shows a no-access page, not the page", (path, code, area, perm) => {
    // Finance also opens for payroll rights alone (owner 2026-12-17), so those are denied too.
    state.deny = new Set(path === "/settings" ? SETTINGS_AREA_PERMS : path === "/finance" ? ["can_view_finance", ...PAYROLL_PERMS] : [code]);
    at(path);
    expect(screen.queryByText("The page")).toBeNull();
    expect(screen.getByRole("heading", { name: `You don't have access to ${area}` })).toBeInTheDocument();
    expect(screen.getByText((t) => t.includes(perm))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Home" })).toHaveAttribute("href", "/");
  });

  // PR 316 review: Settings holds more than company settings. A technician sent to
  // "Settings › Checklists" (only can_manage_checklist_templates) must get in.
  it("lets in a role with only one Settings-area permission (checklist templates)", () => {
    state.deny = new Set(SETTINGS_AREA_PERMS.filter((c) => c !== "can_manage_checklist_templates"));
    at("/settings");
    expect(screen.getByText("The page")).toBeInTheDocument();
  });

  it.each(["can_manage_employees", "can_manage_roles", "can_manage_terminals"])("lets in a role with only %s", (code) => {
    state.deny = new Set(SETTINGS_AREA_PERMS.filter((c) => c !== code));
    at("/settings");
    expect(screen.getByText("The page")).toBeInTheDocument();
  });

  it("a role with no Settings-area permission gets the no-access page", () => {
    state.deny = new Set(SETTINGS_AREA_PERMS);
    at("/settings");
    expect(screen.queryByText("The page")).toBeNull();
    expect(screen.getByRole("heading", { name: "You don't have access to Settings" })).toBeInTheDocument();
  });

  it("waits for who's signed in before deciding (no flash of a page that then 403s)", () => {
    state = { me: null, loading: true, deny: new Set(["can_manage_settings"]) };
    at("/settings");
    expect(screen.queryByText("The page")).toBeNull();
    expect(screen.queryByRole("heading")).toBeNull();
  });
});
