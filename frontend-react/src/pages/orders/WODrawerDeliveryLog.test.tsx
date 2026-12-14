// The job's "Notifications & delivery" list is customer messages: it needs "See customer chats",
// as the server does. Without it the section stays, greyed, with the reason, and isn't requested.
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
let denied: string[] = [];
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: (c?: string) => !c || !denied.includes(c), me: null }), hasFeature: () => true }));

import { ActivityTab } from "./WODrawer";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let calls: string[] = [];
function open() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url.includes("/notifications/log")) return reply({ items: [{ id: "l1", channel: "sms", status: "sent", subject: "Ready for pickup", body: "Your repair is ready", created_at: "2026-12-01T10:00:00Z" }] });
    return reply({ items: [] });
  }));
  render(<MemoryRouter><ActivityTab orderId="o1" onFlash={() => {}} /></MemoryRouter>);
}

afterEach(() => { vi.unstubAllGlobals(); denied = []; });

describe("Job delivery log", () => {
  it("lists the messages sent for the job", async () => {
    open();
    expect(await screen.findByText("Ready for pickup")).toBeInTheDocument();
    expect(screen.queryByTestId("delivery-log-denied")).toBeNull();
  });

  it("without See customer chats, greyed with the reason and not requested", async () => {
    denied = ["can_view_chats"];
    open();
    expect(await screen.findByTestId("delivery-log-denied")).toHaveTextContent(/See customer chats/);
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    expect(calls.some((u) => u.includes("/notifications/log"))).toBe(false);
    expect(screen.queryByText("Ready for pickup")).toBeNull();
  });
});
