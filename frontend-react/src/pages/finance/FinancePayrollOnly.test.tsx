// QA 12-13 follow-up: a role with only payroll rights couldn't open Finance, so it couldn't reach
// Payroll at all. Owner 2026-12-17: Finance opens for it and shows only the tabs it can use.
import { describe, it, expect, vi } from "vitest";
vi.mock("../../components/Shell", () => ({ M: () => null, default: ({ children }: any) => children }));
import { navAllowed } from "../../context/Me";
import { financeTabs } from "./FinanceHub";

const only = (...codes: string[]) => (c?: string) => !!c && codes.includes(c);

describe("payroll-only role and Finance", () => {
  it("can open Finance with any payroll right", () => {
    for (const code of ["can_view_payroll", "can_manage_payroll", "can_accrue_payroll"]) {
      expect(navAllowed(only(code), "/finance")).toBe(true);
    }
  });
  it("still can't open Finance with no finance or payroll right", () => {
    expect(navAllowed(only("can_create_tickets"), "/finance")).toBe(false);
  });
  it("sees only the Payroll tab", () => {
    expect(financeTabs(only("can_manage_payroll"), true)).toEqual(["payroll"]);
  });
  it("sees no Payroll tab when the plan has no payroll", () => {
    expect(financeTabs(only("can_manage_payroll"), false)).toEqual([]);
  });
  it("a finance role keeps every tab it had", () => {
    expect(financeTabs(only("can_view_finance", "can_view_cashbox"), true)).toEqual(
      ["cashboxes", "overview", "pnl", "expenses", "reconcile", "balances", "refunds", "payroll"]);
    expect(financeTabs(only("can_view_finance"), true)).not.toContain("cashboxes");
  });
});
