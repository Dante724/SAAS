import { useEffect, useState } from "react";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import Drawer from "../../components/Drawer";
import { api } from "../../api/client";
import { money } from "./types";
import { fmtDay } from "../../lib/serverTime";

/** 144aq — Purchasing Cockpit: an action worklist (not a Kanban). Surfaces only what needs the
 * buyer now, each row one click from a fix. Reads /inventory/purchasing/cockpit. */
type Row = any;
type Cockpit = { buckets: Record<string, Row[]>; counts: Record<string, number> };

const d = (s?: string | null) => fmtDay(s) || "";

export default function PurchasingCockpit({ onClose, onOpenPO, onReorder }: {
  onClose: () => void; onOpenPO: (id: string) => void; onReorder?: () => void;   // left out for a role without "Manage inventory"
}) {
  const [c, setC] = useState<Cockpit | null>(null);
  const load = () => api.get<Cockpit>("/inventory/purchasing/cockpit").then(setC).catch(() => setC({ buckets: {}, counts: {} }));
  useEffect(() => { load(); }, []);

  const b = c?.buckets || {};
  const has = (k: string) => (b[k] || []).length > 0;
  const empty = c && !["overdue", "arriving", "recost_needed", "awaiting_invoice", "below_min", "supplier_balances"].some(has);

  const Section = ({ k, title, icon, tone, children }: { k: string; title: string; icon: string; tone: string; children: (r: Row) => any }) => {
    const rows = b[k] || [];
    if (!rows.length) return null;
    return (
      <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
        <div className={`px-4 py-2.5 flex items-center gap-2 text-xs font-semibold ${tone}`}>
          <M n={icon} c="text-base" />{title}<span className="ml-auto px-1.5 py-0.5 rounded-full bg-white/70 text-xs">{rows.length}</span>
        </div>
        <div className="divide-y divide-slate-100">{rows.map((r, i) => <div key={i} className="px-4 py-2.5 flex items-center gap-3 text-xs hover:bg-slate-50/70">{children(r)}</div>)}</div>
      </div>
    );
  };
  const poCell = (r: Row) => (<><span className="font-mono font-semibold text-ink-primary">{r.po_number}</span><span className="text-ink-tertiary truncate">{r.supplier}</span></>);
  const openBtn = (id: string, label = "Open") => <button onClick={() => onOpenPO(id)} className="hit44 ml-auto h-8 px-3 rounded-xl border border-slate-200 bg-white text-primary text-xs font-semibold hover:bg-slate-50 whitespace-nowrap">{label}</button>;

  return (
    <Drawer title="Purchasing cockpit" sub="What needs you right now" label="Purchasing cockpit" onClose={onClose}>
          {!c ? <div className="text-sm text-ink-tertiary">Loading…</div> : empty ? (
            <div className="grid place-items-center h-64 text-center"><div><M n="check_circle" c="text-4xl text-ink-tertiary" /><div className="mt-2 text-sm font-semibold text-ink-secondary">All clear. Nothing needs attention.</div></div></div>
          ) : <>
            <Section k="overdue" title="Overdue" icon="warning" tone="bg-rose-50 text-rose-700">
              {(r) => (<>{poCell(r)}<span className="text-rose-600 font-semibold">{r.days_late}d late</span>{openBtn(r.po_id, "Chase / receive")}</>)}
            </Section>
            <Section k="arriving" title="Arriving this week" icon="local_shipping" tone="bg-amber-50 text-amber-700">
              {(r) => (<>{poCell(r)}{d(r.expected_at) && <span className="text-ink-tertiary">ETA {d(r.expected_at)}</span>}{openBtn(r.po_id, "Receive")}</>)}
            </Section>
            <Section k="recost_needed" title="Freight not recosted" icon="paid" tone="bg-amber-50 text-amber-700">
              {(r) => (<>{poCell(r)}<span className="text-amber-700 font-semibold">+{money(r.freight_gap)}</span>{openBtn(r.po_id, "Recost")}</>)}
            </Section>
            <Section k="awaiting_invoice" title="Awaiting supplier invoice" icon="request_quote" tone="bg-blue-50 text-primary">
              {(r) => (<>{poCell(r)}<span className="font-mono text-ink-tertiary">{money(r.total)}</span>{openBtn(r.po_id, "Add invoice")}</>)}
            </Section>
            <Section k="below_min" title="Below minimum, not on order" icon="inventory_2" tone="bg-orange-50 text-orange-700">
              {(r) => (<><span className="font-semibold text-ink-primary truncate">{r.name}</span><span className="text-ink-tertiary">{r.available}/{r.min_stock}</span>{onReorder && <button onClick={onReorder} className={buttonClass("secondary", "sm", "ml-auto text-primary")}>Create PO</button>}</>)}
            </Section>
            <Section k="supplier_balances" title="Supplier balances owed" icon="account_balance_wallet" tone="bg-slate-100 text-ink-secondary">
              {(r) => (<><span className="font-semibold text-ink-primary truncate">{r.name}</span><span className="ml-auto tabular-nums font-semibold text-rose-600">{money(r.balance)}</span></>)}
            </Section>
          </>}
    </Drawer>
  );
}
