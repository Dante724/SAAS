// Tekly Sense: suggestions explain themselves and the owner's switches save.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AgentDraftsCard, JobSuggestions, MorningBriefCard, SenseSettingsSection, TogetherChips, WatchdogPanel, loadSense } from "./Sense";
import { NO_CONNECTION } from "../../api/client";
import { MeProvider } from "../../context/Me";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const SETTINGS = { enabled: true, features: { job_suggestions: true, deferred: true, ready_time_why: true, margin_check: true,
  morning_brief: true, added_together: true, service_due: true, watchdog: true },
  brief: { recipients: [], hour: 7, email: false, push: false },
  watchdog: { discount_pct: 20, cash_tolerance: 10 },
  agents: { collections: { on: false, auto_send: false, wait_days: 3, channel: "sms" },
    quote_followup: { on: false, auto_send: false, wait_days: 2, channel: "sms" },
    win_back: { on: false, auto_send: false, months: 9, channel: "email" }, daily_cap: 50 },
  learning: { closed_jobs: 12, needed: 20, ready: false } };

let calls: { url: string; method: string; body?: any }[] = [];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    if (url.includes("/sense/settings") && method === "PUT") return reply({ ...SETTINGS, features: { ...SETTINGS.features, ...(body.features || {}) }, brief: { ...SETTINGS.brief, ...(body.brief || {}) },
      agents: Object.fromEntries(Object.entries(SETTINGS.agents).map(([k, v]) => [k, typeof v === "object" ? { ...v, ...((body.agents || {})[k] || {}) } : ((body.agents || {})[k] ?? v)])) });
    if (url.includes("/auth/me")) return reply({ id: "o1", name: "Owner", is_shop_owner: true, permissions: {} });
    if (url.includes("/sense/watchdog/review")) return reply({ ok: true });
    if (url.includes("/sense/watchdog")) return reply({ enabled: true, window_days: 30, scorecard: [], flags: [
      { key: "big_discounts:e2:2026-10-18", kind: "big_discounts", employee_name: "Ana", title: "Unusual number of big discounts — Ana",
        rule: "Discounts of 20% or more in the last 30 days", count: 5, others_median: 0.5, amount: 300,
        evidence: [{ date: "2026-10-18", ref: "WO-1", what: "Screen", pct: 30, amount: 60 }] }] });
    if (url.includes("/sense/agents/drafts/approve")) return reply({ approved: 1 });
    if (url.includes("/sense/agents/drafts")) return reply({ items: [{ id: "d1", agent: "collections", customer: "Maria Lopez",
      channel: "sms", recipient: "555", body: "Hi Maria, a friendly reminder: invoice INV-7 is now due." }] });
    if (url.includes("/staff/employees")) return reply([{ id: "e2", name: "Ana", active: true }]);
    if (url.includes("/sense/brief")) return reply({ enabled: true, yesterday: { jobs_closed: 3, paid: 410 }, today: { due: 2 },
      attention: [{ key: "stuck", title: "1 job in the same status for 5+ days", count: 1, to: "/orders" }] });
    if (url.includes("/sense/settings")) return reply(SETTINGS);
    if (url.includes("/sense/draft")) return reply({ enabled: true, learning: false, items: [
      { description: "Screen replacement", kind: "service", unit_price: 129, why: { used: 12, similar: 12 } }] });
    return reply({});
  }));
  loadSense(true);                      // fresh settings per test: no state carried between tests
});
afterEach(() => vi.unstubAllGlobals());

