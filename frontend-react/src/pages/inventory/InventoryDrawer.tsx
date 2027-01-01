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
import { Bar } from "../timesheets/parts";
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
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { fmtDay } from "../../lib/serverTime";
import { useShopTz } from "../../lib/shopTime";
import { shopDay } from "./ui";
import { loadFailed } from "../../lib/notice";
import Switch from "../../components/Switch";
import { fitWithin } from "../../go/lib/photos";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { LoadFailed } from "../../components/Sheet";
import { confirmDialog } from "../../lib/dialog";
import { INPUT, LABEL, Segments, SheetSection } from "../orders/jobSheet";
import Drawer from "../../components/Drawer";
import { Badge } from "../../components/Card";

export type DrawerKind = "product" | "service" | "asset" | "bundle";
type Props = { kind: DrawerKind; id?: string | null; initial?: any; onClose: () => void; onSaved?: () => void };

const BREADCRUMB: Record<DrawerKind, string> = { product: "Inventory › Stock", service: "Catalog › Services", asset: "Inventory › Devices & assets", bundle: "Catalog › Job kits" };
const NOUN: Record<DrawerKind, string> = { product: "product", service: "service", asset: "asset", bundle: "job kit" };
const lbl = LABEL;
const field = INPUT;
const ICON_BTN = "hit44 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary disabled:opacity-50";

type ProdTab = "details" | "stock" | "units" | "movements" | "purchasing" | "batches";
type Movement = { type: string; qty: number; at?: string; ref_type?: string; ref_id?: string; location?: string; unit_cost?: number; document?: string | null; note?: string | null; created_by?: string | null };
type POItem = { id: string; po_number?: string; status?: string; qty_ordered?: number; qty_received?: number; expected_at?: string };
type Reservation = { id: string; part_id?: string; qty: number; order_id?: string; order_number?: string | null; expires_at?: string };
type StockRow = { location: string; location_id?: string; bin_id?: string | null; bin?: string | null; available: number; reserved: number; value: number | null };
type Unit = { id: string; serial_number: string; status: string; status_label: string; bin?: string | null; supplier_warranty_until?: string | null; received_at?: string | null };
type StockResp = { total_available: number; total_reserved: number; total_value: number | null; unit_cost: number | null; items: StockRow[] };
type Batch = { id: string; document?: string | null; supplier?: string | null; location?: string | null; warehouse?: string | null; unit_cost?: number; qty_received?: number; qty_remaining?: number; amount?: number; expiry_date?: string | null; received_at?: string | null; in_stock?: boolean };
type LocLite = { id: string; name: string };
const fmtDate = (s?: string) => shopDay(s) || "—";
// A raw API value ("goods_received") as sentence-case words ("Goods received").
const sentence = (v?: string | null) => { const h = humanize(v).toLowerCase(); return h ? h[0].toUpperCase() + h.slice(1) : ""; };

// What happened to the stock, in the words the shop uses.
const MOVED: Record<string, string> = {
  transfer: "Moved",
  receive: "Received", use: "Used", return: "Came back", return_reverted: "Return undone", writeoff: "Written off", writeoff_adjust: "Write-off corrected",
  writeoff_reverted: "Write-off undone", adjust: "Corrected", transfer_out: "Sent to another location", transfer_in: "Came from another location",
  transfer_cancel: "Transfer canceled", transfer_shortage: "Missing from a transfer", return_to_supplier: "Returned to supplier", posting_undone: "Posting undone",
  reserve: "Held for a job", unreserve: "No longer held", recost: "Cost updated", import_undo: "Import undone", merge: "Merged from another product", convert_to_asset: "Turned into a device",
};
const moveWord = (m: Movement) => (m.type === "use" ? (m.ref_type === "sale" ? "Sold" : m.ref_type === "order" ? "Used on a job" : "Used") : MOVED[m.type] || sentence(m.type));
function MoveRows({ rows, bins, cost }: { rows: Movement[]; bins: boolean; cost?: boolean }) {
  return (
    <ul className="divide-y divide-[rgb(var(--c-hairline))]">
      {rows.map((m, i) => (
        <li key={i} className="flex items-center gap-3 py-2.5">
          <span className="min-w-0 flex-1">
            <span className="block text-ink-primary"><span className="font-medium">{moveWord(m)}</span>{m.document && <span className="text-ink-secondary"> {m.document}</span>}</span>
            <span className="block text-xs text-ink-tertiary">{[m.ref_type === "bin_transfer" && bins ? "Bin transfer" : null, m.location, m.created_by, cost && m.unit_cost ? `${money(m.unit_cost)} each` : null, m.note].filter(Boolean).join(" · ")}</span>
          </span>
          <span className={`text-right font-medium tabular-nums ${m.qty > 0 ? "text-emerald-700" : "text-ink-primary"}`}>{m.qty > 0 ? "+" : ""}{m.qty}</span>
          <span className="w-24 whitespace-nowrap text-right text-label text-ink-tertiary">{fmtDate(m.at)}</span>
        </li>
      ))}
    </ul>
  );
}

// Owner rule (22 Dec 2026, like Orderry): a role that can't save a product ("Create products" /
// "Edit products"), a service ("Edit services") or a job kit ("Manage job kits" + "Manage company
// settings") still opens it to look, but gets no Save and no inputs: the fields are disabled and drawn as plain text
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
const onOff = (v: unknown) => <span className="text-ink-primary font-medium">{v ? "On" : "Off"}</span>;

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
    <fieldset>
      <legend className="sr-only">On the customer's invoice</legend>
      <div className="divide-y divide-[rgb(var(--c-hairline))] overflow-hidden rounded-lg shadow-control">
        {KIT_PRINT_LABELS.map((o) => (
          <label key={o.value} className={`flex cursor-pointer items-start gap-3 px-4 py-3 ${value === o.value ? "bg-blue-50" : "bg-white hover:bg-slate-50"}`}>
            <input type="radio" name="kit-print" value={o.value} checked={value === o.value} onChange={() => onChange(o.value)} className="mt-1" />
            <span><span className="block text-sm font-medium text-ink-primary">{o.label}</span><span className="block text-label text-ink-tertiary">{o.hint}</span></span>
          </label>
        ))}
      </div>
      <p className="mt-2.5 text-label text-ink-tertiary">Stock, cost and profit still count every part. Staff always see each item, and you can print an itemised copy for the customer any time.</p>
      {warning && value !== "itemized" && <p role="note" className="mt-2.5 rounded-md bg-amber-50 px-3 py-2 text-label text-amber-800">{warning}</p>}
    </fieldset>
  );
}

