// Re-check 24 Dec 2026, design pass: "0h 0m / 0h 0m" ran into the next tile, and the date filters
// wrapped one by one under the buttons. Overtime is now the tile's second line, and the filters
// sit together on the right (actions left, filters right).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({
  default: ({ value, onChange, label }: any) => <input aria-label={label || "date"} value={value} onChange={(e) => onChange(e.target.value)} />,
}));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1" }, can: () => true }) }));

import TimesheetsHub from "./TimesheetsHub";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/staff/employees")) return reply({ items: [{ id: "e1", name: "Ana Silva" }] });
    if (url.includes("/timeclock/timesheet")) return reply({ entries: [], entry_count: 0, approved_count: 0, total_hours: 9.5, straight_hours: 8, overtime_hours: 1.5 });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Timesheets layout", () => {
  it("shows regular hours as the number and overtime as its own line", async () => {
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    expect(await screen.findByText("Regular hours")).toBeInTheDocument();
    expect(await screen.findByText("1h 30m overtime")).toBeInTheDocument();
    expect(screen.queryByText(/\dm \/ \d/)).not.toBeInTheDocument();
  });

  it("keeps Employee, From and To together in one group on the right", async () => {
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    const emp = await screen.findByLabelText("Employee");
    const group = emp.closest("[data-filters]") as HTMLElement;
    expect(group).not.toBeNull();
    expect(group.className).toContain("ml-auto");
    expect(group.textContent).toContain("From");
    expect(group.textContent).toContain("To");
    expect(group.textContent).not.toContain("Add entry");
  });
});
