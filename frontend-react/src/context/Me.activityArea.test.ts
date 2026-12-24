// Re-check 24 Dec 2026: the Activity log was in the menu for a payroll-only role, and all it showed
// was "You don't have the right to see every change". It shows a person's own bulk changes (work
// orders, contacts, stock) and, with View reports, every change: with none of those it is hidden.
import { describe, it, expect } from "vitest";
import { canPerm, navAllowed, type Me } from "./Me";

const role = (p: Record<string, boolean>): Me => ({ is_owner: false, permissions: {
  can_view_reports: false, can_edit_tickets: false, can_create_clients: false, can_manage_inventory: false, ...p } });
const can = (m: Me) => (code?: string) => canPerm(m, code);

describe("Activity log in the menu", () => {
  it("is hidden for payroll only", () => {
    expect(navAllowed(can(role({ can_view_payroll: true, can_manage_payroll: true })), "/activity")).toBe(false);
  });
  it.each(["can_view_reports", "can_edit_tickets", "can_create_clients", "can_manage_inventory"])("shows with %s", (code) => {
    expect(navAllowed(can(role({ [code]: true })), "/activity")).toBe(true);
  });
});