export default function InventoryDrawer({ kind, id, initial, onClose, onSaved }: Props) {
  useShopTz();                   // its dates are the shop's days
  const { can, me } = useMe();
  const [loose, setLoose] = useState(false);        // saved with Track inventory off: no stock to show
  const stockTabs = hasFeature(me, "inventory");   // stock, batches, movements, purchasing: Shop plan
  const [p, setP] = useState<any>(initial || {});
  const [compKind, setCompKind] = useState<"service" | "product">("service");  // 144cz — job-kit component picker tab
  const [toast, setToast] = useState<string | null>(null);
  const [ptab, setPtab] = useState<ProdTab>("details");
  const [moves, setMoves] = useState<Movement[] | null>(null);
  const [movesFailed, setMovesFailed] = useState(false);      // on Details the last movements are an extra: the product still opens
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
  const readOnly = kind === "product" ? !can(editing ? "can_edit_products" : "can_create_products")
    : kind === "service" ? !can("can_edit_labors")
    : kind === "bundle" ? !(can("can_manage_bundles") && can("can_manage_settings")) : false;
  const seePrice = can("can_view_item_prices") || (kind !== "bundle" && can("can_create_sales"));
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
      if (r.is_main) putCode({ barcode: r.barcode });
      setNewCode(""); setCodes(null); flash("Barcode added");
    } catch (e: any) { flash(e.message || "Couldn't add the barcode"); }
    finally { setCodeBusy(false); }
  }
  async function removeCode(c: { id: string; barcode: string; is_main: boolean }) {
    if (!id) return;
    setCodeBusy(true);
    try {
      await api.del(`/catalog/products/${id}/barcodes/${c.id}`);
      if (c.is_main) putCode({ barcode: undefined });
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
        putCode({ barcode: r.barcode, barcode_type: r.barcode_type }); setShowCode(true);
        flash(type === "qr" ? "QR generated" : "Barcode generated");
      }
    } catch (e: any) { flash(e.message || "Couldn't make the code. Try again."); }
    finally { setCodeBusy(false); }
  }

  // The list holds less than the whole product, so the fields wait for it: nothing typed is ever overwritten.
  const [full, setFull] = useState<"loading" | "failed" | "ready">(kind === "product" && id ? "loading" : "ready");
  const loadProduct = () => {
    setFull("loading");
    api.get<{ product: Product }>(`/catalog/products/${id}`)
      .then((r) => { setP(r.product); setLoose(r.product.track_inventory === false); setFull("ready"); })
      .catch(() => setFull("failed"));
  };
  useEffect(() => {
    setPtab("details"); setMoves(null); setPos(null); setResv(null); setStock(null); setBatches(null); setUnits(null); setUnitSel(new Set()); setMvFilter("all"); setAdjOpen(false);
    if (kind === "product" && id) loadProduct();
    else if (initial) setP(initial);
  }, [kind, id]);

  // Locations for the adjust form (id + name) — loaded once when editing a product.
  useEffect(() => {
    if (kind === "product" && id && locs.length === 0)
      api.get<{ items: LocLite[] }>(`/staff/locations`).then((r) => { const it = r.items || []; setLocs(it); if (it[0]) setAdjLoc((c) => c || it[0].id); }).catch(loadFailed("locations"));
  }, [kind, id]);

  const [tabFailed, setTabFailed] = useState<ProdTab | null>(null);
  useEffect(() => {
    if (kind !== "product" || !id || tabFailed === ptab) return;
    const missed = () => setTabFailed(ptab);      // said so, never shown as "no stock"
    if (ptab === "stock" && stock === null)
      api.get<StockResp>(`/inventory/parts/${id}/stock`).then(setStock).catch(missed);
    if ((ptab === "movements" || (ptab === "details" && stockTabs)) && moves === null)
      api.get<Movement[]>(`/inventory/parts/${id}/movements`).then((r) => setMoves(Array.isArray(r) ? r : [])).catch(ptab === "details" ? () => setMovesFailed(true) : missed);
    if (ptab === "units" && units === null)
      api.get<{ items: Unit[] }>(`/serials?part_id=${id}&limit=500`).then((r) => setUnits(r.items || [])).catch(missed);
    if (ptab === "batches" && batches === null)
      api.get<{ items: Batch[] }>(`/inventory/parts/${id}/batches`).then((r) => setBatches(r.items || [])).catch(missed);
    if (ptab === "purchasing" && pos === null) {
      api.get<{ items: POItem[] }>(`/inventory/parts/${id}/purchase-orders`).then((r) => setPos(r.items || [])).catch(missed);
      api.get<{ items: Reservation[] }>(`/inventory/reservations`).then((r) => setResv((r.items || []).filter((x) => x.part_id === id))).catch(missed);
    }
  }, [ptab, kind, id, moves, pos, stock, batches, units, tabFailed]);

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

  const tracked = p.track_inventory !== false;
  // Changed by hand, not by a field filling itself in as the panel opens: closing then asks first.
  const touched = useRef(false);
  const [dirty, setDirty] = useState(false);
  const set = (k: string, v: any) => { if (touched.current) setDirty(true); setP((s: any) => ({ ...s, [k]: v })); };
  const putCode = (v: Partial<Product>) => setP((s: any) => ({ ...s, ...v }));      // saved already, so not a change
  const asking = useRef(false);
  const close = async () => {
    if (asking.current) return;
    if (dirty && !readOnly) {
      asking.current = true;
      const leave = await confirmDialog("What you changed here isn't saved yet.", { title: "Leave without saving?", confirmLabel: "Leave", cancelLabel: "Keep editing" });
      asking.current = false;
      if (!leave) return;
    }
    onClose();
  };
  // As the prices are typed: the average cost while there is one (what the stock cost), else the cost price.
  const margin = unitMarginPct(p.sell_price ?? p.price, p.avg_cost, p.cost_price);
  const seeCost = can("can_view_purchase_price");
  // Photo: only sent when it was changed here (lists carry a thumbnail, never sent back).
  const [photoDirty, setPhotoDirty] = useState(!id && !!initial?.image_data);      // a copy brings its photo along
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
  const [err, setErr] = useState<string | null>(null);      // why it wasn't saved, beside the button
  const createKey = useRef<{ sent: string; key: string } | null>(null);
  const createOnce = (url: string, body: unknown) => {
    const sent = `${url} ${JSON.stringify(body)}`;
    if (createKey.current?.sent !== sent) createKey.current = { sent, key: newKey() };
    return api.postOnce(url, body, createKey.current.key);
  };
  async function save() {
    if (saving) return;
    setSaving(true); setErr(null);
    try { await saveNow(); } finally { setSaving(false); }
  }
  async function saveNow() {
    try {
      if (kind === "product") {
        const m = missingRequired(layout, { category: has(p.category_id), description: has(p.description), code: has(p.code), sku: has(p.sku), mpn: has(p.mpn) }, p.custom_data);
        if (m) { setErr(m); return; }
        // Everything this drawer shows goes back; fields it doesn't show (weight, image…) are left out
        // and the API keeps them (it only writes what was sent).
        if (!(p.name || "").trim()) { setErr("Enter a name"); return; }
        const num = (v: any) => (v === "" || v == null ? null : Number(v));
        if ([p.cost_price, p.sell_price, p.repair_price, p.min_stock].some((v) => (num(v) ?? 0) < 0)) { setErr("Prices and min stock can't be negative"); return; }
        const body: Record<string, any> = { name: (p.name || "").trim(), code: p.code, sku: p.sku, mpn: (p.mpn || "").trim() || null, barcode: p.barcode, barcode_type: p.barcode_type || "code128", brand: p.brand, description: p.description,
          category_id: p.category_id || null, uom: p.uom || "pcs", sell_price: Number(p.sell_price) || 0,
          repair_price: num(p.repair_price) || null,
          ...(editing ? {} : { weight: p.weight ?? null, dimensions: p.dimensions ?? null, supplier_warranty_days: p.supplier_warranty_days ?? 0 }),
          min_stock: p.min_stock ?? 0, serialized: !!p.serialized, expiry_tracking: tracked && !!p.expiry_tracking, track_inventory: tracked, warranty_days: p.warranty_days ?? 0,
          compatibility_json: p.compatibility_json || {}, custom_data: p.custom_data || {} };
        if (seeCost) body.cost_price = Number(p.cost_price) || 0;     // a cost-blind role never sends one
        if (!seePrice) { delete body.sell_price; delete body.repair_price; }
        if (photoDirty) body.image_data = p.image_data || null;
        if (editing) await api.put(`/catalog/products/${id}`, body); else await createOnce("/catalog/products", body);
      } else if (kind === "service") {
        const body: Partial<ReturnType<typeof serviceBody>> = serviceBody(p);
        if (!body.name) { setErr("Service title is required"); return; }
        if (!seePrice) delete body.price;
        if (!seeCost) delete body.cost_price;
        if (editing) await api.put(`/catalog/services/${id}`, body); else await createOnce("/catalog/services", body);
      } else if (kind === "bundle") {
        if (!can("can_manage_bundles")) { setErr("Your role can't change job kits"); return; }
        const components = (p.components || []).map((c: any) => ({ ref_type: c.ref_type, ref_id: c.ref_id, qty: Number(c.qty) || 1, device_variant: !!c.device_variant }));
        const name = (p.name || "").trim();
        if (!name) { setErr("Enter a name for the job kit"); return; }
        if (components.length === 0) { setErr("Add at least one service or product"); return; }
        if (p.price_mode === "fixed" && Number(p.price) < 0) { setErr("The kit price can't be negative"); return; }
        const body = { name, price_mode: p.price_mode || "sum", price: Number(p.price) || 0, category_id: p.category_id || null, print_mode: p.print_mode || "itemized", components };
        if (editing) await api.put(`/bundles/${id}`, body); else await createOnce("/bundles", body);
      } else { flash("Saved (view only for this type)"); onSaved?.(); return; }
      flash(editing ? "Saved" : "Created"); onSaved?.(); onClose();
    } catch (e: any) { setErr(e.message || `Couldn't save the ${NOUN[kind]}. Try again.`); }
  }

  const footerLabel = editing ? "Save changes"
    : kind === "product" ? "Create product"   // W3: it never added stock; stock goes in on the Stock tab
    : kind === "service" ? "Create service"
    : kind === "bundle" ? "Create job kit" : "Register asset";

  const heading = p.name || (editing ? "Edit item" : `New ${NOUN[kind]}`);
  const tabs = ([["details", "Details"], ["stock", "Stock"], ...(p.serialized ? [["units", "Units"]] : []), ["batches", "Batches"], ["movements", "Movements"], ["purchasing", "Purchasing"]] as [ProdTab, string][])
    .filter(([t]) => (stockTabs || t === "details") && !(loose && ["stock", "units", "batches"].includes(t))).map(([id, label]) => ({ id, label }));
  const qty = p.qty_available ?? 0, held = p.qty_reserved ?? 0, min = p.min_stock ?? 0;
  const figures: { l: string; v: ReactNode; sub?: string; tone?: string; bar?: boolean }[] = [
    loose ? { l: "Stock", v: "Not tracked" }
      : { l: "Available", v: qty, tone: qty <= 0 ? "text-rose-600" : p.low_stock ? "text-amber-700" : "", bar: min > 0,
          sub: [min > 0 && `minimum ${min}`, held > 0 && `${held} held`].filter(Boolean).join(" · ") },
    ...(seePrice ? [{ l: "Price", v: money(Number(p.sell_price ?? p.price) || 0), sub: seeCost && margin != null ? `${margin}% margin` : "" }] : []),
    // The server sends the one valuation basis the Stock tab and stock reports use
    // (services/valuation: moving average, else list cost) as unit_cost / stock_value.
    ...(seeCost ? [{ l: loose ? "Cost" : "Avg cost", v: money(p.unit_cost ?? 0) }, ...(loose ? [] : [{ l: "Stock value", v: money(p.stock_value ?? 0) }])] : [])];
  // the same widths on the heading, the rows and the total, so the figures line up
  const stockCols = binsOn ? "grid-cols-[minmax(0,1fr)_60px_60px_84px_40px]" : "grid-cols-[minmax(0,1fr)_64px_64px_96px]";
  const batchCols = "grid-cols-[minmax(0,1fr)_80px_76px_88px_92px] max-sm:grid-cols-[minmax(0,1fr)_76px_92px]";
  const shown = tabFailed === ptab ? null : ptab;
  const mark = () => { touched.current = true; };

  return (
    <>
    <Drawer size="form" label={heading} onClose={close}
      title={<span className="flex min-w-0 items-center gap-3">
        {kind === "product" && editing && p.image_data && <img src={p.image_data} alt="" className="h-8 w-8 shrink-0 rounded-md object-cover" />}
        <span className="truncate">{heading}</span>
        {kind === "product" && editing && p.low_stock && <Badge tone="warning" size="sm" className="shrink-0">Low stock</Badge>}
      </span>}
      sub={(kind === "product" && editing && [p.sku || p.code, p.barcode].filter(Boolean).join(" · ")) || BREADCRUMB[kind]}
      tabs={kind === "product" && editing && full === "ready" && <Tabs look="underline" label="Product sections" value={ptab} onChange={setPtab} tabs={tabs} />}
      footer={readOnly ? <ControlButton onClick={onClose}>Close</ControlButton> : <>
          {err && <p role="alert" className="w-full text-sm text-rose-600">{err}</p>}
          <ControlButton variant="main" onClick={save} disabled={saving || full !== "ready"}>{saving ? (editing ? "Saving…" : "Creating…") : footerLabel}</ControlButton>
          <ControlButton onClick={close}>Cancel</ControlButton>
      </>}>
        {full === "failed" ? <LoadFailed what="the product" onRetry={loadProduct} /> : full === "loading" ? <p className="text-sm text-ink-tertiary">Loading…</p> :
        <div className="form-sheet space-y-5 text-sm" onPointerDownCapture={mark} onKeyDownCapture={mark} onInputCapture={mark}>
          <ReadOnly on={readOnly && kind === "product" && ptab === "details"}>
          {kind === "product" && editing && ptab === "details" && (
            <div className={`grid gap-y-4 border-b border-hairline pb-5 ${figures.length > 3 ? "grid-cols-4 max-sm:grid-cols-2" : figures.length === 3 ? "grid-cols-3" : "grid-cols-2"}`}>
              {figures.map((f) => (
                <div key={f.l} className="min-w-0 pr-3">
                  <span className="block text-label text-ink-tertiary">{f.l}</span>
                  <p className={`truncate text-lg font-semibold tabular-nums ${f.tone || "text-ink-primary"}`}>{f.v}</p>
                  {f.bar && <Bar className="my-1 w-20" parts={[{ share: qty / (min * 2), cls: qty <= 0 ? "bg-rose-500" : p.low_stock ? "bg-amber-500" : "bg-emerald-500" }]} />}
                  {f.sub && <span className="block text-xs text-ink-tertiary">{f.sub}</span>}
                </div>
              ))}
            </div>
          )}
          {kind === "product" && editing && ptab === "details" && stockTabs && !movesFailed && (
            <section aria-label="Last movements" className="border-b border-hairline pb-5">
              <div className="flex items-baseline gap-3"><h3 className="text-base font-semibold text-ink-primary">Last movements</h3>
                {!!moves && moves.length > 3 && <a href="#movements" onClick={(e) => { e.preventDefault(); setPtab("movements"); }} className="hit44 text-sm font-medium text-primary hover:underline">See all</a>}</div>
              {moves === null ? <p role="status" className="pt-2 text-ink-tertiary">Loading…</p>
                : moves.length === 0 ? <p className="pt-2 text-ink-tertiary">Nothing has come in or gone out yet.</p>
                  : <MoveRows rows={moves.filter((m) => binsOn || m.ref_type !== "bin_transfer").slice(0, 3)} bins={binsOn} />}
            </section>
          )}
          {kind === "product" && ptab === "details" && readOnly && p.image_data && (
            <img src={p.image_data} alt="Product photo" className="h-20 w-20 rounded-lg object-cover shadow-control" />
          )}
          {kind === "product" && ptab === "details" && !readOnly && (
            p.image_data ? (
              <div className="flex items-center gap-3">
                <img src={p.image_data} alt="Product photo" className="h-20 w-20 rounded-lg object-cover shadow-control" />
                <div className="flex items-center gap-2">
                  <label className={controlClass("plain", false, "cursor-pointer")}>
                    Replace photo
                    <input type="file" accept="image/*" className="sr-only" aria-label="Replace photo" onChange={(e) => { takePhoto(e.target.files?.[0]); e.target.value = ""; }} />
                  </label>
                  <button type="button" onClick={() => { set("image_data", null); setPhotoDirty(true); }} className="hit44 px-2 text-sm font-medium text-ink-secondary hover:text-ink-primary">Remove</button>
                </div>
              </div>
            ) : (
              <label data-testid="photo-drop"
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); takePhoto(e.dataTransfer.files?.[0]); }}
                className={`flex items-center gap-3 rounded-lg border border-dashed px-4 py-3 cursor-pointer transition-colors ${dragOver ? "border-primary/60 bg-slate-50" : "border-slate-300 hover:border-primary/60"}`}>
                <input type="file" accept="image/*" capture="environment" className="sr-only" aria-label="Add a photo" onChange={(e) => { takePhoto(e.target.files?.[0]); e.target.value = ""; }} />
                <M n="add_a_photo" c="text-xl text-ink-tertiary" />
                <span><span className="block text-sm font-medium text-ink-primary">{photoBusy ? "Preparing photo…" : "Drop a photo here, browse, or take one"}</span>
                  <span className="block text-label text-ink-tertiary">JPG, PNG or WebP, shrunk to fit</span></span>
              </label>
            )
          )}

          {kind === "product" && ptab === "details" && (<>
            <div className="space-y-3.5">
              <div className="grid grid-cols-[minmax(0,1fr)_140px] gap-4 max-sm:grid-cols-[minmax(0,1fr)_88px]">
                <div><label htmlFor="prod-name" className={lbl}>Name <span className="text-rose-500">*</span></label><input id="prod-name" value={p.name || ""} onChange={(e) => set("name", e.target.value)} className={field} /></div>
                <div><label htmlFor="prod-unit" className={lbl}>Unit <span className="text-rose-500">*</span></label><input id="prod-unit" value={p.uom || "pcs"} onChange={(e) => set("uom", e.target.value)} className={field} /></div>
              </div>
              <div className="!mt-6 border-t border-hairline pt-6"><h3 className="text-base font-semibold text-ink-primary">Barcodes</h3>
                <p className="mt-0.5 text-label text-ink-tertiary">Scanning any of them finds this product.</p></div>
              {canStock && !readOnly && <div className="flex flex-wrap items-center gap-2.5">
                <button type="button" onClick={() => setShowCode((v) => !v)} disabled={!p.barcode}
                  className={controlClass()}>
                  <M n="barcode" c="text-base" />{showCode ? "Hide code" : "Show code"}</button>
                <button type="button" onClick={() => genCode("ean13")} disabled={codeBusy || !editing || !!p.barcode} title={!editing ? "Save first" : p.barcode ? "This product already has a barcode" : ""}
                  className={controlClass()}>Generate barcode</button>
                <button type="button" onClick={() => genCode("qr")} disabled={codeBusy || !editing}
                  title={!editing ? "Save first" : p.barcode ? "Adds a QR as an extra code. The current barcode stays and keeps scanning." : ""}
                  className={controlClass()}>Generate QR</button>
              </div>}
              {showCode && p.barcode && (
                <div className="flex items-center gap-3 rounded-lg bg-white p-3 shadow-control">
                  <CodeSvg data={p.barcode} type={svgType(p.barcode_type)} />
                  <span className="break-all text-sm tabular-nums text-ink-secondary">{p.barcode}</span>
                </div>
              )}
              {editing && (
                <div className="pt-1">
                  {codes === null ? <div className="text-label text-ink-tertiary">Loading…</div> : (
                    <ul className="space-y-1">
                      {codes.map((c) => (
                        <li key={c.id} className="flex items-center gap-2 py-1 text-sm">
                          <span className="break-all tabular-nums text-ink-primary">{c.barcode}</span>
                          {c.barcode_type && <span className="text-label text-ink-tertiary">{barcodeTypeLabel(c.barcode_type)}</span>}
                          {c.is_main && <Badge size="sm">Main</Badge>}
                          {canStock && !readOnly && <button type="button" onClick={() => removeCode(c)} disabled={codeBusy} aria-label={`Remove barcode ${c.barcode}`}
                            className={`${ICON_BTN} ml-auto`}><M n="close" c="text-sm" /></button>}
                        </li>
                      ))}
                      {codes.length === 0 && <li><EmptyState size="inline" title="No barcode yet." /></li>}
                    </ul>
                  )}
                  {canStock && !readOnly && <div className="mt-2 flex items-center gap-2 max-sm:flex-wrap">
                    <input value={newCode} onChange={(e) => setNewCode(e.target.value)} maxLength={100} aria-label="Add a barcode"
                      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addCode(); } }}
                      placeholder="Scan or type another barcode" className={`${field} tabular-nums`} />
                    <TeklySelect value={newType} onChange={(e) => setNewType(e.target.value)} aria-label="Barcode type"
                      className={`${field} !w-36`}>
                      <option value="">Any type</option>
                      {BARCODE_TYPES.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
                    </TeklySelect>
                    <ScanButton title="Scan a barcode" onScan={(c) => addCode(c)} />
                    <button type="button" onClick={() => addCode()} disabled={codeBusy || !newCode.trim()}
                      className={controlClass()}>Add</button>
                  </div>}
                </div>
              )}
            </div>
            <h3 className="!mt-6 border-t border-hairline pt-6 text-base font-semibold text-ink-primary">Product details</h3>
            {/* Built-in and custom fields in the order set in Settings → Forms → Customize. */}
            <LayoutFields layout={layout} gap="gap-x-3 gap-y-4" blocks={{
              category: { half: true, el: <div><label className={lbl}>Category{star("category")}</label><CategoryPicker entity="product" value={p.category_id} onChange={(id) => set("category_id", id)} /></div> },
              description: { el: <div><label className={lbl}>Description{star("description")}</label><textarea value={p.description || ""} onChange={(e) => set("description", e.target.value)} rows={3} className={field} /></div> },
              code: { half: true, el: <div><label className={lbl}>Code{star("code")}</label><input value={p.code || ""} onChange={(e) => set("code", e.target.value)} className={`${field} tabular-nums`} /></div> },
              sku: { half: true, el: <div><label className={lbl}>SKU{star("sku")}</label><input value={p.sku || ""} onChange={(e) => set("sku", e.target.value)} className={`${field} tabular-nums`} /></div> },
              mpn: { half: true, el: <div><label htmlFor="prod-mpn" className={lbl}>MPN{star("mpn")} <span className="font-normal text-ink-tertiary">(manufacturer part number)</span></label><input id="prod-mpn" value={p.mpn || ""} maxLength={64} onChange={(e) => set("mpn", e.target.value)} className={`${field} tabular-nums`} /></div> },
              stock_policy: { el: <>
                <div className="mt-3 space-y-3 border-t border-hairline pt-6">
                  <h3 className="text-base font-semibold text-ink-primary">Stock tracking</h3>
                  <div className="flex items-center justify-between"><span className="text-ink-primary">Track inventory</span>{readOnly ? onOff(tracked) : <Switch size="sm" label="Track inventory" on={tracked} onChange={(v) => set("track_inventory", v)} />}</div>
                  {!tracked ? <p className="text-ink-tertiary">No quantity is kept. It's sold and used freely at its price and cost, like screws or cleaning fluid.</p> : <>
                  <div className="flex items-center justify-between"><span className="text-ink-primary">Expiration tracking</span>{readOnly ? onOff(p.expiry_tracking) : <Switch size="sm" label="Expiration tracking" on={!!p.expiry_tracking} onChange={(v) => set("expiry_tracking", v)} />}</div>
                  {/* Turning serials on needs "Track serial numbers"; without it the switch is left out (like Orderry) */}
                  {(p.serialized || can("can_track_serials")) && <div className="flex items-center justify-between"><span className="text-ink-primary">Serial-number tracking{!readOnly && <span className="block text-label text-ink-tertiary">Can't be turned off later</span>}</span>{readOnly ? onOff(p.serialized) : <Switch size="sm" label="Serial-number tracking" on={!!p.serialized} onChange={(v) => set("serialized", v)} />}</div>}

                  <div className="flex items-center justify-between"><span className="text-ink-primary">Min stock (reorder at)</span><input type="number" min={0} aria-label="Min stock" value={p.min_stock ?? 0} onChange={(e) => set("min_stock", Number(e.target.value))} className="glass-input w-24 text-right tabular-nums" /></div>
                  </>}
                </div>
              </> },
              pricing: { el: <>
                {(seeCost || seePrice) && <div className="mt-3 border-t border-hairline pt-6">
                  <div className="mb-4 flex items-center gap-3"><h3 className="text-base font-semibold text-ink-primary">{seeCost ? "Pricing & margin" : "Pricing"}</h3>
                    {seeCost && seePrice && <Badge tone={margin != null && margin < 0 ? "danger" : "neutral"} size="sm">{margin == null ? "No sell price, no margin" : `Margin ${margin}%`}</Badge>}</div>
                  <div className="grid grid-cols-2 gap-4">
                    {seeCost && <div><label htmlFor="prod-cost" className={lbl}>Cost price ({currencySymbol()})</label><input id="prod-cost" type="number" step="any" min={0} value={p.cost_price ?? 0} onChange={(e) => set("cost_price", e.target.value)} className={`${field} tabular-nums`} /></div>}
                    {seePrice && <><div><label htmlFor="prod-sell" className={lbl}>Store price ({currencySymbol()})</label><input id="prod-sell" type="number" step="any" min={0} value={p.sell_price ?? 0} onChange={(e) => set("sell_price", e.target.value)} className={`${field} tabular-nums`} /></div>
                    <div><label htmlFor="prod-repair" className={lbl}>Repair price ({currencySymbol()}) <span className="font-normal text-ink-tertiary">(on work orders)</span></label>
                      <input id="prod-repair" type="number" step="any" min={0} value={p.repair_price ? p.repair_price : ""} placeholder={`Same as store price (${money(Number(p.sell_price) || 0)})`}
                        onChange={(e) => set("repair_price", e.target.value)} className={`${field} tabular-nums`} /></div></>}
                  </div>
                </div>}
              </> },
              compatibility: { el: <>
                {(() => {
                  const compat = p.compatibility_json || {};
                  const fits: { brand?: string; model?: string }[] = Array.isArray(compat.fits) ? compat.fits : [];
                  const setFits = (next: any[]) => set("compatibility_json", { ...compat, fits: next });
                  return (
                    <div className="mt-3 space-y-2.5 border-t border-hairline pt-6">
                      <div className="flex items-center gap-3">
                        <h3 className="text-base font-semibold text-ink-primary">Compatible devices</h3>
                        {!readOnly && <button type="button" onClick={() => setFits([...fits, { brand: "", model: "" }])} className="hit44 text-sm font-medium text-primary hover:underline">+ Add</button>}
                      </div>
                      {!readOnly && <p className="text-label text-ink-tertiary">Flagged as “Fits” when adding parts on a matching device. Blank model = any model of that brand.</p>}
                      {fits.length === 0 && <p className="text-label text-ink-tertiary">None yet.</p>}
                      {fits.map((f, i) => (
                        <div key={i} className="flex items-center gap-1.5">
                          <input className={field} placeholder="Brand" value={f.brand || ""} onChange={(e) => setFits(fits.map((x, j) => j === i ? { ...x, brand: e.target.value } : x))} />
                          <input className={field} placeholder="Model (blank = any)" value={f.model || ""} onChange={(e) => setFits(fits.map((x, j) => j === i ? { ...x, model: e.target.value } : x))} />
                          {!readOnly && <button aria-label="Remove line" type="button" onClick={() => setFits(fits.filter((_, j) => j !== i))} className={ICON_BTN}><M n="close" c="text-sm" /></button>}
                        </div>
                      ))}
                    </div>
                  );
                })()}
              </> },
            }} custom={(ids) => <CustomFields entity="product" only={ids} bare={!!ids} value={p.custom_data || {}} onChange={(cd) => set("custom_data", cd)} creating={!editing} />} />
          </>)}
          </ReadOnly>

          {kind === "product" && tabFailed === ptab && <LoadFailed what={ptab === "stock" ? "the stock" : ptab === "purchasing" ? "the purchase orders" : `the ${ptab}`} onRetry={() => setTabFailed(null)} />}
          {kind === "product" && shown === "stock" && (<>
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-base font-semibold text-ink-primary">{binsOn ? "Stock by location and bin" : "Stock by location"}</h3>
              {canStock && <button type="button" onClick={() => { setAdjErr(null); setAdjOpen((o) => !o); }} className={controlClass()}><M n={adjOpen ? "close" : "tune"} c="text-sm" />{adjOpen ? "Cancel" : "Adjust stock"}</button>}
            </div>
            {adjOpen && canStock && (
              <div className="mb-4 space-y-4 border-b border-hairline pb-5">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1"><label className={lbl}>Location</label>
                    <TeklySelect value={adjLoc} onChange={(e) => { setAdjErr(null); setAdjLoc(e.target.value); setAdjBin(""); }} className={field}>{locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
                  <div className="space-y-1"><label className={lbl}>Type</label>
                    <TeklySelect value={adjType} onChange={(e) => { setAdjErr(null); setAdjType(e.target.value); }} className={field}><option value="receive">Receive (+)</option><option value="writeoff">Write off (damaged or lost)</option><option value="adjust">Correction</option></TeklySelect></div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1"><label className={lbl}>Quantity</label><input type="number" value={adjQty} onChange={(e) => { setAdjErr(null); setAdjQty(e.target.value); }} className={field} placeholder="0" /></div>
                  <div className="space-y-1"><label className={lbl}>Note</label><input value={adjNote} onChange={(e) => setAdjNote(e.target.value)} className={field} placeholder="Reason (optional)" /></div>
                </div>
                {seeCost && !adjOut && (
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1"><label className={lbl}>Unit cost (optional)</label>
                      <input type="number" min={0} value={adjCost} onChange={(e) => setAdjCost(e.target.value === "" ? "" : Math.max(0, Number(e.target.value) || 0))} className={field} placeholder="Average" title="Blank uses the product's average cost; 0 = free stock. Needed only for an item with no saved cost yet." /></div>
                  </div>
                )}
                {!adjOut && adjBins.length > 0 && (
                  <div className="space-y-1"><label htmlFor="adjust-into-bin" className={lbl}>Into bin</label>
                    <BinSelect id="adjust-into-bin" aria-label="Into bin" bins={adjBins} value={adjBin} onChange={setAdjBin} /></div>
                )}
                {adjTakes && id && (
                  <LineBins partId={id} locationId={adjLoc} reload={adjReload} qty={Math.abs(Number(adjQty))} value={adjPicked} label={p.name || "this product"}
                    onPicked={setAdjPicked} onQty={(n) => setAdjQty(String(Number(adjQty) < 0 ? -n : n))} />
                )}
                {adjNeedsSerials && (
                  <div className="space-y-1"><label className={lbl}>{adjType === "writeoff" ? "IMEI / serial of each unit written off" : "IMEI / serial of each unit"}</label>
                    {adjType === "writeoff"
                      ? <UnitSerials partId={id || ""} need={Math.floor(Number(adjQty))} value={adjSerials} onChange={setAdjSerials} label={p.name} showBins={binsOn} />
                      : <SerialEntry value={adjSerials} onChange={setAdjSerials} target={Math.floor(Number(adjQty))} partId={id} />}</div>
                )}
                {adjErr && <div role="alert" className="flex items-start gap-1.5 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700"><M n="error" c="text-sm mt-px shrink-0" /><span className="min-w-0">{adjErr}</span></div>}
                <div><ControlButton variant="main" onClick={submitAdjust} disabled={adjBusy}>{adjBusy ? "Saving…" : "Apply adjustment"}</ControlButton></div>
              </div>
            )}
            {stock === null
              ? <p className="text-ink-tertiary">Loading stock…</p>
              : stock.items.length === 0
                ? <EmptyState size="inline" title="No stock at any location yet." />
                : <div className="overflow-hidden rounded-lg bg-white shadow-control">
                    <div className={`grid ${stockCols} gap-3 px-4 py-3 border-b border-hairline text-label font-medium text-ink-tertiary`}><span>{binsOn ? "Location · bin" : "Location"}</span><span className="text-right">Reserved</span><span className="text-right">In stock</span><span className="text-right">Value</span>{binsOn && <span />}</div>
                    <div className="divide-y divide-[rgb(var(--c-hairline))]">
                      {(binsOn ? stock.items : byLocation(stock.items)).map((s: StockRow, i) => (
                        <div key={i} className={`grid ${stockCols} gap-3 px-4 py-3 items-center`}>
                          <span className="min-w-0 break-words font-medium text-ink-primary">{s.bin ? <>{s.location} · <span className="text-primary">{s.bin}</span></> : <>{s.location}{binsOn && <span className="ml-1.5 text-label font-normal text-ink-tertiary">no bin</span>}</>}</span>
                          <span className="text-right tabular-nums text-ink-secondary">{s.reserved}</span>
                          <span className="text-right tabular-nums font-medium text-ink-primary">{s.available}</span>
                          <span className="text-right tabular-nums text-ink-secondary">{s.value == null ? "—" : money(s.value)}</span>
                          {binsOn && <span className="text-right">{s.available > 0 && s.location_id && canStock && <button type="button" onClick={() => setMoveRow(s)} className="text-label font-medium text-primary hover:underline">Move</button>}</span>}
                        </div>
                      ))}
                    </div>
                    <div className={`grid ${stockCols} gap-3 px-4 py-3 border-t border-hairline font-medium`}>
                      <span className="self-center text-ink-primary">Total</span>
                      <span className="text-right tabular-nums">{stock.total_reserved ?? 0}</span>
                      <span className="text-right tabular-nums">{stock.total_available}</span>
                      <span className="text-right tabular-nums">{stock.total_value == null ? "—" : money(stock.total_value)}</span>
                      {binsOn && <span />}
                    </div>
                  </div>}
          </>)}

          {kind === "product" && shown === "units" && (<>
            <div className="flex items-center gap-2 mb-3">
              <button type="button" onClick={() => setUnitLabels(true)} disabled={unitSel.size === 0} className={controlClass()}><M n="print" c="text-sm" />Print serial labels{unitSel.size ? ` (${unitSel.size})` : ""}</button>
              <span className="flex-1" />
              <span className="text-label text-ink-tertiary">{(units || []).filter((u) => u.status === "in_stock").length} in stock · {(units || []).length} in all</span>
            </div>
            {units === null
              ? <p className="text-ink-tertiary">Loading units…</p>
              : units.length === 0
                ? <p className="text-ink-tertiary">No units yet. Each unit appears here with its serial or IMEI when it's received.</p>
                : <div className="overflow-hidden rounded-lg bg-white shadow-control">
                    <div className="grid grid-cols-[auto_1fr_auto_auto] gap-3 px-4 py-3 border-b border-hairline text-label font-medium text-ink-tertiary">
                      <input type="checkbox" aria-label="Select all units" checked={units.every((u) => unitSel.has(u.id))} onChange={(e) => setUnitSel(e.target.checked ? new Set(units.map((u) => u.id)) : new Set())} />
                      <span>Serial / IMEI</span><span>Status</span><span className="text-right">{binsOn ? "Bin" : ""}</span></div>
                    <div className="divide-y divide-[rgb(var(--c-hairline))]">
                      {units.map((u) => (
                        <div key={u.id} className="grid grid-cols-[auto_1fr_auto_auto] gap-3 px-4 py-3 items-center">
                          <input type="checkbox" aria-label={`Select ${u.serial_number}`} checked={unitSel.has(u.id)} onChange={() => { const n = new Set(unitSel); n.has(u.id) ? n.delete(u.id) : n.add(u.id); setUnitSel(n); }} />
                          <button type="button" onClick={() => setPassport(u.id)} className="text-left font-medium text-primary hover:underline truncate">{u.serial_number}</button>
                          <span className={u.status === "in_stock" ? "text-emerald-700 font-medium" : "text-ink-secondary"}>{u.status_label}</span>
                          <span className="text-right text-ink-tertiary">{binsOn ? u.bin || "No bin" : ""}</span>
                        </div>
                      ))}
                    </div>
                  </div>}
          </>)}

          {kind === "product" && shown === "batches" && (
            batches === null
              ? <p className="text-ink-tertiary">Loading batches…</p>
              : batches.length === 0
                ? <p className="text-ink-tertiary">No batches yet. Each delivery shows here with its cost and what is left of it.</p>
                : <div className="overflow-hidden rounded-lg bg-white shadow-control">
                    <div className={`grid ${batchCols} gap-3 px-4 py-3 border-b border-hairline text-label font-medium text-ink-tertiary`}><span>Document · Supplier</span><span className="text-right max-sm:hidden">{seeCost && "Unit cost"}</span><span className="text-right">Remaining</span><span className="text-right max-sm:hidden">{seeCost && "Amount"}</span><span className="text-right">Expiry</span></div>
                    <div className="divide-y divide-[rgb(var(--c-hairline))]">
                      {batches.map((b) => (
                        <div key={b.id} className={`grid ${batchCols} gap-3 px-4 py-3 items-center`}>
                          <div className="min-w-0"><span className="font-medium text-ink-primary tabular-nums">{b.document || "—"}</span>{b.supplier && <span className="ml-2 text-ink-tertiary">{b.supplier}</span>}<div className="text-label text-ink-tertiary">{[b.warehouse !== b.location && b.warehouse !== "Main stock" ? b.warehouse : null, b.location].filter(Boolean).join(" · ") || "—"} · {fmtDate(b.received_at || undefined)}</div></div>
                          <span className="text-right tabular-nums text-ink-secondary max-sm:hidden">{seeCost && money(b.unit_cost ?? 0)}</span>
                          <span className="text-right tabular-nums font-medium text-ink-primary">{b.qty_remaining ?? 0}<span className="text-ink-tertiary font-normal">/{b.qty_received ?? 0}</span></span>
                          <span className="text-right tabular-nums text-ink-secondary max-sm:hidden">{seeCost && money(b.amount ?? 0)}</span>
                          <span className="text-right text-ink-tertiary whitespace-nowrap">{b.expiry_date ? fmtDay(b.expiry_date) : "—"}</span>
                        </div>
                      ))}
                    </div>
                  </div>
          )}

          {kind === "product" && shown === "movements" && (
            moves === null
              ? <p className="text-ink-tertiary">Loading movements…</p>
              : moves.length === 0
                ? <EmptyState size="inline" title="No stock movements yet." />
                : (() => {
                    const shown = moves.filter((m) => mvFilter === "all" || (mvFilter === "in" ? m.qty >= 0 : m.qty < 0));
                    return <>
                      <Segments label="Movements" toggle value={mvFilter} onChange={(v) => setMvFilter(v as typeof mvFilter)}
                        options={[{ v: "all", t: "All" }, { v: "in", t: "In" }, { v: "out", t: "Out" }]} />
                      <MoveRows rows={shown} bins={binsOn} cost />
                      {shown.length === 0 && <p className="text-ink-tertiary">Nothing {mvFilter === "in" ? "came in" : "went out"}.</p>}
                    </>;
                  })()
          )}

          {kind === "product" && shown === "purchasing" && (<>
            <div className="overflow-hidden rounded-lg bg-white shadow-control">
              <div className="px-4 py-3 border-b border-hairline font-medium text-ink-primary">Purchase orders{pos ? ` (${pos.length})` : ""}</div>
              {pos === null ? <p className="text-ink-tertiary p-4">Loading…</p>
                : pos.length === 0 ? <p className="text-ink-tertiary p-4">Not on an open purchase order.</p>
                : <div className="divide-y divide-[rgb(var(--c-hairline))]">
                    {pos.map((o) => (
                      <div key={o.id} className="px-4 py-3 flex items-center justify-between">
                        <div><span className="font-medium text-ink-primary">{o.po_number || "Purchase order"}</span><Badge size="sm" className="ml-2">{sentence(o.status)}</Badge></div>
                        <div className="text-right text-ink-secondary"><span className="tabular-nums font-medium">{o.qty_received ?? 0} of {o.qty_ordered ?? 0} received</span>{o.expected_at && <span className="text-ink-tertiary"> · expected {fmtDay(o.expected_at)}</span>}</div>
                      </div>
                    ))}
                  </div>}
            </div>
            <div className="overflow-hidden rounded-lg bg-white shadow-control">
              <div className="px-4 py-3 border-b border-hairline font-medium text-ink-primary">Held for jobs{resv ? ` (${resv.length})` : ""}</div>
              {resv === null ? <p className="text-ink-tertiary p-4">Loading…</p>
                : resv.length === 0 ? <p className="text-ink-tertiary p-4">None held for a job.</p>
                : <div className="divide-y divide-[rgb(var(--c-hairline))]">
                    {resv.map((r) => (
                      <div key={r.id} className="px-4 py-3 flex items-center justify-between"><span className="font-medium text-ink-primary">{r.order_number || "A job"}</span><div className="text-right text-ink-secondary"><span className="font-medium">{r.qty}</span>{r.expires_at && <span className="text-ink-tertiary"> · until {fmtDate(r.expires_at)}</span>}</div></div>
                    ))}
                  </div>}
            </div>
          </>)}

          {kind === "service" && <ReadOnly on={readOnly}><ServiceForm p={p} set={set} readOnly={readOnly} /></ReadOnly>}

          {kind === "asset" && (
            <div className="space-y-3.5">
              <div><label className={lbl}>Device / model</label><div className="text-sm text-ink-primary">{[p.brand, p.model].filter(Boolean).join(" ") || "—"}</div></div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className={lbl}>Serial / IMEI</label><div className="text-sm tabular-nums text-ink-primary">{p.imei || p.serial || "—"}</div></div>
                <div><label className={lbl}>Ownership</label><div className="text-sm text-ink-primary">{p.owner_type && p.owner_type !== "client" ? sentence(p.owner_type) : "Customer"}</div></div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className={lbl}>Condition</label><div className="text-sm text-ink-primary">{p.condition || "—"}</div></div>
                <div><label className={lbl}>Status</label><div className="text-sm text-ink-primary">{sentence(p.asset_status || "in use")}</div></div>
              </div>
              <p className="text-xs text-ink-tertiary">Full editing opens from the work order. This drawer shows the registered profile.</p>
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
            const fixed = (p.price_mode || "sum") === "fixed";
            const stdTotal = comps.reduce((s, c) => s + (c.std_price || 0) * (c.qty || 1), 0);
            return (
            <ReadOnly on={readOnly}>
            <div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="sm:col-span-2"><label htmlFor="kit-name" className={lbl}>Job kit name <span className="text-rose-500">*</span></label><input id="kit-name" value={p.name || ""} maxLength={200} onChange={(e) => set("name", e.target.value)} className={field} /></div>
                <div><label htmlFor="kit-cat" className={lbl}>Category</label><CategoryPicker id="kit-cat" entity="bundle" disabled={readOnly} value={p.category_id} onChange={(cid) => set("category_id", cid)} /></div>
              </div>

              <SheetSection title="What's in it">
                {comps.length === 0 && <EmptyState size="inline" title="Nothing yet. Add a service or a product." className="!pt-0" />}
                <div className="divide-y divide-[rgb(var(--c-hairline))]">
                {comps.map((c: any, idx: number) => (
                  <div key={c.ref_id + idx} className="py-2.5 first:pt-0">
                    <div className="flex items-center gap-3 max-sm:flex-wrap">
                      <span className="min-w-0 flex-1 max-sm:basis-full">
                        <span className="flex items-center gap-2 text-ink-primary"><span className="truncate font-medium">{c.name || (c.missing ? "An item that no longer exists" : c.ref_id)}</span>{c.missing && <Badge tone="warning" size="sm">Missing</Badge>}</span>
                        <span className="block text-xs text-ink-tertiary">{c.ref_type === "service" ? "Service" : "Product"}</span>
                      </span>
                      <input type="number" min={1} value={c.qty} onChange={(e) => setQty(idx, Number(e.target.value))} className="glass-input w-20 text-center tabular-nums" aria-label="Quantity" />
                      {seePrice && <span className="w-24 text-right tabular-nums text-ink-primary max-sm:flex-1">{money((c.std_price || 0) * (c.qty || 1))}</span>}
                      {!readOnly && <button type="button" onClick={() => removeComp(idx)} aria-label="Remove line" title="Remove" className={ICON_BTN}><M n="close" c="text-base" /></button>}
                    </div>
                    {c.ref_type === "product" && readOnly && c.device_variant && (
                      <p className="mt-1 text-label text-ink-tertiary">Picks the part that fits the device</p>
                    )}
                    {c.ref_type === "product" && !readOnly && (
                      <label className="mt-1.5 flex items-center gap-2 text-label text-ink-secondary max-sm:min-h-11" title="On a job, swaps this part for the one in its category that fits the device">
                        <input type="checkbox" checked={!!c.device_variant} onChange={() => toggleVariant(idx)} />Pick the part that fits the device
                      </label>
                    )}
                  </div>
                ))}
                </div>
                {!readOnly && <div className="mt-3 flex items-center gap-2.5 max-sm:flex-col max-sm:items-stretch">
                  <Segments label="What to add" value={compKind} onChange={(v) => setCompKind(v as typeof compKind)} wide
                    options={[{ v: "service", t: "Services" }, { v: "product", t: "Products" }]} />
                  <div className="min-w-0 flex-1"><CatalogPicker key={compKind} type={compKind} openOnFocus placeholder={`Choose a ${compKind}…`} onPick={addComp} /></div>
                </div>}
              </SheetSection>

              {seePrice && <SheetSection title="Price">
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label htmlFor="kit-mode" className={lbl}>Pricing</label>
                    <TeklySelect id="kit-mode" value={p.price_mode || "sum"} onChange={(e) => set("price_mode", e.target.value)} className={field}>
                      <option value="sum">Sum of items</option>
                      <option value="fixed">Fixed kit price</option>
                    </TeklySelect>
                  </div>
                  {fixed && <div><label htmlFor="kit-price" className={lbl}>Kit price ({currencySymbol()})</label>
                    <input id="kit-price" type="number" min={0} step="any" value={p.price ?? 0} onChange={(e) => set("price", e.target.value)} className={`${field} tabular-nums`} /></div>}
                </div>
                <dl className="mt-4 space-y-1.5 text-sm">
                  <div className="flex justify-between gap-3 text-ink-secondary"><dt>Bought separately</dt><dd className="tabular-nums">{money(stdTotal)}</dd></div>
                  {fixed && stdTotal > Number(p.price || 0) && <div className="flex justify-between gap-3 text-emerald-700"><dt>Customer saves</dt><dd className="tabular-nums">{money(stdTotal - Number(p.price || 0))}</dd></div>}
                  <div className="flex justify-between gap-3 border-t border-hairline pt-2 font-semibold text-ink-primary"><dt>Kit price</dt><dd className="tabular-nums">{money(fixed ? Number(p.price) || 0 : stdTotal)}</dd></div>
                </dl>
              </SheetSection>}

              <SheetSection title="On the customer's invoice">
                {readOnly ? <span className="text-sm text-ink-primary">{kitPrintLabel(p.print_mode)}</span>
                  : <KitPrintChoice value={p.print_mode || "itemized"} onChange={(v) => set("print_mode", v)} />}
              </SheetSection>
            </div>
            </ReadOnly>
            );
          })()}
        </div>}
        {/* Info/success toast: sticks to the bottom of the scrolling body, which ends where the footer
            begins, so it floats just above the footer at any footer height instead of hiding behind it. */}
        {toast && <div className="sticky bottom-3 mx-auto w-fit max-w-[90%] rounded-md bg-ink-primary px-4 py-2 text-sm font-medium text-white shadow-clay-drawer text-center z-20">{toast}</div>}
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
