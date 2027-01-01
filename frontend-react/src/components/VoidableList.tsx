import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import Pager from "./Pager";
import { useMe } from "../context/Me";
import { promptDialog } from "../lib/dialog";
import { LoadFailed } from "./Sheet";
import { fmtShop, useShopClock } from "../lib/shopTime";
import { money } from "../pages/orders/types";
import { getLocale } from "../i18n";
import { serverDate } from "../lib/serverTime";

// A short list of recent money documents (counter sales, refunds) with a Delete button for
// roles allowed to void them. Deleting keeps the row (struck through) and the API puts back
// everything the document moved: stock, rewards, cash, commissions.
const PAGE = 50;
const WHEN: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" };
export type VoidRow = { id: string; title: string; sub?: string; amount: number; created_at?: string | null;
  voided_at?: string | null; void_reason?: string | null };

export default function VoidableList({ load, deletePath, perm, noun, empty, onFlash, actions }: {
  /** The rows from `skip`, and how many there are in all when the list is longer than a page. */
  load: (skip: number, limit: number) => Promise<VoidRow[] | { rows: VoidRow[]; total?: number }>; deletePath: (id: string) => string; perm: string; noun: string;
  empty: string; onFlash: (m: string) => void;
  actions?: (r: VoidRow) => ReactNode;   // extra buttons per row (the POS: take payment, return items)
}) {
  const { can } = useMe();
  const [rows, setRows] = useState<VoidRow[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const { tz } = useShopClock();
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(1), [total, setTotal] = useState(0);
  const refresh = (at = page): Promise<void> => load((at - 1) * PAGE, PAGE).then((r) => {
    // a plain array is the whole list, so the page is cut from it here
    const got = Array.isArray(r) ? { rows: r.slice((at - 1) * PAGE, at * PAGE), total: r.length } : r;
    if (!got.rows.length && at > 1) { setPage(at - 1); return refresh(at - 1); }   // the last row on the last page went
    setRows(got.rows); setTotal(got.total ?? got.rows.length); setFailed(false);
  }).catch(() => setFailed(true));
  useEffect(() => { refresh(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  async function del(r: VoidRow) {
    const reason = await promptDialog(`Delete ${noun} ${r.title}? Everything it moved is put back. Why is it being deleted?`,
      { title: `Delete ${noun}`, placeholder: "Reason", confirmLabel: "Delete" });
    if (reason === null) return;
    setBusy(r.id);
    try {
      await api.del(`${deletePath(r.id)}?reason=${encodeURIComponent(reason.trim() || "Deleted")}`);
      onFlash(`${noun[0].toUpperCase()}${noun.slice(1)} ${r.title} deleted`);
      refresh();
    } catch (e: any) { onFlash(e.message || "Could not delete"); } finally { setBusy(null); }
  }

  if (failed) return <LoadFailed what={`the ${noun}s`} onRetry={() => refresh()} className="p-4" />;
  if (rows === null) return <p role="status" className="p-4 text-sm text-ink-tertiary">Loading…</p>;
  if (rows.length === 0) return <p className="p-4 text-sm text-ink-tertiary">{empty}</p>;
  return (<>
    <div className="divide-y divide-[rgb(var(--c-hairline))]">
      {rows.map((r) => (
        <div key={r.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
          <div className={`flex-1 min-w-0 ${r.voided_at ? "line-through text-ink-tertiary" : ""}`}>
            <div className={`truncate font-medium ${r.voided_at ? "" : "text-ink-primary"}`}>{r.title}</div>
            <div className="text-xs text-ink-tertiary sm:truncate">{[r.sub, (tz ? fmtShop(r.created_at || undefined, tz, WHEN) : serverDate(r.created_at)?.toLocaleString(getLocale(), WHEN)) || null].filter(Boolean).join(" · ")}</div>
          </div>
          <span className={`tabular-nums font-medium ${r.voided_at ? "line-through text-ink-tertiary" : "text-ink-primary"}`}>{money(r.amount)}</span>
          {actions?.(r)}
          {r.voided_at
            ? <span className="text-xs px-1.5 py-0.5 rounded-md bg-slate-100 text-ink-tertiary" title={r.void_reason || undefined}>Deleted</span>
            : can(perm) && <button onClick={() => del(r)} disabled={busy === r.id} aria-label={`Delete ${noun} ${r.title}`}
                className="hit44 text-label font-medium text-rose-600 hover:underline disabled:opacity-50">Delete</button>}
        </div>
      ))}
    </div>
    {total > PAGE && <Pager sheet total={total} page={page} pageSize={PAGE} onPage={(p) => { setPage(p); refresh(p); }} noun={`${noun}s`} />}
  </>);
}
