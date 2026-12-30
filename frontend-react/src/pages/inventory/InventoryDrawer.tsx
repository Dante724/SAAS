import { humanize } from "../../lib/humanize";
import { unitMarginPct } from "../../lib/margin";
import TeklySelect from "../../components/TeklySelect";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { newKey } from "../../go/lib/photos";
import { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import EmptyState from "../../components/EmptyState";
import { useMe, hasFeature } from "../../context/Me";
import { api } from "../../api/client";
import { BARCODE_TYPES, barcodeTypeLabel, sortBarcodes } from "../../lib/barcodes";
import type { BarcodeType } from "../../lib/barcodes";
import ScanButton from "../../components/ScanButton";
import { Product, currencySymbol, money } from "./types";
import CustomFields from "../../components/CustomFields";
import CategoryPicker from "../../components/CategoryPicker";
import CatalogPicker, { CatalogItem } from "../../components/CatalogPicker";
import { useFormLayout, LayoutFields, reqStar, missingRequired, has } from "../../lib/formLayout";
import ServiceForm, { serviceBody } from "./ServiceForm";
import { KIT_PRINT_LABELS, kitPrintLabel } from "../../lib/kitGroups";
import MoveStockDialog from "../../components/MoveStockDialog";
import LabelPrintDialog from "../../components/LabelPrintDialog";
import SerialPassport from "../../components/SerialPassport";
import SerialEntry from "../../components/SerialEntry";
import UnitSerials from "../../components/UnitSerials";
import { binsChanged, byLocation, rowLabel } from "../../lib/stockBins";
import { BinSelect, LineBins, binsProblem, type PickedLine } from "../../components/BinPicker";
import { useBinsEnabled, useCrossRefsEnabled, useLocationBins } from "../../hooks/useBins";
import { fmtDay, fmtServerTime } from "../../lib/serverTime";
import { loadFailed } from "../../lib/notice";
import Switch from "../../components/Switch";
import { sectionCard } from "../../components/Section";
import { fitWithin } from "../../go/lib/photos";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { Badge } from "../../components/Card";

export type DrawerKind = "product" | "service" | "asset" | "bundle";
type Props = { kind: DrawerKind; id?: string | null; initial?: any; onClose: () => void; onSaved?: () => void };

const BREADCRUMB: Record<DrawerKind, string> = { product: "Inventory › Stock", service: "Catalog › Services", asset: "Inventory › Devices & assets", bundle: "Catalog › Job kits" };
const lbl = "block font-semibold text-ink-secondary mb-1";
const field = "glass-input h-9 w-full px-3 rounded-xl text-ink-primary text-sm";

// Cross-references: the other part numbers an item answers to (a supplier's code, an old SKU, a
// competitor's number). The server is the source of truth for validation; this mirror of its
// normalize() is only so a paste doesn't add two chips that the server would store as one.
const XREF_MIN = 3, XREF_MAX = 64, XREF_CAP = 100;
const xrefNorm = (v: string) => (v || "").trim().toLowerCase().replace(/[\s./-]/g, "");

type ProdTab = "details" | "stock" | "units" | "movements" | "purchasing" | "batches";
type Movement = { type: string; qty: number; at?: string; ref_type?: string; ref_id?: string; location?: string; unit_cost?: number };
type POItem = { id: string; po_number?: string; status?: string; qty_ordered?: number; qty_received?: number; expected_at?: string };
type Reservation = { id: string; part_id?: string; qty: number; order_id?: string; expires_at?: string };
type StockRow = { location: string; location_id?: string; bin_id?: string | null; bin?: string | null; available: number; reserved: number; value: number | null };
type Unit = { id: string; serial_number: string; status: string; status_label: string; bin?: string | null; supplier_warranty_until?: string | null; received_at?: string | null };
type StockResp = { total_available: number; total_reserved: number; total_value: number | null; unit_cost: number | null; items: StockRow[] };
type Batch = { id: string; document?: string | null; supplier?: string | null; location?: string | null; warehouse?: string | null; unit_cost?: number; qty_received?: number; qty_remaining?: number; amount?: number; expiry_date?: string | null; received_at?: string | null; in_stock?: boolean };
type LocLite = { id: string; name: string };
const fmtDate = (s?: string) => (!s ? "—" : (s.length <= 10 ? fmtDay(s) : fmtServerTime(s, { month: "short", day: "numeric", year: "numeric" })) || "—");
// A raw API value ("goods_received") as sentence-case words ("Goods received").
const sentence = (v?: string | null) => { const h = humanize(v).toLowerCase(); return h ? h[0].toUpperCase() + h.slice(1) : ""; };

// Owner rule (22 Dec 2026, like Orderry): a role that can't save a product ("Manage inventory" on
// /catalog/products) or a job kit ("Manage job kits" + "Manage company settings" on /bundles) still
// opens it to look, but gets no Save and no inputs: the fields are disabled and drawn as plain text
// (no border, fill, chevron or fade), and the editing extras (photo, codes, pickers) are left out.
const PLAIN = [
  "[&_.glass-input]:!border-transparent", "[&_.glass-input]:!bg-transparent", "[&_.glass-input]:!bg-none",
  "[&_.glass-input]:!shadow-none", "[&_.glass-input]:!px-0", "[&_.glass-input]:!h-auto", "[&_.glass-input]:!opacity-100",
  "[&_.glass-input]:!text-ink-primary", "[&_.glass-input]:!cursor-default", "[&_.glass-input]:!appearance-none",
  "[&_.glass-input]:!resize-none", "[&_.glass-input_svg]:hidden", "[&_:disabled]:!opacity-100", "[&_:disabled]:!cursor-default",
  // No "required" stars and no input hints ("Optional details…") on values nobody can type into.
  "[&_label_.text-rose-500]:hidden", "[&_.glass-input]:placeholder:!text-ink-tertiary",
].join(" ");
function ReadOnly({ on, children }: { on: boolean; children: ReactNode }) {
  const box = useRef<HTMLFieldSetElement>(null);
  // An empty value reads "—" (not the input's hint), and a text box is only as tall as its text.
  useLayoutEffect(() => {
    if (!on || !box.current) return;
    box.current.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("input, textarea").forEach((el) => {
      el.placeholder = "—";
      if (el instanceof HTMLTextAreaElement) el.rows = Math.max(1, (el.value.match(/\n/g)?.length ?? 0) + 1);
    });
  });
  return on ? <fieldset ref={box} disabled className={`min-w-0 space-y-5 ${PLAIN}`}>{children}</fieldset> : <>{children}</>;
}
const onOff = (v: unknown) => <span className="text-ink-primary font-semibold">{v ? "On" : "Off"}</span>;

// Product photo: redrawn on a canvas at most 800px on the long edge as JPEG (which also drops
// EXIF/GPS), stepping the quality down until it fits the server's 400 KB limit.
export const PHOTO_EDGE = 800;
export const PHOTO_MAX_BYTES = 400 * 1024;
export const dataUrlBytes = (d: string) => Math.floor((d.length - d.indexOf(",") - 1) * 3 / 4);
export async function productPhoto(file: Blob): Promise<string> {
  if (!/^image\//.test(file.type)) throw new Error("Choose a photo (JPG, PNG or WebP)");
  const img = await new Promise<HTMLImageElement>((res, rej) => {
    const url = URL.createObjectURL(file);
    const i = new Image();
    i.onload = () => { URL.revokeObjectURL(url); res(i); };
    i.onerror = () => { URL.revokeObjectURL(url); rej(new Error("That file isn't a photo we can read")); };
    i.src = url;
  });
  const { w, h } = fitWithin(img.naturalWidth, img.naturalHeight, PHOTO_EDGE);
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  c.getContext("2d")!.drawImage(img, 0, 0, w, h);
  for (const q of [0.82, 0.7, 0.55]) {
    const d = c.toDataURL("image/jpeg", q);
    if (dataUrlBytes(d) <= PHOTO_MAX_BYTES) return d;
  }
  throw new Error("That photo is too large even after shrinking");
}

// Inlines the authed barcode/QR SVG (/catalog/code.svg needs the bearer, so <img src> can't be used).
type CodeType = BarcodeType;
const svgType = (t?: string | null): CodeType => (BARCODE_TYPES.some((x) => x.key === t) ? t as CodeType : "code128");

function CodeSvg({ data, type }: { data: string; type: CodeType }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let tok = ""; try { tok = localStorage.getItem("ros_tok") || ""; } catch { /* ignore */ }
    fetch(`/api/catalog/code.svg?type=${type}&data=${encodeURIComponent(data)}`, { headers: tok ? { Authorization: `Bearer ${tok}` } : {} })
      .then((r) => (r.ok ? r.text() : "")).then(setSvg).catch(() => setSvg(""));
  }, [data, type]);
  return <div className={`${type === "qr" || type === "datamatrix" ? "w-16 h-16" : "h-12 w-40"} bg-white flex items-center justify-center [&>svg]:max-w-full [&>svg]:max-h-full`} dangerouslySetInnerHTML={{ __html: svg || "" }} />;
}

