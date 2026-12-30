// P3-08 Marketing report: rows per source with campaigns underneath, cost per job, profit greyed
// with the reason for people without "See estimated profit", and adding spend.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
const perms = { expenses: true };
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ ...real.useMe?.(), can: (c: string) => (c === "can_create_expenses" ? perms.expenses : true) }) };
});
import { resetShopTz } from "../../lib/shopTime";
import MarketingReport, { type MarketingData } from "./MarketingReport";

const data = (locked: string | null = null): MarketingData => ({
  profit_locked: locked,
  totals: { jobs: 4, revenue: 390, profit: locked ? null : 260, spend: 105.5, cost_per_job: 26.38 },
  sources: [
    { source: "Google Maps", campaign: null, jobs: 1, revenue: 200, profit: locked ? null : 150, spend: 45.5, cost_per_job: 45.5,
      campaigns: [{ source: "Google Maps", campaign: "Spring", jobs: 1, revenue: 200, profit: locked ? null : 150, spend: 45.5, cost_per_job: 45.5 }] },
    { source: "Yelp", campaign: null, jobs: 2, revenue: 150, profit: locked ? null : 110, spend: 60, cost_per_job: 30, campaigns: [] },
    { source: "Not recorded", campaign: null, jobs: 1, revenue: 40, profit: locked ? null : 0, spend: 0, cost_per_job: null, campaigns: [] },
  ],
});

let posts: any[] = [];
function serve(rep: MarketingData) {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    let json: any = {};
    if (url.includes("/marketing/report")) json = rep;
    else if (url.includes("/marketing/spend")) { if (init?.method === "POST") { posts.push(body); json = { id: "s1", ...body }; } else json = { items: [] }; }
    else if (url.includes("by-key/lead_source")) json = { items: [{ id: "1", value: "Yelp" }, { id: "2", value: "Google Maps" }] };
    else if (url.includes("by-key/campaign")) json = { items: [{ id: "3", value: "Spring" }] };
    return { ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }));
}
beforeEach(() => { perms.expenses = true; serve(data()); });
afterEach(() => vi.unstubAllGlobals());

describe("MarketingReport", () => {
  it("lists each source with jobs, revenue, profit, spend and cost per job, biggest first", async () => {
    render(<MarketingReport locs={[]} />);
    const yelp = (await screen.findByText("Yelp")).closest("tr")!;
    expect(within(yelp).getAllByRole("cell").map((c) => c.textContent)).toEqual(["Yelp", "2", "$150", "$110", "$60", "$30"]);
    const rows = screen.getAllByRole("row").map((r) => r.textContent || "");
    expect(rows.findIndex((t) => t.includes("Google Maps"))).toBeLessThan(rows.findIndex((t) => t.includes("Not recorded")));
  });

  it("covers the shop's month to date, not the browser's", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-31T20:00:00Z") });   // Jan 1, 01:30 in Kolkata
    resetShopTz("Asia/Kolkata");
    try {
      render(<MarketingReport locs={[]} />);
      await screen.findByText("Yelp");
      const url = String(vi.mocked(fetch).mock.calls.find(([u]) => String(u).includes("/marketing/report"))![0]);
      expect(url).toContain("date_from=2027-01-01");
      expect(url).toContain("date_to=2027-01-01");
    } finally { resetShopTz(); vi.useRealTimers(); }
  });

  it("opens a source to show its campaigns", async () => {
    render(<MarketingReport locs={[]} />);
    const toggle = await screen.findByRole("button", { name: /Google Maps/ });
    expect(screen.queryByText("Spring")).toBeNull();
    await userEvent.click(toggle);
    expect(screen.getByText("Spring")).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("leaves the Profit column out for people without See estimated profit (like Orderry)", async () => {
    serve(data("Needs the See estimated profit right"));
    render(<MarketingReport locs={[]} />);
    const yelp = (await screen.findByText("Yelp")).closest("tr")!;
    expect(screen.queryByRole("columnheader", { name: "Profit" })).toBeNull();
    expect(within(yelp).getAllByRole("cell")).toHaveLength(5);
    expect(screen.queryByText(/See estimated profit/)).toBeNull();
    expect(screen.queryByText("$110")).toBeNull();
  });

  it("shows the Profit column for people who may see it", async () => {
    render(<MarketingReport locs={[]} />);
    const yelp = (await screen.findByText("Yelp")).closest("tr")!;
    expect(screen.getByRole("columnheader", { name: "Profit" })).toBeInTheDocument();
    expect(within(yelp).getAllByRole("cell")).toHaveLength(6);
  });

  it("leaves Add spend out without Record expenses", async () => {
    perms.expenses = false;
    render(<MarketingReport locs={[]} />);
    await screen.findByText("Yelp");
    expect(screen.queryByRole("button", { name: "Add spend" })).toBeNull();
    expect(screen.queryByText(/Record expenses/)).toBeNull();
  });

  it("adds spend for a month, source and campaign", async () => {
    render(<MarketingReport locs={[]} />);
    await userEvent.click(await screen.findByRole("button", { name: "Add spend" }));
    const dlg = screen.getByRole("dialog", { name: "Marketing spend" });
    await waitFor(() => expect(within(dlg).getAllByRole("option", { name: "Yelp" }).length).toBeGreaterThan(0));
    const selects = within(dlg).getAllByRole("combobox");
    await userEvent.selectOptions(selects[0], "Yelp");
    await userEvent.type(within(dlg).getByLabelText("Amount"), "60");
    await userEvent.click(within(dlg).getByRole("button", { name: "Add spend" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ source: "Yelp", amount: 60, campaign: null });
    expect(posts[0].month).toMatch(/^\d{4}-\d{2}$/);
  });
});
