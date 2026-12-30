// Re-check 24 Dec 2026: a payroll-only role saw Inquiries, Chats and Sales in the menu (and
// Contacts in search), and every action there was refused. The menu, the command bar and the
// route guard all ask navAllowed, so these lock the area → right map.
import { describe, it, expect } from "vitest";
import { canPerm, navAllowed, type Me } from "./Me";

const payrollOnly: Me = { is_owner: false, permissions: {
  can_view_payroll: true, can_manage_payroll: true,
  can_view_leads: false, can_view_chats: false, can_create_sales: false,
  can_view_client_info: false, can_view_asset_info: false, can_view_invoices: false, can_view_finance: false,
} };
const desk: Me = { is_owner: false, permissions: { can_view_leads: true, can_view_chats: true, can_create_sales: true } };
const can = (m: Me) => (code?: string) => canPerm(m, code);

describe("areas a role can't use are hidden", () => {
  it.each(["/inquiries", "/chats", "/sales", "/clients", "/assets", "/invoices"])("%s is hidden from payroll only", (path) => {
    expect(navAllowed(can(payrollOnly), path)).toBe(false);
  });
  it.each(["/inquiries", "/chats", "/sales"])("%s stays for a desk with the right", (path) => {
    expect(navAllowed(can(desk), path)).toBe(true);
  });
  it("payroll only still opens Finance for its Payroll tab", () => {
    expect(navAllowed(can(payrollOnly), "/finance")).toBe(true);
  });
});
