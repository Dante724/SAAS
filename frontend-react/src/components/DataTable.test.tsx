// The shared list table: late columns, keyboard use, and what shows while rows load or fail.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../lib/userPref", () => ({ cachedPref: (_k: string, d: unknown) => d, loadPref: async (_k: string, d: unknown) => d, savePref: vi.fn() }));

import DataTable, { useColumnPrefs, type ColumnDef } from "./DataTable";

type Row = { id: string; name: string };
const text = (key: string, label: string): ColumnDef<Row> => ({ key, label, sortField: key, render: (r) => `${key}-${r.name}` });
const onRow = vi.fn(), onSort = vi.fn();

function Table({ late = false, loading = false, error }: { late?: boolean; loading?: boolean; error?: string }) {
  const p = useColumnPrefs<Row>("t", [text("a", "Alpha"), ...(late ? [text("mid", "Middle")] : []), text("z", "Zed")]);
  return <DataTable<Row> columns={p.columns} columnWidths={p.columnWidths} onResize={p.onResize} onReorder={p.onReorder} allColumns={p.allColumns} hidden={p.hidden} onToggleColumn={p.toggleColumn}
    rows={loading || error ? [] : [{ id: "1", name: "one" }]} rowKey={(r) => r.id} sort={{ field: null, dir: null }} onSort={onSort} onRowClick={onRow} loading={loading} error={error} emptyState="Nothing here" />;
}
const heads = () => screen.getAllByRole("columnheader").map((h) => h.textContent).filter(Boolean);
beforeEach(() => { onRow.mockClear(); onSort.mockClear(); });

describe("DataTable", () => {
  it("shows a column that appears after the first render in its own place, and drops none", () => {
    const { rerender } = render(<Table />);
    rerender(<Table late />);
    expect(heads()).toEqual(["Alpha", "Middle", "Zed"]);
  });
  it("opens a row and sorts from the keyboard", async () => {
    const u = userEvent.setup();
    render(<Table />);
    screen.getByRole("button", { name: "Alpha" }).focus();
    await u.keyboard("{Enter}");
    expect(onSort).toHaveBeenCalledWith("a", "asc");
    screen.getByText("a-one").closest("tr")!.focus();
    await u.keyboard("{Enter}");
    expect(onRow).toHaveBeenCalledOnce();
  });
  it("hides a column from the chooser, which closes on Escape", async () => {
    const u = userEvent.setup();
    render(<Table />);
    await u.click(screen.getByRole("button", { name: "Column visibility" }));
    await u.click(screen.getByRole("checkbox", { name: "Zed" }));
    expect(heads()).toEqual(["Alpha"]);
    await u.keyboard("{Escape}");
    expect(screen.queryByRole("checkbox", { name: "Zed" })).toBeNull();
  });
  it("never says the list is empty while it loads or after it fails", () => {
    const { rerender } = render(<Table loading />);
    expect(screen.queryByText("Nothing here")).toBeNull();
    rerender(<Table error="Couldn't load" />);
    expect(screen.getByText("Couldn't load")).toBeTruthy();
    expect(screen.queryByText("Nothing here")).toBeNull();
  });
  it("puts the bulk buttons in the heading row, so ticking adds nothing above the rows", async () => {
    const onClear = vi.fn();
    function Picking({ count }: { count: number }) {
      const tick: ColumnDef<Row> = { key: "sel", label: <input type="checkbox" aria-label="Select all" />, render: () => null };
      const p = useColumnPrefs<Row>("p", [tick, text("a", "Alpha"), text("z", "Zed")]);
      return <DataTable<Row> columns={p.columns} columnWidths={p.columnWidths} onResize={p.onResize} onReorder={p.onReorder} allColumns={p.allColumns} hidden={p.hidden} onToggleColumn={p.toggleColumn}
        rows={[{ id: "1", name: "one" }]} rowKey={(r) => r.id} selection={{ count, onClear, label: "Selected things", actions: <button>Print</button> }} />;
    }
    const { rerender, container } = render(<Picking count={0} />);
    const shape = () => [container.querySelectorAll("thead tr").length, container.querySelector("table")!.parentElement!.children.length];
    const before = shape();
    expect(screen.queryByRole("region")).toBeNull();
    rerender(<Picking count={2} />);
    expect(shape()).toEqual(before);
    const bar = screen.getByRole("region", { name: "Selected things" });
    expect(bar.closest("thead")).toBeTruthy();
    expect(bar.textContent).toContain("2 selected");
    expect(screen.getByRole("checkbox", { name: "Select all" })).toBeTruthy();
    expect(screen.queryByText("Alpha")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(onClear).toHaveBeenCalledOnce();
  });
});
