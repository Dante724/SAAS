// Home's profit opens Finance › Profit & loss on the same dates (/finance?tab=pnl&from=&to=):
// the tab and the two dates come from the address, and the figures are asked for with them.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../cash/CashPanel", () => ({ default: () => <div>Cashbox panel</div> }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" }, can: () => true }) };
});
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: "Asia/Kolkata", failed: false, retry: () => {} }) }));

import FinanceHub from "./FinanceHub";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let gets: string[] = [];
beforeEach(() => {
  gets = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    gets.push(url);
    if (url.startsWith("/api/finance/reports/summary")) return reply({ total_revenue: 1, total_expenses: 0, profit_period: { date_from: "2027-01-01", date_to: "2027-01-21" } });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });
const pnl = () => gets.filter((u) => u.includes("/finance/pnl"));

describe("Finance opened by a link", () => {
  it("opens Profit & loss on the link's dates", async () => {
    render(<MemoryRouter initialEntries={["/finance?tab=pnl&from=2026-12-01&to=2026-12-21"]}><FinanceHub /></MemoryRouter>);
    await waitFor(() => expect(pnl().length).toBeGreaterThan(0));
    expect(screen.getByRole("tab", { name: "Profit & loss" }).getAttribute("aria-selected")).toBe("true");
    expect(pnl().every((u) => u.includes("date_from=2026-12-01&date_to=2026-12-21"))).toBe(true);
    expect(document.body.textContent).toMatch(/Dec 1, 2026|1 Dec 2026|12\/1\/2026|01\/12\/2026|2026-12-01/);   // the date fields show the link's dates
  });
  it("ignores a tab it doesn't have and dates that aren't a pair", async () => {
    render(<MemoryRouter initialEntries={["/finance?tab=nonsense&from=2026-12-21&to=2026-12-01"]}><FinanceHub /></MemoryRouter>);
    expect((await screen.findByRole("tab", { name: "Overview" })).getAttribute("aria-selected")).toBe("true");
    expect(pnl()).toHaveLength(0);
  });
});
