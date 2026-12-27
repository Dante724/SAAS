// Without View reports the "All changes" card is left out (it only said the role couldn't see it).
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../components/Shell", () => ({ M: ({ n }: { n: string }) => <i data-icon={n} />, default: ({ children }: any) => <div>{children}</div> }));
const rights = vi.hoisted(() => ({ reports: false }));
vi.mock("../../context/Me", async (orig) => {
  const real: any = await orig();
  return { ...real, useMe: () => ({ me: { id: "e1" }, loading: false, can: (c?: string) => c !== "can_view_reports" || rights.reports, refresh: vi.fn() }) };
});

import ActivityLogPage from "./ActivityLogPage";

const reply = (body: unknown) => ({ ok: true, status: 200, statusText: "", headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
beforeEach(() => { vi.stubGlobal("fetch", vi.fn(async () => reply({ items: [] }))); });
afterEach(() => vi.unstubAllGlobals());

describe("Activity log: All changes", () => {
  it("is left out without View reports", async () => {
    rights.reports = false;
    render(<MemoryRouter><ActivityLogPage /></MemoryRouter>);
    expect(await screen.findByText("Bulk changes")).toBeInTheDocument();
    expect(screen.queryByText("All changes")).not.toBeInTheDocument();
  });
  it("shows with View reports", async () => {
    rights.reports = true;
    render(<MemoryRouter><ActivityLogPage /></MemoryRouter>);
    expect(await screen.findByText("All changes")).toBeInTheDocument();
  });
});
