// Reports opened directly (nothing has loaded the shop's timezone yet): the report that runs by
// itself must still cover the shop's today, not the browser's.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { resetShopTz } from "../../lib/shopTime";
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import ReportsHub from "./ReportsHub";

let runs: string[] = [];
let companyOk = true;
beforeEach(() => {
  runs = []; companyOk = true; resetShopTz();
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-31T20:00:00Z") });   // Jan 1, 01:30 in Kolkata
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url);
    let json: any = {};
    const ok = !(u.includes("/staff/company") && !companyOk);
    if (u.includes("/staff/company")) json = { timezone: "Asia/Kolkata", country: "IN" };
    else if (u.includes("/reports/catalog")) json = { tabs: [{ name: "Finance", reports: [{ key: "payroll_summary", title: "Payroll summary" }] }] };
    else if (u.includes("date_from") || String(init?.body || "").includes("date_from")) { runs.push(u + String(init?.body || "")); json = { key: "payroll_summary", title: "Payroll summary", columns: [], rows: [], row_count: 0 }; }
    return { ok, status: ok ? 200 : 500, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); resetShopTz(); });

describe("ReportsHub default dates", () => {
  it("runs the first report up to the shop's today", async () => {
    render(<MemoryRouter><ReportsHub /></MemoryRouter>);
    await waitFor(() => expect(runs.length).toBeGreaterThan(0));
    expect(runs[0]).toContain("2027-01-01");
  });

  it("still opens when the shop's timezone can't be loaded", async () => {
    companyOk = false;
    render(<MemoryRouter><ReportsHub /></MemoryRouter>);
    expect(await screen.findByRole("tab", { name: /Custom report/ })).toBeInTheDocument();
  });
});
