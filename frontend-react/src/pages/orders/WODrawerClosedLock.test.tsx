// A closed job, for a role without "Edit the closed ticket": the status menu is greyed with the
// reason up front, instead of refusing after the click.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const allowed = vi.hoisted(() => ({ edit: false }));
vi.mock("../../context/Me", () => ({
  useMe: () => ({ me: { id: "e1", name: "Ben", currency: "$" }, can: (c?: string) => c !== "can_edit_closed_ticket" || allowed.edit, fmt: (n: number) => `$${n}` }),
  hasFeature: () => true,
}));

import WODrawer from "./WODrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const statuses = [
  { id: "s1", key: "ready", name: "Ready", status_group: "ready", sort_order: 1 },
  { id: "s2", key: "done", name: "Delivered", status_group: "closed", sort_order: 2, is_terminal: true },
];
const order: any = { id: "o1", order_number: "WO-00012", status: "done", client: { name: "Dana" }, lines: [], total: 40 };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/statuses")) return reply({ items: statuses });
    if (url.endsWith("/orders/o1")) return reply(order);
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("WODrawer status menu on a closed job", () => {
  it("is greyed with the reason for a role without Edit the closed ticket", async () => {
    allowed.edit = false;
    render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
    const pill = await screen.findByRole("button", { name: /^Delivered/ });
    await vi.waitFor(() => expect(pill).toBeDisabled());
    expect(pill).toHaveAttribute("title", "You can't change a closed job");
  });

  it("stays open for a role with the right", async () => {
    allowed.edit = true;
    render(<MemoryRouter><WODrawer order={order} onClose={() => {}} /></MemoryRouter>);
    const pill = await screen.findByRole("button", { name: /^Delivered/ });
    expect(pill).toBeEnabled();
  });
});
