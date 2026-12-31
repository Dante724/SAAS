// The phone card: the fill-in right hides the controls of both lists, and a chosen answer can be cleared.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const right = vi.hoisted(() => ({ on: true }));
vi.mock("../../context/Me", () => ({ useMe: () => ({ can: () => right.on }) }));
vi.mock("../lib/useGo", () => ({ useToast: () => () => {} }));
vi.mock("../lib/scanner", () => ({ haptic: () => {} }));

import ChecklistCard from "./ChecklistCard";

const reply = (body: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: async () => body, text: async () => JSON.stringify(body) }) as Response;
let sent: any[];
beforeEach(() => {
  right.on = true; sent = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PATCH") { sent.push(JSON.parse(String(init.body))); return reply({}); }
    if (url.endsWith("/checklists")) return reply({ items: [{ id: "c1" }] });
    if (url.endsWith("/checklists/c1")) return reply({ id: "c1", items: [
      { id: "i1", label: "Screen", field_kind: "check_result", value: "pass", done: true },
      { id: "i2", label: "Part used", field_kind: "catalog_pick", value: { kind: "product", ref_id: "p1", name: "Glass back" }, done: true }] });
    return reply({ items: [{ id: "f1", label: "Charger", done: false }] });
  }));
});
afterEach(() => vi.unstubAllGlobals());

describe("ChecklistCard", () => {
  it("clears a result when it is pressed again", async () => {
    render(<ChecklistCard orderId="o1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Pass" }));
    expect(sent).toEqual([{ value: null }]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Pass" })).toHaveAttribute("aria-pressed", "false"));
  });
  it("without the fill-in right shows answers only", async () => {
    right.on = false;
    render(<ChecklistCard orderId="o1" />);
    expect(await screen.findByText("Glass back")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pass" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Charger/ })).toBeDisabled();
  });
});
