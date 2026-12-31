import { parseMoneyInput } from "../../lib/moneyInput";
import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { LABEL, Segments } from "./jobSheet";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import AuthedImage from "../../components/AuthedImage";
import { confirmDialog, promptDialog } from "../../lib/dialog";
import { fileForUpload } from "../../lib/media";
import { useMe } from "../../context/Me";
import { currencySymbol, money } from "./types";
import { flashDelivery, type Flash } from "../../lib/delivery";
import { DAY, fmtAt, useShopTz } from "../../lib/shopTime";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { Badge, type BadgeTone } from "../../components/Card";

/* Recommendations on a job: the extra work the technician thinks the customer should do.
   Staff add them here (title, price, why, urgency, photo), send them to the customer's
   tracking page, and see what the customer decided. Every item shows where it stands:
   Draft → Sent → Added to the job, or Saved for later. A phone "yes" can be recorded by
   someone allowed to (it's logged with their name). */

export type RecRow = {
  id: string; title: string; note?: string | null; kind?: string; qty?: number; unit_price?: number; line_total?: number; priced?: boolean;
  status: "draft" | "sent" | "approved" | "declined" | string; urgency?: "now" | "soon" | null;
  media_data?: string | null; media_url?: string | null; order_item_id?: string | null; source?: string;
  decline_reason?: string | null; remind_after?: string | null; decided_by_name?: string | null; decided_at?: string | null;
};
type Item = { id: string; name: string };

const URGENCY_LABEL: Record<string, string> = { now: "Needs it now", soon: "Soon" };
const STATUS: Record<string, { label: string; tone: BadgeTone }> = {
  draft: { label: "Draft", tone: "neutral" },
  sent: { label: "Waiting for the customer", tone: "info" },
  approved: { label: "Added to the job", tone: "success" },
  declined: { label: "Saved for later", tone: "warning" },
};

// Proof photos: the shared shrink and per-file limit (lib/media.ts, PERF-22).
const shrinkPhoto = fileForUpload;

