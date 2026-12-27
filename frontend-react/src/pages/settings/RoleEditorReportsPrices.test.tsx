// rp01 (Orderry: a tick per report, and "Access to prices"): the role editor's Reports and Price
// levels rows under "What they see". All = null (every role today); Only some = the ticked ones.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
let meState: any = null;
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ me: meState, can: () => true }) }));

import { RoleEditor } from "./TeamSettings";

let bodies: any[] = [];
let priceTypes: any = [];
let catalogFails = false;
let pricesFail = false;
const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const CHOICES = [
  { name: "Work orders", reports: [{ key: "wo_created", title: "Work orders created" }, { key: "wo_closed", title: "Work orders closed" }] },
  { name: "Finance", reports: [{ key: "payroll", title: "Payroll summary" }] },
  { name: "More on Reports", reports: [{ key: "insights", title: "Insights" }] },
];

beforeEach(() => {
  bodies = []; meState = null; catalogFails = false; pricesFail = false;
  priceTypes = [{ id: "pt1", name: "Retail" }, { id: "pt2", name: "Wholesale" }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT" || init?.method === "POST") { bodies.push(JSON.parse(String(init.body))); return reply({}); }
    if (url.startsWith("/api/reports/catalog")) {
      if (catalogFails) return reply({ detail: "boom" }, 500);
      const mine: string[] | null = meState?.report_keys ?? null;
      const choices = mine ? CHOICES.map((g) => ({ ...g, reports: g.reports.filter((r) => mine.includes(r.key)) })).filter((g) => g.reports.length) : CHOICES;
      return reply({ tabs: [], pages: [], choices });
    }
    if (url.startsWith("/api/pricing/types")) {
      if (pricesFail) return reply({ detail: "boom" }, 500);
      if (priceTypes === "never") return new Promise<Response>(() => {});
      const mine: string[] | null = meState?.price_type_ids ?? null;
      return reply({ items: mine ? priceTypes.filter((p: any) => mine.includes(p.id)) : priceTypes });
    }
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const catalog = { reports: [{ code: "can_view_reports", label: "View reports" }] };
const base = { id: "r1", name: "Desk", perms_explicit: true, report_keys: null, price_type_ids: null };
const open = async (u: ReturnType<typeof userEvent.setup>) => u.click(screen.getByRole("button", { name: "What they see" }));

describe("Role editor reports and price levels", () => {
  it("saves all reports and all price levels as null by default", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true } }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(await screen.findByRole("button", { name: "All reports" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByRole("button", { name: "All price levels" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/Some reports also need their own right, like Payroll\./)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: null, price_type_ids: null }));
  });

  it("limits to some reports with chips grouped by tab and saves the picked ones", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true } }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    await screen.findByRole("button", { name: "All reports" });
    await u.click(within(screen.getByRole("group", { name: "Reports" })).getByRole("button", { name: "Only some" }));
    expect(screen.getByText("Tick the reports they can open.")).toBeInTheDocument();
    const wo = within(screen.getByRole("group", { name: "Work orders" }));
    expect(screen.getByRole("group", { name: "Finance" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "More on Reports" })).toBeInTheDocument();
    // none picked: saving asks for one
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Pick at least one report, or allow all reports")).toBeInTheDocument();
    await u.click(wo.getByRole("button", { name: "All" }));
    expect(wo.getByRole("button", { name: "Work orders created" })).toHaveAttribute("aria-pressed", "true");
    expect(wo.getByRole("button", { name: "Work orders closed" })).toHaveAttribute("aria-pressed", "true");
    await u.click(wo.getByRole("button", { name: "Work orders closed" }));
    await u.click(screen.getByRole("button", { name: "Payroll summary" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: ["wo_created", "payroll"], price_type_ids: null }));
  });

  it("per-group None clears that group only", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true }, report_keys: ["wo_created", "wo_closed", "payroll"] }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    const wo = within(await screen.findByRole("group", { name: "Work orders" }));
    await u.click(wo.getByRole("button", { name: "None" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: ["payroll"] }));
  });

  it("hides the reports row when the role can't view reports and saves the saved value unchanged", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {}, report_keys: [] }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(await screen.findByRole("button", { name: "All price levels" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All reports" })).not.toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: [] }));
    expect(screen.queryByText("Pick at least one report, or allow all reports")).not.toBeInTheDocument();
  });

  it("limits to some price levels and saves only levels that still exist", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {}, price_type_ids: ["pt2", "gone"] }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(screen.getByText("Price levels")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Wholesale" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Tick the price levels they can use.")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Price levels" })).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Retail" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ price_type_ids: ["pt2", "pt1"] }));
  });

  it("says so when the shop has no price levels", async () => {
    priceTypes = [];
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {} }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(await screen.findByText("No price levels yet. Add them in Settings › Pricing.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All price levels" })).not.toBeInTheDocument();
  });

  it("shows loading and error states", async () => {
    priceTypes = "never";
    const u = userEvent.setup();
    const { unmount } = render(<RoleEditor role={{ ...base, permissions: {} }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(screen.getByText("Loading price levels…")).toBeInTheDocument();
    unmount();
    catalogFails = true; pricesFail = true; priceTypes = [];
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true }, report_keys: ["wo_created"] }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(await screen.findByText("Couldn't load the reports. Close and open the role again.")).toBeInTheDocument();
    expect(await screen.findByText("Couldn't load the price levels. Close and open the role again.")).toBeInTheDocument();
  });

  it("a limited editor only gets their own reports and price levels, and keeps the rest", async () => {
    meState = { report_keys: ["wo_created", "insights"], price_type_ids: ["pt1"] };
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_view_reports: true }, report_keys: ["wo_created", "payroll", "wo_closed"], price_type_ids: null }}
      catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    expect(await screen.findByRole("button", { name: "Work orders created" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("button", { name: "All reports" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All price levels" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Payroll summary" })).not.toBeInTheDocument();
    expect(screen.getByText("Also allowed: 2 reports you can't manage.")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Retail" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Also allowed: all the price levels you can't manage.")).toBeInTheDocument();
    // unticking all of theirs still saves: the hidden ones stay on the role
    await u.click(screen.getByRole("button", { name: "Work orders created" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: [], price_type_ids: ["pt1"] }));
  });

  it("a limited editor's new role starts with their own lists", async () => {
    meState = { report_keys: ["wo_created"], price_type_ids: ["pt1"] };
    const u = userEvent.setup();
    render(<RoleEditor role={null} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.type(screen.getByRole("textbox", { name: "Role name" }), "Front");
    await u.click(screen.getByRole("button", { name: "Create role" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ report_keys: ["wo_created"], price_type_ids: ["pt1"] }));
  });

  it("keeps focus while typing in a row", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: {} }} catalog={catalog} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await open(u);
    await u.click(screen.getByRole("spinbutton", { name: "Days of pay history" }));
    await u.keyboard("30");
    expect(screen.getByRole("spinbutton", { name: "Days of pay history" })).toHaveValue(30);
  });
});

describe("Role editor rights that follow another", () => {
  const cat = { settings: [{ code: "can_manage_settings", label: "Manage company settings" }, { code: "can_manage_campaigns", label: "Run marketing campaigns" }] };
  const follows = { all: { can_manage_campaigns: ["can_manage_settings"] }, any: {} };

  it("shows a right with no value as what it follows, and saves it", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={{ ...base, permissions: { can_manage_settings: true } }} catalog={cat} follows={follows} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: /settings/i, expanded: false }));
    expect(screen.getByRole("switch", { name: "Run marketing campaigns" })).toHaveAttribute("aria-checked", "true");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0].permissions).toMatchObject({ can_manage_settings: true, can_manage_campaigns: true }));
  });
});
