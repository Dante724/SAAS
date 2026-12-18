// QA 18 Dec 2026 (M5): asking for a deposit at check-in needs "Take payments", as on the server.
// Without it the field is greyed and says why, instead of the job saving and the deposit failing.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const allowed = { set: new Set<string>() };
vi.mock("../../context/Me", () => ({ useMe: () => ({ me: { id: "e1", name: "Sam" }, can: (c?: string) => !c || allowed.set.has(c) }) }));
import NewJob from "./NewJob";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers({ "Content-Type": "application/json" }), json: async () => body, text: async () => JSON.stringify(body), clone() { return this; } }) as unknown as Response;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => reply({ items: [] })));
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
});
afterEach(() => vi.unstubAllGlobals());

const app = () => render(<MemoryRouter initialEntries={["/new"]}><NewJob /></MemoryRouter>);

describe("New job deposit", () => {
  it("is greyed with the reason for a role that can't take payments", () => {
    allowed.set = new Set(["can_create_tickets"]);
    app();
    const box = screen.getByLabelText("Ask for a deposit");
    expect(box).toBeDisabled();
    expect(box).toHaveAccessibleDescription(/Needs the “Take payments at the till and on jobs \(cash, card, pay link\)” permission/);
  });
  it("is open to someone who takes payments", () => {
    allowed.set = new Set(["can_create_tickets", "can_take_payments"]);
    app();
    expect(screen.getByLabelText("Ask for a deposit")).toBeEnabled();
  });
});
