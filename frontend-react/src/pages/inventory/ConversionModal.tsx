import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { PayAccount } from "../../components/AccountPicker";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import TeklySelect from "../../components/TeklySelect";
import { useTerminology } from "../../lib/useTerminology";
import { loadFailed } from "../../lib/notice";

type Asset = { id: string; brand?: string; model?: string; serial?: string; owner_type?: string; client_id?: string | null;
  purchase_price?: number; sale_price?: number; converted_to_part_id?: string | null };
const CREDIT = "credit";

/** Put an item into stock as a product. A customer's item is bought from them, so it asks what was
 *  paid and where the money came from. */
export default function ConversionModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const term = useTerminology();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [accounts, setAccounts] = useState<PayAccount[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [name, setName] = useState(""); const [sku, setSku] = useState(""); const [category, setCategory] = useState("");
  const [cost, setCost] = useState(""); const [sell, setSell] = useState("");
  const [from, setFrom] = useState(""); const [locId, setLocId] = useState(""); const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<any>("/assets?state=active&limit=200").then((r) => setAssets((r.items || []).filter((a: Asset) => !a.converted_to_part_id))).catch(() => setAssets([]));
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); if (it[0]) setLocId(it[0].id); }).catch(loadFailed("locations"));
    api.get<{ items: PayAccount[] }>("/cash/accounts").then((r) => setAccounts(r.items || [])).catch(() => setAccounts([]));
  }, []);
  const asset = assets.find((a) => a.id === deviceId);
  const bought = !!asset && (asset.owner_type || "client") === "client";
  const paid = bought && Number(cost) > 0;

  function pick(id: string) {
    const a = assets.find((x) => x.id === id);
    setDeviceId(id); setFrom("");
    if (!a) return;
    setName([a.brand, a.model].filter(Boolean).join(" "));       // never the serial as the SKU
    setCost(a.owner_type === "company" && a.purchase_price ? String(a.purchase_price) : "");
    setSell(a.sale_price ? String(a.sale_price) : "");
  }
  async function save() {
    if (!asset) { setErr(`Pick the ${term.asset.toLowerCase()} to convert.`); return; }
    if (!name.trim()) { setErr("Product name is required."); return; }
    if (bought && cost.trim() === "") { setErr("Enter what you paid the customer. Enter 0 if they gave it to you."); return; }
    if (paid && !from) { setErr("Choose where the money came from."); return; }
    setBusy(true); setErr(null);
    try {
      await api.post("/conversions/asset-to-product", { device_id: deviceId, name: name.trim(), sku: sku.trim() || null,
        category: category.trim() || null, cost_price: cost.trim() === "" ? null : Number(cost), sell_price: Number(sell) || 0,
        location_id: locId || null, account_id: paid && from !== CREDIT ? from : null, to_credit: paid && from === CREDIT, notes: note || null });
      onDone();
    } catch (e: any) { setErr(e.message || "Could not convert"); setBusy(false); }
  }
  const fld = "w-full glass-input h-9 rounded-xl px-3 text-xs";
  const lbl = "block text-xs font-semibold text-ink-tertiary mb-1";
  return (
    <Drawer title="Convert asset → product" label="Convert asset → product" onClose={onClose}
      footer={<>
        <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Converting…" : "Convert"}</button><button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
          {err && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          <div><label htmlFor="conv-asset" className={lbl}>Asset to convert</label>
            <TeklySelect id="conv-asset" value={deviceId} onChange={(e) => pick(e.target.value)} className={fld}><option value="">Select {term.asset.toLowerCase()}…</option>{assets.map((a) => <option key={a.id} value={a.id}>{[a.brand, a.model].filter(Boolean).join(" ") || term.asset}{a.serial ? ` · ${a.serial}` : ""}</option>)}</TeklySelect></div>
          <div className="grid grid-cols-2 gap-3">
            <div><label htmlFor="conv-name" className={lbl}>Product name</label><input id="conv-name" value={name} onChange={(e) => setName(e.target.value)} className={fld} /></div>
            <div><label htmlFor="conv-sku" className={lbl}>SKU (optional)</label><input id="conv-sku" value={sku} onChange={(e) => setSku(e.target.value)} className={fld} placeholder="Set your own" /></div>
          </div>
          <div className="grid grid-cols-3 gap-3 items-end">
            <div><label htmlFor="conv-cat" className={lbl}>Category</label><input id="conv-cat" value={category} onChange={(e) => setCategory(e.target.value)} className={fld} /></div>
            <div><label htmlFor="conv-cost" className={lbl}>{bought ? "Paid to customer" : "Cost"}</label><input id="conv-cost" type="number" min={0} value={cost} onChange={(e) => setCost(e.target.value)} className={`${fld} text-right`} /></div>
            <div><label htmlFor="conv-sell" className={lbl}>Sell price</label><input id="conv-sell" type="number" min={0} value={sell} onChange={(e) => setSell(e.target.value)} className={`${fld} text-right`} /></div>
          </div>
          {paid && <div><label htmlFor="conv-from" className={lbl}>Paid from</label>
            <TeklySelect id="conv-from" value={from} onChange={(e) => setFrom(e.target.value)} className={fld}>
              <option value="" disabled>Where did the money come from?</option>
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name || "Cashbox"}</option>)}
              {asset?.client_id && <option value={CREDIT}>Not paid out: add it to their credit</option>}
            </TeklySelect></div>}
          <div><label htmlFor="conv-loc" className={lbl}>Location</label><TeklySelect id="conv-loc" value={locId} onChange={(e) => setLocId(e.target.value)} className={fld}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
          {bought && <p className="text-xs text-ink-tertiary">It goes into stock and stops being listed as the customer's. Its past jobs stay with them.</p>}
          <div><label htmlFor="conv-note" className={lbl}>Note</label><textarea id="conv-note" value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={`${fld} !h-auto py-2`} /></div>
    </Drawer>
  );
}
