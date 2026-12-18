// Owner 2026-12-18: every Home tile stays, but each one shows only to someone with the right its
// page (and the dashboard's figure) needs, and is left out — not greyed — for everyone else.
// The server sends the money here on purpose: Home must not lean on it alone.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const perms = vi.hoisted(() => ({ denied: new Set<string>() }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Pat", permissions: {} }, can: (c?: string) => !c || !perms.denied.has(c) }),
}));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/sense/Sense", () => ({ AgentDraftsCard: () => null, MorningBriefCard: () => null, WatchdogPanel: () => null }));

import CompanyHub from "./CompanyHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
function stub() {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/reports/company-dashboard")) return reply({
      today: { work_orders: 2, revenue: 120, paid: 90, refunds: 0 },
      kpis: { new: 3, urgent: 1, overdue: 0, receivables: 40, total_money: 500, cash: 300, cashless: 200, unconverted: [] },
      monthly: {}, status_mix: [],
    });
    return reply({ items: [], ok: true });
  }));
}
afterEach(() => { vi.unstubAllGlobals(); perms.denied = new Set(); });

const JOB_TILES = ["New jobs today", "Waiting to start", "Urgent", "Late"];
const MONEY_TILES = ["Sales today", "Paid today", "To collect", "In your accounts"];

async function tiles(denied: string[]) {
  perms.denied = new Set(denied);
  stub();
  render(<MemoryRouter><CompanyHub /></MemoryRouter>);
  await screen.findByText("3");   // Waiting to start has loaded
  return (label: string) => screen.queryByRole("button", { name: new RegExp(`^${label}`) });
}

describe("Home tiles follow the person's rights", () => {
  it("shows the owner every tile", async () => {
    const tile = await tiles([]);
    for (const l of [...JOB_TILES, ...MONEY_TILES]) expect(tile(l), l).toBeTruthy();
  });

  it("leaves every money tile out for front desk without finance", async () => {
    const tile = await tiles(["can_view_finance", "can_view_balance"]);
    for (const l of JOB_TILES) expect(tile(l), l).toBeTruthy();
    for (const l of MONEY_TILES) expect(tile(l), l).toBeNull();
    expect(screen.queryByText(/\$/)).toBeNull();
  });

  it("shows a technician only the job tiles", async () => {
    const tile = await tiles(["can_view_finance", "can_view_balance", "can_view_reports", "can_view_invoices", "can_take_payments"]);
    for (const l of JOB_TILES) expect(tile(l), l).toBeTruthy();
    for (const l of MONEY_TILES) expect(tile(l), l).toBeNull();
  });

  it("hides a tile whose page the person can't open, even with the money right", async () => {
    const tile = await tiles(["can_view_reports", "can_view_invoices"]);
    expect(tile("Sales today")).toBeNull();
    expect(tile("To collect")).toBeNull();
    expect(tile("Paid today")).toBeTruthy();
    expect(tile("In your accounts")).toBeTruthy();
  });
});
