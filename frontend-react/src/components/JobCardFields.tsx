import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { isStaleOrder, patchOrderHeader } from "../pages/orders/orderVersion";
import { controlClass } from "./ControlButton";
import CustomFields from "./CustomFields";

// The work order's own form fields (Passcode, Accessories…) on the job card, editable after intake.
// Shows the fields the form puts on the job card (Settings → Forms → Customize → "Shows on"), plus
// any marked "Before closing" — those must be fillable here or the order could never be closed.
type LayoutItem = { ref: string; kind: string; key: string; label: string; visible: boolean; require?: string; field?: any; of_item?: boolean };

// A role without "Edit work orders" reads the values as text (owner 24 Dec 2026: hidden, not greyed).
const asText = (v: any) => v === true ? "Yes" : v === false ? "No" : Array.isArray(v) ? (v.length ? v.join(", ") : "—")
  : v == null || String(v).trim() === "" ? "—" : String(v);

export default function JobCardFields({ orderId, typeId, value, onSaved, onFlash, onStale, readOnly, hasCode = false, passcode, sheet = false }: {
  orderId: string; typeId?: string | null; value?: Record<string, any> | null;
  onSaved: (v: Record<string, any>) => void; onFlash: (m: string) => void;
  onStale?: () => void;   // someone else saved the job first: reload it
  readOnly?: boolean;
  hasCode?: boolean;      // the item has an unlock code: the form's own passcode field counts as filled in
  /** On an open job: no box of its own, the sheet's sizes. */ sheet?: boolean;
  passcode?: ReactNode;   // the item's locked passcode, shown where the form asks for it. None when there is no item.
}) {
  const [layout, setLayout] = useState<LayoutItem[] | null>(null);
  const [draft, setDraft] = useState<Record<string, any>>(value || {});
  const [busy, setBusy] = useState(false);
  useEffect(() => { setDraft(value || {}); }, [value]);
  useEffect(() => {
    if (!typeId) { setLayout(null); return; }
    api.get<{ items: LayoutItem[] }>(`/forms/layout?form=order&type_id=${typeId}`).then((r) => setLayout(r.items || [])).catch(() => setLayout(null));
  }, [typeId]);
  if (!typeId || !layout) return null;

  // A field about the item, in a shop that keeps none, shows only on a job that has an answer in it.
  const onCard = (i: LayoutItem) => (!i.of_item || !!(value || {})[i.key]) && (i.require === "close" || i.field?.show_on_job_card !== false);
  const ids = layout.filter((i) => i.visible && (i.kind === "custom" || i.kind === "header") && onCard(i)).map((i) => i.ref.slice(3));
  // A section heading with nothing under it on the card would just be noise.
  const shown = ids.filter((id, n) => {
    const it = layout.find((i) => i.ref === `cf:${id}`);
    return it?.kind !== "header" || (n + 1 < ids.length && layout.find((i) => i.ref === `cf:${ids[n + 1]}`)?.kind !== "header");
  });
  if (!shown.some((id) => layout.find((i) => i.ref === `cf:${id}`)?.kind === "custom")) return null;
  const closeIds = layout.filter((i) => i.require === "close" && i.kind === "custom").map((i) => i.ref.slice(3));
  const codeField = passcode ? shown.map((id) => layout.find((i) => i.ref === `cf:${id}`)).find((i) => i?.field?.locked_code) : undefined;
  const dirty = JSON.stringify(draft) !== JSON.stringify(value || {});

  async function save() {
    setBusy(true);
    try {
      // WO-03: sent with the job's version; refused (409) if someone else saved the job first.
      const r = await patchOrderHeader<{ custom_data: Record<string, any> }>(orderId, `/orders/${orderId}/custom-data`, { custom_data: draft });
      onSaved(r.custom_data); onFlash("Details saved");
    } catch (e: any) {
      if (isStaleOrder(e)) { onFlash(e.message); onStale?.(); }
      else onFlash(`Failed: ${e.message}`);
    } finally { setBusy(false); }
  }

  const box = sheet ? "mt-6 space-y-4" : "p-4 rounded-xl bg-slate-50/80 border border-slate-200 space-y-3";
  const head = sheet ? "text-sm font-medium text-ink-primary" : "text-xs font-semibold text-ink-tertiary";
  if (readOnly) {
    const items = shown.map((id) => layout.find((i) => i.ref === `cf:${id}`)).filter(Boolean) as LayoutItem[];
    return (
      <div className={box}>
        <span className={head}>Details</span>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3">
          {items.map((i) => i.kind === "header"
            ? <p key={i.ref} className="sm:col-span-2 text-xs font-semibold text-ink-secondary pt-1">{i.label}</p>
            : <div key={i.ref}><div className={sheet ? "mb-1 text-label text-ink-tertiary" : "text-xs font-medium text-ink-secondary mb-1.5"}>{i.field?.field_label || i.label}</div>
                <div className="text-sm text-ink-primary break-words">{i.field?.locked_code ? (hasCode ? "Locked on the item" : (value || {})[i.field.field_key || i.key] ? "\u2022\u2022\u2022\u2022" : "—")
                  : asText((value || {})[i.field?.field_key || i.key])}</div></div>)}
        </div>
      </div>
    );
  }

  return (
    <div className={box}>
      <div className="flex items-center justify-between">
        <span className={head}>Details</span>
        {dirty && <button type="button" disabled={busy} onClick={save} className={sheet ? controlClass("main", false, "max-sm:h-11") : "hit44 px-3 min-h-8 py-1 rounded-xl bg-primary text-white text-xs font-semibold disabled:opacity-60"}>{busy ? "Saving…" : "Save"}</button>}
      </div>
      {codeField && (
        <div role="group" aria-label={codeField.label}>
          <p className="text-xs font-semibold text-ink-secondary">{codeField.label}{codeField.require === "close" && !hasCode
            && <span className="ml-1.5 rounded bg-amber-50 px-1.5 py-px text-xs font-semibold text-amber-700">Needed to close</span>}</p>
          {passcode}
        </div>
      )}
      <CustomFields typeId={typeId} only={shown} bare closeIds={closeIds} value={draft} onChange={setDraft} creating={false} held={hasCode} codeHere={!passcode} />
    </div>
  );
}
