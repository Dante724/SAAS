// Payroll calculation filters: every filter goes to the API, the export keeps them, and a row
// opens to the rule → job → line item breakdown.
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
const deny = new Set<string>();
let meNow: { id: string; is_owner?: boolean } | null = null;
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: meNow, loading: false, can: (c?: string) => !c || !deny.has(c) }) }));
const opened: string[] = [];
vi.mock("../../api/client", async (orig) => {
  const real: any = await orig();
  return { ...real, openAuthedDoc: async (p: string) => { opened.push(p); } };
});

import PayrollCalcPanel, { amountTone, filterQuery } from "./PayrollCalcPanel";

let urls: string[] = [];
let posts: { url: string; body: any; key?: string }[] = [];
let adjustReply: [number, unknown] = [201, { id: "adj1" }];
const reply = (status: number, body: unknown) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const ROWS = [
  { employee_id: "e1", name: "Ann", position: "Techs", base_salary: 100, commissions_total: 15, computed_total: 115 },
  { employee_id: "e2", name: "Ben", position: "Desk", base_salary: 200, computed_total: 200, accrual_status: "paid" },
];

// jsdom parses its whole default (UA) stylesheet the first time anything calls getComputedStyle:
// ~200ms of CPU when idle, several times that on a loaded machine. The first *ByRole query calls
// it (for the "hidden" check), so that one-off cost landed inside the first test's
// findByRole("Show breakdown for Ann") 1000ms window, on top of the cold first render. Pay it
// once here, outside any assertion timeout, so no test's budget depends on being first.
beforeAll(() => { getComputedStyle(document.body); });

