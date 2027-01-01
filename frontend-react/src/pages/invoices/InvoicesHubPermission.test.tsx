// QA 12-13 P1: a technician without "Create invoices" saw a live New invoice button that ended in
// a refusal. Now it's left out (like Orderry), the same in the empty state.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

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
  it("leaves New invoice out, with no permission note", async () => {
    render(<MemoryRouter><InvoicesHub /></MemoryRouter>);
    await screen.findByText("No invoices yet");
    expect(screen.queryByRole("button", { name: /^new invoice$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /create your first invoice/i })).toBeNull();
    expect(screen.queryByText(/Create invoices/)).toBeNull();
  });
});
