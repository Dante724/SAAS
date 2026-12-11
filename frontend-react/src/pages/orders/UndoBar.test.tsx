import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import UndoBar from "./UndoBar";

afterEach(() => vi.unstubAllGlobals());

describe("UndoBar", () => {
  it("undoes the run and reports what was restored", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      const data = { restored: 2, skipped: [], message: "Restored 2 work orders" };
      return { ok: true, status: 200, headers: new Headers(), json: async () => data, text: async () => JSON.stringify(data) } as any;
    }));
    const undone = vi.fn();
    const u = userEvent.setup();
    render(<MemoryRouter><UndoBar run={{ runId: "r1", message: "Status changed on 2 work orders", undoable: true }} onClose={() => {}} onUndone={undone} /></MemoryRouter>);
    expect(screen.getByText("Status changed on 2 work orders")).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Restored 2 work orders")).toBeTruthy();
    expect(urls[0]).toMatch(/\/bulk-runs\/r1\/undo$/);
    expect(undone).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("has no Undo for a change that can't be undone", () => {
    render(<MemoryRouter><UndoBar run={{ runId: "r2", message: "Invoiced 2 work orders", undoable: false }} onClose={() => {}} onUndone={() => {}} /></MemoryRouter>);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
});
