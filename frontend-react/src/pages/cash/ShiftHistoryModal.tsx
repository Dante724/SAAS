// 144be — drawer reconciliation history (Shopmonkey's "Cash Tracking Report" equivalent). Lists
// recent drawers with balanced / short / over status, who opened, expected vs counted. Admin-only
// surface (the GET /shifts endpoint requires can_view_finance).
import { useEffect, useState } from "react";
import { M } from "../../components/Shell";
import Dialog from "../../components/Dialog";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { money } from "../orders/types";
import { Badge, type BadgeTone } from "../../components/Card";
import { BODY, HEAD, LoadFailed, TABLE } from "../../components/Sheet";
import { fmtServerTime } from "../../lib/serverTime";
import { fmtShop, useShopClock } from "../../lib/shopTime";

type Shift = { id: string; open: boolean; opening_float?: number; closing_float?: number;
               expected_cash?: number | null; discrepancy?: number | null; opened_by?: string | null;
               opened_at?: string | null; closed_at?: string | null };

function status(s: Shift): { label: string; tone: BadgeTone } {
  if (s.open) return { label: "Open", tone: "info" };
  if (s.discrepancy == null) return { label: "Closed", tone: "neutral" };
  if (Math.abs(s.discrepancy) < 0.01) return { label: "Balanced", tone: "success" };
  return { label: s.discrepancy > 0 ? "Over" : "Short", tone: "danger" };
}

const WHEN: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" };

export default function ShiftHistoryModal({ sym, locationId, onClose }: { sym?: string; locationId?: string; onClose: () => void }) {
  const [rows, setRows] = useState<Shift[] | null>(null);
  const [err, setErr] = useState(false);
  const { tz } = useShopClock();
  const load = () => { setErr(false); api.get<{ items: Shift[] }>(`/finance/shifts${locationId ? `?location_id=${encodeURIComponent(locationId)}` : ""}`).then((r) => setRows(r.items || [])).catch(() => setErr(true)); };
  useEffect(load, [locationId]); // eslint-disable-line react-hooks/exhaustive-deps
  const when = (iso?: string | null) => (tz ? fmtShop(iso || undefined, tz, WHEN) : fmtServerTime(iso || undefined, WHEN)) || "—";

  return (
    <Dialog size="sheet" title={<>Drawer history &amp; reconciliation</>} label="Drawer history & reconciliation" onClose={onClose}>
        {err && <LoadFailed what="the drawer history" onRetry={load} className="py-4" />}
        {!rows && !err && <p className="py-6 text-sm text-ink-tertiary">Loading…</p>}
        {rows && !rows.length && <EmptyState size="section" icon={<M n="history" c="text-lg" />} title="No drawers opened yet" />}
        {rows && !!rows.length && (
          <div className="sheet-table sheet-tight max-h-[60vh] overflow-auto">
            <table className={`${TABLE} min-w-[640px]`}>
              <thead><tr className={HEAD}>
                <th>Opened</th><th>By</th><th className="text-right">Started with</th>
                <th className="text-right">Expected</th><th className="text-right">Counted</th>
                <th className="text-right">Difference</th><th>Result</th></tr></thead>
              <tbody className={BODY}>
                {rows.map((s) => {
                  const st = status(s);
                  return (
                    <tr key={s.id}>
                      <td className="whitespace-nowrap">{when(s.opened_at)}</td>
                      <td>{s.opened_by || "—"}</td>
                      <td className="text-right tabular-nums">{money(s.opening_float, sym)}</td>
                      <td className="text-right tabular-nums">{s.expected_cash != null ? money(s.expected_cash, sym) : "—"}</td>
                      <td className="text-right tabular-nums">{s.closing_float != null ? money(s.closing_float, sym) : "—"}</td>
                      <td className={`text-right font-medium tabular-nums ${s.discrepancy == null ? "text-ink-tertiary" : Math.abs(s.discrepancy) < 0.01 ? "text-ink-secondary" : "text-rose-600"}`}>{s.discrepancy != null ? (s.discrepancy > 0 ? "+" : "") + money(s.discrepancy, sym) : "—"}</td>
                      <td><Badge tone={st.tone} size="sm">{st.label}</Badge></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
    </Dialog>
  );
}
