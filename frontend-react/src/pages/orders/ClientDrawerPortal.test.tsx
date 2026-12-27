// QA 12-13 W2: the customer portal link existed on the server, but there was no way to copy it.
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
vi.mock("./CreateOrderDrawer", () => ({ default: () => null }));
vi.mock("../memberships/shared", () => ({ MembershipsCard: () => null }));
vi.mock("../memberships/MembershipsView", () => ({ MembershipDrawer: () => null }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: null }) }));

import ClientDrawer from "./ClientDrawer";

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
const STORED = { id: "c1", name: "Ana Diaz", phone: "+1 647 555 0101", balance: 0, order_count: 0, client_info_hidden: false };
let posts: string[] = [];
const writeText = vi.fn(async (_t: string) => {});
beforeEach(() => {
  posts = []; writeText.mockClear();
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") { posts.push(url); return reply({ portal_url: "/portal/tok123", token: "tok123", expires_in_days: 30 }); }
    if (/\/clients\/c1$/.test(url)) return reply(STORED);
    if (url.includes("/forms/layout")) return reply({ detail: "Not found" }, 404);
    return reply({ items: [] });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); denied = []; });

const open = () => render(<MemoryRouter><ClientDrawer clientId="c1" onClose={() => {}} /></MemoryRouter>);

describe("ClientDrawer portal link", () => {
  it("copies the customer's portal link", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Copy portal link" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/portal/tok123`));
    expect(posts).toEqual(["/api/clients/c1/portal-link"]);
    expect(await screen.findByText(/portal link copied/i)).toBeInTheDocument();
  });

  it("is hidden without the client-info permission", async () => {
    denied = ["can_view_client_info"];
    open();
    await screen.findByRole("button", { name: "Save" });
    expect(screen.queryByRole("button", { name: "Copy portal link" })).toBeNull();
    expect(screen.queryByText(/View the contact info/)).toBeNull();
  });
});
