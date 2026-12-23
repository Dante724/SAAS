import { useEffect, useState } from "react";
import Drawer from "../../components/Drawer";
import Button from "../../components/Button";
import LockNote from "../../components/LockNote";
import AttachmentsPanel from "../../components/AttachmentsPanel";
import { Field, Input, Select } from "../../components/Field";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import { fmtServerTime } from "../../lib/serverTime";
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
  const [t, setT] = useState<TxnDetail | null>(null);
  const [hist, setHist] = useState<TxnHistory[]>([]);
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
    api.get<{ items: TxnHistory[] }>(`/cash/transactions/${txnId}/history`).then((r) => setHist(r.items || [])).catch(() => setHist([]));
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
    <Drawer label="Transaction" title={t ? `${out ? "Money out" : "Money in"} · ${money(Math.abs(t.amount || 0), sym, true)}` : "Transaction"}
      sub={t ? `${t.account || "—"} · ${fmtServerTime(t.actual_date || undefined) || "—"}` : undefined} onClose={onClose}
      footer={<>
        {!noRight && <Button variant="primary" onClick={save} busy={busy} disabled={!t || !t.editable || !dirty}>Save changes</Button>}
        <Button variant="secondary" onClick={onClose}>Close</Button>
      </>}>
      {!t && !err && <div className="h-40 rounded-xl bg-slate-50 animate-pulse" />}
      {err && <p role="alert" className="text-xs text-rose-700">{err}</p>}
      {t && (<>
        {lock && <LockNote testId="txn-lock">{lock}</LockNote>}
        <dl className="grid grid-cols-3 gap-3 rounded-xl border border-slate-200 bg-slate-50/60 p-3 text-xs" aria-label="Fixed details">
          <div><dt className="text-ink-tertiary">Amount</dt><dd className="font-semibold text-ink-primary tabular-nums">{money(t.amount, sym, true)}</dd></div>
          <div><dt className="text-ink-tertiary">Date</dt><dd className="font-semibold text-ink-primary">{fmtServerTime(t.actual_date || undefined) || "—"}</dd></div>
          <div><dt className="text-ink-tertiary">Account</dt><dd className="font-semibold text-ink-primary truncate">{t.account || "—"}</dd></div>
          <p className="col-span-3 text-xs text-ink-tertiary">Amount, date and account never change. To fix the amount, use Correct on the ledger.</p>
        </dl>
        {noRight ? (
          // Without "Correct account transactions" the details read as plain text: no greyed boxes (like Orderry).
          <dl aria-label="Details" className="grid grid-cols-1 gap-3 text-xs">
            <div><dt className="text-ink-tertiary">Category</dt><dd className="font-semibold text-ink-primary">{t.cash_flow_item || (t.direction == null ? "Transfers have no category" : "No category")}</dd></div>
            <div><dt className="text-ink-tertiary">Comment</dt><dd className="text-ink-primary whitespace-pre-wrap">{t.comment || "—"}</dd></div>
            <div><dt className="text-ink-tertiary">Tags</dt><dd className="text-ink-primary">{t.tags.length ? t.tags.map((x) => x.name).join(", ") : "—"}</dd></div>
          </dl>
        ) : (<>
        <Field label="Category" htmlFor="txn-cat" hint={t.sale_income ? "Money from a sale can move to another income category only. The move is noted on the Profit & loss." : undefined}>
          <Select id="txn-cat" value={form.cash_flow_item_id} disabled={!t.editable || t.direction == null} onChange={(e) => setForm({ ...form, cash_flow_item_id: e.target.value })}>
            <option value="">{t.direction == null ? "Transfers have no category" : "No category"}</option>
            {cats.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            {/* its current category was switched off: still shown so the value reads right, never offered */}
            {t.cash_flow_item_id && flow.length > 0 && !flow.some((f) => f.id === t.cash_flow_item_id) && (
              <option value={t.cash_flow_item_id} disabled>{`${t.cash_flow_item || "Category"} (switched off)`}</option>
            )}
          </Select>
        </Field>
        <Field label="Comment" htmlFor="txn-comment">
          <Input id="txn-comment" value={form.comment} maxLength={500} disabled={!t.editable} onChange={(e) => setForm({ ...form, comment: e.target.value })} />
        </Field>
        <div>
          <div className="text-xs font-semibold text-ink-secondary mb-1.5">Tags</div>
          {tags.length === 0 && <p className="text-xs text-ink-tertiary">No tags yet. Add them in Settings › Tags.</p>}
          <div className="flex flex-wrap gap-1.5">
            {tags.map((g) => {
              const on = form.tag_ids.includes(g.id);
              return <button key={g.id} type="button" aria-pressed={on} disabled={!t.editable} onClick={() => toggleTag(g.id)}
                className={`h-7 px-2.5 rounded-lg border text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:text-ink-disabled ${on ? "border-primary bg-blue-50 text-primary" : "border-slate-200 bg-white text-ink-secondary hover:bg-slate-50"}`}>{g.name}</button>;
            })}
          </div>
        </div>
        </>)}
        <AttachmentsPanel recordType="transaction" recordId={t.id} initial={t.attachments} removeBlockedReason={t.remove_blocked_reason}
          addBlockedReason={null} canAdd={mayAddFiles} />
        <section aria-label="History" className="space-y-1.5">
          <h3 className="text-sm font-semibold text-ink-primary">History</h3>
          {hist.length === 0 && <p className="text-xs text-ink-tertiary">Not changed since it was recorded.</p>}
          <ol className="space-y-1.5">
            {hist.map((h) => (
              <li key={h.id} className="text-xs rounded-lg border border-slate-100 px-2.5 py-2">
                <div className="text-ink-tertiary">{fmtServerTime(h.at || undefined)} · {h.by || "Someone"}{h.sale_income_recategorised && " · sale income moved"}</div>
                {changeLines(h).map((l) => <div key={l} className="text-ink-primary">{l}</div>)}
              </li>
            ))}
          </ol>
        </section>
      </>)}
    </Drawer>
  );
}
