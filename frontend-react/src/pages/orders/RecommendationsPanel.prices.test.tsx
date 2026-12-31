// A recommendation's price is for the roles that see item prices; the others still add, send and remove.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

let denied: string[] = [];
let asked: string[] = [];
let answer = true;
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<object>()), useMe: () => ({ me: {}, can: (c: string) => !denied.includes(c) }) }));
vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
vi.mock("../../lib/dialog", () => ({ confirmDialog: async (m: string) => { asked.push(m); return answer; }, promptDialog: async () => "900" }));

import RecommendationsPanel from "./RecommendationsPanel";

let recs: any[] = [];
let calls: { m: string; url: string; body?: any }[] = [];
beforeEach(() => {
  denied = []; asked = []; answer = true; calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ m: init?.method || "GET", url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const body = url.endsWith("/recommendations") ? { items: recs } : {};
    return { ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
});
afterEach(() => vi.unstubAllGlobals());
const show = () => render(<RecommendationsPanel orderId="o1" items={[]} onFlash={() => {}} />);
const sent = (m: string) => calls.filter((c) => c.m === m);

describe("recommendations without the right to see prices", () => {
  it("shows no amount and no price box, and a save sends no price", async () => {
    denied = ["can_view_item_prices"];
    recs = [{ id: "r1", title: "New battery", status: "draft", qty: 2, priced: true }];
    show();
    await screen.findByText("New battery");
    expect(document.body.textContent).not.toMatch(/₹|0\.00|No price yet/);
    expect(screen.getByText("Qty 2")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.queryByLabelText("Price")).toBeNull();
    expect(screen.queryByText(/Customer sees/)).toBeNull();
    await userEvent.type(screen.getByLabelText("Recommendation"), "New fan");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(sent("POST")).toHaveLength(1));
    expect(sent("POST")[0].body).not.toHaveProperty("unit_price");
  });

  it("says when one has no price, and asks before the customer gets it", async () => {
    denied = ["can_view_item_prices"]; answer = false;
    recs = [{ id: "r1", title: "New fan", status: "draft", qty: 1, priced: false }];
    show();
    expect(await screen.findByText("No price yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add a price/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(asked[0]).toMatch(/"New fan" has no price yet/));
    expect(sent("POST")).toHaveLength(0);
  });
});

describe("recommendations with prices", () => {
  it("shows the amount, sends without asking, and prices one that has none", async () => {
    recs = [{ id: "r1", title: "New battery", status: "draft", qty: 1, unit_price: 3500, line_total: 3500, priced: true }];
    const { unmount } = show();
    expect(await screen.findByText(/3,500/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(sent("POST")).toHaveLength(1));
    expect(asked).toHaveLength(0);
    unmount();
    recs = [{ id: "r2", title: "New fan", status: "draft", qty: 1, unit_price: 0, line_total: 0, priced: false }];
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Add a price for New fan" }));
    await waitFor(() => expect(sent("PATCH")[0]?.body).toEqual({ unit_price: 900 }));
  });
});
