// QA 2026-12-13 W5: an expense could only be recorded from Cash. Finance › Expenses now has its own
// "New expense", sent once (with an Idempotency-Key) to the same endpoint as the Go receipt sheet.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

let denied: string[] = [];
vi.mock("../../context/Me", async (orig) => {
  const real = await orig<any>();
  return { ...real, useMe: () => ({ ...real.useMe(), can: (c?: string) => !denied.includes(c || "") }) };
});

import ExpensesPanel from "./ExpensesPanel";

let calls: { method: string; url: string; key?: string; body?: any }[] = [];
let rows: Record<string, unknown>[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  calls = []; denied = []; rows = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || "GET";
    calls.push({ method, url, key: (init?.headers as Record<string, string> | undefined)?.["Idempotency-Key"],
                 body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "POST") { rows = [{ id: "e1", description: "Glue", amount: 12.5, category: "Supplies", attachment_count: 0 }]; return reply({ ok: true, id: "e1" }); }
    if (url.startsWith("/api/finance/expenses")) return reply({ items: rows });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const posts = () => calls.filter((c) => c.method === "POST");

describe("ExpensesPanel new expense", () => {
  it("records an expense from Finance and shows it in the list", async () => {
    const u = userEvent.setup();
    render(<ExpensesPanel />);
    await u.click(await screen.findByRole("button", { name: "New expense" }));
    await u.type(screen.getByLabelText("What for"), "Glue");
    await u.type(screen.getByLabelText("Amount"), "12.5");
    await u.type(screen.getByLabelText("Category"), "Supplies");
    await u.dblClick(screen.getByRole("button", { name: "Save expense" }));
    await vi.waitFor(() => expect(posts()).toHaveLength(1));                  // a double-click sends it once
    expect(posts()[0].url).toBe("/api/finance/expenses");
    expect(posts()[0].body).toMatchObject({ description: "Glue", amount: 12.5, category: "Supplies" });
    expect(posts()[0].key).toBeTruthy();
    expect(await screen.findByText("Glue")).toBeTruthy();
  });

  it("Save stays greyed until there's an amount and what it was for", async () => {
    const u = userEvent.setup();
    render(<ExpensesPanel />);
    await u.click(await screen.findByRole("button", { name: "New expense" }));
    const save = screen.getByRole("button", { name: "Save expense" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await u.type(screen.getByLabelText("What for"), "Glue");
    expect(save.disabled).toBe(true);
    await u.type(screen.getByLabelText("Amount"), "3");
    expect(save.disabled).toBe(false);
  });

  it("New expense is left out when the role can't record expenses (like Orderry)", async () => {
    denied = ["can_create_expenses"];
    render(<ExpensesPanel />);
    await screen.findByRole("button", { name: /All expenses/ });
    expect(screen.queryByRole("button", { name: "New expense" })).toBeNull();
    expect(screen.queryByText(/Record expenses/)).toBeNull();
  });
});
