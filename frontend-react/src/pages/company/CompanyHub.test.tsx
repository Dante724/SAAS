// Review of #318: Home's "In your accounts" adds foreign tills at their stored rate. A till with no
// exchange rate is left out of the figure (kpis.unconverted), so the tile names it, as Finance does,
// instead of letting it silently disappear.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/sense/Sense", () => ({ AgentDraftsCard: () => null, MorningBriefCard: () => null, WatchdogPanel: () => null }));

import CompanyHub from "./CompanyHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
function stub(kpis: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/reports/company-dashboard")) return reply({ today: {}, kpis, monthly: {}, status_mix: [] });
    return reply({ items: [], ok: true });
  }));
}
afterEach(() => vi.unstubAllGlobals());

const base = { total_money: 100, cash: 100, cashless: 0 };

describe("Home: In your accounts", () => {
  it("names a till with no exchange rate that is left out of the figure", async () => {
    stub({ ...base, unconverted: [{ code: "CHF", amount: 1000 }] });
    render(<MemoryRouter><CompanyHub /></MemoryRouter>);
    expect(await screen.findByText(/Not included, no exchange rate: CHF 1,000\. Add a rate in Settings › Currencies\./)).toBeTruthy();
  });

  it("says nothing extra when every till is counted", async () => {
    stub({ ...base, unconverted: [] });
    render(<MemoryRouter><CompanyHub /></MemoryRouter>);
    expect(await screen.findByText("In your accounts")).toBeTruthy();
    expect(screen.queryByText(/no exchange rate/)).toBeNull();
  });
});
