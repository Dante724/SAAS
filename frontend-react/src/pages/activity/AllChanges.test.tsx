// The one Activity log: "All changes" (formerly Reports › Activity log) lists every change in the
// date range, searches it, and says plainly when the person may not see it.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const get = vi.fn();
vi.mock("../../api/client", () => ({ api: { get: (...a: unknown[]) => get(...a) } }));
vi.mock("../../lib/notice", () => ({ showNotice: vi.fn() }));

import AllChanges, { whenText } from "./AllChanges";

const RUN = { columns: ["When", "Entity", "Event"], rows: [
  ["2026-12-11 23:03", "order", "Status changed: diagnosed → ready"],
  ["2026-12-11 21:51", "order", "Priority changed: High → Normal"],
] };

// Midday UTC, when this computer and the shop are on the same date: on different dates the page
// moves its range to the shop's day and loads again, halfway through a test.
beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-15T12:00:00Z") }); });
afterEach(() => { vi.useRealTimers(); });

beforeEach(() => {
  get.mockReset();
  get.mockImplementation(async (path: string) => (path.startsWith("/reports/run/activity_log") ? RUN : []));
});

describe("All changes", () => {
  it("lists the changes from the activity log report and searches them", async () => {
    render(<AllChanges />);
    expect(await screen.findByText("Status changed: diagnosed → ready")).toBeInTheDocument();
    expect(get.mock.calls.some(([p]) => /^\/reports\/run\/activity_log\?date_from=\d{4}-\d\d-\d\d&date_to=/.test(p))).toBe(true);
    expect(screen.getByRole("columnheader", { name: "What happened" })).toBeInTheDocument();
    await userEvent.setup().type(screen.getByRole("textbox", { name: "Search changes" }), "priority");
    expect(screen.queryByText("Status changed: diagnosed → ready")).not.toBeInTheDocument();
    expect(screen.getByText("Priority changed: High → Normal")).toBeInTheDocument();
    expect(screen.getByText(/Showing 1 of 1/)).toBeInTheDocument();
  });

  it("says so when the person may not see every change", async () => {
    get.mockImplementation(async (path: string) => {
      if (path.startsWith("/reports/run/")) throw Object.assign(new Error("Forbidden"), { status: 403 });
      return [];
    });
    render(<AllChanges />);
    expect(await screen.findByText(/don't have the right to see every change/)).toBeInTheDocument();
  });
});

describe("whenText", () => {
  it("reads the report's shop-clock time in the same words as the bulk changes", () => {
    expect(whenText("2026-12-11 23:03")).toMatch(/Dec 11.*11:03\s?PM/);
    expect(whenText("")).toBe("—");
  });
});

// QA 12-13 P5: Export was grey with no reason when there was nothing to export.
describe("All changes export", () => {
  it("says why Export is grey when the dates have no changes", async () => {
    get.mockImplementation(async (path: string) => (path.startsWith("/reports/run/activity_log") ? { columns: RUN.columns, rows: [] } : []));
    render(<AllChanges />);
    const btn = await screen.findByRole("button", { name: /export/i });
    await vi.waitFor(() => expect(btn).toHaveAttribute("title", "No changes in these dates to export"));
    expect(btn).toBeDisabled();
  });

  it("has no reason once there are changes to export", async () => {
    render(<AllChanges />);
    await screen.findByText("Status changed: diagnosed → ready");
    const btn = screen.getByRole("button", { name: /export/i });
    expect(btn).toBeEnabled();
    expect(btn).not.toHaveAttribute("title");
  });
});
