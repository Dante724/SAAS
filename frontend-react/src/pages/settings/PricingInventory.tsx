import { useEffect, useState, type ReactNode } from "react";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import Switch from "../../components/Switch";
import { SettingRow, NumField } from "../../components/SettingRow";
import { clickable } from "../../lib/clickable";
import SaveFooter from "../../components/SaveFooter";
import { ErrorState } from "../../components/EmptyState";

/* Settings › Pricing and Settings › Inventory & warehouses. Same endpoints as before
   (/pricing/types, /pricing/defaults, /staff/inventory-settings, /settings/warehouses);
   adding or editing a price level / warehouse still opens the hub's editor drawer. */

const inp = "glass-input h-9 w-full rounded-xl px-3 text-sm text-ink-primary";
const addBtn = buttonClass("primary", "md");

// `actions` sit under the title on the left, main action first.
function Card({ title, hint, actions, children }: { title: string; hint?: string; actions?: ReactNode; children?: ReactNode }) {
  return (
    <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card">
      <div className="px-5 pt-4 pb-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>{hint && <p className="text-xs text-ink-tertiary">{hint}</p>}
          {actions && <div className="mt-3 flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
      </div>
      {children && <div className="px-5 pb-5">{children}</div>}
    </section>
  );
}
function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="block text-sm font-medium text-ink-primary mb-1.5">{label}</span>
      {children}
      {hint && <span className="block text-xs text-ink-tertiary mt-1">{hint}</span>}
    </label>
  );
}
function Seg({ value, set, opts }: { value: string; set: (v: string) => void; opts: [string, string][] }) {
  return (
    <div className="inline-flex rounded-xl bg-slate-100 p-1">
      {opts.map(([v, l]) => (
        <button key={v} type="button" onClick={() => set(v)} aria-pressed={value === v}
          className={`hit44 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${value === v ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>{l}</button>
      ))}
    </div>
  );
}
// The save bar at the end of the form: a normal bar in the page (never floating over the fields).
function SaveBar({ dirty, busy, onSave, onDiscard }: { dirty: boolean; busy: boolean; onSave: () => void; onDiscard: () => void }) {
  return (
    <div className="mt-4 rounded-2xl border border-slate-200/90 bg-white shadow-clay-sm">
      <SaveFooter dirty={dirty} busy={busy} onSave={onSave} onDiscard={onDiscard} saveLabel="Save changes" />
    </div>
  );
}

const pct = (markup: number) => (100 + markup === 0 ? 0 : (markup / (100 + markup)) * 100);

export function PricingPage({ types, currency, onAdd, onEdit, onDelete, tiers }: {
  types: any[] | null | undefined; currency: string; onAdd?: () => void; onEdit: (t: any) => void; onDelete: (t: any) => void; tiers: ReactNode;
}) {
  const [d, setD] = useState<any>(null);
  const [orig, setOrig] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [cost, setCost] = useState("100");
  const [showTiers, setShowTiers] = useState(false);
  // A failed load keeps `d` empty: blanks shown as settings were saved over the shop's real ones.
  const [failed, setFailed] = useState(false);
  const load = () => { setFailed(false); api.get<any>("/pricing/defaults").then((r) => { setD(r || {}); setOrig(JSON.stringify(r || {})); }).catch(() => setFailed(true)); };
  useEffect(() => { load(); }, []);
  const set = (k: string, v: any) => setD((s: any) => ({ ...s, [k]: v }));
  const dirty = !!d && JSON.stringify(d) !== orig;
  const list = types || [];
  const cur = currency || "$";
  const c = Number(cost) || 0;
  const floor = Number(d?.min_margin_pct) || 0;
  const guard = d?.margin_guard || "off";

  async function save() {
    setBusy(true); setMsg(null);
    try {
      await api.put("/pricing/defaults", {
        price_type_tickets_id: d.price_type_tickets_id || null, price_type_sales_id: d.price_type_sales_id || null,
        price_type_invoices_id: d.price_type_invoices_id || null,
        price_decimals: d.price_decimals === "" || d.price_decimals == null ? null : Number(d.price_decimals),
        min_margin_pct: Number(d.min_margin_pct) || 0, margin_guard: d.margin_guard || "off",
        discount_approval_pct: Number(d.discount_approval_pct) || 0,
      });
      setOrig(JSON.stringify(d)); setMsg("Saved");
      setTimeout(() => setMsg(null), 1800);
    } catch (e: any) { setMsg(e?.message || "Couldn't save"); } finally { setBusy(false); }
  }

  const docPick = (k: string, label: string) => (
    <Field key={k} label={label}>
      <TeklySelect value={d?.[k] || ""} onChange={(e) => set(k, e.target.value)} className={inp}>
        <option value="">Standard price</option>{list.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
      </TeklySelect>
    </Field>
  );

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-base font-semibold text-ink-primary">Pricing</h2>
        <p className="text-xs text-ink-tertiary">How parts are priced from their cost, and the guardrails that stop a job from losing money.</p>
      </div>
      {msg && <div className={`text-xs ${msg === "Saved" ? "text-emerald-700" : "text-rose-600"}`}>{msg}</div>}

      <Card title="Price levels" hint="Each level adds a markup on cost. Use them for retail, trade, insurance customers…"
        actions={onAdd ? <button onClick={onAdd} className={addBtn}><M n="add" c="text-sm" />Add level</button> : undefined}>
        {types == null ? <div className="text-xs text-ink-tertiary">Loading…</div> : list.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 p-5 text-center text-xs text-ink-tertiary">No price levels yet. Parts sell at the price you set on each one.</div>
        ) : (
          // Price levels are rows in one list, not boxes inside the card (design audit 22 Dec 2026).
          <div className="rounded-xl border border-slate-200 divide-y divide-slate-100">
            {list.map((t) => {
              const mk = Number(t.markup_pct ?? t.percent ?? t.value) || 0;
              return (
                <div key={t.id} {...clickable(() => onEdit(t))} className="group relative flex flex-wrap items-center gap-x-4 gap-y-1 px-3.5 py-3 cursor-pointer hover:bg-slate-50/60">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-sm font-medium text-ink-primary truncate">{t.name}</span>
                    {t.is_default && <span className="text-xs font-semibold px-1.5 py-0.5 rounded-md bg-primary/10 text-primary">Default</span>}
                  </div>
                  <div className="text-xs text-ink-tertiary">{money(100, cur)} cost sells for {money(100 * (1 + mk / 100), cur)} · {pct(mk).toFixed(0)}% margin</div>
                  <div className="ml-auto flex items-center gap-2">
                    <span className="text-sm font-semibold text-ink-primary tabular-nums">+{mk}%</span>
                    <button aria-label={`Delete ${t.name}`} onClick={(e) => { e.stopPropagation(); onDelete(t); }}
                      className="w-6 h-6 rounded-md grid place-items-center text-ink-tertiary hover:bg-rose-50 hover:text-rose-600 opacity-0 group-hover:opacity-100 focus:opacity-100"><M n="close" c="text-sm" /></button>
                  </div>
                  {(t.location_scope && t.location_scope !== "all") || t.starts_at || t.ends_at ? (
                    <div className="flex gap-1 basis-full">
                      {t.location_scope && t.location_scope !== "all" && <span className="text-xs px-1.5 py-0.5 rounded-md bg-slate-100 text-ink-secondary">Some locations</span>}
                      {(t.starts_at || t.ends_at) && <span className="text-xs px-1.5 py-0.5 rounded-md bg-amber-50 text-amber-700">Limited dates</span>}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {list.length > 0 && (
        <Card title="Try a price" hint="See what a part sells for at each level, and whether it clears your margin floor.">
          <div className="flex items-center gap-2 mb-3">
            <span className="text-xs text-ink-secondary">Part costs</span>
            <span className="relative"><span className="absolute left-3 top-2 text-sm text-ink-tertiary">{cur}</span>
              <input type="number" min={0} value={cost} onChange={(e) => setCost(e.target.value)} aria-label="Part cost" className="glass-input h-9 w-28 rounded-xl pl-7 pr-3 text-sm" /></span>
          </div>
          <div className="rounded-xl border border-slate-100 divide-y divide-slate-100">
            {list.map((t) => {
              const mk = Number(t.markup_pct ?? t.percent ?? t.value) || 0;
              const m = pct(mk); const low = guard !== "off" && m < floor;
              return (
                <div key={t.id} className="flex items-center gap-3 px-3 py-2 text-sm">
                  <span className="text-ink-secondary flex-1 truncate">{t.name}</span>
                  <span className="font-semibold text-ink-primary">{money(c * (1 + mk / 100), cur)}</span>
                  <span className={`w-24 text-right text-xs ${low ? "text-rose-600 font-semibold" : "text-ink-tertiary"}`}>{m.toFixed(0)}% margin{low ? " ⚠" : ""}</span>
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {failed && <ErrorState title="Your pricing rules didn't load" onRetry={load} />}
      {d && (<>
        <Card title="Which price each document uses" hint="Picked automatically when you add a part. Staff can still change it on the line.">
          <div className="grid sm:grid-cols-3 gap-3">
            {docPick("price_type_tickets_id", "Work orders")}
            {docPick("price_type_sales_id", "Counter sales")}
            {docPick("price_type_invoices_id", "Invoices")}
          </div>
        </Card>

        <Card title="Protect your margin" hint="Stop discounts and low prices from turning a job into a loss.">
          <div className="space-y-4">
            <div>
              <div className="text-sm font-medium text-ink-primary mb-1.5">When a line's margin is below the floor</div>
              <Seg value={guard} set={(v) => set("margin_guard", v)} opts={[["off", "Do nothing"], ["warn", "Warn"], ["block", "Don't allow it"]]} />
            </div>
            <div className="grid sm:grid-cols-3 gap-3">
              <Field label="Margin floor" hint={guard === "off" ? "Turned off above" : "Lowest margin allowed"}>
                <div className="relative"><input type="number" min={0} max={100} value={d.min_margin_pct ?? 0} onChange={(e) => set("min_margin_pct", e.target.value)} className={`${inp} pr-8`} disabled={guard === "off"} /><span className="absolute right-3 top-2.5 text-sm text-ink-tertiary">%</span></div>
              </Field>
              <Field label="Discounts over this need a manager" hint="0 = anyone can discount">
                <div className="relative"><input type="number" min={0} max={100} value={d.discount_approval_pct ?? 0} onChange={(e) => set("discount_approval_pct", e.target.value)} className={`${inp} pr-8`} /><span className="absolute right-3 top-2.5 text-sm text-ink-tertiary">%</span></div>
              </Field>
              <Field label="Decimals on prices">
                <TeklySelect value={d.price_decimals ?? 2} onChange={(e) => set("price_decimals", Number(e.target.value))} className={inp}>
                  {[0, 1, 2].map((n) => <option key={n} value={n}>{n === 0 ? "None (whole numbers)" : `${n} (${(1.5).toFixed(n)})`}</option>)}
                </TeklySelect>
              </Field>
            </div>
          </div>
        </Card>
      </>)}

      {list.length > 0 && (
        <div className="rounded-2xl border border-slate-200/90 bg-white">
          <button onClick={() => setShowTiers((v) => !v)} aria-expanded={showTiers} className="w-full flex items-center gap-3 px-5 py-4 text-left">
            <span><span className="block text-sm text-ink-primary">Quantity breaks</span><span className="block text-xs text-ink-tertiary">Lower the markup when someone buys more. Optional.</span></span>
            <M n={showTiers ? "expand_less" : "expand_more"} c="ml-auto text-base text-ink-tertiary" />
          </button>
          {showTiers && <div className="px-5 pb-5">{tiers}</div>}
        </div>
      )}

      {d && <SaveBar dirty={dirty} busy={busy} onSave={save} onDiscard={() => setD(JSON.parse(orig || "{}"))} />}
    </div>
  );
}

export function InventoryPage({ warehouses, currency, onAdd, onEdit, onDelete }: {
  warehouses: any[] | null | undefined; currency: string; onAdd: () => void; onEdit: (w: any) => void; onDelete: (w: any) => void;
}) {
  const [c, setC] = useState<any>(null);
  const [orig, setOrig] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [patterns, setPatterns] = useState(false);
  const [failed, setFailed] = useState(false);   // same rule as Pricing: no blanks to save
  const { can } = useMe();
  const canSettings = can("can_manage_settings");   // the PO approval limit is the owner's control
  // H-37: the approval gate is on when a limit is set (>0). Local toggle so it can be switched off
  // (→ limit 0, no gate anywhere) and back on without losing the field.
  const [reqApproval, setReqApproval] = useState(false);
  const load = () => { setFailed(false); api.get<any>("/staff/inventory-settings").then((r) => { setC(r || {}); setOrig(JSON.stringify(r || {})); }).catch(() => setFailed(true)); };
  useEffect(() => { load(); }, []);
  useEffect(() => { setReqApproval(Number(c?.po_approval_threshold) > 0); }, [orig]);
  const set = (k: string, v: any) => setC((s: any) => ({ ...s, [k]: v }));
  const dirty = !!c && JSON.stringify(c) !== orig;
  async function save() {
    setBusy(true); setMsg(null);
    const body = { enable_bins: !!c.enable_bins, enable_reservations: !!c.enable_reservations, reservation_max_days: Number(c.reservation_max_days) || 0,
      unique_identifier: c.unique_identifier || "name", default_product_type: c.default_product_type || "default",
      product_serial_template: c.product_serial_template || null, default_vehicle_type: c.default_vehicle_type || "Car",
      asset_serial_template: c.asset_serial_template || null, asset_sticker_auto: c.asset_sticker_auto !== false, po_approval_threshold: Number(c.po_approval_threshold) || 0,
      sku_template: c.sku_template || null, bin_template: c.bin_template || null, barcode_prefix: c.barcode_prefix || "20",
      enable_cross_refs: c.enable_cross_refs !== false,
      po_to_job: c.po_to_job === "manual" ? "manual" : "auto" };
    try { await api.put("/staff/inventory-settings", body); setOrig(JSON.stringify(c)); setMsg("Saved"); setTimeout(() => setMsg(null), 1800); }
    catch (e: any) { setMsg(e?.message || "Couldn't save"); } finally { setBusy(false); }
  }
  // Plain functions (not components), so rows aren't remounted on every render.
  const sw = (k: string, label: string, hint?: string) => (
    <div className="flex items-center gap-3 py-3 border-t border-slate-100 first:border-0">
      <span className="min-w-0"><span className="block text-sm text-ink-primary">{label}</span>{hint && <span className="block text-xs text-ink-tertiary">{hint}</span>}</span>
      <span className="ml-auto"><Switch label={label} on={!!c?.[k]} onChange={(v) => set(k, v)} /></span>
    </div>
  );
  const list = warehouses || [];
  const parts = list.filter((w) => w.kind !== "asset"); const items = list.filter((w) => w.kind === "asset");
  const place = (w: any) => (
    <div key={w.id} {...clickable(() => onEdit(w))} className={`group flex items-center gap-3 px-3 py-2.5 rounded-xl cursor-pointer hover:bg-slate-50 ${w.active === false ? "opacity-50" : ""}`}>
      <span className="min-w-0"><span className="block text-sm text-ink-primary truncate">{w.name}</span>
        <span className="block text-xs text-ink-tertiary">{w.scope === "company" ? "Shared by all locations" : "One location"}{w.active === false ? " · Not in use" : ""}</span></span>
      <button aria-label={`Delete ${w.name}`} onClick={(e) => { e.stopPropagation(); onDelete(w); }}
        className="ml-auto w-7 h-7 rounded-lg grid place-items-center text-ink-tertiary hover:bg-rose-50 hover:text-rose-600 opacity-0 group-hover:opacity-100 focus:opacity-100"><M n="close" c="text-base" /></button>
      <M n="chevron_right" c="text-base text-ink-tertiary" />
    </div>
  );

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-base font-semibold text-ink-primary">Inventory</h2>
        <p className="text-xs text-ink-tertiary">Where parts and customers' items are kept, and how stock is tracked.</p>
      </div>
      {msg && <div className={`text-xs ${msg === "Saved" ? "text-emerald-700" : "text-rose-600"}`}>{msg}</div>}

      <Card title="Where things are kept" hint="Parts you sell, and the customers' items you're repairing, each have their own places."
        actions={<button onClick={onAdd} className={addBtn}><M n="add" c="text-sm" />Add place</button>}>
        {warehouses == null ? <div className="text-xs text-ink-tertiary">Loading…</div> : (
          <div className="grid md:grid-cols-2 gap-4">
            <div>
              <div className="text-xs font-semibold text-ink-tertiary mb-1 px-1">Parts and stock</div>
              {parts.length ? parts.map((w) => place(w)) : <div className="px-3 py-2 text-xs text-ink-tertiary">None yet</div>}
            </div>
            <div>
              <div className="text-xs font-semibold text-ink-tertiary mb-1 px-1">Customers' items</div>
              {items.length ? items.map((w) => place(w)) : <div className="px-3 py-2 text-xs text-ink-tertiary">None yet</div>}
            </div>
          </div>
        )}
      </Card>

      {failed && <ErrorState title="Your inventory settings didn't load" onRetry={load} />}
      {c && (<>
        <Card title="Tracking stock">
          {sw("enable_bins", "Shelf and bin locations", "Record exactly where each part sits.")}
          {sw("enable_reservations", "Hold parts for a job", "A part added to a job is set aside so it isn't sold.")}
          {c.enable_reservations && (
            <div className="py-3 border-t border-slate-100">
              <SettingRow htmlFor="inv-hold-days" label="Release held parts after" help="A held part goes back on sale if the job hasn't used it by then.">
                <NumField id="inv-hold-days" value={c.reservation_max_days ?? 14} onChange={(v) => set("reservation_max_days", v)} unit="days" />
              </SettingRow>
            </div>
          )}
          <div className="py-3 border-t border-slate-100">
            <div className="text-sm text-ink-primary">Parts that arrive for a job</div>
            <div className="text-xs text-ink-tertiary mb-2">When a purchase order raised from a job is received.</div>
            <div className="grid sm:grid-cols-2 gap-2">
              {([["auto", "Write off automatically", "bolt", "Stock goes straight to the job the moment it's received."],
                 ["manual", "Staff write it off", "back_hand", "Parts land in stock; someone writes them off on the job."]] as const).map(([v, l, icon, hint]) => {
                const on = (c.po_to_job || "auto") === v;
                return (
                  <button key={v} type="button" onClick={() => set("po_to_job", v)} aria-pressed={on}
                    className={`text-left rounded-xl border p-3 transition-colors ${on ? "border-primary bg-primary/5 ring-2 ring-primary/15" : "border-slate-200 hover:border-slate-300"}`}>
                    <span className="flex items-center gap-2 text-xs font-semibold text-ink-primary"><M n={icon} c={`text-sm ${on ? "text-primary" : "text-ink-tertiary"}`} />{l}</span>
                    <span className="block text-xs text-ink-tertiary mt-0.5">{hint}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </Card>

        <Card title="Product codes" hint="How products are identified and how new codes are made. Codes you already have are never changed.">
          <div className="space-y-4">
            <div>
              <div className="text-sm font-medium text-ink-primary mb-1.5">Each product is unique by</div>
              <Seg value={c.unique_identifier || "name"} set={(v) => set("unique_identifier", v)} opts={[["name", "Name"], ["sku", "SKU"], ["barcode", "Barcode"], ["code", "Code"]]} />
              <p className="text-xs text-ink-tertiary mt-1.5">Two products can't share it, and imports use it to find the product to update. SKUs and barcodes are always unique.</p>
            </div>
            <div className="grid sm:grid-cols-2 gap-3">
              <Field label="New products start as"><input value={c.default_product_type || "default"} onChange={(e) => set("default_product_type", e.target.value)} className={inp} /></Field>
              <Field label="New barcodes start with" hint="20–29 is set aside for a shop's own barcodes, so they never match a manufacturer's.">
                <TeklySelect value={c.barcode_prefix || "20"} onChange={(e) => set("barcode_prefix", e.target.value)} aria-label="Barcode prefix" className={inp}>
                  {Array.from({ length: 10 }, (_, i) => String(20 + i)).map((v) => <option key={v} value={v}>{v}</option>)}
                </TeklySelect></Field>
            </div>
            <div>
              <button type="button" onClick={() => setPatterns((v) => !v)} aria-expanded={patterns} className="inline-flex items-center gap-1 text-xs font-semibold text-primary">
                <M n={patterns ? "expand_less" : "expand_more"} c="text-sm" />Custom patterns for new codes
              </button>
              {!patterns && <p className="text-xs text-ink-tertiary mt-1">{[c.sku_template, c.product_serial_template, c.enable_bins && c.bin_template].some(Boolean) ? `Your own patterns are in use for new SKUs${c.enable_bins ? ", serials or bin codes" : " or serials"}.` : `New SKUs${c.enable_bins ? ", serials and bin codes" : " and serials"} use the standard format.`}</p>}
              {patterns && (
                <div className="grid sm:grid-cols-2 gap-3 mt-3">
                  <Field label="SKU pattern" hint="Fills the SKU of new products left blank. {CAT} = first letters of the category. Empty = off.">
                    <input value={c.sku_template || ""} onChange={(e) => set("sku_template", e.target.value)} placeholder="{CAT}-{C:5}" maxLength={40} className={`${inp} font-mono`} /></Field>
                  <Field label="Serial number pattern" hint="For units that arrive without a serial. {C:6} = a 6-digit counter.">
                    <input value={c.product_serial_template || ""} onChange={(e) => set("product_serial_template", e.target.value)} placeholder="SN{C:6}" maxLength={40} className={`${inp} font-mono`} /></Field>
                  {c.enable_bins && <Field label="Bin code pattern" hint="The code printed on a new shelf or bin label.">
                    <input value={c.bin_template || ""} onChange={(e) => set("bin_template", e.target.value)} placeholder="BIN-{C:4}" maxLength={40} className={`${inp} font-mono`} /></Field>}
                </div>
              )}
            </div>
            <div className="flex items-center gap-3 pt-4 border-t border-slate-100">
              <span className="min-w-0"><span className="block text-sm text-ink-primary">Cross-reference search</span>
                <span className="block text-xs text-ink-tertiary">Let staff find a product by the other numbers it answers to: a supplier's code, an old SKU, a competitor's number. Add them on each product.</span></span>
              <span className="ml-auto"><Switch label="Cross-reference search" on={c.enable_cross_refs !== false} onChange={(v) => set("enable_cross_refs", v)} /></span>
            </div>
          </div>
        </Card>

        <Card title="Customers' items" hint="Defaults when an item is checked in without these details.">
          <div className="grid sm:grid-cols-2 gap-3">
            <Field label="Default item type"><input value={c.default_vehicle_type || "Car"} onChange={(e) => set("default_vehicle_type", e.target.value)} className={inp} /></Field>
            <Field label="Item number pattern" hint="For items with no number of their own. Never used twice. {T} = first letters of the item type.">
              <input value={c.asset_serial_template || ""} onChange={(e) => set("asset_serial_template", e.target.value)} placeholder="{T}-{C:6}" maxLength={40} className={`${inp} font-mono`} /></Field>
            <label className="sm:col-span-2 flex cursor-pointer items-center gap-2.5 text-sm text-ink-secondary">
              <input type="checkbox" checked={c.asset_sticker_auto !== false} onChange={(e) => set("asset_sticker_auto", e.target.checked)} className="accent-primary" />
              Print a sticker when an item gets its number</label>
          </div>
        </Card>

        {canSettings && (
        <Card title="Purchasing">
          <div className="flex items-center gap-3 py-1">
            <span className="min-w-0"><span className="block text-sm text-ink-primary">Require approval for large purchase orders</span>
              <span className="block text-xs text-ink-tertiary">Off, anyone who can buy places any order. On, a manager approves orders at or above your limit.</span></span>
            <span className="ml-auto"><Switch label="Require approval for large purchase orders" on={reqApproval}
              onChange={(v) => { setReqApproval(v); if (!v) set("po_approval_threshold", 0); else if (!(Number(c.po_approval_threshold) > 0)) set("po_approval_threshold", 1000); }} /></span>
          </div>
          {reqApproval && (
            <div className="pt-3 mt-1 border-t border-slate-100">
              <Field label="Approval needed at or above" hint="An order this size or larger needs a manager with the “Approve purchase orders” permission.">
                <div className="relative max-w-[200px]"><span className="absolute left-3 top-2.5 text-sm text-ink-tertiary">{currency || "$"}</span>
                  <input type="number" min={0} value={c.po_approval_threshold ?? 0} onChange={(e) => set("po_approval_threshold", Number(e.target.value))} className={`${inp} pl-8`} /></div>
              </Field>
            </div>
          )}
        </Card>
        )}
      </>)}

      {c && <SaveBar dirty={dirty} busy={busy} onSave={save} onDiscard={() => setC(JSON.parse(orig || "{}"))} />}
    </div>
  );
}
