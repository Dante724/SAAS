import { useEffect, useState } from "react";
import Drawer from "../../components/Drawer";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import LockNote from "../../components/LockNote";
import AttachmentsPanel from "../../components/AttachmentsPanel";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import { fmtAt, useShopClock } from "../../lib/shopTime";
import { INPUT, LABEL, SheetSection, Value } from "../orders/jobSheet";
import type { Attachment } from "../../lib/attachments";

export type TagLite = { id: string; name: string; color?: string; system?: boolean };
type FlowItem = { id: string; name?: string; direction?: string };
type Change = { from: unknown; to: unknown };
export type TxnHistory = { id: string; at?: string | null; by?: string | null; changes: Record<string, Change>; sale_income_recategorised?: boolean };
export type TxnDetail = {
  id: string; txn_type?: string; amount?: number; account?: string | null; account_id?: string; actual_date?: string | null;
  cash_flow_item_id?: string | null; cash_flow_item?: string | null; comment?: string | null; direction?: "income" | "expense" | null;
  ref_type?: string | null; status?: string; tags: TagLite[]; sale_income?: boolean; recategorised_sale_income?: boolean;
  editable: boolean; locked_reason?: string | null; attachments: Attachment[]; remove_blocked_reason?: string | null;
};

const FIELD_LABEL: Record<string, string> = { category: "Category", comment: "Comment", tags: "Tags" };
const show = (v: unknown) => (Array.isArray(v) ? (v.length ? v.join(", ") : "none") : v == null || v === "" ? "none" : String(v));
/** One history line per changed field: "Category: Repairs → Accessories". */
export const changeLines = (h: TxnHistory) => Object.entries(h.changes).map(([k, c]) => `${FIELD_LABEL[k] || k}: ${show(c.from)} → ${show(c.to)}`);

/** True when the server locks the transaction only because the role lacks "Correct account transactions". */
export const lockedByRight = (reason?: string | null) => !!reason && /Correct account transactions/.test(reason);

/** The reason Save is greyed out. A missing right gives no note: Save is left out instead (like Orderry). */
export function lockText(reason?: string | null): string | null {
  if (!reason) return null;
  if (lockedByRight(reason)) return null;
  if (/^Already sent to /.test(reason)) return `${reason}. Change it there instead, so both sets of books match.`;
  return reason;
}

/** P2-08: a transaction's edit screen. Category, comment and tags can change; amount, date and
 *  account never do (they're shown, read-only). Save is the main action, on the left; greyed with
 *  the reason when the transaction is locked, and left out for a role without the right to correct it. */
