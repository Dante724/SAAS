// QA low #4: a refunded sale still read "Paid ₹200" in Recent sales. It now says it was refunded,
// fully or partly, and how much went back.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../lib/cardReaders", () => ({ useCardReaders: () => false }));
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), me: { ...(real.useMe().me || {}), currency_code: "INR" }, can: () => true }) };
});

import SalesPOS from "./SalesPOS";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const sale = (id: string, n: string, refunded: number) => ({ id, sale_number: n, total: 200, due: 0, paid: true, refunded, created_at: null, voided_at: null });

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = new URL(url, "http://x");
    if (u.pathname === "/api/sales") return reply({ items: [sale("s1", "S-1", 200), sale("s2", "S-2", 50), sale("s3", "S-3", 0)] });
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("Recent sales", () => {
  it("marks a refunded sale, fully or partly, with the amount", async () => {
    render(<SalesPOS />);
    fireEvent.click(screen.getByRole("button", { name: "Recent sales" }));
    const full = (await screen.findByText("S-1")).parentElement!;
    expect(full).toHaveTextContent(/Refunded \D?200/);
    expect(full).not.toHaveTextContent(/Paid/);
    expect(screen.getByText("S-2").parentElement!).toHaveTextContent(/Partly refunded · \D?50/);
    expect(screen.getByText("S-3").parentElement!).toHaveTextContent(/Paid/);
    expect(screen.getByText("S-3").parentElement!).not.toHaveTextContent(/refunded/i);
  });
});
