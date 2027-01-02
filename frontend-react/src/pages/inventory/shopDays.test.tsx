// Dates on screen west of UTC: a day typed for an order is that day, and a moment is the shop's day, not the computer's.
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const was = vi.hoisted(() => { const tz = process.env.TZ; process.env.TZ = "America/Los_Angeles"; return tz; });
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<any>()), useMe: () => ({ can: () => true, me: {}, loading: false, fmt: (n: any) => `${n ?? 0}` }), hasFeature: () => true,
}));
vi.mock("../../components/Shell", () => ({ default: ({ children }: any) => <div>{children}</div>, M: () => null }));
import PODrawer from "./PODrawer";
import History from "./history";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const PO = { id: "po1", po_number: "PO-1", status: "ordered", supplier: "Acme", total: 20, expected_at: "2027-01-18T00:00:00", ordered_at: "2027-01-10T20:00:00Z",
  lines: [{ id: "l1", part_id: "p1", part: "Screen", qty_ordered: 2, qty_received: 0, unit_cost: 10 }] };
beforeEach(() => vi.stubGlobal("fetch", vi.fn(async (u: string) => {
  const url = String(u);
  if (url.includes("/staff/company")) return reply({ timezone: "Asia/Kolkata", country: "IN" });
  if (/\/inventory\/po\/po1$/.test(url)) return reply(PO);
  if (url.includes("/stock-docs/write-offs")) return reply({ items: [{ id: "w", number: "WOF-1", status: "posted", part_name: "Screen", qty: 1, created_at: "2027-01-10T20:00:00Z" }] });
  return reply({ items: [] });
})));
afterEach(() => vi.unstubAllGlobals());
afterAll(() => { if (was === undefined) delete process.env.TZ; else process.env.TZ = was; });

describe("days west of UTC", () => {
  it("an order's expected day is the day that was typed, and its other dates are the shop's days", async () => {
    expect(new Date("2027-01-18T00:00:00Z").getDate()).toBe(17);      // this computer is west of UTC
    render(<MemoryRouter><PODrawer poId="po1" onClose={() => {}} onChanged={() => {}} /></MemoryRouter>);
    expect(await screen.findByText("Jan 18, 2027")).toBeInTheDocument();
    expect(await screen.findByText("Jan 11, 2027")).toBeInTheDocument();   // 1:30 in the morning in the shop
  });
  it("a write-off is listed on the shop's day, and its number opens it", async () => {
    render(<MemoryRouter><History tab="write-offs" refresh={0} bins={false} costs={false} onOpen={() => () => {}} /></MemoryRouter>);
    expect((await screen.findAllByText("Jan 11, 2027")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "WOF-1" })).toHaveClass("text-primary");
  });
});
