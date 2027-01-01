// My work and Timesheets: whose time is asked for, and a dispute's way from the technician to the
// manager. A dispute used to be saved and then shown nowhere.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({ default: ({ value, onChange, label }: any) => <input aria-label={label || "date"} value={value} onChange={(e) => onChange(e.target.value)} /> }));
let allowed = new Set<string>();
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1" }, can: (c?: string) => !c || allowed.has(c) }) }));

import BayChecklist from "./BayChecklist";
import { onClock } from "./parts";
import MyWorkHub from "./MyWorkHub";
import TimesheetsHub from "./TimesheetsHub";

const ENTRY = { id: "t1", order_id: "o1", order_number: "WO-7", started_at: "2026-12-30T09:00:00Z", ended_at: "2026-12-30T10:30:00Z", duration_min: 90, billable: true, state: "stopped", disputed: true, dispute_note: "Only worked an hour" };
const SHEET = { entries: [ENTRY, { ...ENTRY, id: "t2", disputed: false, dispute_note: null, state: "approved", order_number: "WO-8" }], entry_count: 2, approved_count: 1, total_hours: 3, straight_hours: 3, overtime_hours: 0, billable_sec: 5400, utilization: 0.5, labor_cost: 600 };
const WORK = { today_seconds: 3600, week_seconds: 7200, running: [], paused: [], lines: [], orders_total: 1, orders: [{ order_id: "o1", order_number: "WO-7", status: "in_repair", status_label: "In repair", next_status: "ready", next_label: "Ready", checklist_done: 1, checklist_total: 4, client: "Ana Silva", device: "iPhone 14",
  lines: [{ order_id: "o1", order_number: "WO-7", line_id: "l1", description: "Screen replacement", booked_hours: 1, actual_hours: 1.5 }] }] };
let calls: { method: string; url: string }[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  calls = []; allowed = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ method: init?.method || "GET", url });
    if (url.includes("/staff/employees")) return reply({ items: [{ id: "e1", name: "Ana Silva" }, { id: "e2", name: "Ben Tech" }] });
    if (url.includes("/timeclock/timesheet")) return reply(SHEET);
    if (url.includes("/timeclock/my-work")) return reply(WORK);
    if (url.includes("/timeclock/entries?")) return reply({ items: [ENTRY] });
    if (url.includes("/timeclock/roster")) return reply({ on_shift: [{ employee_id: "e2", employee_name: "Ben Tech", location_name: "Main", elapsed_sec: 600 }] });
    if (url.includes("/schedules?")) return reply({ items: [{ id: "s1", day: "2026-12-30", kind: "shift", start: "09:00", end: "17:00", planned_hours: 8 }] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = (el: React.ReactElement, at = "/") => render(<MemoryRouter initialEntries={[at]}>{el}</MemoryRouter>);
/** The usual answers, with this one in place of its own. */
const only = (part: string, body: unknown) => {
  const usual = fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => url.includes(part) ? (calls.push({ method: init?.method || "GET", url }), Promise.resolve(reply(body))) : usual(url, init)));
};
const asked = (part: string) => calls.filter((c) => c.url.includes(part));

describe("My work", () => {
  it("asks for my own time only, once, and each job opens", async () => {
    allowed = new Set(["can_edit_tickets"]);
    show(<MyWorkHub />);
    const job = await screen.findByRole("article", { name: "WO-7" });
    expect(within(job).getByRole("link")).toHaveAttribute("href", "/orders?open=o1");
    expect(within(job).getByText("1h 30m of 1h 0m booked")).toBeInTheDocument();
    expect(within(job).getByRole("button", { name: "Move to Ready" })).toBeInTheDocument();
    expect(asked("/timeclock/entries?").map((c) => c.url).join()).toContain("employee_id=e1");
    expect(asked("/timeclock/my-work")).toHaveLength(1);
  });

  it("a job my role can't open still takes my time, without a link or a move that would be refused", async () => {
    allowed = new Set(["can_edit_tickets"]);
    only("/timeclock/my-work", { ...WORK, orders: [{ ...WORK.orders[0], can_open: false }] });
    show(<MyWorkHub />);
    const job = await screen.findByRole("article", { name: "WO-7" });
    expect(within(job).queryByRole("link")).toBeNull();
    expect(within(job).queryByRole("button", { name: "Move to Ready" })).toBeNull();
    expect(within(job).getByRole("button", { name: /Clock in/ })).toBeInTheDocument();
  });
});

describe("On the clock now", () => {
  it("counts someone who only started a job, and lists a person once", () => {
    const ana = { employee_id: "e1", employee_name: "Ana", location_name: "Main" }, ben = { employee_id: "e2", employee_name: "Ben", location_name: "—" };
    expect(onClock({ on_shift: [{ ...ana, elapsed_sec: 7200 }], timers: [{ ...ana, order_number: "WO-7", elapsed_sec: 60 }, { ...ben, order_number: "WO-8", elapsed_sec: 90 }, { ...ben, category: "admin", elapsed_sec: 30 }] })).toEqual([
      { employee_id: "e1", employee_name: "Ana", elapsed_sec: 7200, doing: "WO-7 · Main" },
      { employee_id: "e2", employee_name: "Ben", elapsed_sec: 90, doing: "WO-8 · Admin" },
    ]);
    expect(onClock({})).toEqual([]);
  });
});

