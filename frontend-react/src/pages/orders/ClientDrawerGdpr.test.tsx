// QA low #10: the Privacy card read the consent records before checking the role, so a role
// without "Manage settings" got a 403 nobody saw. It now asks only when the role allows it.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: { id: "e1", permissions: {} } }) }));

import ClientDrawer from "./ClientDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const STORED = { id: "c1", name: "Ana Diaz", phone: "+91 98765 43210", balance: 0, order_count: 0, client_info_hidden: false };
let urls: string[] = [];
beforeEach(() => {
  urls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    if (/\/clients\/c1$/.test(url)) return reply(STORED);
    if (url.includes("/forms/layout")) return reply({ detail: "Not found" }, 404);
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied = []; });

const open = () => render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);

describe("ClientDrawer privacy card", () => {
  it("doesn't read consent records without Manage settings", async () => {
    denied = ["can_manage_settings"];
    open();
    await screen.findAllByText("Ana Diaz");
    await new Promise((r) => setTimeout(r, 20));
    expect(urls.filter((u) => u.includes("/consent"))).toEqual([]);
  });

  it("reads them with the right", async () => {
    open();
    await screen.findAllByText("Ana Diaz");
    await new Promise((r) => setTimeout(r, 20));
    expect(urls.filter((u) => u.includes("/consent")).length).toBe(1);
  });
});
