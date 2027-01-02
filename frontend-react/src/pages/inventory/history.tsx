// Inventory's records, one list layout for all of them: one row of controls, then a white sheet.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { M } from "../../components/Shell";
import ControlButton from "../../components/ControlButton";
import EmptyState from "../../components/EmptyState";
import SkeletonRows from "../../components/SkeletonRows";
import Pager from "../../components/Pager";
import { Badge } from "../../components/Card";
import { BODY, HEAD, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { clickableRow } from "../../lib/clickable";
import { humanize } from "../../lib/humanize";
import { useShopTz } from "../../lib/shopTime";
import { TRANSFER_STATUS } from "./TransferDrawer";
import { money } from "./types";
import { NumberLink, shopDay as day } from "./ui";

export type HistoryTab = "postings" | "reservations" | "conversions" | "transfers" | "stock-takes" | "write-offs" | "returns";
type Row = Record<string, any>;
type Tone = "neutral" | "success" | "warning" | "danger" | "info";
type Col = { h: string; cell: (r: Row) => ReactNode; /** what the search looks at, in a list that arrives whole */ text?: (r: Row) => string; num?: boolean; /** left out on a phone */ wide?: boolean; /** a document's number: a link to the document */ link?: boolean;
  /** on a phone it is a small line under the first column instead of a column */ under?: boolean };

// A raw API value ("partially_received") as sentence-case words ("Partially received").
const sentence = (s?: string | null) => { const h = humanize(s).toLowerCase(); return h ? h[0].toUpperCase() + h.slice(1) : ""; };
const date = (key: string): Col => ({ h: "Date", cell: (r) => day(r[key]), under: true });
const words = (h: string, get: (r: Row) => any, more: Partial<Col> = {}): Col => ({ h, cell: (r) => get(r) ?? "", text: (r) => String(get(r) ?? ""), ...more });
const num = (h: string, get: (r: Row) => any, more: Partial<Col> = {}): Col => ({ h, cell: get, num: true, ...more });
const status = (get: (r: Row) => [string, Tone]): Col => ({ h: "Status", cell: (r) => { const [w, tone] = get(r); return <Badge tone={tone}>{w}</Badge>; }, text: (r) => get(r)[0] });

const MOVE: Record<string, string> = { receive: "Received", adjust: "Corrected", posting_undone: "Posting undone" };
const MOVED: Record<string, Tone> = { completed: "success", in_transit: "info", received: "warning", ready: "warning" };

type Spec = { title: string; sub: string; why: string; url: string; noun: string; /** the server sends every row: searched and paged here */ whole?: boolean; cols: (o: { bins: boolean; costs: boolean }) => Col[] };
export const HISTORY: Record<HistoryTab, Spec> = {
  transfers: {
    title: "Transfers", sub: "Stock moved between locations.", url: "/transfers", noun: "transfers",
    why: "Move stock between locations to keep each branch supplied. Every move is listed here.",
    cols: () => [words("Number", (r) => r.transfer_number, { link: true }), date("created_at"), words("From", (r) => r.from_location, { under: true }), words("To", (r) => r.to_location, { under: true }),
      words("Products", (r) => { const l: Row[] = r.lines || []; return l.length ? `${l[0].part_name || "Product"}${l.length > 1 ? ` +${l.length - 1} more` : ""}` : ""; }, { wide: true }),
      status((r) => [TRANSFER_STATUS[r.status] || sentence(r.status), MOVED[r.status] || "neutral"])],
  },
  "stock-takes": {
    title: "Stock takes", sub: "Shelf counts, and the differences they corrected.", url: "/stocktake", noun: "stock takes",
    why: "Count what is on the shelf and see the difference from what your stock says, product by product.",
    cols: ({ bins }) => [words("Location", (r) => r.location_name || r.warehouse_name), date("created_at"),
      words("Covers", (r) => [r.bin_code ? (bins ? `Bin ${r.bin_code}` : "Part of the location") : r.by_bin && bins ? "Bin by bin" : "Whole location", r.category_name, r.blind ? "blind" : null].filter(Boolean).join(" · "), { wide: true }),
      num("Counted", (r) => `${r.counted ?? 0} of ${r.lines ?? 0}`),
      status((r) => (r.status === "posted" ? ["Posted", "success"] : r.status === "in_progress" ? ["Draft", "neutral"] : [sentence(r.status), "neutral"]))],
  },
  "write-offs": {
    title: "Write-offs", sub: "Damaged, lost or expired stock removed from inventory.", url: "/stock-docs/write-offs", noun: "write-offs",
    why: "Record damaged, lost or expired products so your stock and costs stay accurate.",
    cols: ({ costs }) => [words("Number", (r) => r.number, { link: true }), date("created_at"), words("Product", (r) => r.part_name), words("Location", (r) => r.location_name, { wide: true }),
      words("Reason", (r) => r.reason || r.note, { wide: true }), num("Qty", (r) => r.qty), ...(costs ? [num("Cost", (r) => money(r.total_cost), { wide: true })] : []),
      status((r) => (r.status === "reverted" ? ["Undone", "neutral"] : ["Written off", "success"]))],
  },
  returns: {
    title: "Return to supplier", sub: "Stock sent back to suppliers, and how each was settled.", url: "/stock-docs/returns", noun: "returns",
    why: "Send faulty or unwanted stock back to a supplier: it leaves the shelf and the supplier credits you or refunds you. Customer returns are made on the sale.",
    cols: ({ costs }) => [words("Number", (r) => r.number, { link: true }), date("created_at"), words("Supplier", (r) => r.supplier_name, { under: true }), words("Product", (r) => r.part_name, { wide: true }),
      num("Qty", (r) => r.qty), words("Settled", (r) => (r.settlement === "cash" ? "Refunded" : "Credited to balance"), { wide: true }),
      ...(costs ? [num("Amount", (r) => money(r.total))] : [])],
  },
  postings: {
    title: "Stock postings", sub: "Every delivery received, count and stock correction, newest first.", url: "/inventory/movements", noun: "movements",
    why: "Paste or type a supplier delivery to bring stock in. Every receipt, count and correction is listed here.",
    cols: () => [words("Product", (r) => r.part_name), date("at"), words("What", (r) => MOVE[r.type] || sentence(r.type)), words("Location", (r) => r.location, { wide: true }),
      words("Posting", (r) => r.posting_number, { wide: true, link: true }), num("Qty", (r) => (r.qty > 0 ? `+${r.qty}` : r.qty))],
  },
  reservations: {
    title: "Reservations", sub: "Products set aside for open jobs and booked appointments.", url: "/inventory/reservations", noun: "reservations", whole: true,
    why: "Products are held here when you add them to a work order or a confirmed appointment, so nobody sells them twice.",
    cols: () => [words("Product", (r) => r.part), words("Held for", (r) => r.order_number || "Appointment"), words("Location", (r) => r.location_name, { wide: true }),
      { h: "Held until", cell: (r) => day(r.expires_at), wide: true }, num("Qty", (r) => r.qty)],
  },
  conversions: {
    title: "Conversions", sub: "Devices turned into products, and products turned back into devices.", url: "/conversions", noun: "conversions",
    why: "Turn a traded-in device into products, or products into a device, and keep both sides of your stock right.",
    cols: () => { const out = (r: Row) => r.direction === "asset_to_product"; return [
      words("From", (r) => (out(r) ? r.asset_name || "Device" : r.product_name)), words("To", (r) => (out(r) ? r.product_name : r.asset_name || "Device")), date("created_at"),
      words("Serial", (r) => r.serial_identifier, { wide: true }), status((r) => (r.status === "reversed" || r.reversed_by_id ? ["Undone", "neutral"] : ["Done", "success"]))]; },
  },
};

const PAGE = 50;
/** One of the record lists. `onOpen` answers whether a row opens something. */
export default function History(props: Parameters<typeof Records>[0]) {
  return <Records key={props.tab} {...props} />;       // another tab starts afresh: its own search, page and rows
}
function Records({ tab, add, refresh, bins, costs, onOpen }: {
  tab: HistoryTab; add?: { word: string; name: string; run: () => void }; refresh: number; bins: boolean; costs: boolean; onOpen?: (r: Row) => (() => void) | undefined;
}) {
  const spec = HISTORY[tab];
  useShopTz();                   // the dates below are the shop's days
  const [q, setQ] = useState("");
  const find = useDebounced(q.trim());
  const list = useServerPage<Row>(spec.url, { search: spec.whole ? undefined : find }, { pageSize: PAGE });
  const { rows: got, page, setPage, reload } = list, err = !!list.err;
  const first = useRef(true);
  useEffect(() => { if (first.current) first.current = false; else reload(); }, [refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  const cols = spec.cols({ bins, costs });
  const under = cols.filter((c) => c.under);
  const needle = spec.whole ? q.trim().toLowerCase() : "";
  const match = (got || []).filter((r) => !needle || cols.some((c) => c.text?.(r).toLowerCase().includes(needle)));
  const total = spec.whole ? match.length : list.total;
  const rows = spec.whole ? match.slice((page - 1) * PAGE, page * PAGE) : match;
  // the last row of the last page went: show the page before it
  useEffect(() => { if (got && !rows.length && total > 0 && page > 1) setPage(Math.ceil(total / PAGE)); }, [got, rows.length, total, page, setPage]);
  const start = add && <ControlButton variant="main" className="min-w-[10.5rem] max-sm:h-11 max-sm:min-w-0" aria-label={add.name} onClick={add.run} icon={<M n="add" c="text-base" />}>{add.word}</ControlButton>;
  const cls = (c: Col) => `${c.num ? "text-right tabular-nums" : ""} ${c.wide || c.under ? "max-sm:hidden" : ""}`;
  return (
    <>
      <Toolbar>{start}<div className="ml-auto max-sm:min-w-0 max-sm:flex-1"><SearchBox value={q} onChange={(v) => { setQ(v); if (spec.whole) setPage(1); }} label={`Search ${spec.noun}`} placeholder={`Search ${spec.noun}…`} /></div></Toolbar>
      <TableSheet footer={!err && total > 0 && <Pager total={total} page={page} pageSize={PAGE} onPage={setPage} noun={spec.noun} sheet />}>
        <table className={`${TABLE} fit-phone sm:min-w-[640px]`}>
          <thead><tr className={HEAD}>{cols.map((c) => <th key={c.h} className={cls(c)}>{c.h}</th>)}</tr></thead>
          <tbody className={BODY}>
            {err ? <RowsFailed cols={cols.length} what={spec.noun} onRetry={reload} /> : !got && <SkeletonRows cols={cols.length} />}
            {!err && got && !rows.length && <tr><td colSpan={cols.length} className="p-0">{find || needle
              ? <EmptyState icon={<M n="search_off" c="text-lg" />} title={`No ${spec.noun} match "${q.trim()}"`} />
              : <EmptyState icon={<M n="inventory_2" c="text-lg" />} title={`No ${spec.noun} yet`} body={spec.why} />}</td></tr>}
            {!err && rows.map((r, i) => {
              const open = onOpen?.(r);
              return (
                <tr key={r.id || i} {...clickableRow(open)} className={open ? "cursor-pointer hover:bg-slate-50" : ""}>
                  {cols.map((c, j) => <td key={c.h} className={`${cls(c)} ${j === 0 ? "font-medium text-ink-primary" : ""}`}>{c.link && open && c.cell(r) ? <NumberLink onClick={open}>{c.cell(r)}</NumberLink> : c.cell(r)}
                    {j === 0 && under.length > 0 && <span className="block text-xs font-normal text-ink-tertiary sm:hidden">{under.map((u) => u.cell(r)).filter(Boolean).join(" · ")}</span>}</td>)}
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableSheet>
    </>
  );
}
