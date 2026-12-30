// Money typed with a decimal comma ("12,50") is 12.50, never 1250: the recommendation price and the
// estimate deposit read what was typed with lib/moneyInput (they used to strip the comma).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "me" }, can: () => true }), Gate: ({ children }: any) => <>{children}</> }));

import RecommendationsPanel from "./RecommendationsPanel";
import EstimateTerms from "./EstimateTerms";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: { m: string; url: string; body?: any }[] = [];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const m = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ m, url, body });
    if (m === "PATCH" && url.includes("/deposit")) return reply({ deposit_amount: body.amount });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("recommendation price", () => {
  it("'12,50' is saved as 12.5", async () => {
    const u = userEvent.setup();
    render(<RecommendationsPanel orderId="o1" items={[]} onFlash={() => {}} />);
    await u.click(await screen.findByRole("button", { name: "Add" }));
    await u.type(screen.getByLabelText("Recommendation"), "New battery");
    await u.type(screen.getByLabelText("Price"), "12,50");
    await u.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls.find((c) => c.m === "POST")?.body).toMatchObject({ unit_price: 12.5 }));
  });

  it("an amount it can't read is refused, not saved as something else", async () => {
    const u = userEvent.setup();
    render(<RecommendationsPanel orderId="o1" items={[]} onFlash={() => {}} />);
    await u.click(await screen.findByRole("button", { name: "Add" }));
    await u.type(screen.getByLabelText("Recommendation"), "New battery");
    await u.type(screen.getByLabelText("Price"), "1.2.3");
    expect(screen.getByLabelText("Price")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText("Type the price like 12.50")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled();
  });
});

describe("estimate deposit", () => {
  it("'12,50' is saved as 12.5", async () => {
    const u = userEvent.setup();
    render(<EstimateTerms orderId="o1" d={{ deposit_amount: 0 }} onChanged={() => {}} onFlash={() => {}} />);
    await u.type(screen.getByLabelText("Deposit at approval"), "12,50{Enter}");
    await waitFor(() => expect(calls.find((c) => c.m === "PATCH")).toMatchObject({ url: expect.stringContaining("/orders/o1/deposit"), body: { amount: 12.5 } }));
  });

  it("an unreadable deposit warns and saves nothing", async () => {
    const u = userEvent.setup();
    const flash = vi.fn();
    render(<EstimateTerms orderId="o1" d={{ deposit_amount: 0 }} onChanged={() => {}} onFlash={flash} />);
    await u.type(screen.getByLabelText("Deposit at approval"), "1.2.3{Enter}");
    expect(flash).toHaveBeenCalledWith(expect.stringMatching(/amount/), "warn");
    expect(calls.some((c) => c.m === "PATCH")).toBe(false);
  });
});
