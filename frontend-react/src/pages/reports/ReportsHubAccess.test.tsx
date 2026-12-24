// rp01: a role limited to some reports sees only those in the list, and a report it can't open
// (a stale link or remembered pick) shows a plain no-access note instead of a blank screen.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import ReportsHub from "./ReportsHub";

let runStatus = 200;
let runs: string[] = [];
beforeEach(() => {
  runStatus = 200; runs = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = String(url);
    let json: any = {};
    let status = 200;
    if (u.includes("/reports/catalog")) json = { tabs: [{ name: "Work Orders", reports: [{ key: "wo_created", title: "Work orders created" }] }] };
    else if (u.includes("/reports/run/")) {
      runs.push(u); status = runStatus;
      json = status === 200 ? { key: "wo_created", title: "Work orders created", columns: ["Day", "Count"], rows: [["Mon", 2]], row_count: 1 }
        : { detail: "You don't have access to this report." };
    }
    return { ok: status < 400, status, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("ReportsHub report access", () => {
  it("lists only the reports the catalog gives", async () => {
    render(<MemoryRouter><ReportsHub /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Work orders created" })).toBeInTheDocument();
    expect(screen.queryByText("Work orders closed")).not.toBeInTheDocument();
    await waitFor(() => expect(runs.length).toBeGreaterThan(0));
    expect(runs.every((u) => u.includes("/reports/run/wo_created"))).toBe(true);
  });

  it("shows a plain no-access note when a report is refused", async () => {
    runStatus = 403;
    render(<MemoryRouter><ReportsHub /></MemoryRouter>);
    expect(await screen.findByText("You don't have access to this report.")).toBeInTheDocument();
    expect(screen.queryByText("Pick a report from the left to get started.")).not.toBeInTheDocument();
  });
});
