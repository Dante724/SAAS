import { type ReactNode, useCallback, useId, useRef, useState } from "react";
import { Settings2 } from "lucide-react";
import FloatingMenu from "./FloatingMenu";
import SelectionBar from "./SelectionBar";
import SkeletonRows from "./SkeletonRows";
import { clickableRow } from "../lib/clickable";
import { SortArrow, tableClass, theadRowClass, Td, type SortDir } from "./Table";
import type { ColumnDef } from "./useColumnPrefs";

export type { ColumnDef } from "./useColumnPrefs";
export { useColumnPrefs } from "./useColumnPrefs";

type Sort = { field: string | null; dir: SortDir };

type DataTableProps<T> = {
  columns: ColumnDef<T>[];
  columnWidths: Record<string, number>;
  onResize: (key: string, newWidth: number) => void;
  onReorder: (fromKey: string, toKey: string) => void;
  rows: T[];
  rowKey: (row: T) => string | number;
  sort?: Sort;
  onSort?: (field: string, dir: SortDir) => void;
  onRowClick?: (row: T) => void;
  onRowContextMenu?: (row: T, e: React.MouseEvent) => void;
  rowClassName?: (row: T) => string;
  /** Bulk ticking: while count > 0 the headings after the first (tick box) column give way to these buttons. */
  selection?: { count: number; onClear: () => void; label: string; actions: ReactNode };
  tableAttrs?: { [key: `data-${string}`]: string };
  emptyState?: ReactNode;
  /** Rows are still loading: placeholder rows show under the header. */
  loading?: boolean;
  /** Loading failed: this shows in place of the rows. */
  error?: ReactNode;
  before?: ReactNode;
  after?: ReactNode;
  className?: string;
  allColumns?: ColumnDef<T>[];
  hidden?: Set<string>;
  onToggleColumn?: (key: string) => void;
};

