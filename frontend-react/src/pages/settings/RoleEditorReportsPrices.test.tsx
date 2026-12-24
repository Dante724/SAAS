// rp01 (Orderry: a tick per report, and "Access to prices"): the role editor's Reports and Prices
// rows under "What they see". All = null (every role today); Only some = the ticked ones.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import { RoleEditor } from "./TeamSettings";

let bodies: any[] = [];
let priceTypes: any[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  bodies = [];
  priceTypes = [{ id: "pt1", name: "Retail" }, { id: "pt2", name: "Wholesale" }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT" || init?.method === "POST") { bodies.push(JSON.parse(String(init.body))); return reply({}); }
    if (url.startsWith("/api/reports/catalog")) return reply({ tabs: [
      { name: "Work Orders", reports: [{ key: "wo_created", title: "Work orders created" }, { key: "wo_closed", title: "Work orders closed" }] },
      { name: "Finance", reports: [{ key: "payroll", title: "Payroll summary" }] }] });
    if (url.startsWith("/api/pricing/types")) return reply({ items: priceTypes });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const catalog = { reports: [{ code: "can_view_reports", label: "View reports" }] };
const base = { id: "r1", name: "Desk", perms_explicit: true, report_keys: null, price_type_ids: null };

describe("Role editor reports and prices", () => {
  it("saves all reports and all price levels as null by default", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true } }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    expect(await screen.findByRole("button", { name: "All reports" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "All price levels" })).toHaveAttribute("aria-pressed", "true");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: null, price_type_ids: null }));
  });

  it("limits to some reports grouped by tab and saves the ticked ones", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true } }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    await screen.findByRole("button", { name: "All reports" });
    await u.click(within(screen.getByRole("group", { name: "Reports" })).getByRole("button", { name: "Only some" }));
    const group = within(screen.getByRole("group", { name: "Reports" }));
    expect(group.getByText("Work orders")).toBeInTheDocument();
    expect(group.getByText("Finance")).toBeInTheDocument();
    // none ticked: saving asks for one
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Pick at least one report, or allow all reports")).toBeInTheDocument();
    await u.click(screen.getByRole("checkbox", { name: "Work orders created" }));
    await u.click(screen.getByRole("checkbox", { name: "Payroll summary" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: ["wo_created", "payroll"], price_type_ids: null }));
  });

  it("hides the reports row when the role can't view reports", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {} }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    expect(await screen.findByRole("button", { name: "All price levels" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All reports" })).not.toBeInTheDocument();
  });

  it("limits to some price levels and saves them", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {}, price_type_ids: ["pt2"] }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    expect(await screen.findByRole("checkbox", { name: "Wholesale" })).toBeChecked();
    await u.click(screen.getByRole("checkbox", { name: "Retail" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ price_type_ids: ["pt2", "pt1"] }));
  });

  it("says so when the shop has no price levels", async () => {
    priceTypes = [];
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {} }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    expect(await screen.findByText(/No price levels yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All price levels" })).not.toBeInTheDocument();
  });
});
