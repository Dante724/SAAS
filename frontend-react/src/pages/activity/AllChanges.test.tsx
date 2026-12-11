// The one Activity log: "All changes" (formerly Reports › Activity log) lists every change in the
// date range, searches it, and says plainly when the person may not see it.
import { describe, it, expect, vi, beforeEach } from "vitest";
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
