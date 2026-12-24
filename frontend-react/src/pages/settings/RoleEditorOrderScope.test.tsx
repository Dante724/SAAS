// Owner 24 Dec 2026: "Only work orders assigned to them" matches Orderry's "My orders" (assigned
// as technician or manager). Plain words: work orders, not jobs.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));

import { RoleEditor } from "./TeamSettings";

let bodies: any[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;

beforeEach(() => {
  bodies = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PUT" || init?.method === "POST") { bodies.push(JSON.parse(String(init.body))); return reply({}); }
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const role = { id: "r1", name: "Bench", permissions: {}, perms_explicit: true, order_scope: "all" };

describe("Role editor work order scope", () => {
  it("names the choices in plain words and saves own scope", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={role} catalog={{}} statuses={[]} onClose={() => {}} onSaved={() => {}} />);
    await u.click(screen.getByRole("button", { name: "What they see" }));
    expect(screen.getByRole("button", { name: "All work orders" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("“Assigned to them” means they're the technician or the manager on it.")).toBeInTheDocument();
    expect(screen.queryByText(/jobs/i)).not.toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Only work orders assigned to them" }));
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0]).toMatchObject({ order_scope: "own" }));
  });
});