export default function DataTable<T>({
  columns,
  columnWidths,
  onResize,
  onReorder,
  rows,
  rowKey,
  sort,
  onSort,
  onRowClick,
  onRowContextMenu,
  rowClassName,
  selection,
  tableAttrs,
  emptyState,
  loading = false,
  error,
  before,
  after,
  className = "",
  allColumns,
  hidden,
  onToggleColumn,
}: DataTableProps<T>) {
  const [dragCol, setDragCol] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const showChooser = !!(allColumns && hidden && onToggleColumn);
  const span = columns.length + (showChooser ? 1 : 0);
  const picking = !!selection && selection.count > 0;

  return (
    <div className={`overflow-x-auto ${className}`}>
      {before}
      <table className={tableClass} style={{ tableLayout: "fixed" }} {...tableAttrs}>
        <colgroup>
          {columns.map((c) => (
            <col key={c.key} style={{ width: columnWidths[c.key] ?? 150 }} />
          ))}
          {showChooser && <col style={{ width: 40 }} />}
        </colgroup>
        <thead>
          <tr className={theadRowClass}>
            {(picking ? columns.slice(0, 1) : columns).map((c) => (
              <HeaderCell
                key={c.key}
                col={c}
                width={columnWidths[c.key] ?? 150}
                onResize={onResize}
                sort={sort}
                onSort={onSort}
                draggable={c.draggable !== false}
                dragCol={dragCol}
                dropTarget={dropTarget}
                onDragStart={() => setDragCol(c.key)}
                onDragOver={() => setDropTarget(c.key)}
                onDragEnd={() => {
                  if (dragCol && dropTarget && dragCol !== dropTarget) {
                    onReorder(dragCol, dropTarget);
                  }
                  setDragCol(null);
                  setDropTarget(null);
                }}
              />
            ))}
            {picking && (
              <th colSpan={span - 1} className="py-3 px-4">
                <SelectionBar count={selection.count} onClear={selection.onClear} label={selection.label} hint="or right-click a ticked row">{selection.actions}</SelectionBar>
              </th>
            )}
            {showChooser && !picking && (
              <th className="w-10 p-0 align-middle text-center sticky right-0 bg-slate-50">
                <ColumnChooser allColumns={allColumns} hidden={hidden} onToggle={onToggleColumn} />
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {error ? (
            <tr>
              <td colSpan={span} className="p-0">{error}</td>
            </tr>
          ) : loading ? (
            <SkeletonRows cols={span} />
          ) : rows.length === 0 && emptyState ? (
            <tr>
              <td colSpan={span} className="p-0">{emptyState}</td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr
                key={rowKey(row)}
                className={`border-b border-slate-100 hover:bg-blue-50/30 transition-colors${onRowClick ? " cursor-pointer" : ""}${rowClassName ? " " + rowClassName(row) : ""}`}
                {...clickableRow(onRowClick && (() => onRowClick(row)))}
                onContextMenu={onRowContextMenu ? (e) => onRowContextMenu(row, e) : undefined}
              >
                {columns.map((c) => (
                  <Td key={c.key} num={c.num} className={c.cellClassName}>
                    {c.render(row)}
                  </Td>
                ))}
                {showChooser && <td className="w-10 sticky right-0" />}
              </tr>
            ))
          )}
        </tbody>
      </table>
      {after}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Header cell: handles sort click, resize drag handle, and column reorder DnD
// ---------------------------------------------------------------------------

function HeaderCell<T>({
  col,
  width,
  onResize,
  sort,
  onSort,
  draggable,
  dragCol,
  dropTarget,
  onDragStart,
  onDragOver,
  onDragEnd,
}: {
  col: ColumnDef<T>;
  width: number;
  onResize: (key: string, newWidth: number) => void;
  sort?: Sort;
  onSort?: (field: string, dir: SortDir) => void;
  draggable: boolean;
  dragCol: string | null;
  dropTarget: string | null;
  onDragStart: () => void;
  onDragOver: () => void;
  onDragEnd: () => void;
}) {
  const resizing = useRef(false);
  const startX = useRef(0);
  const startW = useRef(0);

  const handleMouseDown = useCallback(
    (e: React.MouseEvent) => {
      if (col.resizable === false) return;
      e.preventDefault();
      e.stopPropagation();
      resizing.current = true;
      startX.current = e.clientX;
      startW.current = width;

      const onMove = (ev: MouseEvent) => {
        if (!resizing.current) return;
        const delta = ev.clientX - startX.current;
        onResize(col.key, startW.current + delta);
      };
      const onUp = () => {
        resizing.current = false;
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    },
    [col.key, col.resizable, width, onResize],
  );

  const isDragOver = dropTarget === col.key && dragCol !== col.key;
  const isDragging = dragCol === col.key;

  const isSortable = !!(col.sortField && sort && onSort);
  const sortActive = isSortable && sort!.field === col.sortField;
  const nextDir = (): SortDir => {
    if (!sortActive) return "asc";
    if (sort!.dir === "asc") return "desc";
    return null;
  };

  const dndProps = draggable
    ? {
        draggable: true as const,
        onDragStart: (e: React.DragEvent) => {
          e.dataTransfer.effectAllowed = "move";
          onDragStart();
        },
        onDragOver: (e: React.DragEvent) => {
          e.preventDefault();
          onDragOver();
        },
        onDragEnd,
        onDrop: (e: React.DragEvent) => {
          e.preventDefault();
          onDragEnd();
        },
      }
    : {};

  return (
    <th
      className={`py-3 px-4 relative select-none${col.num ? " text-right" : ""}${isDragging ? " opacity-50" : ""}`}
      aria-sort={sortActive ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined}
      {...dndProps}
    >
      {isSortable ? (
        <button type="button" onClick={() => onSort!(col.sortField!, nextDir())} className="group/sh inline-flex items-center gap-1 align-top font-semibold">
          {col.num && <SortArrow active={sortActive} dir={sort!.dir} />}
          {col.label}
          {!col.num && <SortArrow active={sortActive} dir={sort!.dir} />}
        </button>
      ) : col.label}
      {col.resizable !== false && <ResizeHandle onMouseDown={handleMouseDown} />}
      {isDragOver && <DropIndicator />}
    </th>
  );
}

// Thin vertical drag handle on the right edge of the header cell
function ResizeHandle({ onMouseDown }: { onMouseDown: (e: React.MouseEvent) => void }) {
  return (
    <span
      className="absolute right-0 top-1/2 -translate-y-1/2 w-1 h-4/5 cursor-col-resize opacity-0 hover:opacity-100 bg-slate-300 rounded-full transition-opacity"
      onMouseDown={onMouseDown}
      role="separator"
      aria-orientation="vertical"
    />
  );
}

// Blue drop indicator line shown when dragging a column over another
function DropIndicator() {
  return (
    <span className="absolute left-0 top-1 bottom-1 w-0.5 bg-primary rounded-full pointer-events-none" />
  );
}

// ---------------------------------------------------------------------------
// Column chooser: gear icon that opens a menu with checkboxes
// ---------------------------------------------------------------------------

function ColumnChooser<T>({
  allColumns,
  hidden,
  onToggle,
}: {
  allColumns: ColumnDef<T>[];
  hidden: Set<string>;
  onToggle: (key: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();

  return (
    <>
      <button
        type="button"
        data-columns={id}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="p-1.5 rounded-md text-ink-tertiary hover:text-ink-primary hover:bg-slate-500/10 transition-colors"
        title="Show/hide columns"
        aria-label="Column visibility"
      >
        <Settings2 size={15} />
      </button>
      {/* Drawn above the page: inside the table's scroll box a short list would cut it off. */}
      {open && (
        <FloatingMenu anchorSel={`[data-columns="${id}"]`} onClose={() => setOpen(false)} width={208}>
          {allColumns.filter((c) => typeof c.label === "string" && c.label !== "").map((c) => (
            <label key={c.key} className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-xs font-medium text-ink-primary">
              <input type="checkbox" checked={!hidden.has(c.key)} onChange={() => onToggle(c.key)} />
              <span className="truncate">{c.label}</span>
            </label>
          ))}
        </FloatingMenu>
      )}
    </>
  );
}
