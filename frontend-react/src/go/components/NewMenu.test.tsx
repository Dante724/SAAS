// The "+" sheet lists only what the role may do (like Orderry): Receipt needs "Record expenses",
// and without it the row is left out, with no greyed row or permission note.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const allowed = { set: new Set<string>() };
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", name: "Sam" }, can: (c?: string) => !c || allowed.set.has(c) }) }));
vi.mock("./TaskSheet", () => ({ default: () => null }));
vi.mock("./InquirySheet", () => ({ default: () => null }));
vi.mock("./ReceiptSheet", () => ({ default: () => null }));
import NewMenu from "./NewMenu";

beforeEach(() => vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, headers: new Headers(), json: async () => ({}) }))));
afterEach(() => vi.unstubAllGlobals());

async function openMenu() {
  render(<MemoryRouter><NewMenu /></MemoryRouter>);
  await userEvent.click(screen.getByRole("button", { name: "New" }));
}

describe("New menu", () => {
  it("leaves Receipt out for a role without Record expenses", async () => {
    allowed.set = new Set(["can_create_tickets"]);
    await openMenu();
    expect(screen.getByRole("button", { name: /New job/ })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Receipt/ })).toBeNull();
    expect(screen.queryByText(/permission|Record expenses/i)).toBeNull();
  });
  it("shows Receipt, enabled, for a role that records expenses", async () => {
    allowed.set = new Set(["can_create_tickets", "can_create_expenses"]);
    await openMenu();
    expect(screen.getByRole("button", { name: /Receipt/ })).toBeEnabled();
  });
});