export default function TransactionDrawer({ txnId, sym, onClose, onSaved }: { txnId: string; sym?: string; onClose: () => void; onSaved?: () => void }) {
  const { can } = useMe();
  const { tz } = useShopClock();
  const when = (iso?: string | null) => fmtAt(iso, tz, { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }) || "—";
  const [t, setT] = useState<TxnDetail | null>(null);
  const [hist, setHist] = useState<TxnHistory[] | null>([]);      // null: it didn't load
  const [flow, setFlow] = useState<FlowItem[]>([]);
  const [tags, setTags] = useState<TagLite[]>([]);
  const [form, setForm] = useState<{ cash_flow_item_id: string; comment: string; tag_ids: string[] }>({ cash_flow_item_id: "", comment: "", tag_ids: [] });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  function fill(d: TxnDetail) {
    setT(d);
    setForm({ cash_flow_item_id: d.cash_flow_item_id || "", comment: d.comment || "", tag_ids: d.tags.map((x) => x.id) });
  }
  useEffect(() => {
    api.get<TxnDetail>(`/cash/transactions/${txnId}`).then(fill).catch((e) => setErr(e?.message || "Couldn't load this transaction."));
    api.get<{ items: TxnHistory[] }>(`/cash/transactions/${txnId}/history`).then((r) => setHist(r.items || [])).catch(() => setHist(null));
    api.get<{ items: FlowItem[] }>("/cash/flow-items").then((r) => setFlow(r.items || [])).catch(() => setFlow([]));
    api.get<{ items: TagLite[] }>("/tags").then((r) => setTags((r.items || []).filter((x) => !x.system))).catch(() => setTags([]));
  }, [txnId]);

  const lock = t && !t.editable ? lockText(t.locked_reason) : null;
  const noRight = !!t && !t.editable && lockedByRight(t.locked_reason);
  const mayAddFiles = can("can_view_finance");
  const dirty = !!t && (form.comment !== (t.comment || "") || form.cash_flow_item_id !== (t.cash_flow_item_id || "")
    || [...form.tag_ids].sort().join() !== t.tags.map((x) => x.id).sort().join());
  const cats = flow.filter((f) => !t?.direction || (f.direction || "income") === t.direction);

  async function save() {
    if (!t) return;
    setBusy(true); setErr(null);
    try {
      const d = await api.patch<TxnDetail>(`/cash/transactions/${t.id}`, {
        cash_flow_item_id: form.cash_flow_item_id || null, comment: form.comment, tag_ids: form.tag_ids });
      fill(d);
      api.get<{ items: TxnHistory[] }>(`/cash/transactions/${t.id}/history`).then((r) => setHist(r.items || [])).catch(() => undefined);
      onSaved?.();
    } catch (e: any) { setErr(e?.message || "The change wasn't saved."); }
    finally { setBusy(false); }
  }
  const toggleTag = (id: string) => setForm((f) => ({ ...f, tag_ids: f.tag_ids.includes(id) ? f.tag_ids.filter((x) => x !== id) : [...f.tag_ids, id] }));
  const out = t ? (t.amount || 0) < 0 : false;

  return (
    <Drawer size="form" label="Transaction" title={t ? `${out ? "Money out" : "Money in"} · ${money(Math.abs(t.amount || 0), sym, true)}` : "Transaction"}
      sub={t ? `${t.account || "—"} · ${when(t.actual_date)}` : undefined} onClose={onClose}
      footer={<>
        {err && t && <p role="alert" className="w-full text-sm text-rose-600">{err}</p>}
        {!noRight && <ControlButton variant="main" onClick={save} busy={busy} disabled={!t || !t.editable || !dirty}>Save changes</ControlButton>}
        <ControlButton onClick={onClose}>Close</ControlButton>
      </>}>
      {!t && (err ? <p role="alert" className="text-sm text-rose-600">{err}</p> : <p className="text-sm text-ink-tertiary">Loading…</p>)}
      {t && (<div className="form-sheet">
        {lock && <div className="mb-5"><LockNote testId="txn-lock">{lock}</LockNote></div>}
        <section aria-label="Fixed details">
          <div className="grid grid-cols-3 gap-4 max-sm:grid-cols-2">
            <Value label="Amount"><span className="font-medium tabular-nums">{money(t.amount, sym)}</span></Value>
            <Value label="Date">{when(t.actual_date)}</Value>
            <Value label="Cashbox">{t.account || "—"}</Value>
          </div>
          <p className="mt-3 text-label text-ink-tertiary">Amount, date and cashbox never change. To fix the amount, use Correct on the ledger.</p>
        </section>
        <SheetSection title="Details">
          {noRight ? (
            // Without "Correct account transactions" the details read as plain text: no greyed boxes (like Orderry).
            <div className="space-y-4">
              <Value label="Category">{t.cash_flow_item || (t.direction == null ? "Transfers have no category" : "No category")}</Value>
              <Value label="Comment"><span className="whitespace-pre-wrap">{t.comment || "—"}</span></Value>
              <Value label="Tags">{t.tags.length ? t.tags.map((x) => x.name).join(", ") : "—"}</Value>
            </div>
          ) : (
            <div className="space-y-4">
              <div><label htmlFor="txn-cat" className={LABEL}>Category</label>
                <TeklySelect id="txn-cat" className={INPUT} value={form.cash_flow_item_id} disabled={!t.editable || t.direction == null} onChange={(e) => setForm({ ...form, cash_flow_item_id: e.target.value })}>
                  <option value="">{t.direction == null ? "Transfers have no category" : "No category"}</option>
                  {cats.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
                  {/* its current category was switched off: still shown so the value reads right, never offered */}
                  {t.cash_flow_item_id && flow.length > 0 && !flow.some((f) => f.id === t.cash_flow_item_id) && (
                    <option value={t.cash_flow_item_id} disabled>{`${t.cash_flow_item || "Category"} (switched off)`}</option>
                  )}
                </TeklySelect>
                {t.sale_income && <p className="mt-1.5 text-label text-ink-tertiary">Money from a sale can move to another income category only. The move is noted on the Profit & loss.</p>}</div>
              <div><label htmlFor="txn-comment" className={LABEL}>Comment</label>
                <input id="txn-comment" className={INPUT} value={form.comment} maxLength={500} disabled={!t.editable} onChange={(e) => setForm({ ...form, comment: e.target.value })} /></div>
              <div>
                <div className={LABEL}>Tags</div>
                {tags.length === 0 && <p className="text-sm text-ink-tertiary">No tags yet. Add them in Settings › Tags.</p>}
                <div className="flex flex-wrap gap-2">
                  {tags.map((g) => {
                    const on = form.tag_ids.includes(g.id);
                    return <button key={g.id} type="button" aria-pressed={on} disabled={!t.editable} onClick={() => toggleTag(g.id)}
                      className={`hit44 h-[30px] rounded-md px-2.5 text-sm transition-colors disabled:cursor-not-allowed disabled:text-ink-disabled ${on ? "bg-blue-50 text-primary shadow-[0_0_0_1px_rgb(var(--c-primary-text)/.45)]" : "bg-white text-ink-primary shadow-control hover:bg-slate-50"}`}>{g.name}</button>;
                  })}
                </div>
              </div>
            </div>
          )}
        </SheetSection>
        <div className="mt-7 border-t border-hairline pt-6">
          <AttachmentsPanel recordType="transaction" recordId={t.id} initial={t.attachments} removeBlockedReason={t.remove_blocked_reason}
            addBlockedReason={null} canAdd={mayAddFiles} />
        </div>
        <SheetSection title="History">
          {!hist ? <p className="text-sm text-rose-600">Couldn't load the history. Close and open this again.</p>
            : hist.length === 0 && <p className="text-sm text-ink-tertiary">Not changed since it was recorded.</p>}
          <ol className="divide-y divide-[rgb(var(--c-hairline))]">
            {hist?.map((h) => (
              <li key={h.id} className="py-2.5 first:pt-0">
                {changeLines(h).map((l) => <div key={l} className="text-sm text-ink-primary">{l}</div>)}
                <div className="mt-0.5 text-label text-ink-tertiary">{h.by || "Someone"} · {when(h.at)}{h.sale_income_recategorised && " · sale income moved"}</div>
              </li>
            ))}
          </ol>
        </SheetSection>
      </div>)}
    </Drawer>
  );
}