describe("Timesheets", () => {
  it("a technician sees the plan without Remove, and nothing is asked for that the server refuses", async () => {
    show(<TimesheetsHub />);
    expect(await screen.findByText(/^9:00\sAM to 5:00\sPM$/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    await screen.findByText("WO-8");
    expect(screen.queryByRole("button", { name: "Reopen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Settle" })).toBeNull();
    expect(screen.queryByText("On the clock now")).toBeNull();
    expect(asked("/timeclock/roster")).toHaveLength(0);
    expect(asked("/schedules/compare")).toHaveLength(0);
  });

  it("a manager sees the dispute with its note, and settles it", async () => {
    allowed = new Set(["can_manage_payroll", "can_approve_time", "can_manage_staff"]);
    show(<TimesheetsHub />);
    expect(await screen.findByText("Disputed")).toBeInTheDocument();
    expect(screen.getByText("Disputed: Only worked an hour")).toBeInTheDocument();
    expect(await screen.findByText("Ben Tech", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Settle" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/timeclock/entries/t1/resolve-dispute"))).toBe(true));
  });

  it("an approval that finishes after picking someone else reloads the person now on screen", async () => {
    allowed = new Set(["can_manage_payroll", "can_approve_time"]);
    let finish = () => {};
    const usual = fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => url.includes("/resolve-dispute")
      ? new Promise<Response>((ok) => { finish = () => ok(reply({ ok: true })); }) : usual(url, init)));
    show(<TimesheetsHub />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Settle" }));
    await u.selectOptions(screen.getByLabelText("Employee"), "e2");
    await waitFor(() => expect(asked("/timeclock/timesheet").slice(-1)[0].url).toContain("employee_id=e2"));
    const before = asked("/timeclock/timesheet").length;
    finish();
    await waitFor(() => expect(asked("/timeclock/timesheet")).toHaveLength(before + 1));
    expect(asked("/timeclock/timesheet").slice(-1)[0].url).toContain("employee_id=e2");
  });

  it("a notice about someone's hours opens that person on that day", async () => {
    allowed = new Set(["can_manage_payroll"]);
    show(<TimesheetsHub />, "/timesheets?employee=e2&on=2026-12-30");
    await screen.findByText("Disputed");
    expect(asked("/timeclock/timesheet").slice(-1)[0].url).toContain("employee_id=e2&date_from=2026-12-30&date_to=2026-12-30");
    expect(screen.getByLabelText("Employee")).toHaveValue("e2");
  });

  it("a notice's link passed on to someone who may not see that person leaves them on their own", async () => {
    show(<TimesheetsHub />, "/timesheets?employee=e2&on=2026-12-30");
    await screen.findByText("WO-8");
    expect(asked("/timeclock/timesheet").every((c) => c.url.includes("employee_id=e1"))).toBe(true);
  });

  it("nobody but the owner is offered to approve their own hours", async () => {
    allowed = new Set(["can_manage_payroll", "can_approve_time"]);
    show(<TimesheetsHub />);
    await screen.findByText("Disputed");
    expect(screen.queryByRole("button", { name: "Approve range" })).toBeNull();
    const u = userEvent.setup();
    await u.selectOptions(screen.getByLabelText("Employee"), "e2");
    expect(await screen.findByRole("button", { name: "Approve range" })).toBeInTheDocument();
  });
});

describe("The checklist on My work", () => {
  it("sends the answer it was showing, so a colleague's newer one isn't overwritten", async () => {
    const sent: any[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") { sent.push(JSON.parse(String(init.body))); return reply({ ok: true }); }
      if (url.endsWith("/checklists/c1")) return reply({ title: "Intake", items: [{ id: "i1", label: "Powers on", field_kind: "check_result", value: "pass", done: true, required: true }] });
      return reply({ items: [{ id: "c1" }] });
    }));
    allowed = new Set(["can_edit_checklist"]);
    show(<BayChecklist orderId="o1" onChange={() => {}} />);
    expect(await screen.findByRole("button", { name: "Pass" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.setup().click(screen.getByRole("button", { name: "Fail" }));
    await waitFor(() => expect(sent).toEqual([{ value: "fail", was: "pass" }]));
  });

  it("keeps showing the checks when the connection drops", async () => {
    let online = true;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (!online) throw new TypeError("Failed to fetch");
      return reply(url.endsWith("/checklists/c1") ? { title: "Intake", items: [{ id: "i1", label: "Powers on", field_kind: "check_result", value: null, done: false, required: true }] } : { items: [{ id: "c1" }] });
    }));
    allowed = new Set(["can_edit_checklist"]);
    show(<BayChecklist orderId="o1" onChange={() => {}} />);
    const pass = await screen.findByRole("button", { name: "Pass" });
    online = false;
    await userEvent.setup().click(pass);
    await waitFor(() => expect(screen.getByRole("button", { name: "Pass" })).toBeEnabled());
    expect(screen.queryByText("No checklist on this job.")).toBeNull();
  });
});
