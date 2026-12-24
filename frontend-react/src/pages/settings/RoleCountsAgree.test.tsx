// 24 Dec 2026: the seeded technician's card said "Can do 65", its editor 62, the server allowed 58.
// The card and the editor now both read `effective` (what the server's role_allows grants), and
// the editor still follows live while switches change.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} /> }));
vi.mock("../../context/Me", async (orig) => ({ ...(await orig<any>()), useMe: () => ({ me: null, can: () => true }) }));

import { RoleEditor, TeamPage } from "./TeamSettings";

let bodies: any[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  bodies = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PUT" || init?.method === "POST") { bodies.push(JSON.parse(String(init.body))); return reply({}); }
    return reply({ items: [], choices: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const catalog = {
  Settings: [{ code: "can_manage_settings", label: "Manage company settings" }, { code: "can_manage_campaigns", label: "Run marketing campaigns" }],
  Work: [{ code: "can_override_reservation", label: "Override reservations" }, { code: "can_create_tickets", label: "Create work orders" }],
};
const follows = { all: { can_manage_campaigns: ["can_manage_settings"] }, any: {} };
// A legacy (deny-wins) role: settings off, campaigns unset (follows settings), the opt-in
// reservation override unset (off on the server), work orders unset (on).
const legacy = {
  id: "r1", name: "technician", perms_explicit: false, permissions: { can_manage_settings: false },
  effective: { can_manage_settings: false, can_manage_campaigns: false, can_override_reservation: false, can_create_tickets: true },
};
const noop = () => {};

describe("role card and role editor agree with the server", () => {
  it("shows the same count on the card and in the editor", async () => {
    const u = userEvent.setup();
    render(<TeamPage team={[]} roles={[legacy]} invites={[]} rules={[]} catalog={catalog} payLabel={() => ({ event: "", amount: "" })}
      onEditPerson={noop} onNewPerson={noop} onInvite={noop} onEditRole={noop} onNewRole={noop} onEditRule={noop} onNewRule={noop}
      onChanged={noop} onFlash={noop} />);
    await u.click(screen.getByRole("button", { name: /^Roles/ }));
    expect(screen.getByText("Can do 1 of 4 things")).toBeInTheDocument();
  });

  it("starts the editor from what the server grants, follows live, and saves it unchanged", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={legacy} catalog={catalog} follows={follows} statuses={[]} onClose={noop} onSaved={noop} />);
    expect(screen.getByText("Can do 1 of 4 things")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(bodies[0].permissions).toEqual(legacy.effective));
  });

  it("updates live: switching on settings turns on what follows it", async () => {
    const u = userEvent.setup();
    render(<RoleEditor role={legacy} catalog={catalog} follows={follows} statuses={[]} onClose={noop} onSaved={noop} />);
    await u.click(screen.getByRole("button", { name: /settings/i, expanded: false }));
    await u.click(screen.getByRole("switch", { name: "Manage company settings" }));
    expect(screen.getByRole("switch", { name: "Run marketing campaigns" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Can do 3 of 4 things")).toBeInTheDocument();
  });
});