describe("Teckli Sense", () => {
  it("suggests a line with its usual price, explains why, and adds it on tap", async () => {
    const u = userEvent.setup();
    const onAdd = vi.fn();
    render(<JobSuggestions complaint="cracked screen" onAdd={onAdd} />);
    const chip = await screen.findByRole("button", { name: /^\+ Screen replacement/ }, { timeout: 2000 });
    await u.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByRole("note").textContent).toContain("Used on 12 of your last 12 similar jobs");
    await u.click(chip);
    expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ description: "Screen replacement", price: 129 }));
  });

  it("shows how far the shop is from suggestions and saves a switch straight away", async () => {
    const u = userEvent.setup();
    render(<SenseSettingsSection />);
    expect(await screen.findByText("12 of 20 closed jobs")).toBeTruthy();
    await u.click(screen.getByRole("switch", { name: "Margin check" }));
    const put = calls.find((c) => c.method === "PUT");
    expect(put?.body).toEqual({ features: { margin_check: false } });
    expect(screen.getByRole("switch", { name: "Margin check" }).getAttribute("aria-checked")).toBe("false");
  });

  it("lets the owner choose email and who else gets the brief", async () => {
    const u = userEvent.setup();
    render(<SenseSettingsSection />);
    await u.click(await screen.findByRole("switch", { name: "Email" }));
    expect(calls.filter((c) => c.method === "PUT").pop()?.body).toEqual({ brief: { email: true } });
    await u.click(await screen.findByRole("checkbox", { name: "Ana" }));
    expect(calls.filter((c) => c.method === "PUT").pop()?.body).toEqual({ brief: { recipients: ["e2"] } });
  });

  it("shows the brief on the Today page and opens what needs a look", async () => {
    const u = userEvent.setup();
    const onOpen = vi.fn();
    render(<MorningBriefCard onOpen={onOpen} />);
    expect(await screen.findByText("3 jobs closed")).toBeTruthy();
    expect(screen.getByText("2 jobs due")).toBeTruthy();
    await u.click(screen.getByRole("button", { name: /same status/ }));
    expect(onOpen).toHaveBeenCalledWith("/orders");
  });

  it("shows the owner an unusual pattern with its evidence, and hides it once reviewed", async () => {
    const u = userEvent.setup();
    render(<MeProvider><WatchdogPanel /></MeProvider>);
    expect(await screen.findByText("Unusual number of big discounts — Ana")).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByText(/others usually 0.5/)).toBeTruthy();
    expect(screen.getByText(/WO-1/)).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Mark reviewed" }));
    expect(calls.find((c) => c.url.includes("/watchdog/review"))?.body).toEqual({ key: "big_discounts:e2:2026-10-18" });
    expect(await screen.findByText("Nothing unusual.")).toBeTruthy();
  });

  it("turning an agent on keeps 'ask me before sending' on", async () => {
    const u = userEvent.setup();
    render(<SenseSettingsSection />);
    await u.click(await screen.findByRole("switch", { name: "Collections" }));
    expect(calls.filter((c) => c.method === "PUT").pop()?.body).toEqual({ agents: { collections: { on: true } } });
    expect((await screen.findByRole("switch", { name: "Ask me before sending" })).getAttribute("aria-checked")).toBe("true");
  });

  it("shows drafted messages and sends one on the owner's OK", async () => {
    const u = userEvent.setup();
    render(<MeProvider><AgentDraftsCard /></MeProvider>);   // the card waits for the signed-in role
    expect(await screen.findByText(/invoice INV-7 is now due/)).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Send" }));
    expect(calls.find((c) => c.url.includes("/drafts/approve"))?.body).toEqual({ ids: ["d1"] });
  });

  it("adding a 'Usually added' line sends an Idempotency-Key, the same one when the add is retried (council M13)", async () => {
    const u = userEvent.setup();
    const inner = globalThis.fetch as any;
    const adds: (string | undefined)[] = [];
    let fail = 1;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes("/sense/orders/o1/together")) return reply({ items: [{ description: "Screen protector", kind: "product", unit_price: 9, why: { with: "Screen", together: 8, of: 10 } }] });
      if (url.endsWith("/orders/o1/lines") && init?.method === "POST") {
        adds.push((init.headers as Record<string, string> | undefined)?.["Idempotency-Key"]);
        if (fail > 0) { fail--; throw new TypeError("Failed to fetch"); }
        return reply({ ok: true, line_id: "l1" });
      }
      return inner(url, init);
    }));
    const onFlash = vi.fn();
    render(<MeProvider><TogetherChips orderId="o1" linesKey="l0" onFlash={onFlash} /></MeProvider>);
    await u.click(await screen.findByRole("button", { name: /^\+ Screen protector/ }, { timeout: 2000 }));
    await vi.waitFor(() => expect(onFlash).toHaveBeenCalledWith(NO_CONNECTION));
    await u.click(await screen.findByRole("button", { name: /^\+ Screen protector/ }));   // the chip is back: retry
    await vi.waitFor(() => expect(onFlash).toHaveBeenCalledWith("Line added"));
    expect(adds).toHaveLength(2);
    expect(adds[0]).toBeTruthy();
    expect(adds[1]).toBe(adds[0]);
  });
});