// How a kit prints on the customer's invoice and job printout. Plain words; the itemising-law
// reminder shows before a shop picks one of the one-line options.
function KitPrintChoice({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [warning, setWarning] = useState<string | null>(null);
  useEffect(() => { api.get<{ warning: string | null }>("/bundles/print-warning").then((r) => setWarning(r.warning)).catch(() => { /* silent: optional print hint */ }); }, []);
  return (
    <fieldset className="p-3 rounded-xl bg-slate-50/90 border border-slate-200/80 space-y-1.5">
      <legend className="px-1 text-xs font-semibold text-ink-primary">On the customer's invoice</legend>
      {KIT_PRINT_LABELS.map((o) => (
        <label key={o.value} className={`flex items-start gap-2 p-2 rounded-lg border cursor-pointer bg-white ${value === o.value ? "border-primary/40 shadow-clay-sm" : "border-slate-200 hover:border-slate-300"}`}>
          <input type="radio" name="kit-print" value={o.value} checked={value === o.value} onChange={() => onChange(o.value)} className="mt-0.5" />
          <span><span className="block text-xs font-semibold text-ink-primary">{o.label}</span><span className="block text-xs text-ink-tertiary">{o.hint}</span></span>
        </label>
      ))}
      <p className="text-xs text-ink-tertiary">Stock, cost and profit still count every part. Staff always see each item, and you can print an itemised copy for the customer any time.</p>
      {warning && value !== "itemized" && <p role="note" className="text-xs text-amber-800 bg-amber-50 border border-amber-100 rounded-lg px-2 py-1.5">{warning}</p>}
    </fieldset>
  );
}

export default function InventoryDrawer({ kind, id, initial, onClose, onSaved }: Props) {
  const { can, me } = useMe();
  const stockTabs = hasFeature(me, "inventory");   // stock, batches, movements, purchasing: Shop plan
  const [p, setP] = useState<any>(initial || {});
  const [compKind, setCompKind] = useState<"service" | "product">("service");  // 144cz — job-kit component picker tab
  const [toast, setToast] = useState<string | null>(null);
  const [ptab, setPtab] = useState<ProdTab>("details");
  const [moves, setMoves] = useState<Movement[] | null>(null);
  const [mvFilter, setMvFilter] = useState<"all" | "in" | "out">("all");
  const [pos, setPos] = useState<POItem[] | null>(null);
  const [resv, setResv] = useState<Reservation[] | null>(null);
  const [stock, setStock] = useState<StockResp | null>(null);
  const [batches, setBatches] = useState<Batch[] | null>(null);
  const [units, setUnits] = useState<Unit[] | null>(null);           // ii144c: serialized units + passport
  const [unitSel, setUnitSel] = useState<Set<string>>(new Set());
  const [passport, setPassport] = useState<string | null>(null);
  const [unitLabels, setUnitLabels] = useState(false);
  const [moveRow, setMoveRow] = useState<StockRow | null>(null);
  // Manual stock adjust (receive / write-off / correction) — backend: POST /inventory/parts/:id/adjust
  const [locs, setLocs] = useState<LocLite[]>([]);
  const [adjOpen, setAdjOpen] = useState(false);
  // A refusal shows inline by the Apply button (not the drawer-foot toast, which a taller footer
  // hides on a phone), red and announced to screen readers; it clears on the next try or a change.
  const [adjErr, setAdjErr] = useState<string | null>(null);
  const [adjLoc, setAdjLoc] = useState(""); const [adjQty, setAdjQty] = useState(""); const [adjType, setAdjType] = useState("receive"); const [adjNote, setAdjNote] = useState(""); const [adjBusy, setAdjBusy] = useState(false);
  const [adjSerials, setAdjSerials] = useState<string[]>([]);   // QA F2: serialized stock comes in with a serial per unit
  const binsOn = useBinsEnabled();
  const xrefOn = useCrossRefsEnabled();
  const [xrefInput, setXrefInput] = useState("");
  const [xrefWarn, setXrefWarn] = useState<string | null>(null);
  const adjBins = useLocationBins(adjLoc, binsOn && adjOpen);
  const [adjBin, setAdjBin] = useState("");                     // stock coming in: "" = the default bin
  // B-01 hole: an item with no saved cost needs one to be received/corrected up. Price-visible staff
  // get an optional box (blank = average, 0 = free); others get a message they can act on.
  const [adjCost, setAdjCost] = useState<number | "">("");
  const [adjReload, setAdjReload] = useState(0);      // look at the shelves again after a refusal
  const [adjPicked, setAdjPicked] = useState<PickedLine>();     // stock going out: the bins it leaves
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 2000); };
  const editing = !!id;
  const canStock = can("can_manage_inventory");
  const readOnly = (kind === "product" && !canStock) || (kind === "bundle" && !(can("can_manage_bundles") && can("can_manage_settings")));
  const [codeBusy, setCodeBusy] = useState(false);
  const [showCode, setShowCode] = useState(false);
  // ii144a — a product can answer to several barcodes (a supplier's EAN, a repack's UPC).
  const [codes, setCodes] = useState<{ id: string; barcode: string; barcode_type?: string | null; is_main: boolean }[] | null>(null);
  const [newCode, setNewCode] = useState("");
  const [newType, setNewType] = useState<string>("");
  useEffect(() => {
    if (kind === "product" && id && codes === null)
      api.get<{ items: { id: string; barcode: string; is_main: boolean }[] }>(`/catalog/products/${id}/barcodes`)
        .then((r) => setCodes(sortBarcodes(r.items || []))).catch(() => setCodes([]));
  }, [kind, id, codes]);
  async function addCode(scanned?: string) {
    const v = (scanned ?? newCode).trim();
    if (!v || !id) return;
    setCodeBusy(true);
    try {
      const r = await api.post<{ barcode: string; is_main: boolean }>(`/catalog/products/${id}/barcodes`,
        { barcode: v, barcode_type: newType || null });
      if (r.is_main) set("barcode", r.barcode);
      setNewCode(""); setCodes(null); flash("Barcode added");
    } catch (e: any) { flash(e.message || "Couldn't add the barcode"); }
    finally { setCodeBusy(false); }
  }
  async function removeCode(c: { id: string; barcode: string; is_main: boolean }) {
    if (!id) return;
    setCodeBusy(true);
    try {
      await api.del(`/catalog/products/${id}/barcodes/${c.id}`);
      if (c.is_main) set("barcode", null);
      setCodes(null); flash("Barcode removed");
    } catch (e: any) { flash(e.message || "Couldn't remove the barcode"); }
    finally { setCodeBusy(false); }
  }
  // Assign + persist a barcode or QR value to this product, then preview it. Needs a saved
  // product (the endpoint writes to the row). ii144a: a barcode is a shop-made EAN-13 (20–29),
  // valid at any till and never a manufacturer's number.
  async function genCode(type: "ean13" | "qr") {
    if (!id) { flash("Save the product first, then generate a code"); return; }
    setCodeBusy(true);
    try {
      const r = await api.post<{ barcode: string; barcode_type: string; is_main?: boolean }>(`/catalog/products/${id}/barcode/generate?type=${type}`, {});
      setCodes(null);
      if (r.is_main === false) {
        // The product already had a barcode: it stays the main one (it's on the box and still scans).
        flash(type === "qr" ? "QR added as an extra code" : "Barcode added as an extra code");
      } else {
        set("barcode", r.barcode); set("barcode_type", r.barcode_type); setShowCode(true);
        flash(type === "qr" ? "QR generated" : "Barcode generated");
      }
    } catch (e: any) { flash(e.message || "Could not generate code"); }
    finally { setCodeBusy(false); }
  }

  useEffect(() => {
    setPtab("details"); setMoves(null); setPos(null); setResv(null); setStock(null); setBatches(null); setUnits(null); setUnitSel(new Set()); setMvFilter("all"); setAdjOpen(false);
    if (kind === "product" && id) api.get<{ product: Product }>(`/catalog/products/${id}`).then((r) => setP(r.product)).catch(loadFailed("the product"));
    else if (initial) setP(initial);
  }, [kind, id]);

  // Locations for the adjust form (id + name) — loaded once when editing a product.
  useEffect(() => {
    if (kind === "product" && id && locs.length === 0)
      api.get<{ items: LocLite[] }>(`/staff/locations`).then((r) => { const it = r.items || []; setLocs(it); if (it[0]) setAdjLoc((c) => c || it[0].id); }).catch(loadFailed("locations"));
  }, [kind, id]);

  useEffect(() => {
    if (kind !== "product" || !id) return;
    if (ptab === "stock" && stock === null)
      api.get<StockResp>(`/inventory/parts/${id}/stock`).then(setStock).catch(() => setStock({ total_available: 0, total_reserved: 0, total_value: 0, unit_cost: 0, items: [] }));
    if (ptab === "movements" && moves === null)
      api.get<Movement[]>(`/inventory/parts/${id}/movements`).then((r) => setMoves(Array.isArray(r) ? r : [])).catch(() => setMoves([]));
    if (ptab === "units" && units === null)
      api.get<{ items: Unit[] }>(`/serials?part_id=${id}&limit=500`).then((r) => setUnits(r.items || [])).catch(() => setUnits([]));
    if (ptab === "batches" && batches === null)
      api.get<{ items: Batch[] }>(`/inventory/parts/${id}/batches`).then((r) => setBatches(r.items || [])).catch(() => setBatches([]));
    if (ptab === "purchasing" && pos === null) {
      api.get<{ items: POItem[] }>(`/inventory/parts/${id}/purchase-orders`).then((r) => setPos(r.items || [])).catch(() => setPos([]));
      api.get<{ items: Reservation[] }>(`/inventory/reservations`).then((r) => setResv((r.items || []).filter((x) => x.part_id === id))).catch(() => setResv([]));
    }
  }, [ptab, kind, id, moves, pos, stock, batches, units]);

  // Serialized stock moves unit by unit: new units get a serial, a write-off names the units that leave.
  const adjNeedsSerials = !!p.serialized && Number(adjQty) > 0;
  const adjOut = adjType === "writeoff" || Number(adjQty) < 0;
  const adjTakes = binsOn && adjOut && !p.serialized && Number(adjQty) !== 0;   // which bins it leaves
  async function submitAdjust() {
    setAdjErr(null);
    if (!adjLoc || !adjQty) { setAdjErr("Pick a location and quantity"); return; }
    const wrong = adjTakes && binsProblem([{ name: p.name || "this product", bins: adjPicked }]);
    if (wrong) { setAdjErr(wrong); return; }
    const withSerials = adjNeedsSerials;
    if (withSerials && adjSerials.length !== Number(adjQty)) { setAdjErr(`Scan the IMEI / serial of each unit: ${adjSerials.length} of ${Number(adjQty)} done`); return; }
    setAdjBusy(true);
    try {
      await api.post(`/inventory/parts/${id}/adjust`, { location_id: adjLoc, qty: Number(adjQty), movement_type: adjType, note: adjNote || null,
        ...(seeCost && !adjOut && adjCost !== "" ? { unit_cost: Number(adjCost) } : {}),
        ...(withSerials ? { serials: adjSerials } : {}), ...(adjTakes && adjPicked ? { bins: adjPicked.picks } : {}),
        ...(!adjOut && adjBin ? { bin_id: adjBin } : {}) });
      flash("Stock adjusted");
      setAdjOpen(false); setAdjQty(""); setAdjNote(""); setAdjSerials([]); setAdjBin(""); setAdjCost(""); setAdjPicked(undefined);
      setStock(null); setMoves(null); setBatches(null);   // refetch affected tabs
    } catch (e: any) {
      // 383: a refusal shows in the drawer's red message block (setAdjErr), not a toast hidden behind
      // the footer. 390: a missing saved cost gets the "enter a unit cost" wording, and a no-price role
      // is told to ask someone who can set prices instead.
      const m = e.message || "";
      setAdjErr(/no earlier cost/i.test(m)
        ? (seeCost ? "No saved cost yet. Enter a unit cost (0 for free stock)." : "No price set for this item yet, so it can't be received. Ask someone who can set prices to add one first.")
        : (m || "Couldn't adjust the stock"));
      if (binsChanged(e)) setAdjReload((n) => n + 1);
    } finally { setAdjBusy(false); }
  }

  const set = (k: string, v: any) => setP((s: any) => ({ ...s, [k]: v }));

  // Add one or many cross-references (a paste can be a list split by ";" or new lines). Too-short or
  // too-long values and ones already on the list are dropped with a short note; the server validates
  // again and holds the final word.
  const xrefs: string[] = Array.isArray(p.cross_refs) ? p.cross_refs : [];
  function addXrefs(raw: string) {
    const parts = raw.split(/[;\n\r]+/).map((s) => s.trim()).filter(Boolean);
    if (parts.length === 0) return;
    const have = new Set(xrefs.map(xrefNorm));
    const next = [...xrefs];
    let short = 0, long = 0, dup = 0, full = 0;
    for (const v of parts) {
      if (v.length < XREF_MIN) { short++; continue; }
      if (v.length > XREF_MAX) { long++; continue; }
      const n = xrefNorm(v);
      if (!n || have.has(n)) { dup++; continue; }
      if (next.length >= XREF_CAP) { full++; continue; }
      have.add(n); next.push(v);
    }
    set("cross_refs", next);
    setXrefInput("");
    const notes = [short && `${short} too short`, long && `${long} too long`, dup && `${dup} already there`, full && `over the ${XREF_CAP} limit`].filter(Boolean);
    setXrefWarn(notes.length ? `Skipped ${notes.join(", ")}.` : null);
  }
  const removeXref = (v: string) => { set("cross_refs", xrefs.filter((x) => x !== v)); setXrefWarn(null); };
  // As the prices are typed: the average cost while there is one (what the stock cost), else the cost price.
  const margin = unitMarginPct(p.sell_price ?? p.price, p.avg_cost, p.cost_price);
  const seeCost = can("can_view_purchase_price");
  // Photo: only sent when it was changed here (lists carry a thumbnail, never sent back).
  const [photoDirty, setPhotoDirty] = useState(false);
  const [photoBusy, setPhotoBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  async function takePhoto(file?: File | null) {
    if (!file) return;
    setPhotoBusy(true);
    try { set("image_data", await productPhoto(file)); setPhotoDirty(true); }
    catch (e: any) { flash(e.message || "Couldn't read that photo"); }
    finally { setPhotoBusy(false); }
  }

  const layout = useFormLayout("product", kind === "product");
  const star = (k: string) => reqStar(layout, k);
  // QA 12-13 bug 5: one create at a time, and each create carries an Idempotency-Key for this opened
  // form, so a double-click or a retried request can't make a second product or kit. The key is
  // kept while the request is the same (a retry), and replaced once the form is changed.
  const [saving, setSaving] = useState(false);
  const createKey = useRef<{ sent: string; key: string } | null>(null);
  const createOnce = (url: string, body: unknown) => {
    const sent = `${url} ${JSON.stringify(body)}`;
    if (createKey.current?.sent !== sent) createKey.current = { sent, key: newKey() };
    return api.postOnce(url, body, createKey.current.key);
  };
  async function save() {
    if (saving) return;
    setSaving(true);
    try { await saveNow(); } finally { setSaving(false); }
  }
  async function saveNow() {
    try {
      if (kind === "product") {
        const m = missingRequired(layout, { category: has(p.category_id), description: has(p.description), code: has(p.code), sku: has(p.sku), mpn: has(p.mpn) }, p.custom_data);
        if (m) { flash(m); return; }
        // Everything this drawer shows goes back; fields it doesn't show (weight, image…) are left out
        // and the API keeps them (it only writes what was sent).
        if (!(p.name || "").trim()) { flash("Enter a name"); return; }
        const num = (v: any) => (v === "" || v == null ? null : Number(v));
        if ([p.cost_price, p.sell_price, p.repair_price, p.min_stock].some((v) => (num(v) ?? 0) < 0)) { flash("Prices and min stock can't be negative"); return; }
        const body: Record<string, any> = { name: (p.name || "").trim(), code: p.code, sku: p.sku, mpn: (p.mpn || "").trim() || null, barcode: p.barcode, barcode_type: p.barcode_type || "code128", brand: p.brand, description: p.description,
          category_id: p.category_id || null, uom: p.uom || "pcs", sell_price: Number(p.sell_price) || 0,
          repair_price: num(p.repair_price) || null,
          min_stock: p.min_stock ?? 0, serialized: !!p.serialized, expiry_tracking: !!p.expiry_tracking, warranty_days: p.warranty_days ?? 0,
          compatibility_json: p.compatibility_json || {}, custom_data: p.custom_data || {} };
        if (seeCost) body.cost_price = Number(p.cost_price) || 0;     // a cost-blind role never sends one
        if (xrefOn) body.cross_refs = xrefs;      // off ⇒ never in the payload, so nothing leaks
        if (photoDirty) body.image_data = p.image_data || null;
        if (editing) await api.put(`/catalog/products/${id}`, body); else await createOnce("/catalog/products", body);
      } else if (kind === "service") {
        const body = serviceBody(p);
        if (!body.name) { flash("Service title is required"); return; }
        if (editing) await api.put(`/catalog/services/${id}`, body); else await api.post("/catalog/services", body);
      } else if (kind === "bundle") {
        if (!can("can_manage_bundles")) { flash("Your role can't change job kits"); return; }
        const components = (p.components || []).map((c: any) => ({ ref_type: c.ref_type, ref_id: c.ref_id, qty: Number(c.qty) || 1, device_variant: !!c.device_variant }));
        if (components.length === 0) { flash("Add at least one service or product"); return; }
        const body = { name: p.name, price_mode: p.price_mode || "sum", price: Number(p.price) || 0, category_id: p.category_id || null, print_mode: p.print_mode || "itemized", components };
        if (editing) await api.put(`/bundles/${id}`, body); else await createOnce("/bundles", body);
      } else { flash("Saved (view only for this type)"); onSaved?.(); return; }
      flash(editing ? "Saved" : "Created"); onSaved?.(); onClose();
    } catch (e: any) { flash(e.message || (kind === "product" ? "Couldn't save the product" : "Couldn't save")); }
  }

  const footerLabel = editing ? "Save changes"
    : kind === "product" ? "Create product"   // W3: it never added stock; stock goes in on the Stock tab
    : kind === "service" ? "Create service"
    : kind === "bundle" ? "Create job kit" : "Register asset";

  return (
    <>
    <Drawer label={p.name || (editing ? "Edit item" : `New ${kind === "bundle" ? "job kit" : kind}`)} onClose={onClose} flush
      header={<>
        <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between bg-slate-50/70">
          <div className="flex items-center gap-3 min-w-0">
            {kind === "product" && editing && p.image_data && (
              <img src={p.image_data} alt="" className="w-10 h-10 rounded-xl object-cover border border-slate-200 shrink-0" />
            )}
            <div className="min-w-0">
              <span className="text-xs font-semibold text-primary block">{BREADCRUMB[kind]}</span>
              <h3 className="text-base font-semibold text-ink-primary truncate">{p.name || (editing ? "Edit item" : `New ${kind === "bundle" ? "job kit" : kind}`)}</h3>
              {kind === "product" && editing && (p.sku || p.code || p.barcode) && (
                <p className="text-xs text-ink-tertiary font-mono truncate">{p.sku || p.code}{p.barcode ? ` · ${p.barcode}` : ""}</p>
              )}
            </div>
            {kind === "product" && editing && p.low_stock && <Badge tone="danger" size="sm" className="shrink-0">Low stock</Badge>}
          </div>
          <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary hover:text-ink-primary shrink-0"><M n="close" c="text-base" /></button>
        </div>

        {kind === "product" && editing && (
          <Tabs look="underline" label="Product sections" className="px-6 bg-slate-50/70" value={ptab} onChange={setPtab}
            tabs={(([["details", "Details"], ["stock", "Stock"], ...(p.serialized ? [["units", "Units"]] : []), ["batches", "Batches"], ["movements", "Movements"], ["purchasing", "Purchasing"]] as [ProdTab, string][]).filter(([t]) => stockTabs || t === "details")).map(([id, label]) => ({ id, label }))} />
        )}
      </>}
      footer={readOnly ? <button onClick={onClose} className={buttonClass("secondary", "md")}>Close</button> : <>
          <button onClick={save} disabled={saving} className={buttonClass("primary", "md")}>{saving ? (editing ? "Saving…" : "Creating…") : footerLabel}</button>
          <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
        <div className="p-6 space-y-5 text-xs">
          <ReadOnly on={readOnly && kind === "product" && ptab === "details"}>
          {kind === "product" && editing && ptab === "details" && (
            <div className={`grid ${seeCost ? "grid-cols-4" : "grid-cols-2"} gap-2.5`}>
              {([["Available", (p.qty_available ?? 0), p.low_stock ? "text-rose-600" : "text-ink-primary"],
                ["Reserved", (p.qty_reserved ?? 0), "text-ink-primary"],
                // The server sends the one valuation basis the Stock tab and stock reports use
                // (services/valuation: moving average, else list cost) as unit_cost / stock_value.
                ...(seeCost ? [["Avg cost", money(p.unit_cost ?? 0), "text-ink-primary"],
                  ["Stock value", money(p.stock_value ?? 0), "text-ink-primary"]] : [])] as [string, any, string][]).map(([l, v, c]) => (
                <div key={l as string} className="bg-white rounded-xl p-3 border border-slate-200/90 shadow-sm">
                  <span className="text-xs font-semibold text-ink-tertiary block">{l}</span>
                  <p className={`text-lg font-semibold tabular-nums truncate ${c}`}>{v}</p>
                </div>
              ))}
            </div>
          )}
          {kind === "product" && ptab === "details" && readOnly && p.image_data && (
            <img src={p.image_data} alt="Product photo" className="w-20 h-20 rounded-xl object-cover border border-slate-200" />
          )}
          {kind === "product" && ptab === "details" && !readOnly && (
            p.image_data ? (
              <div className="flex items-center gap-3">
                <img src={p.image_data} alt="Product photo" className="w-20 h-20 rounded-xl object-cover border border-slate-200" />
                <div className="flex items-center gap-2">
                  <label className="hit44 inline-flex items-center justify-center px-2.5 min-h-8 py-1 rounded-xl border border-slate-200 hover:bg-slate-50 text-ink-secondary text-xs font-medium cursor-pointer">
                    Replace photo
                    <input type="file" accept="image/*" className="sr-only" aria-label="Replace photo" onChange={(e) => { takePhoto(e.target.files?.[0]); e.target.value = ""; }} />
                  </label>
                  <button type="button" onClick={() => { set("image_data", null); setPhotoDirty(true); }} className="px-2.5 py-1 rounded-lg text-ink-tertiary hover:text-ink-primary text-xs font-medium">Remove</button>
                </div>
              </div>
            ) : (
              <label data-testid="photo-drop"
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); takePhoto(e.dataTransfer.files?.[0]); }}
                className={`block border-2 border-dashed rounded-2xl p-5 text-center cursor-pointer transition-colors ${dragOver ? "border-primary/60 bg-slate-50" : "border-slate-200 hover:border-primary/50 bg-slate-50/40"}`}>
                <input type="file" accept="image/*" capture="environment" className="sr-only" aria-label="Add a photo" onChange={(e) => { takePhoto(e.target.files?.[0]); e.target.value = ""; }} />
                <M n="add_a_photo" c="text-xl text-ink-tertiary block mb-1" />
                <span className="text-xs font-semibold text-ink-secondary block">{photoBusy ? "Preparing photo…" : "Drop a photo here, browse, or take one"}</span>
                <span className="text-xs text-ink-tertiary">JPG, PNG or WebP — shrunk to fit automatically</span>
              </label>
            )
          )}

          {kind === "product" && ptab === "details" && (<>
            <div className="space-y-3.5">
              <div><label className={lbl}>Name <span className="text-rose-500">*</span></label><input value={p.name || ""} onChange={(e) => set("name", e.target.value)} className={field} /></div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className={lbl}>Unit <span className="text-rose-500">*</span></label><input value={p.uom || "pcs"} onChange={(e) => set("uom", e.target.value)} className={field} /></div>
              </div>
              {!readOnly && <div className="pt-1 flex items-center gap-2 flex-wrap">
                <button type="button" onClick={() => setShowCode((v) => !v)} disabled={!p.barcode}
                  className="hit44 px-2.5 min-h-8 py-1 rounded-xl bg-slate-100 hover:bg-slate-200 text-ink-secondary text-xs font-semibold flex items-center gap-1.5 disabled:opacity-50">
                  <M n="barcode" c="text-xs" />{showCode ? "Hide code" : "Show code"}</button>
                <button type="button" onClick={() => genCode("ean13")} disabled={codeBusy || !editing || !!p.barcode} title={!editing ? "Save first" : p.barcode ? "This product already has a barcode" : ""}
                  className="hit44 px-2.5 min-h-8 py-1 rounded-xl border border-slate-200 hover:bg-slate-50 text-ink-secondary text-xs font-medium disabled:opacity-50">Generate barcode</button>
                <button type="button" onClick={() => genCode("qr")} disabled={codeBusy || !editing}
                  title={!editing ? "Save first" : p.barcode ? "Adds a QR as an extra code — the current barcode stays and keeps scanning" : ""}
                  className="hit44 px-2.5 min-h-8 py-1 rounded-xl border border-slate-200 hover:bg-slate-50 text-ink-secondary text-xs font-medium disabled:opacity-50">Generate QR</button>
              </div>}
              {showCode && p.barcode && (
                <div className="flex items-center gap-3 p-2.5 rounded-lg bg-white border border-slate-200">
                  <CodeSvg data={p.barcode} type={svgType(p.barcode_type)} />
                  <span className="font-mono text-xs text-ink-secondary break-all">{p.barcode}</span>
                </div>
              )}
              {editing && (
                <div className="pt-1">
                  <div className={lbl}>Barcodes <span className="font-normal text-ink-tertiary">(scanning any of them finds this product)</span></div>
                  {codes === null ? <div className="text-xs text-ink-tertiary">Loading…</div> : (
                    <ul className="space-y-1">
                      {codes.map((c) => (
                        <li key={c.id} className="flex items-center gap-2 text-xs">
                          <span className="font-mono text-ink-primary break-all">{c.barcode}</span>
                          {c.barcode_type && <span className="text-xs text-ink-tertiary">{barcodeTypeLabel(c.barcode_type)}</span>}
                          {c.is_main && <span className="px-1.5 py-0.5 rounded bg-slate-100 text-xs text-ink-secondary">Main</span>}
                          {!readOnly && <button type="button" onClick={() => removeCode(c)} disabled={codeBusy} aria-label={`Remove barcode ${c.barcode}`}
                            className="ml-auto w-6 h-6 rounded-md grid place-items-center text-ink-tertiary hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50"><M n="close" c="text-sm" /></button>}
                        </li>
                      ))}
                      {codes.length === 0 && <li><EmptyState size="inline" title="No barcode yet." /></li>}
                    </ul>
                  )}
                  {!readOnly && <div className="mt-1.5 flex items-center gap-2">
                    <input value={newCode} onChange={(e) => setNewCode(e.target.value)} maxLength={100} aria-label="Add a barcode"
                      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addCode(); } }}
                      placeholder="Scan or type another barcode" className={`${field} font-mono`} />
                    <TeklySelect value={newType} onChange={(e) => setNewType(e.target.value)} aria-label="Barcode type"
                      className={`${field} w-auto appearance-none`}>
                      <option value="">Any type</option>
                      {BARCODE_TYPES.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
                    </TeklySelect>
                    <ScanButton title="Scan a barcode" onScan={(c) => addCode(c)} />
                    <button type="button" onClick={() => addCode()} disabled={codeBusy || !newCode.trim()}
                      className="hit44 px-2.5 min-h-9 py-1 rounded-xl border border-slate-200 hover:bg-slate-50 text-ink-secondary text-xs font-medium disabled:opacity-50 whitespace-nowrap">Add</button>
                  </div>}
                </div>
              )}
            </div>
            {/* Built-in and custom fields in the order set in Settings → Forms → Customize. */}
            <LayoutFields layout={layout} gap="gap-x-3 gap-y-4" blocks={{
              category: { half: true, el: <div><label className={lbl}>Category{star("category")}</label><CategoryPicker entity="product" value={p.category_id} onChange={(id) => set("category_id", id)} /></div> },
              description: { el: <div><label className={lbl}>Description{star("description")}</label><textarea value={p.description || ""} onChange={(e) => set("description", e.target.value)} className="glass-input w-full px-3 py-2 rounded-xl text-ink-primary text-sm h-20 resize-none" placeholder="Optional details..." /></div> },
              code: { half: true, el: <div><label className={lbl}>Code{star("code")}</label><input value={p.code || ""} onChange={(e) => set("code", e.target.value)} className={`${field} font-mono`} /></div> },
              sku: { half: true, el: <div><label className={lbl}>SKU{star("sku")}</label><input value={p.sku || ""} onChange={(e) => set("sku", e.target.value)} className={`${field} font-mono`} /></div> },
              mpn: { half: true, el: <div><label htmlFor="prod-mpn" className={lbl}>MPN{star("mpn")} <span className="font-normal text-ink-tertiary">(manufacturer part number)</span></label><input id="prod-mpn" value={p.mpn || ""} maxLength={64} onChange={(e) => set("mpn", e.target.value)} className={`${field} font-mono`} /></div> },
              stock_policy: { el: <>
                <div className="p-4 rounded-xl bg-slate-50/90 border border-slate-200/80 space-y-3">
                  <div className="text-xs font-semibold text-ink-primary ">Stock tracking & policies</div>
                  <div className="flex items-center justify-between"><span className="text-ink-secondary font-medium">Expiration tracking</span>{readOnly ? onOff(p.expiry_tracking) : <Switch size="sm" label="Expiration tracking" on={!!p.expiry_tracking} onChange={(v) => set("expiry_tracking", v)} />}</div>
                  {/* Turning serials on needs "Track serial numbers"; without it the switch is left out (like Orderry) */}
                  {(p.serialized || can("can_track_serials")) && <div className="flex items-center justify-between"><span className="text-ink-secondary font-medium">Serial-number tracking{!readOnly && <span className="ml-1 inline-flex items-center px-1.5 py-0.5 rounded text-xs font-semibold bg-slate-100 text-ink-secondary">can't be turned off</span>}</span>{readOnly ? onOff(p.serialized) : <Switch size="sm" label="Serial-number tracking" on={!!p.serialized} onChange={(v) => set("serialized", v)} />}</div>}

                  <div className="flex items-center justify-between"><span className="text-ink-secondary font-medium">Min stock (reorder at)</span><input type="number" min={0} aria-label="Min stock" value={p.min_stock ?? 0} onChange={(e) => set("min_stock", Number(e.target.value))} className="glass-input h-9 w-20 px-3 rounded-xl text-xs text-right tabular-nums" /></div>
                </div>
              </> },
              pricing: { el: <>
                <div className={`${sectionCard} p-4 space-y-3`}>
                  <div className="flex items-center justify-between"><span className="text-xs font-semibold text-ink-primary">{seeCost ? "Pricing & margin" : "Pricing"}</span>
                    {seeCost && <Badge tone={margin != null && margin < 0 ? "danger" : "neutral"} size="sm">{margin == null ? "No sell price, no margin" : `Margin ${margin}%`}</Badge>}</div>
                  <div className="grid grid-cols-2 gap-3">
                    {seeCost && <div><label htmlFor="prod-cost" className={lbl}>Cost price ({currencySymbol()})</label><input id="prod-cost" type="number" min={0} value={p.cost_price ?? 0} onChange={(e) => set("cost_price", e.target.value)} className={`${field} font-mono font-semibold bg-white`} /></div>}
                    <div><label htmlFor="prod-sell" className={lbl}>Store price ({currencySymbol()})</label><input id="prod-sell" type="number" min={0} value={p.sell_price ?? 0} onChange={(e) => set("sell_price", e.target.value)} className={`${field} font-mono font-semibold bg-white`} /></div>
                    <div><label htmlFor="prod-repair" className={lbl}>Repair price ({currencySymbol()}) <span className="font-normal text-ink-tertiary">(on work orders)</span></label>
                      <input id="prod-repair" type="number" min={0} value={p.repair_price ? p.repair_price : ""} placeholder={`Same as store price (${money(Number(p.sell_price) || 0)})`}
                        onChange={(e) => set("repair_price", e.target.value)} className={`${field} font-mono bg-white`} /></div>
                  </div>
                </div>
              </> },
              compatibility: { el: <>
                {(() => {
                  const compat = p.compatibility_json || {};
                  const fits: { brand?: string; model?: string }[] = Array.isArray(compat.fits) ? compat.fits : [];
                  const setFits = (next: any[]) => set("compatibility_json", { ...compat, fits: next });
                  return (
                    <div className="p-4 rounded-xl bg-slate-50/90 border border-slate-200/80 space-y-2">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-ink-primary ">Compatible devices</span>
                        {!readOnly && <button type="button" onClick={() => setFits([...fits, { brand: "", model: "" }])} className="text-xs font-semibold text-primary hover:underline">+ Add</button>}
                      </div>
                      {!readOnly && <p className="text-xs text-ink-tertiary">Flagged as “Fits” when adding parts on a matching device. Blank model = any model of that brand.</p>}
                      {fits.length === 0 && <p className="text-xs text-ink-tertiary">None yet.</p>}
                      {fits.map((f, i) => (
                        <div key={i} className="flex items-center gap-1.5">
                          <input className={field} placeholder="Brand" value={f.brand || ""} onChange={(e) => setFits(fits.map((x, j) => j === i ? { ...x, brand: e.target.value } : x))} />
                          <input className={field} placeholder="Model (blank = any)" value={f.model || ""} onChange={(e) => setFits(fits.map((x, j) => j === i ? { ...x, model: e.target.value } : x))} />
                          {!readOnly && <button aria-label="Remove line" type="button" onClick={() => setFits(fits.filter((_, j) => j !== i))} className="text-ink-tertiary hover:text-rose-500 shrink-0"><M n="close" c="text-sm" /></button>}
                        </div>
                      ))}
                    </div>
                  );
                })()}
              </> },
            }} custom={(ids) => <CustomFields entity="product" only={ids} bare={!!ids} value={p.custom_data || {}} onChange={(cd) => set("custom_data", cd)} creating={!editing} />} />
            {xrefOn && (
              <div className="pt-1">
                <div className={lbl}>Cross-references{!readOnly && <span className="font-normal text-ink-tertiary"> (other numbers that find this product)</span>}</div>
                {!readOnly && <p className="text-xs text-ink-tertiary mb-2">A supplier's code, an old SKU, the number on a competitor's box. Staff find the product by searching any of them. Scanning still uses the barcode.</p>}
                {xrefs.length > 0 ? (
                  <ul className="flex flex-wrap gap-1.5">
                    {xrefs.map((v) => (
                      <li key={v} className="inline-flex items-center gap-1 rounded-lg bg-slate-100 py-1 pl-2.5 pr-1 font-mono text-xs text-ink-primary">
                        <span className="break-all">{v}</span>
                        {!readOnly && <button type="button" onClick={() => removeXref(v)} aria-label={`Remove cross-reference ${v}`}
                          className="w-5 h-5 shrink-0 rounded grid place-items-center text-ink-tertiary hover:bg-rose-50 hover:text-rose-600"><M n="close" c="text-sm" /></button>}
                      </li>
                    ))}
                  </ul>
                ) : readOnly && <p className="text-xs text-ink-tertiary">None.</p>}
                {!readOnly && <>
                  <div className="mt-2 flex items-center gap-2">
                    <input value={xrefInput} onChange={(e) => { setXrefInput(e.target.value); setXrefWarn(null); }} maxLength={XREF_MAX} aria-label="Add a cross-reference"
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === ";") { e.preventDefault(); addXrefs(xrefInput); } }}
                      onPaste={(e) => { const t = e.clipboardData.getData("text"); if (/[;\n\r]/.test(t)) { e.preventDefault(); addXrefs(xrefInput + t); } }}
                      disabled={xrefs.length >= XREF_CAP} placeholder={xrefs.length >= XREF_CAP ? `${XREF_CAP} is the limit` : "Type one and press Enter, or paste a list"} className={`${field} font-mono`} />
                    <button type="button" onClick={() => addXrefs(xrefInput)} disabled={!xrefInput.trim() || xrefs.length >= XREF_CAP}
                      className="hit44 px-2.5 min-h-9 py-1 rounded-xl border border-slate-200 hover:bg-slate-50 text-ink-secondary text-xs font-medium disabled:opacity-50 whitespace-nowrap">Add</button>
                  </div>
                  {xrefWarn
                    ? <p role="status" className="mt-1 text-xs text-amber-700">{xrefWarn}</p>
                    : <p className="mt-1 text-xs text-ink-tertiary">{xrefs.length} of {XREF_CAP}. Each is {XREF_MIN} to {XREF_MAX} characters. Paste a list separated by semicolons or new lines.</p>}
                </>}
              </div>
            )}
          </>)}
          </ReadOnly>

          {kind === "product" && ptab === "stock" && (<>
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-ink-tertiary">{binsOn ? "Stock by location and bin" : "Stock by location"}</span>
              {canStock && <button type="button" onClick={() => { setAdjErr(null); setAdjOpen((o) => !o); }} className="hit44 flex items-center gap-1 px-2.5 min-h-8 py-1 rounded-xl bg-blue-50 text-primary border border-blue-100 text-xs font-semibold hover:bg-blue-100 transition-colors"><M n={adjOpen ? "close" : "tune"} c="text-sm" />{adjOpen ? "Cancel" : "Adjust stock"}</button>}
            </div>
            {adjOpen && canStock && (
              <div className="mb-3 rounded-2xl bg-slate-50/70 border border-slate-200/80 p-3.5 space-y-3">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">Location</label>
                    <div className="relative"><TeklySelect value={adjLoc} onChange={(e) => { setAdjErr(null); setAdjLoc(e.target.value); setAdjBin(""); }} className="glass-input h-9 bg-none block w-full px-3 pr-8 text-sm font-semibold text-ink-primary rounded-xl appearance-none">{locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect><M n="expand_more" c="absolute right-2.5 top-1/2 -translate-y-1/2 text-ink-tertiary pointer-events-none text-sm" /></div></div>
                  <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">Type</label>
                    <div className="relative"><TeklySelect value={adjType} onChange={(e) => { setAdjErr(null); setAdjType(e.target.value); }} className="glass-input h-9 bg-none block w-full px-3 pr-8 text-sm font-semibold text-ink-primary rounded-xl appearance-none"><option value="receive">Receive (+)</option><option value="writeoff">Write off (damaged or lost)</option><option value="adjust">Correction</option></TeklySelect><M n="expand_more" c="absolute right-2.5 top-1/2 -translate-y-1/2 text-ink-tertiary pointer-events-none text-sm" /></div></div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">Quantity</label><input type="number" value={adjQty} onChange={(e) => { setAdjErr(null); setAdjQty(e.target.value); }} className="glass-input h-9 font-mono block w-full px-3 text-sm font-semibold text-ink-primary rounded-xl" placeholder="0" /></div>
                  <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">Note</label><input value={adjNote} onChange={(e) => setAdjNote(e.target.value)} className="glass-input h-9 block w-full px-3 text-sm font-semibold text-ink-primary rounded-xl" placeholder="Reason (optional)" /></div>
                </div>
                {seeCost && !adjOut && (
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">Unit cost (optional)</label>
                      <input type="number" min={0} value={adjCost} onChange={(e) => setAdjCost(e.target.value === "" ? "" : Math.max(0, Number(e.target.value) || 0))} className="glass-input font-mono block w-full h-9 px-3 text-sm font-semibold text-ink-primary rounded-xl" placeholder="avg" title="Blank uses the product's average cost; 0 = free stock. Needed only for an item with no saved cost yet." /></div>
                  </div>
                )}
                {!adjOut && adjBins.length > 0 && (
                  <div className="space-y-1"><label htmlFor="adjust-into-bin" className="block text-xs font-semibold text-ink-tertiary">Into bin</label>
                    <BinSelect id="adjust-into-bin" aria-label="Into bin" bins={adjBins} value={adjBin} onChange={setAdjBin} /></div>
                )}
                {adjTakes && id && (
                  <LineBins partId={id} locationId={adjLoc} reload={adjReload} qty={Math.abs(Number(adjQty))} value={adjPicked} label={p.name || "this product"}
                    onPicked={setAdjPicked} onQty={(n) => setAdjQty(String(Number(adjQty) < 0 ? -n : n))} />
                )}
                {adjNeedsSerials && (
                  <div className="space-y-1"><label className="block text-xs font-semibold text-ink-tertiary">{adjType === "writeoff" ? "IMEI / serial of each unit written off" : "IMEI / serial of each unit"}</label>
                    {adjType === "writeoff"
                      ? <UnitSerials partId={id || ""} need={Math.floor(Number(adjQty))} value={adjSerials} onChange={setAdjSerials} label={p.name} showBins={binsOn} />
                      : <SerialEntry value={adjSerials} onChange={setAdjSerials} target={Math.floor(Number(adjQty))} partId={id} />}</div>
                )}
                {adjErr && <div role="alert" className="flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-700"><M n="error" c="text-sm mt-px shrink-0" /><span className="min-w-0">{adjErr}</span></div>}
                <div className="flex justify-end"><button type="button" onClick={submitAdjust} disabled={adjBusy} className={buttonClass("primary", "md")}>{adjBusy ? "Saving…" : "Apply adjustment"}</button></div>
              </div>
            )}
            {stock === null
              ? <p className="text-ink-tertiary">Loading stock…</p>
              : stock.items.length === 0
                ? <EmptyState size="inline" title="No stock at any location yet." />
                : <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
                    <div className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-3 px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-tertiary"><span>{binsOn ? "Location · bin" : "Location"}</span><span className="text-right">Reserved</span><span className="text-right">In stock</span><span className="text-right">Value</span><span className="w-12" /></div>
                    <div className="divide-y divide-slate-100">
                      {(binsOn ? stock.items : byLocation(stock.items)).map((s: StockRow, i) => (
                        <div key={i} className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-3 px-4 py-2.5 items-center">
                          <span className="font-semibold text-ink-primary truncate">{s.bin ? <>{s.location} · <span className="text-primary">{s.bin}</span></> : <>{s.location}{binsOn && <span className="ml-1.5 text-xs font-normal text-ink-tertiary">no bin</span>}</>}</span>
                          <span className="text-right tabular-nums text-ink-secondary">{s.reserved}</span>
                          <span className="text-right tabular-nums font-semibold text-ink-primary">{s.available}</span>
                          <span className="text-right tabular-nums text-ink-secondary">{s.value == null ? "—" : money(s.value)}</span>
                          <span className="w-12 text-right">{binsOn && s.available > 0 && s.location_id && canStock && <button type="button" onClick={() => setMoveRow(s)} className="text-xs font-semibold text-primary hover:underline">Move</button>}</span>
                        </div>
                      ))}
                    </div>
                    <div className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-3 px-4 py-2.5 bg-slate-50 border-t border-slate-200 text-xs font-semibold">
                      <span className="text-ink-tertiary text-xs self-center">Total</span>
                      <span className="text-right tabular-nums">{stock.total_reserved ?? 0}</span>
                      <span className="text-right tabular-nums">{stock.total_available}</span>
                      <span className="text-right tabular-nums">{stock.total_value == null ? "—" : money(stock.total_value)}</span>
                      <span className="w-12" />
                    </div>
                  </div>}
          </>)}

          {kind === "product" && ptab === "units" && (<>
            <div className="flex items-center gap-2 mb-3">
              <button type="button" onClick={() => setUnitLabels(true)} disabled={unitSel.size === 0} className="hit44 flex items-center gap-1 px-2.5 min-h-8 py-1 rounded-xl bg-blue-50 text-primary border border-blue-100 text-xs font-semibold hover:bg-blue-100 disabled:opacity-50"><M n="print" c="text-sm" />Print serial labels{unitSel.size ? ` (${unitSel.size})` : ""}</button>
              <span className="flex-1" />
              <span className="text-xs text-ink-tertiary">{(units || []).filter((u) => u.status === "in_stock").length} in stock · {(units || []).length} in all</span>
            </div>
            {units === null
              ? <p className="text-ink-tertiary">Loading units…</p>
              : units.length === 0
                ? <p className="text-ink-tertiary">No units yet. Each unit appears here with its serial or IMEI when it's received.</p>
                : <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
                    <div className="grid grid-cols-[auto_1fr_auto_auto] gap-3 px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-tertiary">
                      <input type="checkbox" aria-label="Select all units" checked={units.every((u) => unitSel.has(u.id))} onChange={(e) => setUnitSel(e.target.checked ? new Set(units.map((u) => u.id)) : new Set())} />
                      <span>Serial / IMEI</span><span>Status</span><span className="text-right">{binsOn ? "Bin" : ""}</span></div>
                    <div className="divide-y divide-slate-100">
                      {units.map((u) => (
                        <div key={u.id} className="grid grid-cols-[auto_1fr_auto_auto] gap-3 px-4 py-2.5 items-center text-xs">
                          <input type="checkbox" aria-label={`Select ${u.serial_number}`} checked={unitSel.has(u.id)} onChange={() => { const n = new Set(unitSel); n.has(u.id) ? n.delete(u.id) : n.add(u.id); setUnitSel(n); }} />
                          <button type="button" onClick={() => setPassport(u.id)} className="text-left font-mono font-semibold text-primary hover:underline truncate">{u.serial_number}</button>
                          <span className={u.status === "in_stock" ? "text-emerald-700 font-semibold" : "text-ink-secondary"}>{u.status_label}</span>
                          <span className="text-right text-ink-tertiary">{binsOn ? u.bin || "No bin" : ""}</span>
                        </div>
                      ))}
                    </div>
                  </div>}
          </>)}

          {kind === "product" && ptab === "batches" && (
            batches === null
              ? <p className="text-ink-tertiary">Loading batches…</p>
              : batches.length === 0
                ? <p className="text-ink-tertiary">No cost/stock layers recorded yet. Batches appear as stock is received against purchase orders.</p>
                : <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
                    <div className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-3 px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-tertiary"><span>Document · Supplier</span><span className="text-right">Unit cost</span><span className="text-right">Remaining</span><span className="text-right">Amount</span><span className="text-right">Expiry</span></div>
                    <div className="divide-y divide-slate-100">
                      {batches.map((b) => (
                        <div key={b.id} className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-3 px-4 py-2.5 items-center text-xs">
                          <div className="min-w-0"><span className="font-semibold text-ink-primary tabular-nums">{b.document || "—"}</span>{b.supplier && <span className="ml-2 text-ink-tertiary">{b.supplier}</span>}<div className="text-xs text-ink-tertiary">{[b.warehouse, b.location].filter(Boolean).join(" · ") || "—"} · {fmtDate(b.received_at || undefined)}</div></div>
                          <span className="text-right tabular-nums text-ink-secondary">{money(b.unit_cost ?? 0)}</span>
                          <span className="text-right tabular-nums font-semibold text-ink-primary">{b.qty_remaining ?? 0}<span className="text-ink-tertiary font-normal">/{b.qty_received ?? 0}</span></span>
                          <span className="text-right tabular-nums text-ink-secondary">{money(b.amount ?? 0)}</span>
                          <span className="text-right text-ink-tertiary whitespace-nowrap">{b.expiry_date ? fmtDate(b.expiry_date) : "—"}</span>
                        </div>
                      ))}
                    </div>
                  </div>
          )}

          {kind === "product" && ptab === "movements" && (
            moves === null
              ? <p className="text-ink-tertiary">Loading movements…</p>
              : moves.length === 0
                ? <EmptyState size="inline" title="No stock movements yet." />
                : (() => {
                    const shown = moves.filter((m) => mvFilter === "all" || (mvFilter === "in" ? m.qty >= 0 : m.qty < 0));
                    return <>
                      <div className="flex gap-1.5">
                        {([["all", "All"], ["in", "Inbound"], ["out", "Outbound"]] as ["all" | "in" | "out", string][]).map(([f, l]) => (
                          <button key={f} onClick={() => setMvFilter(f)} className={`hit44 px-3 min-h-8 py-1 rounded-xl text-xs font-semibold border transition-colors ${mvFilter === f ? "bg-primary text-white border-primary" : "bg-white text-ink-secondary border-slate-200 hover:bg-slate-50"}`}>{l}</button>
                        ))}
                      </div>
                      <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden mt-3">
                    <div className="grid grid-cols-[1fr_auto_auto] gap-3 px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-tertiary"><span>Type · reference</span><span className="text-right">Qty</span><span className="text-right">When</span></div>
                    <div className="divide-y divide-slate-100">
                      {shown.map((m, i) => (
                        <div key={i} className="grid grid-cols-[1fr_auto_auto] gap-3 px-4 py-2.5 items-center">
                          <div>
                            <span className="font-semibold text-ink-primary">{sentence(m.type)}</span>
                            {m.location && <span className="text-ink-tertiary"> · {m.location}</span>}
                            {m.ref_type && (binsOn || m.ref_type !== "bin_transfer") && <div className="text-xs text-ink-tertiary font-mono">{humanize(m.ref_type)}{m.ref_id ? ` #${String(m.ref_id).slice(0, 8)}` : ""}{m.unit_cost ? ` · ${money(m.unit_cost)}` : ""}</div>}
                          </div>
                          <span className={`text-right tabular-nums font-semibold ${m.qty >= 0 ? "text-emerald-600" : "text-rose-600"}`}>{m.qty >= 0 ? "+" : ""}{m.qty}</span>
                          <span className="text-right text-ink-tertiary whitespace-nowrap">{fmtDate(m.at)}</span>
                        </div>
                      ))}
                      {shown.length === 0 && <p className="text-ink-tertiary px-4 py-3">No {mvFilter === "in" ? "inbound" : "outbound"} movements.</p>}
                    </div>
                      </div>
                    </>;
                  })()
          )}

          {kind === "product" && ptab === "purchasing" && (<>
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
              <div className="p-3.5 border-b border-slate-100 text-xs font-semibold text-ink-primary ">Purchase orders{pos ? ` (${pos.length})` : ""}</div>
              {pos === null ? <p className="text-ink-tertiary p-4">Loading…</p>
                : pos.length === 0 ? <p className="text-ink-tertiary p-4">No purchase orders reference this product.</p>
                : <div className="divide-y divide-slate-100">
                    {pos.map((o) => (
                      <div key={o.id} className="px-4 py-2.5 flex items-center justify-between">
                        <div><span className="font-semibold text-ink-primary font-mono">{o.po_number || o.id.slice(0, 8)}</span><Badge size="sm" className="ml-2">{sentence(o.status)}</Badge></div>
                        <div className="text-right text-ink-secondary"><span className="tabular-nums font-semibold">{o.qty_received ?? 0}/{o.qty_ordered ?? 0}</span><span className="text-ink-tertiary"> · exp {fmtDate(o.expected_at)}</span></div>
                      </div>
                    ))}
                  </div>}
            </div>
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
              <div className="p-3.5 border-b border-slate-100 text-xs font-semibold text-ink-primary ">Reservations{resv ? ` (${resv.length})` : ""}</div>
              {resv === null ? <p className="text-ink-tertiary p-4">Loading…</p>
                : resv.length === 0 ? <p className="text-ink-tertiary p-4">No open reservations against this product.</p>
                : <div className="divide-y divide-slate-100">
                    {resv.map((r) => (
                      <div key={r.id} className="px-4 py-2.5 flex items-center justify-between"><span className="font-mono font-semibold text-ink-primary">Order {r.order_id ? `#${String(r.order_id).slice(0, 8)}` : "—"}</span><div className="text-right text-ink-secondary"><span className="font-mono font-semibold">{r.qty}</span><span className="text-ink-tertiary"> · until {fmtDate(r.expires_at)}</span></div></div>
                    ))}
                  </div>}
            </div>
          </>)}

          {kind === "service" && <ServiceForm p={p} set={set} />}

          {kind === "asset" && (
            <div className="space-y-3.5">
              <div><label className={lbl}>Device / model</label><div className="glass-input min-h-9 py-1.5 flex items-center w-full px-3 rounded-xl text-ink-primary text-xs font-semibold">{[p.brand, p.model].filter(Boolean).join(" ") || "—"}</div></div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className={lbl}>Serial / IMEI</label><div className="glass-input min-h-9 py-1.5 flex items-center w-full px-3 rounded-xl font-mono text-xs">{p.imei || p.serial || "—"}</div></div>
                <div><label className={lbl}>Ownership</label><div className="glass-input min-h-9 py-1.5 flex items-center w-full px-3 rounded-xl text-xs font-semibold">{p.owner_type && p.owner_type !== "client" ? sentence(p.owner_type) : "Customer"}</div></div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className={lbl}>Condition</label><div className="glass-input min-h-9 py-1.5 flex items-center w-full px-3 rounded-xl text-xs">{p.condition || "—"}</div></div>
                <div><label className={lbl}>Status</label><div className="glass-input min-h-9 py-1.5 flex items-center w-full px-3 rounded-xl text-xs">{sentence(p.asset_status || "in use")}</div></div>
              </div>
              <p className="text-xs text-ink-tertiary">Full editing opens from the Work Order → asset card. This drawer shows the registered profile.</p>
            </div>
          )}

          {kind === "bundle" && (() => {
            const comps: any[] = p.components || [];
            const addComp = (i: CatalogItem) => {
              if ((i.kind as string) === "bundle") { flash("A job kit can't contain another job kit"); return; }
              if (comps.some((c) => c.ref_id === i.ref_id && c.ref_type === i.kind)) { flash("Already added"); return; }
              set("components", [...comps, { ref_type: i.kind, ref_id: i.ref_id, name: i.name, qty: 1, std_price: i.price || 0 }]);
            };
            const setQty = (idx: number, v: number) => set("components", comps.map((c, j) => j === idx ? { ...c, qty: Math.max(1, v || 1) } : c));
            const removeComp = (idx: number) => set("components", comps.filter((_, j) => j !== idx));
            const toggleVariant = (idx: number) => set("components", comps.map((c, j) => j === idx ? { ...c, device_variant: !c.device_variant } : c));
            const stdTotal = comps.reduce((s, c) => s + (c.std_price || 0) * (c.qty || 1), 0);
            return (
            <ReadOnly on={readOnly}>
            <div className="space-y-3.5">
              <div><label className={lbl}>Job kit name <span className="text-rose-500">*</span></label><input value={p.name || ""} onChange={(e) => set("name", e.target.value)} className={field} /></div>
              <div className="p-4 rounded-xl bg-slate-50/90 border border-slate-200/80 space-y-2.5">
                <div className="text-xs font-semibold text-ink-primary ">Services & products</div>
                {comps.length === 0 && <EmptyState size="inline" title="No items yet" />}
                {comps.map((c: any, idx: number) => (
                  <div key={c.ref_id + idx} className="bg-white rounded-lg border border-slate-200/80 px-2.5 py-1.5 space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-ink-secondary">{c.ref_type === "service" ? "Service" : "Product"}</span>
                      <span className="flex-1 text-xs font-semibold text-ink-primary truncate">{c.name || c.ref_id}{c.missing && <span className="ml-1 text-xs font-semibold text-amber-700">missing</span>}</span>
                      <input type="number" min={1} value={c.qty} onChange={(e) => setQty(idx, Number(e.target.value))} className="w-16 glass-input h-9 px-2 text-xs rounded-xl text-center tabular-nums" aria-label="Quantity" />
                      <span className="w-16 text-right tabular-nums text-xs text-ink-tertiary">{money((c.std_price || 0) * (c.qty || 1))}</span>
                      {!readOnly && <button type="button" onClick={() => removeComp(idx)} aria-label="Remove line" className="text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>}
                    </div>
                    {c.ref_type === "product" && readOnly && c.device_variant && (
                      <p className="text-xs text-ink-tertiary pl-0.5">Picks the part that fits the device</p>
                    )}
                    {c.ref_type === "product" && !readOnly && (
                      <button type="button" onClick={() => toggleVariant(idx)} className="flex items-center gap-1.5 text-xs font-semibold text-ink-tertiary hover:text-primary pl-0.5" title="At apply-time, swap this part for the one in its category that fits the work order's device">
                        <M n={c.device_variant ? "check_box" : "check_box_outline_blank"} c={` ${c.device_variant ? "text-primary" : ""}`} />
                        Auto-pick the part that fits the device
                      </button>
                    )}
                  </div>
                ))}
                {!readOnly && <div className="pt-1 space-y-1.5">
                  <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
                    {(["service", "product"] as const).map((k) => (
                      <button key={k} type="button" onClick={() => setCompKind(k)}
                        className={`hit44 px-3 py-1 rounded-md text-xs font-semibold capitalize transition-colors ${compKind === k ? "bg-white text-primary shadow-clay-sm" : "text-ink-tertiary hover:text-ink-secondary"}`}>
                        {k === "service" ? "Services" : "Products"}
                      </button>
                    ))}
                  </div>
                  <CatalogPicker key={compKind} type={compKind} openOnFocus placeholder={`Choose a ${compKind}…`} onPick={addComp} />
                </div>}
                <div className="text-xs text-ink-tertiary text-right">Components total <span className="tabular-nums font-semibold text-ink-secondary">{money(stdTotal)}</span></div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={lbl}>Pricing</label>
                  <TeklySelect value={p.price_mode || "sum"} onChange={(e) => set("price_mode", e.target.value)} className={field}>
                    <option value="sum">Sum of items</option>
                    <option value="fixed">Fixed kit price</option>
                  </TeklySelect>
                </div>
                <div>
                  <label className={lbl}>{(p.price_mode || "sum") === "fixed" ? `Kit price (${currencySymbol()})` : "Price (auto)"}</label>
                  <input type="number" value={(p.price_mode || "sum") === "fixed" ? (p.price ?? 0) : stdTotal} disabled={(p.price_mode || "sum") !== "fixed"} onChange={(e) => set("price", e.target.value)} className={`${field} font-mono font-semibold disabled:opacity-60`} />
                </div>
              </div>
              {readOnly
                ? <div><span className={lbl}>On the customer's invoice</span><span className="text-sm text-ink-primary">{kitPrintLabel(p.print_mode)}</span></div>
                : <KitPrintChoice value={p.print_mode || "itemized"} onChange={(v) => set("print_mode", v)} />}
            </div>
            </ReadOnly>
            );
          })()}
        </div>
        {/* Info/success toast: sticks to the bottom of the scrolling body, which ends where the footer
            begins, so it floats just above the footer at any footer height instead of hiding behind it. */}
        {toast && <div className="sticky bottom-3 mx-auto w-fit max-w-[90%] bg-ink-primary text-white text-xs font-semibold px-4 py-2 rounded-xl shadow-clay-drawer text-center z-20">{toast}</div>}
    </Drawer>
      {moveRow && id && moveRow.location_id && <MoveStockDialog partId={id} partName={p.name || "product"} locationId={moveRow.location_id} fromBinId={moveRow.bin_id || null}
        fromLabel={moveRow.bin ? rowLabel(moveRow) : `${moveRow.location} (no bin)`} max={moveRow.available}
        onClose={() => setMoveRow(null)} onMoved={() => { setMoveRow(null); setStock(null); setMoves(null); setUnits(null); flash("Stock moved"); }} />}
      {unitLabels && <LabelPrintDialog title="Print serial labels" count={unitSel.size} noun={["unit", "units"]} prefer="Serial label" typeChoice="required"
        render={(tid, copies, kind) => api.post<any>("/documents/render-serial-labels", { template_id: tid, serial_ids: [...unitSel], copies, barcode_type: kind || "code128" })}
        onClose={() => setUnitLabels(false)} />}
      {passport && <SerialPassport unitId={passport} onClose={() => { setPassport(null); setUnits(null); }} />}
    </>
  );
}
