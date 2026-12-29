// QA 12-13 follow-up: a role with only payroll rights couldn't open Finance, so it couldn't reach
// Payroll at all. Owner 2026-12-17: Finance opens for it and shows only the tabs it can use.
import { describe, it, expect, vi } from "vitest";
vi.mock("../../components/Shell", () => ({ M: () => null, default: ({ children }: any) => children }));
import { navAllowed } from "../../context/Me";
import { financeTabs } from "./FinanceHub";

const only = (...codes: string[]) => (c?: string) => !!c && codes.includes(c);

describe("payroll-only role and Finance", () => {
  it("can open Finance with the rights to view and manage payroll", () => {
    expect(navAllowed(only("can_view_payroll", "can_manage_payroll"), "/finance")).toBe(true);
  });
  it("one payroll right alone doesn't open it: the Payroll tab's data needs both", () => {
    expect(navAllowed(only("can_view_payroll"), "/finance")).toBe(false);
    expect(navAllowed(only("can_accrue_payroll"), "/finance")).toBe(false);
    // QA 21 Dec 2026 (H1): Manage payroll alone showed everyone's pay
    expect(navAllowed(only("can_manage_payroll"), "/finance")).toBe(false);
    expect(financeTabs(only("can_view_payroll", "can_accrue_payroll"), true)).toEqual([]);
    expect(financeTabs(only("can_manage_payroll"), true)).toEqual([]);
  });
  it("still can't open Finance with no finance or payroll right", () => {
    expect(navAllowed(only("can_create_tickets"), "/finance")).toBe(false);
  });
  it("sees only the Payroll tab", () => {
    expect(financeTabs(only("can_view_payroll", "can_manage_payroll"), true)).toEqual(["payroll"]);
  });
  it("sees no Payroll tab when the plan has no payroll", () => {
    expect(financeTabs(only("can_view_payroll", "can_manage_payroll"), false)).toEqual([]);
  });
  it("a finance role with the profit right keeps every tab it had", () => {
    expect(financeTabs(only("can_view_finance", "can_see_profit", "can_view_cashbox", "can_view_payroll", "can_manage_payroll"), true)).toEqual(
      ["cashboxes", "overview", "pnl", "expenses", "reconcile", "balances", "refunds", "payroll"]);
    expect(financeTabs(only("can_view_finance"), true)).not.toContain("cashboxes");
  });
  // 392: Profit & loss needs the profit right (GET /finance/pnl is can_see_profit).
  it("drops Profit & loss without the profit right", () => {
    expect(financeTabs(only("can_view_finance"), true)).not.toContain("pnl");
    expect(financeTabs(only("can_view_finance", "can_see_profit"), true)).toContain("pnl");
  });
  // QA 21 Dec 2026 (H1): a Manager-based role with the Payroll group off kept Manage payroll
  // (it sat under Administration) and, with the finance right, saw everyone's pay.
  it("the finance right alone doesn't show Payroll", () => {
    expect(financeTabs(only("can_view_finance", "can_manage_payroll"), true)).not.toContain("payroll");
    expect(financeTabs(only("can_view_finance"), true)).not.toContain("payroll");
  });
});
