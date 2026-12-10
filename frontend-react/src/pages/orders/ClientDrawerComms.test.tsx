// F14: the customer's Communication tab needs "See customer chats". Without it the tab is greyed
// with the reason (owner rule: grey, don't hide) and its messages are never requested.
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
  it("is greyed with the reason when the role can't see customer chats", async () => {
    perms.deny = new Set(["can_view_chats"]);
    drawer();
    const tab = await screen.findByRole("tab", { name: "Communications" });
    expect(tab).toBeDisabled();
    expect(tab).toHaveAttribute("title", expect.stringContaining("See customer chats"));
    expect(urls.some((u) => u.includes("/communication"))).toBe(false);
  });

  it("shows the reason as visible text under the tabs, not only a hover tooltip", async () => {
    perms.deny = new Set(["can_view_chats"]);
    drawer();
    const note = await screen.findByTestId("comms-denied");
    expect(note).toHaveTextContent("Communications needs the “See customer chats” permission. Ask the owner to add it to your role.");
  });

  it("is available with the right", async () => {
    drawer();
    const tab = await screen.findByRole("tab", { name: "Communications" });
    expect(tab).not.toBeDisabled();
    expect(tab).not.toHaveAttribute("title");
    expect(screen.queryByTestId("comms-denied")).toBeNull();
  });
});
