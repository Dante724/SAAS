// QA 12-13 P1: a technician without "Create invoices" saw a live New invoice button that ended in
// a refusal. It's greyed, with the reason, the same in the empty state.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../components/BulkPrintDialog", () => ({ default: () => null }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => c !== "can_create_invoices", me: null, loading: false }) }));

import InvoicesHub from "./InvoicesHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.startsWith("/api/finance/invoices") ? reply({ items: [], total: 0 }) : reply({})));
});
afterEach(() => vi.unstubAllGlobals());

describe("InvoicesHub without Create invoices", () => {
  it("greys New invoice and says which permission it needs", async () => {
    render(<InvoicesHub />);
    const btn = await screen.findByRole("button", { name: /^new invoice$/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("title", expect.stringContaining("“Create invoices”"));
    const first = await screen.findByRole("button", { name: /create your first invoice/i });
    expect(first).toBeDisabled();
  });
});
