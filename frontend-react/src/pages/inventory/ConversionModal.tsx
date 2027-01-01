import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { PayAccount } from "../../components/AccountPicker";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import { useTerminology } from "../../lib/useTerminology";
import { loadFailed } from "../../lib/notice";
import { useDebounced } from "../../hooks/useServerPage";
import { useMe } from "../../context/Me";
import { INPUT, LABEL } from "../orders/jobSheet";
import { Said, SheetDrawer, homePlace } from "./ui";

type Asset = { id: string; brand?: string; model?: string; serial?: string; owner_type?: string; client_id?: string | null;
  purchase_price?: number; sale_price?: number; converted_to_part_id?: string | null };
const CREDIT = "credit";

/** Put an item into stock as a product. A customer's item is bought from them, so it asks what was
 *  paid and where the money came from. */
export default function ConversionModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const term = useTerminology();
  const { me } = useMe();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [q, setQ] = useState(""); const dq = useDebounced(q.trim());
  const [more, setMore] = useState(false);            // the shop has more than the list shows: search for the rest
  const [picked, setPicked] = useState<Asset | null>(null);
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [accounts, setAccounts] = useState<PayAccount[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [name, setName] = useState(""); const [sku, setSku] = useState(""); const [category, setCategory] = useState("");
  const [cost, setCost] = useState(""); const [sell, setSell] = useState("");
  const [from, setFrom] = useState(""); const [locId, setLocId] = useState(""); const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); setLocId(homePlace(it, me?.location_id)); }).catch(loadFailed("locations"));
    api.get<{ items: PayAccount[] }>("/cash/accounts").then((r) => setAccounts(r.items || [])).catch(loadFailed("accounts"));
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let live = true;
    api.get<any>(`/assets?state=active&limit=50${dq ? `&search=${encodeURIComponent(dq)}` : ""}`).then((r) => {
      if (!live) return;
      setAssets((r.items || []).filter((a: Asset) => !a.converted_to_part_id)); setMore((r.total || 0) > (r.items || []).length);
    }).catch(loadFailed(term.assets.toLowerCase()));
    return () => { live = false; };
  }, [dq]);   // eslint-disable-line react-hooks/exhaustive-deps
  const shown = picked && !assets.some((a) => a.id === picked.id) ? [picked, ...assets] : assets;
  const asset = shown.find((a) => a.id === deviceId);
  const bought = !!asset && (asset.owner_type || "client") === "client";
  const paid = bought && Number(cost) > 0;

  function pick(id: string) {
    const a = shown.find((x) => x.id === id);
    setDeviceId(id); setPicked(a || null); setFrom("");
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
    } catch (e: any) { setErr(e.message || "Couldn't convert it. Try again."); setBusy(false); }
  }
  const word = term.asset.toLowerCase(), title = `Turn a ${word} into a product`;
  return (
    <SheetDrawer title={title} label={title} onClose={onClose}
      footer={<><ControlButton variant="main" onClick={save} busy={busy}>{busy ? "Converting…" : "Convert"}</ControlButton><ControlButton onClick={onClose}>Cancel</ControlButton></>}>
      <Said err={err} />
      <div className="grid grid-cols-2 gap-x-5 gap-y-4 max-sm:grid-cols-1">
        <div><label htmlFor="conv-find" className={LABEL}>Search</label>
          <input id="conv-find" type="search" value={q} onChange={(e) => setQ(e.target.value)} className={INPUT} placeholder="Serial, IMEI, model or customer" /></div>
        <div><label htmlFor="conv-asset" className={LABEL}>{term.asset}</label>
          <TeklySelect id="conv-asset" value={deviceId} onChange={(e) => pick(e.target.value)} className={INPUT}><option value="">{shown.length ? `Select ${word}…` : "Nothing found"}</option>{shown.map((a) => <option key={a.id} value={a.id}>{[a.brand, a.model].filter(Boolean).join(" ") || term.asset}{a.serial ? ` · ${a.serial}` : ""}</option>)}</TeklySelect>
          {more && !deviceId && <p className="mt-1.5 text-xs text-ink-tertiary">Only the newest 50 are listed. Search to find the rest.</p>}</div>
        <div><label htmlFor="conv-name" className={LABEL}>Product name</label><input id="conv-name" value={name} onChange={(e) => setName(e.target.value)} className={INPUT} /></div>
        <div><label htmlFor="conv-sku" className={LABEL}>SKU (optional)</label><input id="conv-sku" value={sku} onChange={(e) => setSku(e.target.value)} className={INPUT} placeholder="Set your own" /></div>
        <div><label htmlFor="conv-cost" className={LABEL}>{bought ? "Paid to customer" : "Cost"}</label><input id="conv-cost" type="number" min={0} value={cost} onChange={(e) => setCost(e.target.value)} className={`${INPUT} text-right tabular-nums`} /></div>
        <div><label htmlFor="conv-sell" className={LABEL}>Sell price</label><input id="conv-sell" type="number" min={0} value={sell} onChange={(e) => setSell(e.target.value)} className={`${INPUT} text-right tabular-nums`} /></div>
        {paid && <div className="col-span-full"><label htmlFor="conv-from" className={LABEL}>Paid from</label>
          <TeklySelect id="conv-from" value={from} onChange={(e) => setFrom(e.target.value)} className={INPUT}>
            <option value="" disabled>Where did the money come from?</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name || "Cashbox"}</option>)}
            {asset?.client_id && <option value={CREDIT}>Not paid out: add it to their credit</option>}
          </TeklySelect></div>}
        <div><label htmlFor="conv-cat" className={LABEL}>Category</label><input id="conv-cat" value={category} onChange={(e) => setCategory(e.target.value)} className={INPUT} /></div>
        <div><label htmlFor="conv-loc" className={LABEL}>Location</label><TeklySelect id="conv-loc" value={locId} onChange={(e) => setLocId(e.target.value)} className={INPUT}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
      </div>
      {bought && <p className="text-sm text-ink-secondary">It goes into stock and stops being listed as the customer's. Its past jobs stay with them.</p>}
      <div><label htmlFor="conv-note" className={LABEL}>Note</label><textarea id="conv-note" value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={INPUT} /></div>
    </SheetDrawer>
  );
}