beforeEach(() => {
  urls = []; posts = []; opened.length = 0; deny.clear(); meNow = null; adjustReply = [201, { id: "adj1" }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    urls.push(url);
    if (init?.method === "POST") { posts.push({ url, body: JSON.parse(String(init.body)), key: (init.headers as Record<string, string> | undefined)?.["Idempotency-Key"] }); return reply(...adjustReply); }
    if (url.startsWith("/api/staff/locations")) return reply(200, { items: [{ id: "l1", name: "Main" }, { id: "l2", name: "Branch 2" }] });
    if (url.startsWith("/api/settings/rbac/roles")) return reply(200, { items: [{ id: "r1", name: "Techs" }, { id: "r2", name: "Desk" }] });
    if (url.startsWith("/api/payroll/calculation/detail")) return reply(200, { bonuses: [], penalties: [{ id: "p", amount: -10, note: "Late", date: "2026-10-02" }], breakdown: [
      { rule_id: "r", rule_name: "Labour 10%", event: "labor_performed", calc_type: "percent", rate: 10, percent_basis: "total", active: true, total: 15,
        documents: [{ doc_type: "order", doc_id: "o1", number: "WO-00009", title: null, total: 15, items: [] }] }] });
    if (url.startsWith("/api/payroll/calculation")) return reply(200, { items: url.includes("role_id=r2") ? [ROWS[1]] : ROWS });
    return reply(200, { items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const renderPanel = () => render(<MemoryRouter><PayrollCalcPanel month="2026-10" onMonth={() => {}} /></MemoryRouter>);

describe("Payroll calculation panel", () => {
  it("builds the query from the month and only the filters that are set", () => {
    expect(filterQuery("2026-10", { location_id: "", role_id: "r1", employee_id: "" })).toBe("month=2026-10&role_id=r1");
  });

  it("filters by location, role and employee and exports with the same filters", async () => {
    const u = userEvent.setup();
    renderPanel();
    await screen.findByRole("button", { name: "Show breakdown for Ann" });
    await u.selectOptions(await screen.findByLabelText("Location"), "l2");
    await u.selectOptions(screen.getByLabelText("Role"), "r2");
    await u.selectOptions(screen.getByLabelText("Employee"), "e2");
    await vi.waitFor(() => expect(urls.at(-1)).toBe("/api/payroll/calculation?month=2026-10&location_id=l2&role_id=r2&employee_id=e2"));
    expect(await screen.findByRole("button", { name: "Show breakdown for Ben" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show breakdown for Ann" })).not.toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Export" }));
    expect(opened).toEqual(["/payroll/calculation/export.csv?month=2026-10&location_id=l2&role_id=r2&employee_id=e2"]);
    await u.click(screen.getByRole("button", { name: "Clear filters" }));
    await vi.waitFor(() => expect(urls.at(-1)).toBe("/api/payroll/calculation?month=2026-10"));
  });

  it("opens a row to the commission breakdown", async () => {
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    expect(urls).toContain("/api/payroll/calculation/detail?employee_id=e1&month=2026-10");
    await u.click(await screen.findByRole("button", { name: /Labour 10%/ }));
    expect(screen.getByRole("link", { name: /WO-00009/ })).toBeInTheDocument();
    expect(screen.getByText("Late")).toBeInTheDocument();
  });

  it("says when nobody matches the filters", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(200, { items: url.includes("role_id") ? [] : url.includes("rbac") ? [{ id: "r1", name: "Techs" }] : ROWS })));
    const u = userEvent.setup();
    renderPanel();
    await screen.findByRole("button", { name: "Show breakdown for Ann" });
    await u.selectOptions(screen.getByLabelText("Role"), "r1");
    expect(await screen.findByText("Nobody matches these filters.")).toBeInTheDocument();
  });

  it("keeps money columns neutral and colours them only when non-zero", async () => {
    expect(amountTone(0, "gain")).toBe("text-ink-tertiary");
    expect(amountTone(undefined, "loss")).toBe("text-ink-tertiary");
    expect(amountTone(15, "gain")).toBe("text-emerald-700");
    expect(amountTone(-10, "loss")).toBe("text-rose-600");
    const { container } = renderPanel();
    await screen.findByRole("button", { name: "Show breakdown for Ann" });
    const cell = (row: number, col: string) => container.querySelectorAll("tbody tr")[row].querySelector(`[data-col="${col}"]`)!;
    expect(cell(0, "commission").className).toContain("text-emerald-700");   // Ann earned commission
    expect(cell(1, "commission").className).toContain("text-ink-tertiary");  // Ben has none
    expect(cell(1, "commission").className).not.toContain("emerald");
    expect(cell(0, "penalty").className).toContain("text-ink-tertiary");
    expect(cell(0, "bonus").className).not.toContain("emerald");
  });

  it("adds a bonus or penalty from the open row, then refreshes that row", async () => {
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    await u.click(await screen.findByRole("button", { name: "Add bonus or penalty" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a bonus or penalty for Ann" });
    expect(dialog).toBeInTheDocument();
    await u.selectOptions(screen.getByLabelText("Type"), "penalty");
    await u.type(screen.getByLabelText(/^Amount/), "50");
    await u.type(screen.getByLabelText("Reason"), "Late three times");
    const before = urls.length;
    await u.click(screen.getByRole("button", { name: "Add penalty" }));
    await vi.waitFor(() => expect(posts.map(({ url, body }) => ({ url, body }))).toEqual([{ url: "/api/payroll/adjustment", body: { employee_id: "e1", kind: "penalty", amount: 50, note: "Late three times", month: "2026-10" } }]));
    expect(posts[0].key).toBeTruthy();
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const after = urls.slice(before);
    expect(after).toContain("/api/payroll/calculation?month=2026-10");
    expect(after).toContain("/api/payroll/calculation/detail?employee_id=e1&month=2026-10");
  });

  it("keeps the dialog open with the server's reason when it refuses", async () => {
    adjustReply = [409, { detail: "That month's payroll is already accrued. Add it to this month instead." }];
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    await u.click(await screen.findByRole("button", { name: "Add bonus or penalty" }));
    await u.type(screen.getByLabelText(/^Amount/), "20");
    await u.click(screen.getByRole("button", { name: "Add bonus" }));
    expect(await screen.findByText("That month's payroll is already accrued. Add it to this month instead.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("asks for an amount above zero before sending", async () => {
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    await u.click(await screen.findByRole("button", { name: "Add bonus or penalty" }));
    await u.click(screen.getByRole("button", { name: "Add bonus" }));
    expect(await screen.findByText("Enter an amount above zero.")).toBeInTheDocument();
    expect(posts).toEqual([]);
  });

  it("greys the action with the reason when the role can't add either", async () => {
    deny.add("can_create_bonuses"); deny.add("can_create_penalties");
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    const btn = await screen.findByRole("button", { name: "Add bonus or penalty" });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("title", "Adding a bonus needs the “Create bonuses” permission; adding a penalty needs the “Create penalties” permission. Ask the owner to add them to your role.");
  });

  it("offers only the type the role may add, and says why the other is off", async () => {
    deny.add("can_create_bonuses");
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    await u.click(await screen.findByRole("button", { name: "Add bonus or penalty" }));
    expect((screen.getByLabelText("Type") as HTMLSelectElement).value).toBe("penalty");
    expect(screen.getByRole("option", { name: "Bonus" })).toBeDisabled();
    expect(screen.getByText("Adding a bonus needs the “Create bonuses” permission. Ask the owner to add it to your role.")).toBeInTheDocument();
  });

  it("a double Enter sends one request, with one key", async () => {
    let release: () => void = () => {};
    const slow = new Promise<void>((r) => { release = r; });
    const base = (globalThis.fetch as any).getMockImplementation();
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") { await slow; }
      return base(url, init);
    }));
    const u = userEvent.setup();
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    await u.click(await screen.findByRole("button", { name: "Add bonus or penalty" }));
    await u.type(screen.getByLabelText(/^Amount/), "20{Enter}{Enter}");
    release();
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(posts).toHaveLength(1);
  });

  it("greys the action on your own row, unless you are the owner", async () => {
    meNow = { id: "e1" };
    const u = userEvent.setup();
    const { unmount } = renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    const btn = await screen.findByRole("button", { name: "Add bonus or penalty" });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("title", "You can't change your own pay. Ask the owner.");
    unmount();

    meNow = { id: "e1", is_owner: true };
    renderPanel();
    await u.click(await screen.findByRole("button", { name: "Show breakdown for Ann" }));
    expect(await screen.findByRole("button", { name: "Add bonus or penalty" })).toBeEnabled();
  });
});
