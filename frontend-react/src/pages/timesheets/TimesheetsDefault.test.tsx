// Timesheets opens on the signed-in person, not whoever is first in the staff list (a technician
// used to land on a colleague's sheet and get a 403). Without payroll rights only their own is listed.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/DateField", () => ({
  default: ({ value, onChange, label }: any) => <input aria-label={label || "date"} value={value} onChange={(e) => onChange(e.target.value)} />,
}));
let meId: string | null = "e2";
let payroll = false;
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: meId ? { id: meId } : null, can: (c?: string) => c !== "can_manage_payroll" || payroll }),
}));

import TimesheetsHub, { defaultEmployee } from "./TimesheetsHub";

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let urls: string[] = [];
const STAFF = [{ id: "e1", name: "Ana Silva" }, { id: "e2", name: "Ben Tech" }, { id: "e3", name: "Cy Lee" }];

beforeEach(() => {
  urls = []; meId = "e2"; payroll = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    if (url.includes("/staff/employees")) return reply(200, { items: STAFF });
    if (url.includes("/timeclock/timesheet")) return reply(200, { entries: [], entry_count: 0, approved_count: 0 });
    return reply(200, { items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const sheetFor = () => urls.filter((u) => u.includes("/timeclock/timesheet?")).map((u) => new URL(u, "http://x").searchParams.get("employee_id"));

describe("defaultEmployee", () => {
  it("is me when I'm in the list, else the first, else nobody", () => {
    expect(defaultEmployee(STAFF, "e3")).toBe("e3");
    expect(defaultEmployee(STAFF, "owner-without-staff-row")).toBe("e1");
    expect(defaultEmployee(STAFF, null)).toBe("e1");
    expect(defaultEmployee([], "e2")).toBe("");
  });
});

describe("Timesheets: whose sheet opens", () => {
  it("a technician opens on their own timesheet and can only pick themself", async () => {
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    await waitFor(() => expect(sheetFor()).toContain("e2"));
    expect(sheetFor()).not.toContain("e1");
    const sel = screen.getByLabelText("Employee") as HTMLSelectElement;
    expect(sel.value).toBe("e2");
    expect([...sel.options].map((o) => o.value)).toEqual(["e2"]);
  });

  it("a payroll manager also opens on themself and can pick anyone", async () => {
    payroll = true;
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    await waitFor(() => expect(sheetFor()).toContain("e2"));
    expect([...(screen.getByLabelText("Employee") as HTMLSelectElement).options].map((o) => o.value)).toEqual(["e1", "e2", "e3"]);
  });

  it("someone not in the staff list falls back to the first person", async () => {
    meId = "owner"; payroll = true;
    render(<MemoryRouter><TimesheetsHub /></MemoryRouter>);
    await waitFor(() => expect(sheetFor()).toContain("e1"));
  });
});
