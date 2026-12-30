// QA low #2: a payroll draft's gross leaves out the manual bonuses and fines (added when pay is
// confirmed), with no word why. A draft with some waiting now says so next to its total.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({ default: () => <input aria-label="date" /> }));
vi.mock("./PayrollCalcPanel", () => ({ default: () => null }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" }, can: () => true }) };
});
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: "Asia/Kolkata", failed: false, retry: () => {} }) }));

import FinanceHub from "./FinanceHub";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const run = (id: string, name: string, status: string, extra: object = {}) => ({ id, employee_name: name, employee_id: id, period_start: "2026-10-01", period_end: "2026-10-31", status, gross_total: 231.25, ...extra });

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/payroll/runs")) return reply({ items: [
      run("r1", "Asha", "draft", { pending_bonuses: 800, pending_fines: 0 }),
      run("r2", "Ben", "draft", { pending_bonuses: 0, pending_fines: 0 }),
      run("r3", "Chen", "accrued"),
    ] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("Payroll draft total", () => {
  it("says bonuses and fines come at Confirm pay, only on a draft that has some waiting", async () => {
    render(<MemoryRouter><FinanceHub initialTab="payroll" /></MemoryRouter>);
    const asha = (await screen.findByText("Asha")).closest("tr")!;
    expect(asha).toHaveTextContent("Bonuses and fines are added when you confirm pay.");
    expect(screen.getByText("Ben").closest("tr")!).not.toHaveTextContent(/added when you confirm pay/);
    expect(screen.getByText("Chen").closest("tr")!).not.toHaveTextContent(/added when you confirm pay/);
  });
});