export default function RecommendationsPanel({ orderId, items, locked, onFlash, onChanged }: {
  orderId: string; items: Item[]; locked?: boolean; onFlash: Flash; onChanged?: () => void;
}) {
  const { can: allowed } = useMe();
  const prices = allowed("can_view_item_prices");
  const tz = useShopTz();
  const can = (code: string) => !locked && allowed(code);   // a locked job reads as plain text
  const [recs, setRecs] = useState<RecRow[] | null>(null);
  const [form, setForm] = useState<null | { title: string; price: string; qty: string; kind: string; urgency: string; note: string; photo: string | null; item: string }>(null);
  const [busy, setBusy] = useState(false);
  const [enabled, setEnabled] = useState(true);

  const load = () => api.get<any>(`/orders/${orderId}/recommendations`).then((r) => setRecs(r.items || [])).catch(() => setRecs([]));
  useEffect(() => { load(); }, [orderId]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { api.get<any>("/staff/public-pages").then((c) => setEnabled(c?.oe_allow_recommend !== false)).catch(() => { /* silent: defaults to enabled */ }); }, []);

  // ok: a fixed sentence, or (for sends) read the server's delivery result, so the screen never
  // says "sent" when email/text isn't set up or the customer has no contact.
  async function call(fn: () => Promise<any>, ok?: string | ((r: any) => void)) {
    setBusy(true);
    try { const r = await fn(); if (typeof ok === "function") ok(r); else if (ok) onFlash(ok); await load(); onChanged?.(); }
    catch (e: any) { onFlash(e?.message || "Couldn't do that"); }
    finally { setBusy(false); }
  }

  // The price as typed ("12,50" is 12.5); null when it can't be read, so nothing different is saved.
  const priceOf = (raw: string) => (raw.trim() ? parseMoneyInput(raw) : 0);
  async function save() {
    if (!form || !form.title.trim() || priceOf(form.price) === null) return;
    await call(async () => {
      await api.post(`/orders/${orderId}/recommendations`, {
        title: form.title.trim(), note: form.note.trim() || null, kind: form.kind,
        ...(prices ? { unit_price: priceOf(form.price) ?? 0 } : {}), qty: Number(form.qty) || 1,
        urgency: form.urgency || null, media_data: form.photo, order_item_id: form.item || null,
      });
      setForm(null);
    }, "Recommendation saved as a draft");
  }

  const unpriced = (r: RecRow) => !(r.priced ?? !!r.unit_price);
  // Nothing goes to the customer without a price unless the sender means it.
  const sendAnyway = async (list: RecRow[]) => {
    const none = list.filter(unpriced);
    return !none.length || await confirmDialog(`${none.length === 1 ? `"${none[0].title}" has` : `${none.length} of them have`} no price yet. The customer will see it at ${money(0)}.`,
      { title: "Send without a price?", confirmLabel: "Send anyway" });
  };
  async function addPrice(r: RecRow) {
    const raw = await promptDialog(`Price for ${r.title}`, { title: "Add a price", confirmLabel: "Save" });
    if (raw === null || !raw.trim()) return;
    const price = parseMoneyInput(raw);
    if (price === null) { onFlash("Type the price like 12.50"); return; }
    await call(() => api.patch(`/orders/${orderId}/recommendations/${r.id}`, { unit_price: price }), "Price saved");
  }

  const drafts = (recs || []).filter((r) => r.status === "draft");
  const order = ["draft", "sent", "declined", "approved"];
  const sorted = [...(recs || [])].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));

  return (
    <section aria-label="Recommended to the customer" className="mt-7 border-t border-hairline pt-6">
      <h3 className="text-base font-semibold text-ink-primary">Recommended to the customer</h3>
      <p className="mt-1 text-label text-ink-tertiary">{recs && !recs.length && locked ? "Nothing was recommended on this job." : "Extra work the customer can choose from their phone."}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2 empty:hidden">
        {can("can_recommend") && !form && <ControlButton className="max-sm:h-11" icon={<M n="add" c="text-base text-ink-tertiary" />} onClick={() => setForm({ title: "", price: "", qty: "1", kind: "service", urgency: "", note: "", photo: null, item: "" })}>Add</ControlButton>}
        {drafts.length > 1 && can("can_publish_recommend") && (
          <ControlButton className="max-sm:h-11" disabled={busy} onClick={async () => { if (await sendAnyway(drafts)) await call(() => api.post(`/orders/${orderId}/recommendations/publish-all`, {}), (r) => flashDelivery(onFlash, r?.delivery, `${Array.isArray(r?.published) ? r.published.length : (r?.published ?? drafts.length)} shown on the customer's tracking page`)); }}>Send all {drafts.length}</ControlButton>
        )}
      </div>
      {!enabled && (
        <div className="mt-3 text-label text-amber-800">Customers can't see recommendations: they're switched off in Settings › Public pages.</div>
      )}

      {form && !locked && (() => {
        const price = priceOf(form.price);
        const total = (price ?? 0) * (Math.max(1, Number(form.qty) || 1));
        const photoInput = <input type="file" accept="image/*" capture="environment" className="hidden" onChange={async (e) => { const f = e.target.files?.[0]; if (f) { const photo = await shrinkPhoto(f); setForm((cur) => cur && { ...cur, photo }); } }} />;
        return (
          <div className="mt-4 overflow-hidden rounded-md border border-slate-200 bg-white">
            {/* What and why read like a note to the customer, with the photo as proof beside it. */}
            <div className="flex gap-4 px-5 pt-5">
              <div className="min-w-0 flex-1">
                <input autoFocus value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="Replace the swollen battery" aria-label="Recommendation"
                  className="w-full bg-transparent text-base font-semibold text-ink-primary placeholder:text-ink-tertiary/70 placeholder:font-medium outline-none" />
                <textarea value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} rows={2} placeholder="Why, in plain words for the customer. e.g. The battery is swollen and pushing on the screen." aria-label="Why"
                  className="mt-1.5 w-full resize-none bg-transparent text-sm leading-relaxed text-ink-secondary placeholder:text-ink-tertiary/70 outline-none" />
              </div>
              {form.photo
                ? <div className="relative h-20 w-20 shrink-0">
                    <img src={form.photo} alt="Photo for the customer" className="h-20 w-20 rounded-md object-cover ring-1 ring-slate-200" />
                    <button type="button" aria-label="Remove photo" onClick={() => setForm({ ...form, photo: null })}
                      className="absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full bg-white text-ink-secondary shadow ring-1 ring-slate-200 hover:text-rose-600"><M n="close" c="text-sm" /></button>
                  </div>
                : <label className="grid h-20 w-20 shrink-0 cursor-pointer place-content-center justify-items-center gap-1 rounded-md border border-dashed border-slate-300 text-ink-tertiary transition hover:border-primary/40 hover:bg-slate-50 hover:text-primary">
                    <M n="photo_camera" c="text-lg" /><span className="text-xs font-medium">Add photo</span>{photoInput}
                  </label>}
            </div>

            <div className="mt-4 flex flex-wrap items-end gap-x-2.5 gap-y-3 border-t border-hairline px-5 py-4">
                {prices && <label className="block">
                  <span className={LABEL}>Price</span>
                  <span className="flex h-[34px] w-28 items-center rounded-md border border-slate-200 max-sm:h-11 bg-white px-3 focus-within:border-primary/50 focus-within:ring-2 focus-within:ring-primary/15">
                    <span className="text-sm text-ink-tertiary">{currencySymbol()}</span>
                    <input inputMode="decimal" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value.replace(/[^\d.,\s]/g, "") })} placeholder="0" aria-label="Price"
                      aria-invalid={price === null} aria-describedby={price === null ? "rec-price-why" : undefined}
                      className="ml-1 w-full min-w-0 bg-transparent text-sm font-medium tabular-nums text-ink-primary outline-none" />
                  </span>
                </label>}
                <div>
                  <span className={LABEL}>Qty</span>
                  <span className="flex h-[34px] items-center rounded-md border max-sm:h-11 border-slate-200 bg-white">
                    <button type="button" aria-label="Decrease quantity" onClick={() => setForm({ ...form, qty: String(Math.max(1, (Number(form.qty) || 1) - 1)) })} className="grid h-full w-8 place-items-center max-sm:w-11 text-ink-tertiary hover:text-ink-primary"><M n="remove" c="text-sm" /></button>
                    <input inputMode="numeric" value={form.qty} onChange={(e) => setForm({ ...form, qty: e.target.value.replace(/\D/g, "") })} aria-label="Qty"
                      className="w-7 bg-transparent text-center text-sm font-medium tabular-nums text-ink-primary outline-none" />
                    <button type="button" aria-label="Increase quantity" onClick={() => setForm({ ...form, qty: String((Number(form.qty) || 1) + 1) })} className="grid h-full w-8 place-items-center max-sm:w-11 text-ink-tertiary hover:text-ink-primary"><M n="add" c="text-sm" /></button>
                  </span>
                </div>
                <div><span className={LABEL}>Type</span><Segments label="Type" value={form.kind} onChange={(kind) => setForm({ ...form, kind })}
                  options={[{ v: "service", t: "Service" }, { v: "product", t: "Product" }, { v: "custom", t: "Other" }]} /></div>
              <div><span className={LABEL}>How urgent</span><Segments label="How urgent" value={form.urgency} onChange={(urgency) => setForm({ ...form, urgency })}
                options={[{ v: "", t: "Not urgent" }, { v: "soon", t: "Soon" }, { v: "now", t: "Needs it now" }]} /></div>
              {items.length > 1 && (
                <label className="flex basis-full items-center gap-2 text-label text-ink-secondary">For
                  <TeklySelect value={form.item} onChange={(e) => setForm({ ...form, item: e.target.value })} aria-label="Which item"
                    className="glass-input text-ink-primary">
                    <option value="">The whole job</option>{items.map((it) => <option key={it.id} value={it.id}>{it.name}</option>)}
                  </TeklySelect>
                </label>
              )}
            </div>

            <div className="flex items-center flex-wrap gap-3 border-t border-hairline px-5 py-3.5">
              <ControlButton variant="main" className="max-sm:h-11" disabled={busy || !form.title.trim() || price === null} onClick={save}>Save draft</ControlButton>
              <ControlButton className="max-sm:h-11" onClick={() => setForm(null)}>Cancel</ControlButton>
              {price === null && <span id="rec-price-why" role="status" className="text-label text-rose-600">Type the price like 12.50</span>}
              {prices && <div className="min-w-0 text-label text-ink-tertiary">
                Customer sees <span className="ml-0.5 text-sm font-semibold tabular-nums text-ink-primary">{money(total)}</span>
                {(Number(form.qty) || 1) > 1 && <span className="ml-1 tabular-nums">({form.qty} × {money(price ?? 0)})</span>}
              </div>}
            </div>
          </div>
        );
      })()}

      <div className="mt-3">
        {recs === null && <div className="text-label text-ink-tertiary">Loading…</div>}
        <ul className="divide-y divide-hairline">
          {sorted.map((r) => {
            const st = STATUS[r.status] || STATUS.draft;
            const total = r.line_total ?? (r.qty || 1) * (r.unit_price || 0);
            const itemName = r.order_item_id ? items.find((it) => it.id === r.order_item_id)?.name : null;
            return (
              <li key={r.id} className="flex gap-3 py-3">
                {r.media_url && <AuthedImage src={r.media_url} alt="" className="h-12 w-12 shrink-0 rounded object-cover border border-slate-200" />}
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-sm font-medium text-ink-primary">{r.title}</span>
                    <Badge tone={st.tone} size="sm">{st.label}</Badge>
                    {r.urgency && <Badge tone={r.urgency === "now" ? "warning" : "neutral"} size="sm">{URGENCY_LABEL[r.urgency]}</Badge>}
                    {r.source === "checklist" && <Badge size="sm">From checklist</Badge>}
                  </div>
                  {r.note && <p className="mt-0.5 text-label text-ink-secondary">{r.note}</p>}
                  <p className="mt-0.5 text-label text-ink-tertiary">
                    {[itemName ? `For ${itemName}` : null,
                      r.status === "approved" && r.decided_by_name ? `Confirmed by ${r.decided_by_name}${r.decided_at ? `, ${fmtAt(r.decided_at, tz, DAY)}` : ""}` : null,
                      r.status === "declined" && r.remind_after ? `Raise again after ${fmtAt(r.remind_after, tz, DAY)}` : null].filter(Boolean).join(", ")}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    {(r.status === "draft" || r.status === "sent") && can("can_recommend") && (
                      <TeklySelect value={r.urgency || ""} disabled={busy} onChange={(e) => call(() => api.patch(`/orders/${orderId}/recommendations/${r.id}`, { urgency: e.target.value || null }))}
                        aria-label={`How urgent ${r.title} is`} className="glass-input text-ink-primary">
                        <option value="">Not urgent</option><option value="soon">Soon</option><option value="now">Needs it now</option>
                      </TeklySelect>
                    )}
                    {r.status === "draft" && prices && unpriced(r) && can("can_recommend") && (
                      <button disabled={busy} aria-label={`Add a price for ${r.title}`} onClick={() => void addPrice(r)} className={controlClass("plain", false, "max-sm:h-11")}>Add price</button>
                    )}
                    {r.status === "draft" && can("can_publish_recommend") && (
                      <button disabled={busy} onClick={async () => { if (await sendAnyway([r])) await call(() => api.post(`/orders/${orderId}/recommendations/${r.id}/publish`, {}), (res) => flashDelivery(onFlash, res?.delivery, "Shown on the customer's tracking page")); }}
                        className={controlClass("plain", false, "max-sm:h-11")}>Send to customer</button>
                    )}
                    {r.status === "sent" && can("can_publish_recommend") && (
                      <button disabled={busy} onClick={() => call(() => api.post(`/orders/${orderId}/recommendations/${r.id}/unpublish`, {}), "Taken back to draft")}
                        className={controlClass("plain", false, "max-sm:h-11")}>Unsend</button>
                    )}
                    {(r.status === "sent" || r.status === "declined" || r.status === "draft") && can("can_approve_rec_for_customer") && can("can_edit_tickets") && (
                      <button disabled={busy} onClick={async () => {
                        const name = await promptDialog("Who said yes? (the customer's name)", { title: "Customer said yes", confirmLabel: prices ? `Add ${money(total)} to the job` : "Add to the job" });
                        if (name === null) return;
                        await call(() => api.post(`/orders/${orderId}/recommendations/${r.id}/approve-for-customer`, { how: "phone", customer_name: name || null }), `${r.title} added to the job`);
                      }} className={controlClass("plain", false, "max-sm:h-11")}>Customer said yes</button>
                    )}
                    {r.status !== "approved" && can("can_recommend") && (
                      <button disabled={busy} aria-label={`Delete ${r.title}`} onClick={async () => {
                        if (!(await confirmDialog(`Delete "${r.title}"?`, { title: "Delete recommendation", confirmLabel: "Delete", danger: true }))) return;
                        await call(() => api.del(`/orders/${orderId}/recommendations/${r.id}`), "Deleted");
                      }} className="hit44 h-[34px] rounded-md px-2 text-sm font-medium text-ink-tertiary hover:text-rose-600">Delete</button>
                    )}
                  </div>
                </div>
                <div className="text-right">
                  {unpriced(r) ? <div className="text-label text-ink-tertiary">No price yet</div>
                    : prices && <div className="text-sm font-medium tabular-nums text-ink-primary">{money(total)}</div>}
                  {(r.qty || 1) > 1 && !prices && <div className="text-label tabular-nums text-ink-tertiary">Qty {r.qty}</div>}
                  {(r.qty || 1) > 1 && prices && !unpriced(r) && <div className="text-label tabular-nums text-ink-tertiary">{r.qty} × {money(r.unit_price || 0)}</div>}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
