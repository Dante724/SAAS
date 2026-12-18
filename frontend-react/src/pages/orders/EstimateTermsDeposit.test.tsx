// QA 18 Dec 2026 (M5): the deposit asked at approval needs "Take payments", as on the server.
// Without it the field is greyed and says why, instead of failing when it loses focus.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const allowed = { set: new Set<string>() };
vi.mock("../../context/Me", async (orig) => ({
  ...(await orig<typeof import("../../context/Me")>()),
  useMe: () => ({ me: { id: "e1" }, loading: false, can: (c?: string) => !c || allowed.set.has(c), fmt: (n: number) => `${n}`, refresh: async () => {} }),
}));

import EstimateTerms from "./EstimateTerms";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => { vi.stubGlobal("fetch", vi.fn(async () => reply({ items: [] }))); });
afterEach(() => vi.unstubAllGlobals());

describe("EstimateTerms deposit at approval", () => {
  it("is greyed with the reason for a role that can't take payments", async () => {
    allowed.set = new Set();
    render(<EstimateTerms orderId="o1" d={{ total: 100 }} onChanged={vi.fn()} onFlash={vi.fn()} />);
    expect(screen.getByLabelText("Deposit at approval")).toBeDisabled();
    expect(screen.getByLabelText("Deposit at approval")).toHaveAccessibleDescription(/Needs the “Take payments at the till and on jobs \(cash, card, pay link\)” permission/);
  });
  it("works for someone who takes payments", () => {
    allowed.set = new Set(["can_take_payments"]);
    render(<EstimateTerms orderId="o1" d={{ total: 100 }} onChanged={vi.fn()} onFlash={vi.fn()} />);
    expect(screen.getByLabelText("Deposit at approval")).toBeEnabled();
  });
});
