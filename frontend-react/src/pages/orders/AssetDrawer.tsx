import NameSuggestInput from "../../components/NameSuggestInput";
import Tabs from "../../components/Tabs";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { useEffect, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { balanceView } from "../../lib/balance";
import { sectionCard } from "../../components/Section";
import { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { useClientSearch } from "../../hooks/useClientSearch";
import { confirmDialog } from "../../lib/dialog";
import { money } from "./types";
import { serverDate } from "../../lib/serverTime";
import CustomFields from "../../components/CustomFields";
import { assetNoun } from "../../lib/useTerminology";
import { identifierFields, itemIdentifiers } from "../../lib/assetIdentifiers";
import { example, fieldName, tradeFields, useItemTerms } from "../../lib/itemForm";
import TradeFields from "../../components/TradeFields";
import TeklySelect from "../../components/TeklySelect";
import { CONDITIONS } from "./create/ItemPanel";
import ScanButton from "../../components/ScanButton";
import { assetStatusTone } from "../inventory/statusTone";
import { useFormLayout, LayoutFields, reqStar, missingRequired, has } from "../../lib/formLayout";
import { loadFailed } from "../../lib/notice";
import { MembershipsCard } from "../memberships/shared";
import { MembershipDrawer } from "../memberships/MembershipsView";
import { Badge } from "../../components/Card";
import { takeItemNumber } from "../../components/ItemNumberBox";
import { autoPrintSticker, printItemSticker, type StickerNumber } from "../../lib/itemSticker";

const TABS = ["General", "Work orders", "History"];

type HistOrder = { id: string; order_number?: string; status?: string; total?: number; created_at?: string };
type Asset = { id?: string; owner_type?: string; owner_name?: string; client_id?: string; client_balance?: number;
  asset_type?: string; asset_label?: string; template_key?: string; brand?: string; model?: string; serial?: string; imei?: string; vin?: string; hin?: string; is_generated_serial?: boolean; color?: string; condition?: string; asset_status?: string; custom_data?: Record<string, any>; history?: HistOrder[] };
/* Older moves were logged with the owner as "Client"; the app says "Customer". */
const zoneLabel = (z?: string) => (!z ? "Unknown" : z === "Client" ? "Customer" : z);
const EVENT: Record<string, string> = { create: "Added", owner: "New owner", transfer: "Moved to new owner", number: "Number changed", merge: "Merged", writeoff: "Archived", zone: "Moved" };
type Movement = { event_type?: string; from_zone?: string; to_zone?: string; status_key?: string; note?: string; by?: string; at?: string };
type ClientLite = { id: string; name?: string; phone?: string };
const fmtDate = (s?: string) => serverDate(s)?.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) || "";

// A read-only value: plain label and text, so it doesn't look like a field you can type in.
function F({ l, children }: { l: string; children: ReactNode }) {
  return (
    <div><div className="text-xs font-medium text-ink-secondary mb-1">{l}</div>
      <div className="text-sm font-semibold text-ink-primary">{children}</div></div>
  );
}

export default function AssetDrawer({ woNum, assetId, onClose, onSaved }: { woNum?: string; assetId?: string; onClose: () => void; onSaved?: () => void }) {
  const [a, setA] = useState<Asset>(!assetId ? { owner_type: "client" } : {});
  // Its own trade's fields and words, also in a shop that has since moved to another trade.
  const term = useItemTerms(a.template_key), form = term.form;
  const nav = useNavigate();
  // Open a work order in the work orders hub (it reads ?open=<id>), and close this drawer.
  const openOrder = (id: string) => { onClose(); nav(`/orders?open=${encodeURIComponent(id)}`); };
  const creating = !assetId;
  const [tab, setTab] = useState(0);
  const [moves, setMoves] = useState<Movement[] | null>(null);
  const [plan, setPlan] = useState<string | null>(null);
  useEffect(() => { if (!assetId) return; setMoves(null); api.get<Asset>(`/assets/${assetId}`).then(setA).catch(loadFailed("the asset")); }, [assetId]);
  useEffect(() => {
    if (assetId && tab === 2 && moves === null)
      api.get<{ items: Movement[] }>(`/assets/${assetId}/movements`).then((r) => setMoves(r.items || [])).catch(() => setMoves([]));
  }, [tab, assetId, moves]);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [q, setQ] = useState(""); const [picking, setPicking] = useState(false);
  const set = (k: keyof Asset, v: any) => setA((s) => ({ ...s, [k]: v }));
  const results = useClientSearch<ClientLite>(q, picking);   // opens with the newest clients, searches as you type
  const layout = useFormLayout("device");
  const numbers = (["vin", "hin", "imei", "serial"] as StickerNumber[]).filter((k) => has(a[k]));
  const [saved, setSaved] = useState<StickerNumber[]>([]);   // only saved numbers can be printed
  // The shop's own kinds of number, plus any other this item has, so none is hidden.
  const usual = itemIdentifiers(term.identifier, term.asset), ownNumber = !!usual[0].own;
  const shownIds = [...usual, ...identifierFields(["vin", "hin", "imei", "serial"]).filter((f) => (saved.includes(f.kind as StickerNumber) || has(a[f.kind as StickerNumber])) && !usual.some((u) => u.kind === f.kind))];
  // Generate: the number Tekly gave this new item. Typing over it makes it the item's own serial.
  const [given, setGiven] = useState(""); const [taking, setTaking] = useState(false);
  const isGiven = !!given && a.serial === given;
  async function generate() {
    if (taking) return;
    setTaking(true);
    try {
      const n = await takeItemNumber(a.asset_type);
      setA((s) => (!has(s.serial) || s.serial === given ? { ...s, serial: n } : s)); setGiven(n);
    } catch { setToast("Couldn't get a number. Tap Generate to try again."); }
    setTaking(false);
  }
  useEffect(() => { if (a.id) setSaved((cur) => (cur.length ? cur : numbers)); }, [a.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  async function sticker(k: StickerNumber) {
    try { await printItemSticker(assetId!, k); } catch (e: any) { setToast(e.message || "Couldn't print. Try again."); }
  }
  async function save() {
    const m = missingRequired(layout, { condition: has(a.condition), brand: has(a.brand), model: has(a.model), color: has(a.color),
      identifiers: ownNumber || [a.serial, a.imei, a.vin, a.hin].some(has) }, a.custom_data);
    if (m) { setToast(m); return; }
    const asksNumber = !layout || layout.some((i) => i.key === "identifiers" && i.visible);
    if (creating && asksNumber && !ownNumber && !numbers.length) { setToast("Enter a number, or tap Generate if it has none."); return; }
    setBusy(true);
    try {
      const body = { owner_type: a.owner_type || "client", client_id: (a.owner_type || "client") === "client" ? a.client_id : null,
        asset_type: a.asset_type || (creating && form ? term.groups[0]?.label : undefined), brand: a.brand,
        model: a.model, serial: a.serial, imei: a.imei, vin: a.vin, hin: a.hin, color: a.color, condition: a.condition, custom_data: a.custom_data || {} };
      if (creating) {
        if ((body.owner_type === "client") && !body.client_id) { setToast("Choose a customer first, or set the owner to Company."); setBusy(false); return; }
        const made = await api.post<Asset>(`/assets`, { ...body, generate_number: isGiven });
        if (made?.is_generated_serial) void autoPrintSticker(made.id);
      } else {
        await api.put(`/assets/${assetId}`, body);
      }
      setToast(creating ? "Created" : "Saved"); onSaved?.(); setTimeout(() => onClose(), 700);
    } catch (e: any) { setToast(e.message || "Couldn't save. Check the details and try again."); setBusy(false); }
  }
  async function archive() {
    if (a.asset_status === "written_off") { setToast("Already archived"); return; }
    if (!(await confirmDialog(`Archive this ${assetNoun(a, term).toLowerCase()}? It leaves the lists and its number can be used again. Its jobs stay.`, { danger: true, confirmLabel: "Archive" }))) return;
    setBusy(true);
    try { await api.post(`/assets/${assetId}/write-off`, { note: "Archived from asset drawer" }); setToast("Archived"); setTimeout(() => onClose(), 700); }
    catch (e: any) { setToast(e.message || "Couldn't archive. Try again."); setBusy(false); }
  }
  const title = [a.brand, a.model].filter(Boolean).join(" ") || assetNoun(a, term);
  const isClient = (a.owner_type || "client") === "client";
  const lone = !!form && !form.labels.condition;      // without Condition these two have no neighbor
  const groups = term.groups.map((g) => g.label), group = a.asset_type || (creating ? groups[0] : "");
  // What the shop's form no longer shows but this item holds (the shop moved to another trade) stays in sight.
  const offForm = form && layout ? (["brand", "model", "color", "condition"] as const).filter((k) => has(a[k]) && !layout.some((i) => i.kind === "system" && i.key === k)) : [];
  const E = ({ l, k, mono, scan, req, eg }: { l: string; k: keyof Asset; mono?: boolean; scan?: boolean; req?: string; eg?: string }) => (
    <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">{l}{req && reqStar(layout, req)}</label>
      <div className="flex items-center gap-1.5">
        <input value={(a[k] as string) || ""} onChange={(e) => set(k, e.target.value)} aria-label={l} placeholder={eg} className={`glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary w-full ${mono ? "tabular-nums" : ""}`} />
        {scan && <ScanButton title={`Scan ${l}`} onScan={(code) => set(k, code)} />}
      </div></div>
  );
  const pick = (l: string, k: "asset_type" | "condition", v: string, options: string[], empty?: string) => (
    <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">{l}{reqStar(layout, k)}</label>
      <TeklySelect aria-label={l} value={v} onChange={(e) => set(k, e.target.value)} className="glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary w-full">
        {(empty || !v) && <option value="">{empty || "Choose a type"}</option>}
        {v && !options.includes(v) && <option value={v}>{v}</option>}
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </TeklySelect></div>
  );

  return (
    <Drawer label={creating ? `New ${assetNoun(a, term).toLowerCase()}` : title} onClose={onClose} size="md" z={60} flush
      header={<header className="px-6 pt-4 border-b border-slate-200/90 bg-white">
          <div className="flex items-center gap-2 mb-3">
            <button onClick={onClose} className="flex items-center gap-1.5 text-xs font-semibold text-primary"><M n="arrow_back" c="text-sm" /> {woNum ? `Back to ${woNum}` : "Back"}</button>
            <Badge size="sm">{assetNoun(a, term)}</Badge>
            <div className="flex-1" />
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-full flex items-center justify-center text-ink-tertiary hover:text-ink-primary hover:bg-slate-100"><M n="close" c="text-lg" /></button>
          </div>
          <div className="pb-3">
            <div><div className="text-base font-semibold text-ink-primary">{creating ? `New ${assetNoun(a, term).toLowerCase()}` : title}{!creating && a.color ? ` (${a.color})` : ""}</div><div className="text-xs text-ink-tertiary">{creating ? `Register ${/^[aeiou]/i.test(assetNoun(a, term)) ? "an" : "a"} ${assetNoun(a, term).toLowerCase()}` : (a.owner_name ? `Owned by ${a.owner_name}` : "Company-owned")}</div></div>
          </div>
          <Tabs look="underline" label="Asset sections" className="border-b-0" value={String(tab)} onChange={(id) => setTab(Number(id))}
            tabs={(creating ? [TABS[0]] : TABS).map((t, i) => ({ id: String(i), label: t }))} />
        </header>}
      footer={<>
          <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : creating ? `Create ${assetNoun(a, term).toLowerCase()}` : "Save"}</button>
          <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
          {!creating && <button onClick={archive} disabled={busy} className="ml-auto h-9 px-3 rounded-xl text-xs font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50">Archive {assetNoun(a, term).toLowerCase()}</button>}
      </>}>
        <div className="min-h-full p-6 bg-canvas space-y-4">
          {tab === 0 ? (
            <>
              {/* Memberships: the plan on this boat / vehicle / device (docs/SPEC_memberships.md) */}
              {assetId && a.owner_type === "client" && a.client_id && (
                <MembershipsCard clientId={a.client_id} deviceId={assetId} onOpen={setPlan} />
              )}
              {plan && <MembershipDrawer id={plan} onClose={() => setPlan(null)} />}
              <div className="text-xs font-medium text-ink-secondary">Ownership</div>
              <div className="flex items-center gap-2">
                <div className="flex bg-slate-100 rounded-lg p-0.5 border border-slate-200/60">
                  <button onClick={() => set("owner_type", "company")} className={`hit44 px-3 py-1.5 rounded-md text-xs ${!isClient ? "font-semibold bg-white text-primary shadow-xs" : "font-semibold text-ink-secondary"}`}>Company</button>
                  <button onClick={() => set("owner_type", "client")} className={`hit44 px-3 py-1.5 rounded-md text-xs ${isClient ? "font-semibold bg-white text-primary shadow-xs" : "font-semibold text-ink-secondary"}`}>Customer</button>
                </div>
                <span className="text-xs text-ink-tertiary">{isClient ? "Belongs to a customer" : "Owned by the workshop"}</span>
              </div>
              {isClient && (
                <div className="relative">
                  <div className="text-xs font-medium text-ink-secondary mb-1">Customer</div>
                  {!picking ? (
                    <div className="text-sm font-semibold text-ink-primary flex items-center gap-3">
                      <span className={a.owner_name ? "" : "text-ink-tertiary font-normal"}>{a.owner_name || "No customer"}</span>
                      <button onClick={() => { setPicking(true); setQ(""); }} className="text-xs text-primary font-semibold hover:underline">{a.owner_name ? "Change" : "Choose customer"}</button>
                    </div>
                  ) : (
                    <div className="relative">
                      <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setPicking(false); } }} autoComplete="off" aria-label="Search customers" placeholder="Search customer by name or phone…" className="glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary w-full" />
                      {(results.length > 0 || q.trim()) && (
                        <div className="absolute z-10 left-0 right-0 mt-1 bg-white border border-slate-200 rounded-xl shadow-clay-drawer p-1.5 max-h-72 overflow-y-auto">
                          {!q.trim() && <div className="px-2.5 pt-1 pb-0.5 text-xs text-ink-tertiary">Recent customers</div>}
                          {q.trim() && results.length === 0 && <div className="px-2.5 py-2 text-xs text-ink-tertiary">No customer matches "{q.trim()}"</div>}
                          {results.map((r) => <button key={r.id} onClick={() => { set("client_id", r.id); setA((s) => ({ ...s, owner_name: r.name })); setPicking(false); }} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-blue-50/60 text-sm"><span className="font-semibold text-ink-primary">{r.name}</span><span className="text-ink-tertiary font-mono text-xs">{r.phone}</span></button>)}
                        </div>
                      )}
                      <button onClick={() => setPicking(false)} className="absolute right-2 top-2.5 text-xs text-ink-tertiary">Cancel</button>
                    </div>
                  )}
                </div>
              )}
              <div className="grid grid-cols-2 gap-3">
                {isClient && a.client_id && (() => { const bv = balanceView(a.client_balance); return (
                  <F l="Customer balance">{a.client_balance != null
                    ? <>{money(bv.amount)} <span className={`text-xs font-semibold ${bv.className}`}>({bv.label})</span></>
                    : <span className="text-ink-tertiary font-normal">Not available</span>}</F>
                ); })()}
                <F l="Status">
                  {(() => { const tone = a.asset_status === "written_off" ? { cls: "bg-slate-100 text-ink-secondary border-slate-200/70", dot: "bg-slate-400", label: "Archived" } : assetStatusTone(a.asset_status); return (
                    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border ${tone.cls}`}><span className={`w-1.5 h-1.5 rounded-full ${tone.dot}`} />{tone.label}</span>
                  ); })()}
                </F>
              </div>
              <div className="text-xs font-medium text-ink-secondary">Details</div>
              {/* Built-in and custom fields in the order set in Settings → Forms → Customize. */}
              <LayoutFields layout={layout} blocks={{
                asset_type: { half: true, el: form ? pick("Type", "asset_type", group, groups) : E({ l: "Type", k: "asset_type" }) },
                condition: { half: true, el: form ? pick("Condition", "condition", a.condition || "", CONDITIONS, "Not set") : E({ l: "Condition", k: "condition", req: "condition" }) },
                brand: { half: true, el: <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">{fieldName(form, "brand", "Brand")}{reqStar(layout, "brand")}</label>
                  <NameSuggestInput field="brand" group={(a.asset_type as string) || undefined} template={(a.template_key as string) || undefined} value={(a.brand as string) || ""} onChange={(v) => set("brand", v)} placeholder={example(form, "brand", "")} className="glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary w-full" /></div> },
                model: { half: !lone, el: ownNumber ? E({ l: fieldName(form, "model", "Model"), k: "model", req: "model", eg: example(form, "model", "") }) : <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Model{reqStar(layout, "model")}</label>
                  <NameSuggestInput field="model" brand={(a.brand as string) || ""} group={(a.asset_type as string) || undefined} template={(a.template_key as string) || undefined} value={(a.model as string) || ""} onChange={(v) => set("model", v)} placeholder={example(form, "model", "")} className="glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary w-full" /></div> },
                identifiers: { el: <div className="grid grid-cols-2 gap-3">{shownIds.map((f) =>
                  <div key={f.kind}>{E({ l: f.label, k: f.kind as keyof Asset, mono: true, scan: true, req: ownNumber ? undefined : "identifiers", eg: ownNumber && creating ? "Leave blank" : undefined })}</div>)}
                  {creating && ownNumber && !numbers.length && <p className="col-span-2 text-xs text-ink-tertiary">Leave it blank and it gets the next number when you save.</p>}
                  {creating && !ownNumber && (isGiven || !numbers.length) && <div className="col-span-2 flex flex-wrap items-center gap-2">
                    <button type="button" onClick={generate} aria-busy={taking} className="h-9 shrink-0 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-ink-primary hover:bg-slate-50">Generate</button>
                    <span role="status" className="text-xs text-ink-tertiary">{isGiven ? <><span className="sr-only">{given}. </span>Teckli's number for this item. Tap again for a different one.</> : "No number on it? Teckli gives it one."}</span></div>}
                  {!creating && saved.length > 0 && <div className="col-span-2 flex flex-wrap items-center gap-2">
                    {saved.map((k) => <button type="button" key={k} onClick={() => sticker(k)} className="flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold text-ink-primary hover:bg-slate-50">
                      <M n="qr_code_2" c="text-sm text-ink-tertiary" />Print {k === "serial" ? (a.is_generated_serial || ownNumber ? "number" : "serial") : k.toUpperCase()} sticker</button>)}
                  </div>}</div> },
                color: { half: !lone, el: E({ l: "Color", k: "color", req: "color", eg: form ? example(form, "color", "") : undefined }) },
              }} custom={(ids) => <CustomFields entity="device" only={ids} bare={!!ids} value={a.custom_data || {}} onChange={(cd) => set("custom_data", cd)} creating={creating} inputSize="sm" />} />
              {offForm.length > 0 && <div className="grid grid-cols-2 gap-3">{offForm.map((k) => <div key={k}>{E({ l: fieldName(form, k, k[0].toUpperCase() + k.slice(1)), k })}</div>)}</div>}
              <TradeFields look="drawer" fields={tradeFields(form, group, a.custom_data, layout)} value={a.custom_data || {}} onChange={(cd) => set("custom_data", cd)} />
              {woNum && (<>
                <div className="text-xs font-medium text-ink-secondary">Active work order</div>
                {/* Opened from this work order, so going back is the way to open it. */}
                <button type="button" onClick={onClose} className={`${sectionCard} w-full text-left p-3.5 flex items-center gap-3 hover:border-slate-300 transition-colors`}><div className="flex-1"><div className="text-xs font-semibold text-ink-primary">{woNum}</div><div className="text-xs text-ink-tertiary">Linked to this {assetNoun(a, term).toLowerCase()}</div></div><M n="chevron_right" c="text-ink-tertiary text-base" /></button>
              </>)}
            </>
          ) : null}

          {tab === 1 && (
            (a.history && a.history.length > 0)
              ? <div className={`${sectionCard} overflow-hidden`}>
                  <div className="grid grid-cols-[1fr_auto_auto] gap-3 px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-tertiary"><span>Work order</span><span className="text-right">Total</span><span className="text-right">Date</span></div>
                  <div className="divide-y divide-slate-100">
                    {a.history.map((o) => (
                      <button type="button" key={o.id} onClick={() => openOrder(o.id)} aria-label={`Open work order ${o.order_number || ""}`.trim()} className="w-full text-left grid grid-cols-[1fr_auto_auto] gap-3 px-4 py-2.5 items-center text-xs hover:bg-slate-50 transition-colors">
                        <div><span className="font-semibold text-ink-primary font-mono">{o.order_number || o.id.slice(0, 8)}</span>{o.status && <Badge size="sm" className="ml-2 capitalize">{o.status.replace(/_/g, " ")}</Badge>}</div>
                        <span className="text-right tabular-nums font-semibold text-ink-primary">{money(o.total ?? 0)}</span>
                        <span className="text-right text-ink-tertiary whitespace-nowrap">{fmtDate(o.created_at)}</span>
                      </button>
                    ))}
                  </div>
                </div>
              : <p className="text-xs text-ink-tertiary">No work orders reference this {assetNoun(a, term).toLowerCase()} yet.</p>
          )}

          {tab === 2 && (
            moves === null
              ? <p className="text-xs text-ink-tertiary">Loading history…</p>
              : moves.length === 0
                ? <EmptyState size="inline" title="No lifecycle events logged yet." />
                : <div className={`${sectionCard} divide-y divide-slate-100`}>
                    {moves.map((m, i) => (
                      <div key={i} className="px-4 py-3">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-ink-primary first-letter:uppercase">{EVENT[m.event_type || ""] || (m.event_type || "event").replace(/_/g, " ")}{m.status_key ? ` · ${m.status_key}` : ""}</div>
                          {(m.from_zone || m.to_zone) && <div className="text-xs text-ink-secondary break-all">{m.event_type === "number" ? `${m.from_zone || "None"} → ${m.to_zone || "None"}` : `${zoneLabel(m.from_zone)} → ${zoneLabel(m.to_zone)}`}</div>}
                          {m.note && <div className="text-xs text-ink-tertiary">{m.note}</div>}
                          <div className="text-xs text-ink-tertiary mt-0.5">{m.by ? `${m.by} · ` : ""}{fmtDate(m.at)}</div>
                        </div>
                      </div>
                    ))}
                  </div>
          )}
        </div>
        {toast && <div className="absolute bottom-16 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-drawer">{toast}</div>}
    </Drawer>
  );
}
