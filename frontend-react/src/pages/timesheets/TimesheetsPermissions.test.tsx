// QA 12-13 bug 27, P2: a new time entry starts an hour back (a start of "now" ends in the future and
// is refused), and a technician doesn't see Approve range / Add shift at all (like Orderry).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({
  default: ({ value, onChange, label }: any) => <input aria-label={label || "date"} data-value={value} value={value} onChange={(e) => onChange(e.target.value)} />,
}));
let allowed = new Set<string>();
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e2" }, can: (c?: string) => !c || allowed.has(c) }) }));

import TimesheetsHub from "./TimesheetsHub";

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  allowed = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/staff/employees")) return reply(200, { items: [{ id: "e2", name: "Ben Tech" }] });
    if (url.includes("/timeclock/timesheet")) return reply(200, { entries: [], entry_count: 0, approved_count: 0 });
    return reply(200, { items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("Timesheets for a technician", () => {
  it("leaves Approve range and Add shift / absence out (like Orderry)", async () => {
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    await screen.findByRole("button", { name: /add entry/i });
    await screen.findByText("Planned shifts");
    expect(screen.queryByRole("button", { name: "Approve range" })).toBeNull();
    expect(screen.queryByRole("button", { name: /add shift \/ absence/i })).toBeNull();
    expect(screen.queryByText(/Approve staff hours|Manage staff schedules/)).toBeNull();
  });

  it("a manager gets both live", async () => {
    allowed = new Set(["can_approve_time", "can_manage_staff"]);
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Approve range" })).toBeEnabled();
    expect(screen.getByRole("button", { name: /add shift \/ absence/i })).toBeEnabled();
  });
});

describe("Add time entry", () => {
  it("starts the default entry its duration ago, so it ends now", async () => {
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    await userEvent.setup().click(await screen.findByRole("button", { name: /add entry/i }));
    const started = await waitFor(() => {
      const el = document.querySelector('input[aria-label="Started at"][data-value*="T"]') as HTMLInputElement;
      expect(el).toBeTruthy();
      return el.value;
    });
    const mins = (Date.now() - new Date(started).getTime()) / 60000;
    expect(mins).toBeGreaterThanOrEqual(59);
    expect(mins).toBeLessThan(62);
  });
});
