// P2-20: one "Print & export" button on the Timesheets screen: print rota, print timesheet,
// download the timesheet as CSV, for the dates on the screen. The print pages escape what the
// server sends.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const printed: string[] = [];
vi.mock("../../lib/safeHtml", () => ({ printHtmlInFrame: (html: string) => { printed.push(html); } }));

import PrintExportMenu from "./PrintExportMenu";
import { esc, hm, rotaHtml, timesheetHtml, type Rota, type TimesheetDays } from "./printViews";

const ROTA: Rota = {
  date_from: "2026-11-02", date_to: "2026-11-03", days: ["2026-11-02", "2026-11-03"],
  people: [
    { employee_id: "a", name: "Ann <b>", planned_hours: 8, days: { "2026-11-02": [{ kind: "shift", start: "09:00", end: "17:00", note: "Front desk", planned_hours: 8 }], "2026-11-03": [{ kind: "vacation", planned_hours: 0 }] } },
    { employee_id: "b", name: "Bob", planned_hours: 0, days: {} },
  ],
};
const DAYS: TimesheetDays = {
  date_from: "2026-11-02", date_to: "2026-11-03",
  rows: [{ employee_id: "a", employee_name: "Ann <b>", date: "2026-11-02", planned: "09:00–17:00", planned_hours: 8, first_in: "09:00", last_out: "19:00",
    worked_hours: 9.5, job_hours: 4, billable_hours: 4, overtime_hours: 1.5, entries: 2, approved: 1 }],
  totals: [{ employee_id: "a", employee_name: "Ann <b>", planned_hours: 8, worked_hours: 9.5, billable_hours: 4, overtime_hours: 1.5, days_worked: 1 }],
};

let calls: string[] = [];
const reply = (body: unknown, type = "application/json") => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": type, "content-disposition": 'attachment; filename="timesheet.csv"' }),
  json: async () => body, text: async () => (typeof body === "string" ? body : JSON.stringify(body)), blob: async () => new Blob([String(body)]) }) as unknown as Response;

beforeEach(() => {
  calls = []; printed.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url.includes("/schedules/rota")) return reply(ROTA);
    if (url.includes("format=csv")) return reply("Employee,Date\n", "text/csv");
    if (url.includes("/schedules/timesheet-days")) return reply(DAYS);
    return reply({});
  }));
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => vi.unstubAllGlobals());

describe("print views", () => {
  it("escape and format", () => {
    expect(esc(`<a href="x">'&`)).toBe("&lt;a href=&quot;x&quot;&gt;&#39;&amp;");
    expect(hm(9.5)).toBe("9h 30m");
    expect(hm(0)).toBe("—");
  });
  it("rota: a row per person, a column per day", () => {
    const html = rotaHtml(ROTA, "Northside");
    expect(html).toContain("Rota · Northside");
    expect(html).toContain("Ann &lt;b&gt;");
    expect(html).not.toContain("Ann <b>");
    expect(html).toContain("09:00–17:00");
    expect(html).toContain("Vacation");
    expect(html).toContain("Front desk");
    expect(html.match(/<tr>/g)?.length).toBe(3);   // header + 2 people
  });
  it("timesheet: days then a total per person", () => {
    const html = timesheetHtml(DAYS);
    expect(html).toContain("9h 30m");
    expect(html).toContain("1h 30m");
    expect(html).toContain("1/2");
    expect(html).toContain('class="total"');
    expect(html).not.toContain("Ann <b>");
    expect(timesheetHtml({ ...DAYS, rows: [], totals: [] })).toContain("No time or planned shifts");
  });
});

describe("PrintExportMenu", () => {
  it("offers the three choices and prints the rota for the screen's dates", async () => {
    render(<PrintExportMenu from="2026-11-02" to="2026-11-03" onError={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: /Print & export/ }));
    expect(screen.getByRole("menuitem", { name: "Print rota" })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Print timesheet" })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Download timesheet (CSV)" })).toBeTruthy();
    await userEvent.click(screen.getByRole("menuitem", { name: "Print rota" }));
    await vi.waitFor(() => expect(printed.length).toBe(1));
    expect(calls.some((u) => u.includes("/schedules/rota?date_from=2026-11-02&date_to=2026-11-03"))).toBe(true);
    expect(printed[0]).toContain("Ann &lt;b&gt;");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("prints the timesheet and downloads the CSV", async () => {
    render(<PrintExportMenu from="2026-11-02" to="2026-11-03" onError={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: /Print & export/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Print timesheet" }));
    await vi.waitFor(() => expect(printed.length).toBe(1));
    expect(printed[0]).toContain("Timesheet");
    await userEvent.click(screen.getByRole("button", { name: /Print & export/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Download timesheet (CSV)" }));
    await vi.waitFor(() => expect(calls.some((u) => u.includes("/schedules/timesheet-days?date_from=2026-11-02&date_to=2026-11-03&format=csv"))).toBe(true));
  });

  it("shows the server's message when it refuses", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 422, statusText: "", headers: new Headers(),
      json: async () => ({ detail: "Pick at most 62 days" }), text: async () => JSON.stringify({ detail: "Pick at most 62 days" }) }) as unknown as Response));
    const onError = vi.fn();
    render(<PrintExportMenu from="2026-01-01" to="2026-12-31" onError={onError} />);
    await userEvent.click(screen.getByRole("button", { name: /Print & export/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Print rota" }));
    await vi.waitFor(() => expect(onError).toHaveBeenCalled());
    expect(String(onError.mock.calls[0][0])).toContain("62 days");
    expect(printed.length).toBe(0);
  });
});
