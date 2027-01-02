import { useEffect, useState } from "react";
import ControlButton from "../../components/ControlButton";
import EmptyState from "../../components/EmptyState";
import { LoadFailed } from "../../components/Sheet";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { fmtDay } from "../../lib/serverTime";
import { SheetDrawer } from "./ui";
import { money } from "./types";

// What needs the buyer now, most urgent first, each row one click from the order it is about.
type Row = any;

export default function PurchasingCockpit({ onClose, onOpenPO, onReorder }: {
  onClose: () => void; onOpenPO: (id: string) => void; onReorder?: () => void;   // left out for a role without "Manage inventory"
}) {
  const { can } = useMe();
  const canCost = can("can_view_purchase_price");
  const [b, setB] = useState<Record<string, Row[]> | null>(null);
  const [failed, setFailed] = useState(false);
  const load = () => { setFailed(false); api.get<{ buckets: Record<string, Row[]> }>("/inventory/purchasing/cockpit").then((r) => setB(r.buckets || {})).catch(() => setFailed(true)); };
  useEffect(load, []);

  const po = (r: Row, note: string, bad = false) => ({ name: r.po_number, sub: r.supplier, note, bad, run: () => onOpenPO(r.po_id) });
  type Shown = { name: string; sub?: string; note: string; bad?: boolean; run?: () => void };
  const groups: { k: string; title: string; go: string; rows: Shown[] }[] = !b ? [] : [
    { k: "overdue", title: "Late", go: "Open", rows: (b.overdue || []).map((r) => po(r, `${r.days_late} day${r.days_late === 1 ? "" : "s"} late`, true)) },
    { k: "arriving", title: "Arriving this week", go: "Receive", rows: (b.arriving || []).map((r) => po(r, r.expected_at ? fmtDay(r.expected_at) || "" : "")) },
    // the rest is about money: only for a role that sees purchase prices
    ...(canCost ? [
      { k: "recost_needed", title: "Shipping not in the product cost yet", go: "Open", rows: (b.recost_needed || []).map((r) => po(r, money(r.freight_gap))) },
      { k: "awaiting_invoice", title: "Waiting for the supplier's invoice", go: "Add invoice", rows: (b.awaiting_invoice || []).map((r) => po(r, money(r.total))) },
    ] : []),
    { k: "below_min", title: "At or below the minimum, not on order", go: "Reorder", rows: (b.below_min || []).map((r) => ({ name: r.name, note: `${r.available} of ${r.min_stock}`, run: onReorder })) },
    ...(canCost ? [{ k: "supplier_balances", title: "Supplier balances", go: "", rows: (b.supplier_balances || []).map((r) => ({ name: r.name, note: r.balance < 0 ? `${money(-r.balance)} in your favor` : `You owe ${money(r.balance)}` })) }] : []),
  ].filter((g) => g.rows.length);

  return (
    <SheetDrawer title="What needs attention" sub="Purchase orders and stock to act on now" label="What needs attention" onClose={onClose}
      footer={<ControlButton onClick={onClose}>Close</ControlButton>}>
      {failed ? <LoadFailed what="what needs attention" onRetry={load} /> : !b ? <p role="status" className="text-sm text-ink-tertiary">Loading…</p>
        : !groups.length ? <EmptyState icon={<M n="check_circle" c="text-lg" />} title="Nothing needs attention" body="No order is late and nothing is below its minimum without an order." />
          : groups.map((g) => (
            <section key={g.k} aria-label={g.title}>
              <h3 className="flex items-baseline gap-2 text-base font-semibold text-ink-primary">{g.title}<span className="text-label font-normal text-ink-tertiary tabular-nums">{g.rows.length}</span></h3>
              <ul className="mt-1 divide-y divide-[rgb(var(--c-hairline))]">
                {g.rows.map((r, i) => (
                  <li key={i} className="flex min-h-[48px] items-center gap-3 py-1.5 text-sm">
                    <span className="min-w-0 flex-1"><span className="block truncate font-medium text-ink-primary">{r.name}</span>{r.sub && <span className="block truncate text-xs text-ink-tertiary">{r.sub}</span>}</span>
                    <span className={`tabular-nums ${r.bad ? "font-medium text-rose-600" : "text-ink-secondary"}`}>{r.note}</span>
                    {r.run && <ControlButton onClick={r.run}>{g.go}</ControlButton>}
                  </li>
                ))}
              </ul>
            </section>
          ))}
    </SheetDrawer>
  );
}
