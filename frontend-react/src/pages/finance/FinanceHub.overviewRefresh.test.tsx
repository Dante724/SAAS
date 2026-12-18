// QA low #5: income recorded in Cashboxes didn't show on Overview until the page was reloaded.
// Coming back to Overview reads the figures again.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({ default: () => <input aria-label="date" /> }));
vi.mock("../cash/CashPanel", () => ({ default: () => <div>Cashbox panel</div> }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" }, can: () => true }) };
});
vi.mock("../../lib/shopTime", async (orig) => ({ ...(await orig<any>()), useShopClock: () => ({ tz: "Asia/Kolkata", failed: false, retry: () => {} }) }));

import FinanceHub from "./FinanceHub";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let till = 5000;
let gets: string[] = [];

beforeEach(() => {
  till = 5000; gets = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    gets.push(url);
    if (url.startsWith("/api/finance/reports/summary")) return reply({ total_revenue: till, total_expenses: 0 });
    if (url.startsWith("/api/cash/summary")) return reply({ total_cash: till, accounts: [{ id: "a1", name: "Main till", balance: till }] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("Finance Overview after Cashboxes", () => {
  it("reads the figures again when you come back from Cashboxes", async () => {
    render(<MemoryRouter><FinanceHub initialTab="overview" /></MemoryRouter>);
    expect((await screen.findAllByText(/5,000/)).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("tab", { name: "Cashboxes" }));
    await screen.findByText("Cashbox panel");
    till = 5200;                                   // income recorded in the cashbox
    await userEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect((await screen.findAllByText(/5,200/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/5,000/)).toBeNull();
  });

  it("opened on Cashboxes, Overview shows money recorded there", async () => {
    render(<MemoryRouter><FinanceHub initialTab="cashboxes" /></MemoryRouter>);
    await screen.findByText("Cashbox panel");
    await new Promise((r) => setTimeout(r, 0));
    till = 5300;
    await userEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect((await screen.findAllByText(/5,300/)).length).toBeGreaterThan(0);
  });
});
