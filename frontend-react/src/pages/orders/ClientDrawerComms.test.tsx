// F14: the customer's Communication tab needs "See customer chats". Without it the tab is left out
// (owner rule 22 Dec 2026: hide what a role can't do, like Orderry) and its messages are never requested.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const perms = { deny: new Set<string>() };
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !perms.deny.has(c), me: null, loading: false, fmt: (n: any) => `${n ?? 0}` }) }));

// The General tab's memberships card isn't what this test is about.
vi.mock("../memberships/shared", async (orig) => ({ ...(await orig<any>()), MembershipsCard: () => null }));

import ClientDrawer from "./ClientDrawer";

let urls: string[] = [];
const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers({ "content-type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => {
  urls = []; perms.deny = new Set();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(String(url));
    if (String(url).endsWith("/clients/c1")) return reply({ id: "c1", name: "Ada", devices: [] });
    return reply({ items: [] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const drawer = () => render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);

describe("Client drawer › Communications tab", () => {
  it("is left out when the role can't see customer chats, with no note", async () => {
    perms.deny = new Set(["can_view_chats"]);
    drawer();
    await screen.findByRole("tab", { name: "Loyalty" });
    expect(screen.queryByRole("tab", { name: "Communications" })).toBeNull();
    expect(screen.queryByText(/See customer chats/)).toBeNull();
    expect(urls.some((u) => u.includes("/communication"))).toBe(false);
  });

  it("is available with the right", async () => {
    drawer();
    const tab = await screen.findByRole("tab", { name: "Communications" });
    expect(tab).not.toBeDisabled();
    expect(tab).not.toHaveAttribute("title");
  });
});

// Owner rule 22 Dec 2026: without "Delete and merge contacts" the drawer's Delete is left out.
describe("Client drawer › Delete", () => {
  it("is hidden without the permission, with no note", async () => {
    perms.deny = new Set(["can_delete_clients"]);
    drawer();
    await screen.findByRole("button", { name: "Save" });
    expect(screen.queryByRole("button", { name: /Delete customer/ })).toBeNull();
    expect(screen.queryByText(/Delete and merge contacts/)).toBeNull();
  });

  it("is usable with the permission", async () => {
    drawer();
    expect(await screen.findByRole("button", { name: /Delete customer/ })).not.toBeDisabled();
  });
});
