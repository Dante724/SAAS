// Re-check 24 Dec 2026: a role without "Create work orders" saw New appointment, status, move and
// convert buttons the server refuses. It now sees the bookings only.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  const me = { is_owner: false, permissions: { can_create_tickets: false, can_create_estimates: false } };
  return { ...real, useMe: () => ({ me, loading: false, can: (c?: string) => real.canPerm(me, c), fmt: String, refresh: async () => {} }) };
});
import AppointmentsHub from "./AppointmentsHub";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const appt = { id: "a1", client_name: "Dana Fix", service_name: "Screen repair", scheduled_for: "2030-01-02T10:00:00", duration_min: 60, status: "booked" };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/staff/locations")) return reply({ items: [{ id: "L1", name: "Main St" }] });
    if (url.includes("/appointments")) return reply({ items: [appt] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("Appointments without Create work orders", () => {
  it("shows bookings but no actions", async () => {
    render(<AppointmentsHub />);
    await userEvent.click(await screen.findByText(/Screen repair/));
    await waitFor(() => expect(screen.getAllByText(/Dana Fix/).length).toBeGreaterThan(0));
    for (const name of [/New appointment/, /Create work order/, /Create estimate/, /^Move$/, /^Done$/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });
});
