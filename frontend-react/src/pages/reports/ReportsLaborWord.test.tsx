// Report titles, groups and columns always said "Labor"; a non-US shop reads "Labour".
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { setLaborSpelling } from "../../lib/labor";
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import ReportsHub from "./ReportsHub";

beforeEach(() => {
  setLaborSpelling("GB");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = String(url);
    let json: any = {};
    if (u.includes("/staff/company")) json = { timezone: "Europe/London", country: "GB" };
    else if (u.includes("/reports/catalog")) json = { tabs: [{ name: "Labor", reports: [{ key: "labor_by_wo", title: "Labor by work order" }] }] };
    else if (u.includes("/reports/")) json = { key: "labor_by_wo", title: "Labor by work order", columns: [{ key: "c", label: "Labor cost" }], rows: [[12]], row_count: 1 };
    return { ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
});
afterEach(() => { vi.unstubAllGlobals(); setLaborSpelling("US"); });

describe("Reports use the shop's Labor/Labour spelling", () => {
  it("shows Labour in groups, titles and columns for a UK shop", async () => {
    render(<MemoryRouter><ReportsHub /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Labour by work order" })).toBeInTheDocument();
    expect(screen.getByText("Labour")).toBeInTheDocument();
    expect(await screen.findByText("Labour cost")).toBeInTheDocument();
    expect(screen.queryByText(/\bLabor\b/)).toBeNull();
  });
});
