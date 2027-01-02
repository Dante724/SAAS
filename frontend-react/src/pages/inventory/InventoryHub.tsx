import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Dialog from "../../components/Dialog";
import Drawer from "../../components/Drawer";
import { Field, fieldClass } from "../../components/Field";
import { useEffect, useState, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import LinkFilter from "../../components/LinkFilter";
import Shell, { M } from "../../components/Shell";
import EmptyState, { TableEmpty } from "../../components/EmptyState";
import ScanStockPanel from "../../components/ScanStockPanel";
import { api, downloadAuthed, getLocationScope, idempotencyKey, openAuthedDoc } from "../../api/client";
import { missingBarcodesMessage } from "../../lib/barcodes";
import { shrinkImageFile } from "../../lib/files";
import { Product, Supplier, PO, Service, Bundle, Asset, currencySymbol, money } from "./types";
import { analyzePaste, gridToRows, mergeRemap, loadRememberedMap, saveRememberedMap, fileToGrid, mapByHeader, splitSerials, postingCost, bookedCost, costSource, initialChoice, needsChoice, isNewChoice, FIELD_LABELS, FIELD_ORDER } from "./pasteMap";
import type { PasteField, PostRow } from "./pasteMap";
import InventoryDrawer, { DrawerKind } from "./InventoryDrawer";
import PODrawer from "./PODrawer";
import NewPODrawer from "./NewPODrawer";
import PurchasingCockpit from "./PurchasingCockpit";
import MergeProductsDialog from "./MergeProductsDialog";
import { NOT_DRAFT_REASON, isDraftPO, poMergeBlock } from "./poMerge";
import BinsPanel from "./BinsPanel";
import BinScanField, { ScannedBin } from "../../components/BinScanField";
import StocktakeDrawer from "./StocktakeDrawer";
import LeftOut from "./LeftOut";
import SupplierReturnModal from "./SupplierReturnModal";
import ConversionModal from "./ConversionModal";
import PostingDrawer from "./PostingDrawer";
import TransferDrawer, { TRANSFER_STATUS } from "./TransferDrawer";
import AssetDrawer from "../orders/AssetDrawer";
import { useTerminology, assetNoun } from "../../lib/useTerminology";
import { assetStatusTone } from "./statusTone";
import { cachedPref, loadPref, savePref } from "../../lib/userPref";
import Pager from "../../components/Pager";
import SerialEntry from "../../components/SerialEntry";
import UnitSerials, { unnamedUnits } from "../../components/UnitSerials";
import DateField from "../../components/DateField";
import AssetStateTabs, { AssetCounts, useAssetState } from "../../components/AssetStateTabs";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { useMe, hasFeature } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import { alertDialog, confirmDialog, promptDialog } from "../../lib/dialog";
import { type BlockedItem, keptMessage, splitBlocked, writeOffPrompt } from "./archiveBlocked";
import { printHtmlInFrame } from "../../lib/safeHtml";
import { MoreMenu, inputCls } from "../invoices/billing";
import { humanize } from "../../lib/humanize";
import { unitMarginPct } from "../../lib/margin";
import { fmtDay, fmtServerTime } from "../../lib/serverTime";
import { RowMenu } from "../../components/RowMenu";
import { loadFailed } from "../../lib/notice";
import { clickableRow } from "../../lib/clickable";
import { TableCount, theadRowClass, useClientSort } from "../../components/Table";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import SelectionBar, { SelectionBarOverlay, pickingRowClass } from "../../components/SelectionBar";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { BinSelect, LineBins, binsProblem, type PickedLine } from "../../components/BinPicker";
import StockBinsPeek from "../../components/StockBinsPeek";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { binsChanged, type Bin } from "../../lib/stockBins";
import LockNote from "../../components/LockNote";
import { type ReorderRow, blockedReason, draftCount, orderable, jobsReason, lowReason, makeDraftLabel, onOrderNote, rowSupplier } from "./reorderList";

type Tab = "stock" | "devices" | "services" | "bundles" | "purchase-orders"
  | "postings" | "reservations" | "conversions" | "transfers" | "stock-takes" | "write-offs" | "returns" | "bins";

const TABS: { id: Tab; label: string; count?: string }[] = [
  { id: "stock", label: "Stock" }, { id: "devices", label: "Devices & assets" },
  { id: "purchase-orders", label: "Purchase orders" }, { id: "postings", label: "Stock postings" },
  { id: "reservations", label: "Reservations" }, { id: "bins", label: "Bins" }, { id: "conversions", label: "Conversions" },
  { id: "transfers", label: "Transfers" }, { id: "stock-takes", label: "Stock takes" },
  { id: "write-offs", label: "Write-offs" }, { id: "returns", label: "Return to supplier" },
];

// A set filter reads as active in the primary tint; an unset one stays neutral.
const filterSel = (on: boolean) => `h-9 px-3 text-xs font-semibold rounded-lg border cursor-pointer ${on ? "bg-primary/10 text-primary border-primary/30" : "bg-white text-ink-secondary border-slate-200 hover:bg-slate-50"}`;

// A raw API value ("partially_received", "IN") as sentence-case words ("Partially received").
const sentence = (s?: string | null) => { const h = humanize(s).toLowerCase(); return h ? h[0].toUpperCase() + h.slice(1) : ""; };
// A date for a history row: a bare shop date as-is, a timestamp in the viewer's clock.
const dayOf = (v?: string | null) => (!v ? "" : v.length <= 10 ? fmtDay(v) : fmtServerTime(v, { month: "short", day: "numeric", year: "numeric" }));
// Bulk-bar buttons: compact ghost buttons; Archive reads as danger without shouting.
// Greyed, they look like every other disabled button (Button.tsx): neutral grey, not faded pink.
const bulkBtn = buttonClass("secondary", "sm", "gap-1");
const bulkDanger = buttonClass("danger", "sm", "gap-1");

// Margin as a percentage: ink when healthy, red only when the part sells below cost. The server's
// figure when it sent one; else the same rule worked out here (lib/margin).
export function marginOf(p: Pick<Product, "margin_pct" | "sell_price" | "cost_price" | "avg_cost">): number | null {
  if (p.margin_pct != null) return p.margin_pct;
  return unitMarginPct(p.sell_price, p.avg_cost, p.cost_price);
}

// Exception-only stock status: healthy rows show a plain number (returns null),
// only out/low get a coloured pill — so the eye lands on what needs action.
// A failed load must not look like an empty shop: "No stock yet" after a server error sent
// people to re-enter stock they already had (launch review B9).
export function StockLoadError({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center text-center gap-3 max-w-sm mx-auto">
      <M n="cloud_off" c="text-2xl text-ink-tertiary" />
      <div><div className="font-semibold text-ink-primary text-sm">Couldn't load your stock</div><div className="text-ink-tertiary mt-0.5">Your products are safe. Check your connection and try again.</div></div>
      <button onClick={onRetry} className={`${ghostBtn} mt-1`}><M n="refresh" c="text-sm" />Try again</button>
    </div>
  );
}

const primaryBtn = buttonClass("primary", "md");
const ghostBtn = buttonClass("secondary", "md");

// Empty history tab: why it's worth having, and (when the header has no button) the first step.
const AUDIT_EMPTY: Record<string, { why: string; action?: string }> = {
  postings: { why: "Paste or type a supplier delivery to bring stock in. Every receipt, count and correction is listed here.", action: "Stock posting" },
  reservations: { why: "Products are held here when you add them to a work order or a confirmed appointment, so nobody sells them twice." },
  conversions: { why: "Turn a traded-in device into products, or products into a device, and keep both sides of your stock right." },
  transfers: { why: "Move stock between locations to keep each branch supplied. Every move is listed here." },
  "stock-takes": { why: "Count what is on the shelf and see the difference from what your stock says, product by product." },
  "write-offs": { why: "Record damaged, lost or expired products so your stock and costs stay accurate." },
  returns: { why: "Send faulty or unwanted stock back to a supplier: it leaves the warehouse and the supplier credits you or refunds you. Customer returns are made on the sale." },
};
function AuditEmpty({ tab, title, sub, onStart }: { tab: string; title: string; sub: string; onStart?: () => void }) {
  const e = AUDIT_EMPTY[tab];
  return (
    <div className="flex flex-col items-center text-center gap-1 max-w-sm mx-auto">
      <div className="text-sm font-semibold text-ink-primary">No {title.toLowerCase()} yet</div>
      <div className="text-xs text-ink-tertiary">{e?.why || sub}</div>
      {onStart && e?.action && <button onClick={onStart} className={`${ghostBtn} mt-2`}><M n="add" c="text-sm" />{e.action}</button>}
    </div>
  );
}

function stockPill(p: Product): { cls: string; dot: string; label: string } | null {
  const q = p.qty_available ?? 0;
  if (q <= 0) return { cls: "bg-rose-50 text-rose-700 border-rose-200/60", dot: "bg-rose-500", label: "Out of stock" };
  if (p.low_stock) return { cls: "bg-amber-50 text-amber-700 border-amber-200/60", dot: "bg-amber-500", label: `${q} left` };
  return null;
}

export default function InventoryHub() {
  const term = useTerminology();
  const keepsAssets = useAssets();
  const { can, me } = useMe();
  const [tab, setTab] = useState<Tab>("stock");
  const [products, setProducts] = useState<Product[] | null>(null);
  const [productsFailed, setProductsFailed] = useState(false);
  const [lowList, setLowList] = useState<Product[] | null>(null), [lowFailed, setLowFailed] = useState(false);
  // Devices tab pages on the server (the API serves at most 200 rows per request).
  const [aq, setAq] = useState("");
  const daq = useDebounced(aq.trim());
  const [aState, setAState] = useAssetState();                      // 19: active / written off, remembered
  const [aOwner, setAOwner] = useState<"" | "company" | "client">("");
  const ap = useServerPage<Asset, { counts?: AssetCounts }>("/assets", { search: daq || undefined, state: aState, owner_type: aOwner || undefined },
    { pageSize: 50, enabled: tab === "devices" && keepsAssets });
  const assets = ap.rows;
  const [services, setServices] = useState<Service[] | null>(null);
  const [bundles, setBundles] = useState<Bundle[] | null>(null);
  const [pos, setPos] = useState<PO[] | null>(null);
  const [poOpen, setPoOpen] = useState<string | null>(null);
  const [newPo, setNewPo] = useState(false);
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [drawer, setDrawer] = useState<{ kind: DrawerKind; id?: string | null; initial?: any } | null>(null);
  const [assetOpen, setAssetOpen] = useState<string | null>(null);
  const [scanStock, setScanStock] = useState(false);
  const [assetCreate, setAssetCreate] = useState(false);
  const [auditRows, setAuditRows] = useState<Record<string, any[] | null>>({});
  const [psel, setPsel] = useState<Set<string>>(new Set());
  const [asel, setAsel] = useState<Set<string>>(new Set());   // asset selection
  const PAGE_SIZE = 50;                 // numbered pagination — 50 rows/page (Stock + Devices)
  const [pPage, setPPage] = useState(1);   // Stock page
  const [poQ, setPoQ] = useState("");   // purchase orders search
  const [secPage, setSecPage] = useState(1);  // shared page for the other tabs (PO + audit) — one visible at a time
  const aToggle = (id: string) => setAsel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const [labelDlg, setLabelDlg] = useState(false);
  const [labelMode, setLabelMode] = useState<"product" | "asset">("product");
  const [labelTpls, setLabelTpls] = useState<any[]>([]);
  const [labelTplId, setLabelTplId] = useState("");
  const [labelCopies, setLabelCopies] = useState(1);
  const [labelErr, setLabelErr] = useState<string | null>(null);   // e.g. a product whose MPN isn't a valid EAN-13
  async function openLabelDlg(mode: "product" | "asset") {
    setLabelMode(mode);
    try {
      const d = await api.get<any>("/documents/templates");
      const wanted = mode === "asset" ? ["vehicle_label", "label", "product_label"] : ["label", "price_tag", "product_label"];
      const items = (d?.items || []).filter((t: any) => wanted.includes(t.doc_type));
      setLabelTpls(items); setLabelTplId(items[0]?.id || "");
    } catch { setLabelTpls([]); }
    setLabelErr(null); setLabelDlg(true);
  }
  async function printLabels() {
    if (!labelTplId) return;
    const url = labelMode === "asset" ? "/documents/render-asset-labels" : "/documents/render-labels";
    const body = labelMode === "asset"
      ? { template_id: labelTplId, asset_ids: [...asel], copies: labelCopies || 1 }
      : { template_id: labelTplId, part_ids: [...psel], copies: labelCopies || 1 };
    setLabelErr(null);
    try {
      const r = await api.post<any>(url, body);
      const html = r?.html; if (!html) return;
      printHtmlInFrame(html); setLabelDlg(false);
    } catch (e: any) { setLabelErr(e?.message || "Couldn't print these labels"); }
  }
  const labelSelCount = labelMode === "asset" ? asel.size : psel.size;
  const [pBusy, setPBusy] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);              // P2-06: merge the selected products
  const [mergedMsg, setMergedMsg] = useState<string | null>(null);
  const [posel, setPosel] = useState<Set<string>>(new Set());    // P2-06: draft POs picked to merge
  const [poBusy, setPoBusy] = useState(false);
  const [action, setAction] = useState<null | { kind: "transfer" | "stocktake" | "write-off" | "return" | "conversion" }>(null);
  const [stk, setStk] = useState<null | { id?: string }>(null);
  const [transferOpen, setTransferOpen] = useState<string | null>(null);   // a transfer's detail: Send / Receive
  const [conv, setConv] = useState(false);
  const [stockMenu, setStockMenu] = useState(false);
  const [navMore, setNavMore] = useState(false);   // Phase 2: overflow menu for secondary tabs
  const [pq, setPq] = useState("");
  const [ownAvail, setOwnAvail] = useState<"all" | "in" | "low" | "out">("in");
  // ?avail=low comes with a link from Home ("Reorder"). It wins while it is in the address and
  // leaves the person's own Availability choice as it was, so clearing it brings that back.
  const [linkSp, setLinkSp] = useSearchParams();
  const linkLow = linkSp.get("avail") === "low";
  const clearLink = () => setLinkSp((p) => { p.delete("avail"); return p; }, { replace: true });
  useEffect(() => { if (linkLow) setTab("stock"); }, [linkLow]);   // eslint-disable-line react-hooks/exhaustive-deps
  const avail = linkLow ? "low" : ownAvail;
  const setAvail = (v: "all" | "in" | "low" | "out") => { setOwnAvail(v); if (linkLow) clearLink(); };   // choosing for yourself ends the link's filter
  const [cat, setCat] = useState("");   // selected category_id ("" = all)
  const [wh, setWh] = useState("");     // selected warehouse_id ("" = all)
  const [bin, setBin] = useState("");   // selected bin_id ("" = all, "none" = stock in no bin)
  const [cats, setCats] = useState<{ id: string; name: string; depth: number }[]>([]);
  // Phase 2 — saved views: named filter combos (availability + category + warehouse), per-browser.
  type SavedView = { name: string; avail: "all" | "in" | "low" | "out"; cat: string; wh: string; bin?: string };
  // 144ca — saved views now sync across devices via /api/prefs (localStorage = instant cache).
  const VKEY = "listview:inventory-views";
  const [savedViews, setSavedViews] = useState<SavedView[]>(() => cachedPref<{ views: SavedView[] }>(VKEY, { views: [] }).views || []);
  const persistViews = (v: SavedView[]) => { setSavedViews(v); savePref(VKEY, { views: v }); };
  const viewActive = (v: SavedView) => avail === v.avail && cat === v.cat && wh === v.wh && bin === (v.bin || "");
  function applyView(v: SavedView) { setAvail(v.avail); setCat(v.cat); setWh(v.wh); setBin((cfg.enable_bins && v.bin) || ""); }
  async function saveCurrentView() {
    const name = await promptDialog("Name this view (its current filters are saved):");
    if (!name || !name.trim()) return;
    persistViews([...savedViews.filter((v) => v.name !== name.trim()), { name: name.trim(), avail, cat, wh, bin }]);
  }
  function deleteView(name: string) { persistViews(savedViews.filter((v) => v.name !== name)); }
  // Phase C — persisted density toggle (per browser). Comfortable default; compact for bulk scanning.
  const DKEY = "listview:inventory-density";
  const [density, setDensity] = useState<"comfortable" | "compact">(() => cachedPref<{ d: "comfortable" | "compact" }>(DKEY, { d: "comfortable" }).d || "comfortable");
  const setDens = (d: "comfortable" | "compact") => { setDensity(d); savePref(DKEY, { d }); };
  // reconcile saved views + density with the server once on mount (cross-device)
  useEffect(() => {
    loadPref<{ views: SavedView[] }>(VKEY, { views: savedViews }).then((v) => setSavedViews(v.views || []));
    loadPref<{ d: "comfortable" | "compact" }>(DKEY, { d: density }).then((v) => { if (v.d) setDensity(v.d); });
  }, []); // eslint-disable-line
  const [warehouses, setWarehouses] = useState<{ id: string; name: string; location_id?: string }[]>([]);
  const [reorderOpen, setReorderOpen] = useState(false);
  const [cockpitOpen, setCockpitOpen] = useState(false);
  const [postingOpen, setPostingOpen] = useState(false);
  const [postingView, setPostingView] = useState<string | null>(null);
  const [bulkAdj, setBulkAdj] = useState(false);
  const [toOrderOpen, setToOrderOpen] = useState(false);
  // Inventory settings gate which tabs/columns show — the legacy enable_bins / enable_reservations reveal.
  const [cfg, setCfg] = useState<{ enable_bins?: boolean; enable_reservations?: boolean }>({});
  useEffect(() => { api.get<any>("/staff/inventory-settings").then(setCfg).catch(() => setCfg({})); }, []);
  const visibleTabs = TABS.filter((t) =>
    (t.id !== "devices" || (can("can_view_asset_info") && keepsAssets)) &&
    (t.id !== "conversions" || keepsAssets) &&
    (t.id !== "reservations" || cfg.enable_reservations) &&
    (t.id !== "bins" || cfg.enable_bins) &&
    // Pro plan: purchase orders, and stock transfers between locations
    (t.id !== "purchase-orders" || hasFeature(me, "purchase_orders")) &&
    (t.id !== "transfers" || hasFeature(me, "multi_location")));

  // `products` is always the shop's stock as filtered by category and location: transfers,
  // stocktakes, write-offs, supplier returns and new purchase orders pick from it. The low-stock
  // link keeps its own list beside it (the server's list of what Home counts as low, right beyond
  // the first page), so it never narrows what those pick from. An answer that comes back after the
  // filters changed, or after the link was cleared, is thrown away.
  const productsSeq = useRef(0), lowSeq = useRef(0);
  function loadProducts() {
    const qs = new URLSearchParams();
    if (cat) qs.set("category_id", cat);
    if (wh) qs.set("warehouse_id", wh);
    if (bin && cfg.enable_bins) qs.set("bin_id", bin);
    const q = qs.toString(), mine = ++productsSeq.current;
    api.get<{ items: Product[] }>(`/catalog/products${q ? "?" + q : ""}`)
      .then((r) => { if (mine !== productsSeq.current) return; setProductsFailed(false); setProducts(r.items || []); })
      .catch(() => { if (mine !== productsSeq.current) return; setProductsFailed(true); setProducts([]); });
    loadLow();
  }
  function loadLow() {
    const mine = ++lowSeq.current;
    if (!linkLow) { setLowList(null); setLowFailed(false); return; }
    const qs = new URLSearchParams({ low_stock: "true" });
    if (cat) qs.set("category_id", cat);
    if (wh) qs.set("warehouse_id", wh);
    if (bin && cfg.enable_bins) qs.set("bin_id", bin);
    setLowList(null);
    api.get<{ items: Product[] }>(`/catalog/products?${qs.toString()}`)
      .then((r) => { if (mine !== lowSeq.current) return; setLowFailed(false); setLowList(r.items || []); })
      .catch(() => { if (mine !== lowSeq.current) return; setLowFailed(true); setLowList([]); });
  }
  function loadServices() { api.get<{ items: Service[] }>("/catalog/services").then((r) => setServices(r.items || [])).catch(() => setServices([])); }
  useEffect(() => { loadProducts(); }, [cat, wh, bin, linkLow]); // eslint-disable-line
  const [allBins, setAllBins] = useState<Bin[]>([]);
  useEffect(() => {
    if (cfg.enable_bins) api.get<{ items: Bin[] }>("/bins").then((r) => setAllBins(r.items || [])).catch(loadFailed("bins"));
  }, [cfg.enable_bins]);
  // With a location picked, only its bins; otherwise each bin names its location.
  const whLoc = warehouses.find((w) => w.id === wh)?.location_id;
  const binOptions = allBins.filter((b) => !wh || (b.warehouse_id ? b.warehouse_id === wh : b.location_id === whLoc));
  // Every location's own warehouse is called "Main stock", so bins are told apart by the location.
  const [places, setPlaces] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => { if (cfg.enable_bins) api.get<any>("/staff/locations").then((r) => setPlaces(r.items || [])).catch(loadFailed("locations")); }, [cfg.enable_bins]);
  const placeOf = (locId?: string) => places.find((l) => l.id === locId)?.name;
  const pickWh = (id: string) => { setWh(id); setBin((b) => (b === "none" ? b : "")); };
  // The products list is filtered here, but the server search also matches what a plain substring
  // can't ("scrip12" for SCR-IP12, "screen iphone", a barcode's UPC/EAN form) — union its hits in.
  const dpq = useDebounced(pq.trim());
  const [pHits, setPHits] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (!dpq) { setPHits(null); return; }
    let live = true;
    api.get<{ items: Product[] }>(`/catalog/products?search=${encodeURIComponent(dpq)}`)
      .then((r) => { if (live) setPHits(new Set((r.items || []).map((p) => p.id))); })
      .catch(() => { if (live) setPHits(null); });
    return () => { live = false; };
  }, [dpq]);
  // deep-open from a scan (?open=<part id>, or ?tab=bins&open=<bin id>), also when already on this page; then clear the params
  const [sp, setSp] = useSearchParams();
  const openParam = sp.get("open"), tabParam = sp.get("tab");
  const [scannedBin, setScannedBin] = useState<string | null>(null);
  useEffect(() => {
    if (!openParam && tabParam !== "bins") return;
    if (tabParam === "bins") { setTab("bins"); setScannedBin(openParam); }
    else { setTab("stock"); setDrawer({ kind: "product", id: openParam! }); }
    setSp((p) => { p.delete("open"); p.delete("tab"); return p; }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openParam, tabParam]);
  // Category + warehouse filter options
  useEffect(() => {
    const flat: { id: string; name: string; depth: number }[] = [];
    const walk = (nodes: any[], d: number) => (nodes || []).forEach((n) => { flat.push({ id: n.id, name: n.name, depth: d }); if (n.children?.length) walk(n.children, d + 1); });
    api.get<any>("/catalog/categories?entity_type=product").then((r) => { walk(r.tree || [], 0); setCats(flat); }).catch(() => setCats([]));
    api.get<any>("/settings/warehouses?kind=product").then((r) => setWarehouses(r.items || [])).catch(() => setWarehouses([]));
  }, []);
  useEffect(() => {
    setSecPage(1);   // leaving a tab resets the shared (PO/audit) pager to page 1
    if (tab === "services" && !services) loadServices();
    if (tab === "bundles" && !bundles) api.get<{ items: Bundle[] }>("/bundles").then((r) => setBundles(r.items || [])).catch(() => setBundles([]));
    if (tab === "purchase-orders" && !pos) { api.get<{ items: PO[] }>("/inventory/po").then((r) => setPos(r.items || [])).catch(() => setPos([])); api.get<{ items: Supplier[] }>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(loadFailed("suppliers")); }
    if (tab === "returns" && !suppliers.length) api.get<{ items: Supplier[] }>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(loadFailed("suppliers"));   // names in the list
    if (AUDIT[tab] && auditRows[tab] === undefined) {
      const url = AUDIT_URL[tab];
      if (url) api.get<any>(url).then((r) => setAuditRows((s) => ({ ...s, [tab]: r.items || r || [] }))).catch(() => setAuditRows((s) => ({ ...s, [tab]: [] })));
      else setAuditRows((s) => ({ ...s, [tab]: [] }));
    }
  }, [tab]);

  const AUDIT: Record<string, { title: string; sub: string }> = {
    postings: { title: "Stock postings", sub: "Every delivery received, count and stock correction, newest first." },
    reservations: { title: "Reservations", sub: "Products set aside for open jobs and booked appointments." },
    conversions: { title: "Conversions", sub: "Devices turned into stock products, and products turned back into devices." },
    transfers: { title: "Transfers", sub: "Stock moved between locations." },
    "stock-takes": { title: "Stock takes", sub: "Shelf counts, and the differences they corrected." },
    "write-offs": { title: "Write-offs", sub: "Damaged, lost or expired stock removed from inventory." },
    returns: { title: "Return to supplier", sub: "Stock sent back to suppliers, and how each was settled. Customer returns are made on the sale." },
  };
  // The first step for a history tab whose header has no button of its own.
  const AUDIT_START: Record<string, (() => void) | undefined> = { postings: can("can_manage_inventory") ? () => setPostingOpen(true) : undefined };
  const AUDIT_URL: Record<string, string> = {
    postings: "/inventory/movements", reservations: "/inventory/reservations",
    conversions: "/conversions", transfers: "/transfers",
    "stock-takes": "/stocktake", "write-offs": "/stock-docs/write-offs", returns: "/stock-docs/returns",
  };
  const av = (o: any, keys: string[], fb = "") => { for (const k of keys) { const v = o?.[k]; if (v !== undefined && v !== null && v !== "") return typeof v === "number" ? String(v) : String(v); } return fb; };
  const dt = (o: any, keys: string[]) => { for (const k of keys) { if (o?.[k]) return dayOf(String(o[k])) || ""; } return ""; };
  const lab = (o: any, keys: string[]) => { const v = av(o, keys); return v ? sentence(v) : ""; };
  const AUDIT_COLS: Record<string, [string, (o: any) => string][]> = {
    postings: [["Date", (r) => dt(r, ["at"])], ["Product", (r) => av(r, ["part_name", "part", "product_name"])], ["Type", (r) => lab(r, ["movement_type", "type", "kind"])], ["Qty", (r) => av(r, ["qty", "quantity", "delta"])], ["Number", (r) => av(r, ["posting_number"])]],
    reservations: [["Product", (r) => av(r, ["part_name", "part", "product_name"])], ["Qty", (r) => av(r, ["qty", "quantity"])], ["Order", (r) => av(r, ["order_number", "order_id"])], ["Status", (r) => lab(r, ["status", "state"])]],
    conversions: [["Date", (r) => dt(r, ["created_at", "date"])], ["From", (r) => av(r, ["from_name", "source_name", "source", "from"])], ["To", (r) => av(r, ["to_name", "target_name", "target", "to"])], ["Direction", (r) => lab(r, ["direction", "type", "kind"])]],
    transfers: [["Date", (r) => dt(r, ["created_at", "date"])], ["From", (r) => av(r, ["from_location_name", "from_location", "source"])], ["To", (r) => av(r, ["to_location_name", "to_location", "dest"])], ["Items", (r) => av(r, ["item_count", "lines_count"], String((r?.lines || r?.items || []).length || 0))], ["Status", (r) => TRANSFER_STATUS[r?.status] || lab(r, ["status", "state"])]],
    "stock-takes": [["Date", (r) => dt(r, ["created_at", "date", "started_at"])], ["Location", (r) => av(r, ["location_name", "warehouse_name", "warehouse"])],
      ["Covers", (r) => [r?.bin_code ? (cfg.enable_bins ? `Bin ${r.bin_code}` : "Part of the location") : r?.by_bin && cfg.enable_bins ? "Bin by bin" : "Whole location", r?.category_name, r?.blind ? "blind" : null].filter(Boolean).join(" · ")],
      ["Status", (r) => (r?.status === "posted" ? "Posted" : r?.status === "in_progress" ? "Draft" : lab(r, ["status", "state"]))], ["Counted", (r) => `${r?.counted ?? 0} / ${r?.lines ?? 0}`]],
    "write-offs": [["Date", (r) => dt(r, ["created_at", "date"])], ["Product", (r) => av(r, ["part_name", "part", "product_name"])], ["Qty", (r) => av(r, ["qty", "quantity"])], ["Reason", (r) => av(r, ["reason", "note"])]],
    returns: [["Date", (r) => dt(r, ["created_at", "date"])], ["Number", (r) => av(r, ["number"])], ["Supplier", (r) => supName[r?.supplier_id || ""] || ""],
      ["Settlement", (r) => (r?.settlement === "cash" ? "Refunded" : "Credited to balance")], ["Amount", (r) => money(r?.total)]],
  };

  const AUDIT_NUM = new Set(["Qty", "Amount", "Items", "Counted"]);   // right-aligned numeric columns

  const supName = Object.fromEntries(suppliers.map((s) => [s.id, s.name]));
  const catName = Object.fromEntries(cats.map((c) => [c.id, c.name]));

  // ── Products bulk-select ──────────────────────────────────────────
  // "Select all" means all rows matching the current filters (shownProducts), not just
  // the visible page and not the unfiltered catalog. pAllSel is computed after
  // shownProducts (below); these handlers read it at call-time so order is fine.
  function pToggle(id: string) { const n = new Set(psel); n.has(id) ? n.delete(id) : n.add(id); setPsel(n); }
  function pToggleAll() { const ids = shownProducts.map((p) => p.id); setPsel(ids.every((id) => psel.has(id)) ? new Set() : new Set(ids)); }
  const poChosen = (pos || []).filter((po) => posel.has(po.id)), poWhy = poMergeBlock(poChosen);
  const pMenu = useSelectionMenu(), aMenu = useSelectionMenu();
  function pClear() { setPsel(new Set()); }
  // P2-06: merge the picked draft POs into the oldest one (one transaction on the server)
  async function mergePOs(chosen: PO[]) {
    const nums = chosen.map((p) => p.po_number).filter(Boolean).join(", ");
    if (!(await confirmDialog(`Merge ${nums} into one draft? Lines move into the oldest draft; the others are marked grouped.`, { title: `Merge ${chosen.length} draft POs?`, confirmLabel: "Merge POs" }))) return;
    setPoBusy(true);
    try {
      const r = await api.post<{ po_number: string; merged: string[] }>("/inventory/po/merge", { po_ids: chosen.map((p) => p.id) });
      setPosel(new Set());
      api.get<{ items: PO[] }>("/inventory/po").then((x) => setPos(x.items || [])).catch(loadFailed("purchase orders"));
      await alertDialog(`${r.merged.join(", ")} ${r.merged.length === 1 ? "was" : "were"} merged into ${r.po_number}.`, "POs merged");
    } catch (e: any) { await alertDialog(e.message || "Couldn't merge these POs. Nothing was changed."); }
    finally { setPoBusy(false); }
  }
  async function pBulk(act: "delete" | "price", extra: any = {}) {
    setPBusy(true);
    try {
      type BulkOut = { count?: number; blocked?: string[]; blocked_items?: BlockedItem[] };
      const r = await api.post<BulkOut>("/catalog/products/bulk", { ids: [...psel], action: act, ...extra });
      pClear();
      let { stocked, other } = splitBlocked(r?.blocked_items || []);
      // still in stock: one step — write it off and archive
      if (stocked.length && await confirmDialog(writeOffPrompt(stocked), { danger: true, confirmLabel: "Write off and archive" })) {
        const r2 = await api.post<BulkOut>("/catalog/products/bulk",
          { ids: stocked.map((i) => i.id), action: "delete", write_off_remaining: true });
        other = [...other, ...(r2?.blocked_items || [])];
        stocked = [];
      }
      loadProducts();
      const kept = [...other, ...stocked];
      if (kept.length) await alertDialog(keptMessage(kept), "Some products weren't archived");
      else if (!r?.blocked_items && r?.blocked?.length) await alertDialog(`${r.blocked.length} item(s) were kept: ${r.blocked.join(", ")}.`, "Some products weren't archived");
    }
    catch (e: any) { await alertDialog(e.message || "Couldn't update the selected products. Try again."); }
    finally { setPBusy(false); }
  }
  // ii144a — give products without a barcode one (shop-made EAN-13 codes; existing ones untouched).
  async function pAddBarcodes(onlySelected: boolean) {
    const n = onlySelected ? psel.size : 0;
    const q = onlySelected
      ? `Add a barcode to the ${n} selected product${n === 1 ? "" : "s"} that don't have one yet?`
      : "Add a barcode to every product that doesn't have one yet?";
    if (!(await confirmDialog(`${q} Products that already have a barcode keep it.`, { confirmLabel: "Add barcodes" }))) return;
    setPBusy(true);
    try {
      const r = await api.post<{ generated: number; more?: boolean }>("/catalog/products/barcodes/generate-missing",
        onlySelected ? { ids: [...psel] } : {});
      if (onlySelected) pClear();
      loadProducts();
      await alertDialog(missingBarcodesMessage(r, n), "Barcodes");
    } catch (e: any) { await alertDialog(e.message || "Couldn't add barcodes"); }
    finally { setPBusy(false); }
  }
  async function pDelete() {
    if (!(await confirmDialog(psel.size === 1 ? "Archive this product? Its history is kept; it leaves active stock." : `Archive ${psel.size} products? Their history is kept; they leave active stock.`, { danger: true, confirmLabel: "Archive" }))) return;
    pBulk("delete");
  }
  async function pMarkup() {
    const v = await promptDialog("Adjust sell price by what percent? (10 for +10%, -5 for -5%)");
    if (v == null || v.trim() === "" || isNaN(Number(v))) return;
    pBulk("price", { price_pct: Number(v) });
  }
  // F18: built on the server, which checks "Export products", hides cost without cost rights, logs
  // it and tells the owner (the browser-built CSV skipped all of that).
  async function pExport() {
    setPBusy(true);
    try { await downloadAuthed("/catalog/products/export", { ids: [...psel] }); }
    catch (e: any) { await alertDialog(e.message || "Couldn't export the selected products. Try again."); }
    finally { setPBusy(false); }
  }
  const canExportProducts = can("can_export_products"), canArchiveProducts = can("can_delete_products");
  const canMergeProducts = can("can_merge_products"), canCreatePOs = can("can_create_purchase_orders");
  const canCost = can("can_view_purchase_price");   // PO totals are prices — a no-price role sees "—"
  // Owner rule (22 Dec 2026, like Orderry): what a role can't do is left out, not greyed.
  // Stock postings, write-offs, the reorder lists and every bulk action but Print labels need
  // "Manage inventory" on the server (/catalog/products/bulk, /inventory/parts/bulk-adjust,
  // barcodes/generate-missing); Export, Archive and Merge need their own permission too.
  // So do Scan to stock (/inventory/scan-adjust), New purchase
  // order (/inventory/po), transfers, returns to supplier and stock takes; New conversion needs
  // "Convert an asset into a product" (/conversions/asset-to-product); New product needs "Create products".
  const canManageInventory = can("can_manage_inventory");
  const canPrice = can("can_view_item_prices") || can("can_create_sales");   // the server sends others no selling price
  const stockItem = (icon: string, label: string, open: () => void) => canManageInventory && (
    <button onClick={() => { setStockMenu(false); open(); }}
      className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-slate-50 text-ink-secondary">
      <M n={icon} c="text-sm" />
      <span>{label}</span>
    </button>
  );

  const newBtn = (label: string, kind: DrawerKind) => (
    <button aria-label={`New ${label.toLowerCase()}`} onClick={() => setDrawer({ kind })} className={primaryBtn}><M n="add" c="text-sm" />{label}</button>
  );
  const searchBar = (ph: string, value?: string, onChange?: (v: string) => void) => (
    <div className="relative flex-1 min-w-[240px] max-w-md ml-auto"><M n="search" c="absolute left-3 top-1/2 -translate-y-1/2 text-ink-tertiary text-sm pointer-events-none" /><input value={value} onChange={onChange ? (e) => onChange(e.target.value) : undefined} aria-label={ph.replace(/…$/, "")} className={`${inputCls} h-9 py-0 pl-9 text-ink-primary`} placeholder={ph} /></div>
  );

  // Client-side stock filter (data already loaded) — search + availability wired; warehouse/category left static (no resolved names loaded).
  const AVAIL_LABEL = { all: "All", in: "In stock", low: "Low stock", out: "Out of stock" } as const;
  const matchesSearch = (p: any) => {
    if (!pq.trim()) return true;
    if (pHits?.has(p.id)) return true;   // server: SKU without dashes, name words in any order, GTIN forms
    const q = pq.toLowerCase();
    return `${p.name} ${p.sku || ""} ${p.code || ""} ${p.barcode || ""} ${(p.extra_barcodes || []).join(" ")} ${p.mpn || ""}`.toLowerCase().includes(q);
  };
  // What the table lists: the low-stock list while that link is on, otherwise the stock.
  const listed = linkLow ? lowList : products, listedFailed = linkLow ? lowFailed || productsFailed : productsFailed;
  const searchMatches = (listed || []).filter(matchesSearch);
  // Stock documents take only products with a quantity (Track inventory on).
  const loose = new Set((products || []).filter((p) => p.track_inventory === false).map((p) => p.id));
  const stocked = (products || []).filter((p) => !loose.has(p.id));
  const pselStocked = [...psel].filter((id) => !loose.has(id));
  const shownProducts = searchMatches.filter((p) => {
    const qa = p.qty_available ?? 0;
    if (loose.has(p.id)) return avail === "all" || avail === "in";      // no quantity: always there to use, never low or out
    if (linkLow) return true;                                           // the server already sent only what is low
    if (avail === "in") return qa > 0;
    if (avail === "low") return !!p.low_stock;
    if (avail === "out") return qa <= 0;
    return true;
  });
  // A searched part that exists but is hidden by the availability filter (e.g. an MPN with no stock
  // yet) used to look like "no such part"; the empty state offers to show those matches instead.
  const shownLoose = shownProducts.filter((p) => loose.has(p.id)).length;
  const hiddenByAvail = pq.trim() && avail !== "all" ? searchMatches.length - shownProducts.length : 0;
  const pAllSel = shownProducts.length > 0 && shownProducts.every((p) => psel.has(p.id));
  // Numbered pagination (50/page). Reset to page 1 when the filtered set changes, and
  // clamp if the current page falls off the end (e.g. after an archive/delete).
  useEffect(() => { setPPage(1); }, [pq, avail, cat, wh, bin]);
  const pPages = Math.max(1, Math.ceil(shownProducts.length / PAGE_SIZE));
  const pSort = useClientSort<Product>({ field: "name", dir: "asc" });
  const sortedProducts = pSort.sorted(shownProducts, (p, field) =>
    field === "category" ? catName[p.category_id || ""] : field === "margin" ? marginOf(p) : field === "cost_price" ? (p.avg_cost || p.cost_price) : p[field as keyof Product]);
  const pageProducts = sortedProducts.slice((Math.min(pPage, pPages) - 1) * PAGE_SIZE, Math.min(pPage, pPages) * PAGE_SIZE);
  const pageAssets = assets || [];
  // PO + audit tables share secPage (only one of these tabs renders at a time).
  // PO search: number, supplier or status.
  const poNeedle = poQ.trim().toLowerCase();
  const shownPos = (pos || []).filter((po) => !poNeedle || [po.po_number, supName[po.supplier_id || ""], po.status]
    .some((x) => String(x || "").toLowerCase().includes(poNeedle)));
  const poPages = Math.max(1, Math.ceil(shownPos.length / PAGE_SIZE));
  const pagePos = shownPos.slice((Math.min(secPage, poPages) - 1) * PAGE_SIZE, Math.min(secPage, poPages) * PAGE_SIZE);
  const auditAll: any[] = auditRows[tab] || [];
  const auditPages = Math.max(1, Math.ceil(auditAll.length / PAGE_SIZE));
  const pageAudit = auditAll.slice((Math.min(secPage, auditPages) - 1) * PAGE_SIZE, Math.min(secPage, auditPages) * PAGE_SIZE);


  const stockColDefs: ColumnDef<Product>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={pAllSel} onChange={pToggleAll} />, width: 48, resizable: false, draggable: false,
      render: (p) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={psel.has(p.id)} onChange={() => pToggle(p.id)} /></span> },
    { key: "name", label: "Product", sortField: "name", width: 260, render: (p) => {
      const codes = [p.sku || p.code, p.mpn ? `MPN ${p.mpn}` : "", p.barcode].filter(Boolean).join(" · ");
      return (
        <div className="flex items-center gap-3">
          {p.image_data && <img src={p.image_data} alt="" className="w-8 h-8 rounded-lg object-cover border border-slate-200 flex-shrink-0" />}
          <div className="min-w-0"><span className="font-semibold text-ink-primary block truncate">{p.name}</span><span className="text-xs text-ink-tertiary block truncate">{codes && <span className="font-mono">{codes}</span>}{codes && p.brand ? " · " : ""}{p.brand}</span></div>
        </div>
      );
    } },
    { key: "category", label: "Category", sortField: "category", width: 140, render: (p) => p.category_id ? <span className="text-ink-secondary font-medium">{catName[p.category_id] || ""}</span> : <span className="text-ink-tertiary">Uncategorized</span> },
    { key: "unit", label: "Unit", width: 80, render: (p) => <span className="text-ink-tertiary">{p.uom || "pcs"}</span> },
    { key: "cost", label: "Cost", sortField: "cost_price", num: true, width: 110, render: (p) => <span className="text-ink-secondary">{money(p.avg_cost || p.cost_price)}</span> },
    ...(canPrice ? [{ key: "sell", label: "Sell price", sortField: "sell_price", num: true, width: 120, render: (p) => <span className="font-semibold text-ink-primary">{money(p.sell_price)}</span> } as ColumnDef<Product>] : []),
    ...(canPrice ? [{ key: "margin", label: "Margin", sortField: "margin", num: true, width: 90, render: (p) => { const m = marginOf(p); return <span data-testid="margin" className={m == null ? "text-ink-tertiary" : m < 0 ? "text-rose-600 font-semibold" : "text-ink-secondary"}>{m != null ? `${m < 0 ? "−" : ""}${Math.abs(m)}%` : ""}</span>; } } as ColumnDef<Product>] : []),
    { key: "stock", label: "In stock", sortField: "qty_available", num: true, width: 120, render: (p) => {
      if (p.track_inventory === false) return <span className="text-ink-tertiary">Not tracked</span>;
      const pill = stockPill(p);
      const shown = pill ? <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border ${pill.cls}`}><span className={`w-1.5 h-1.5 rounded-full ${pill.dot}`} />{pill.label}</span> : <span className="font-semibold text-ink-primary">{p.qty_available ?? 0}</span>;
      return cfg.enable_bins && p.bins?.some((b) => b.bin_id) ? <StockBinsPeek name={p.name} bins={p.bins} locName={placeOf} locationId={whLoc}>{shown}</StockBinsPeek> : shown;
    } },
    ...(cfg.enable_reservations ? [{ key: "reserved", label: "Reserved", sortField: "qty_reserved", num: true, width: 100, render: (p: Product) => p.qty_reserved ? <span className="font-semibold text-amber-700">{p.qty_reserved}</span> : <span className="text-ink-tertiary">—</span> }] : []),
    { key: "actions", label: <span className="sr-only">Actions</span>, width: 56, resizable: false, draggable: false, render: (p) => <span onClick={(e) => e.stopPropagation()}><RowMenu label={`More actions for ${p.name}`} items={[
      { label: "Open", icon: "edit", onClick: () => setDrawer({ kind: "product", id: p.id }) },
      ...(canManageInventory && p.track_inventory !== false ? [{ label: "Adjust quantity", icon: "tune", onClick: () => { setPsel(new Set([p.id])); setBulkAdj(true); } }] : []),
      { label: "Print label", icon: "print", onClick: () => { setPsel(new Set([p.id])); openLabelDlg("product"); } },
    ]} /></span> },
  ];
  const pColPrefs = useColumnPrefs("inventory-stock", stockColDefs);

  const assetColDefs: ColumnDef<Asset>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={!!assets?.length && assets.every((a) => asel.has(a.id))} onChange={(e) => setAsel((s) => { const n = new Set(s); (assets || []).forEach((a) => (e.target.checked ? n.add(a.id) : n.delete(a.id))); return n; })} />, width: 48, resizable: false, draggable: false,
      render: (a) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={asel.has(a.id)} onChange={() => aToggle(a.id)} /></span> },
    { key: "device", label: "Device / Model", sortField: "model", width: 240, render: (a) => <><div className="font-semibold text-ink-primary">{[a.brand, a.model].filter(Boolean).join(" ") || a.asset_type || assetNoun(a, term)}</div><span className="text-xs text-ink-tertiary font-normal block">{a.asset_type && a.asset_type !== "Device" ? a.asset_type : assetNoun(a, term)}</span></> },
    { key: "serial", label: "Serial / VIN / IMEI", sortField: "imei", width: 180, render: (a) => <span className="font-mono text-xs text-ink-secondary">{a.imei || a.serial || a.vin || a.hin || ""}</span> },
    { key: "owner", label: "Ownership", width: 120, render: (a) => <span className="px-2 py-0.5 rounded text-xs font-semibold border bg-slate-50 text-ink-secondary border-slate-200">{a.owner_type === "company" ? "Company" : "Customer"}</span> },
    { key: "status", label: "Status", width: 130, render: (a) => { const tone = assetStatusTone(a.asset_status); return <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border ${tone.cls}`}><span className={`w-1.5 h-1.5 rounded-full ${tone.dot}`} />{tone.label}</span>; } },
  ];
  const aSort = useClientSort<Asset>({ field: "model", dir: "asc" });
  const aColPrefs = useColumnPrefs("inventory-assets", assetColDefs);

  return (
    <Shell title="Inventory">
      {/* sub-nav */}
      <div className="px-6 pt-3 border-b border-slate-200/60 bg-white/40 flex-shrink-0">
        {(() => {
          // Phase 2 — keep the daily tabs first-class, fold the long tail into a labelled "More"
          // menu (NN/g "fewer tabs"; ~5 visible max). Honors the settings gates via visibleTabs.
          const PRIMARY: Tab[] = ["stock", "devices", "purchase-orders"];
          const primaryTabs = visibleTabs.filter((t) => PRIMARY.includes(t.id));
          const overflowTabs = visibleTabs.filter((t) => !PRIMARY.includes(t.id));
          const inOverflow = overflowTabs.some((t) => t.id === tab);
          const tabLabel = (t: { id: Tab; label: string }) => (t.id === "devices" ? term.assets : t.label);
          const tabBtn = (t: { id: Tab; label: string }) => {
            const cnt = t.id === "stock" ? products?.length : t.id === "services" ? services?.length : undefined;
            return (
              <button key={t.id} onClick={() => setTab(t.id)} className={`pb-3 whitespace-nowrap flex items-center gap-2 border-b-2 transition-colors ${tab === t.id ? "text-primary font-semibold border-primary" : "text-ink-secondary hover:text-ink-primary border-transparent"}`}>
                {tabLabel(t)}{cnt != null && <span className={`px-1.5 py-0.5 rounded-full text-xs font-semibold ${tab === t.id ? "bg-blue-100 text-primary" : "bg-slate-100 text-ink-secondary"}`}>{cnt}</span>}
              </button>
            );
          };
          return (
            <nav className="flex space-x-6 -mb-px text-xs font-semibold items-center">
              {primaryTabs.map(tabBtn)}
              {overflowTabs.length > 0 && (
                <div className="relative">
                  <button onClick={() => setNavMore((o) => !o)} aria-haspopup="menu" aria-expanded={navMore} className={`pb-3 whitespace-nowrap flex items-center gap-1 border-b-2 transition-colors ${inOverflow ? "text-primary font-semibold border-primary" : `${navMore ? "text-ink-primary" : "text-ink-secondary"} hover:text-ink-primary border-transparent`}`}>
                    {inOverflow ? tabLabel(overflowTabs.find((t) => t.id === tab)!) : "More"}
                    <M n="expand_more" c={`text-sm transition-transform duration-200 ${navMore ? "rotate-180" : ""}`} />
                  </button>
                  {navMore && (<>
                    <div className="fixed inset-0 z-30" aria-hidden="true" onClick={() => setNavMore(false)} />
                    {/* A rich menu (name, one line on what it holds) that opens under More; the tabs never move. */}
                    <div role="menu" className="absolute left-0 top-full mt-1 w-[24rem] max-w-[calc(100vw-2rem)] bg-white rounded-2xl border border-slate-200/90 shadow-drawer ring-1 ring-black/[0.02] z-40 p-1.5">
                      <p className="px-3 pt-2 pb-1.5 text-xs font-semibold text-ink-tertiary">Stock records</p>
                      {overflowTabs.map((t) => {
                        const meta = AUDIT[t.id];
                        const on = tab === t.id;
                        return (
                          <button key={t.id} role="menuitem" onClick={() => { setTab(t.id); setNavMore(false); }}
                            className={`group w-full flex items-start gap-3 px-3 py-2 rounded-xl text-left transition-colors ${on ? "bg-primary/[0.06]" : "hover:bg-slate-50"}`}>
                            <span className="min-w-0 flex-1">
                              <span className={`block text-xs font-semibold ${on ? "text-primary" : "text-ink-primary"}`}>{tabLabel(t)}</span>
                              {meta?.sub && <span className="block text-xs font-normal leading-snug text-ink-tertiary mt-0.5">{meta.sub}</span>}
                            </span>
                            <M n="check" c={`text-sm mt-1 text-primary ${on ? "" : "invisible"}`} />
                          </button>
                        );
                      })}
                    </div>
                  </>)}
                </div>
              )}
            </nav>
          );
        })()}
      </div>

      <div className="flex-1 overflow-y-auto px-6 py-5">
        {/* STOCK */}
        {tab === "stock" && (<>
          <div className="flex items-center gap-3 mb-5 flex-wrap">
            {can("can_create_products") && newBtn("Product", "product")}
            {canManageInventory && <button onClick={() => setScanStock(true)} className={ghostBtn}><M n="qr_code_scanner" c="text-sm text-ink-tertiary" />Scan to stock</button>}
            <div className="relative">
              <button onClick={() => setStockMenu((o) => !o)} aria-expanded={stockMenu} className={ghostBtn}><span>Actions</span><M n="expand_more" c="text-sm" /></button>
              {stockMenu && (
                <>
                  <div className="fixed inset-0 z-30" aria-hidden="true" onClick={() => setStockMenu(false)} />
                  <div className="absolute left-0 mt-1 w-56 bg-white rounded-xl border border-slate-200 shadow-drawer z-40 py-1.5 text-xs">
                    <button onClick={() => { setStockMenu(false); setToOrderOpen(true); }} className="w-full flex items-center gap-2 px-3 py-2 hover:bg-slate-50 text-ink-secondary"><M n="assignment_late" c="text-sm" />Products to order for jobs</button>
                    {canManageInventory && <button onClick={() => { setStockMenu(false); setReorderOpen(true); }} className="w-full flex items-center gap-2 px-3 py-2 hover:bg-slate-50 text-ink-secondary"><M n="sync_alt" c="text-sm" />Reorder list</button>}
                    {stockItem("add", "Stock posting", () => setPostingOpen(true))}
                    <button onClick={() => { setStockMenu(false); if (products?.length) { setPsel(new Set(products.map((p) => p.id))); } }} className="w-full flex items-center gap-2 px-3 py-2 hover:bg-slate-50 text-ink-secondary"><M n="filter_list" c="text-sm" />Bulk edit filtered</button>
                    {canManageInventory && <button onClick={() => { setStockMenu(false); pAddBarcodes(false); }} className="w-full flex items-center gap-2 px-3 py-2 hover:bg-slate-50 text-ink-secondary"><M n="barcode" c="text-sm" />Add missing barcodes</button>}
                    {stockItem("delete_sweep", "Write off damaged stock", () => setAction({ kind: "write-off" }))}
                  </div>
                </>
              )}
            </div>
            <div className="ml-auto flex items-center gap-1.5 flex-wrap justify-end">
              <TeklySelect aria-label="Location" value={wh} onChange={(e) => pickWh(e.target.value)} className={filterSel(!!wh)}>
                <option value="">Location: All</option>
                {warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
              </TeklySelect>
              {cfg.enable_bins && allBins.length > 0 && (
                <TeklySelect aria-label="Bin" value={bin} onChange={(e) => setBin(e.target.value)} className={filterSel(!!bin)}>
                  <option value="">Bin: All</option>
                  <option value="none">Not in a bin</option>
                  {binOptions.map((b) => <option key={b.id} value={b.id}>{!wh && places.length > 1 && placeOf(b.location_id) ? `${b.name}, ${placeOf(b.location_id)}` : b.name}</option>)}
                </TeklySelect>
              )}
              {linkLow && <LinkFilter label="Low stock" onClear={clearLink} />}
              <TeklySelect aria-label="Availability" value={avail} onChange={(e) => setAvail(e.target.value as any)} className={filterSel(avail !== "in")}>
                {(["all", "in", "low", "out"] as const).map((k) => <option key={k} value={k}>Availability: {AVAIL_LABEL[k]}</option>)}
              </TeklySelect>
              <TeklySelect aria-label="Category" value={cat} onChange={(e) => setCat(e.target.value)} className={filterSel(!!cat)}>
                <option value="">Category: All</option>
                {cats.map((c) => <option key={c.id} value={c.id}>{`${"  ".repeat(c.depth)}${c.name}`}</option>)}
              </TeklySelect>
              {(cat || wh || bin || avail !== "in") && (
                <button onClick={() => { setCat(""); setWh(""); setBin(""); setAvail("in"); }} className="h-9 px-2.5 text-xs font-semibold rounded-lg text-primary hover:bg-primary/10 flex items-center gap-1"><M n="filter_alt_off" c="text-sm" />Clear <span className="px-1.5 rounded-lg bg-primary/15 text-xs tabular-nums">{(cat ? 1 : 0) + (wh ? 1 : 0) + (bin ? 1 : 0) + (avail !== "in" ? 1 : 0)}</span></button>
              )}
              {searchBar("Search name, SKU, barcode…", pq, setPq)}
            </div>
          </div>
          {/* Phase 2 — saved views: quick switch between named filter combos (reuses availability/category/warehouse) */}
          <div className="flex items-center gap-2 mb-4 flex-wrap text-xs">
            <button onClick={() => { setAvail("all"); setCat(""); setWh(""); setBin(""); }} className={`hit44 h-8 px-3 rounded-lg border font-semibold ${avail === "all" && !cat && !wh && !bin ? "bg-primary/10 text-primary border-primary/40" : "bg-white text-ink-secondary border-slate-200 hover:bg-slate-50"}`}>All stock</button>
            {savedViews.map((v) => (
              <span key={v.name} className={`group inline-flex items-center rounded-full border font-semibold ${viewActive(v) ? "bg-primary/10 text-primary border-primary/40" : "bg-white text-ink-secondary border-slate-200 hover:bg-slate-50"}`}>
                <button onClick={() => applyView(v)} className="pl-3 pr-1.5 py-1.5">{v.name}</button>
                <button aria-label="Delete view" onClick={() => deleteView(v.name)} title="Delete view" className="pr-2 pl-0.5 py-1.5 text-ink-tertiary hover:text-rose-600"><M n="close" c="text-xs" /></button>
              </span>
            ))}
            <button onClick={saveCurrentView} className="hit44 h-8 px-2.5 rounded-lg border border-dashed border-slate-300 text-ink-tertiary hover:text-primary hover:border-primary/40 font-semibold flex items-center gap-1"><M n="bookmark_add" c="text-sm" />Save view</button>
            <div className="ml-auto inline-flex items-center gap-0.5 bg-white border border-slate-200 rounded-lg p-0.5" title="Row density">
              <button aria-label="Comfortable" onClick={() => setDens("comfortable")} className={`hit44 h-8 w-8 grid place-items-center rounded-md ${density === "comfortable" ? "bg-primary/10 text-primary" : "text-ink-tertiary hover:text-ink-secondary"}`} title="Comfortable"><M n="density_medium" c="text-base" /></button>
              <button aria-label="Compact" onClick={() => setDens("compact")} className={`hit44 h-8 w-8 grid place-items-center rounded-md ${density === "compact" ? "bg-primary/10 text-primary" : "text-ink-tertiary hover:text-ink-secondary"}`} title="Compact"><M n="density_small" c="text-base" /></button>
            </div>
          </div>
          {mergedMsg && (
            <div role="status" className="bg-emerald-50 rounded-xl border border-emerald-200 px-4 py-2.5 mb-4 flex items-center gap-2 text-xs font-semibold">
              <M n="check_circle" c="text-sm text-emerald-600" /><span className="text-emerald-800">{mergedMsg}</span>
              <div className="flex-1" />
              <button aria-label="Close" onClick={() => setMergedMsg(null)} className="px-2 py-1.5 rounded-lg hover:bg-emerald-100 text-emerald-700"><M n="close" c="text-sm" /></button>
            </div>
          )}
          <SelectionMenu menu={pMenu} count={psel.size} onClear={pClear} items={[
            { label: "Print labels", icon: "print", onClick: () => openLabelDlg("product") },
            ...(canManageInventory ? [{ label: "Adjust qty", icon: "tune", onClick: () => setBulkAdj(true) }] : []),
            ...(canManageInventory && canPrice ? [{ label: "Adjust price", icon: "percent", onClick: pMarkup }] : []),
            ...(canMergeProducts && psel.size > 1 && psel.size <= 10 ? [{ label: "Merge", icon: "merge", onClick: () => setMergeOpen(true) }] : []),
            ...(canExportProducts ? [{ label: "Export", icon: "download", onClick: pExport }] : []),
            ...(canManageInventory ? [{ label: "Add barcodes", icon: "barcode", onClick: () => pAddBarcodes(true) }, { label: "Write off", icon: "delete_sweep", onClick: () => setAction({ kind: "write-off" }) }] : []),
            ...(canArchiveProducts && canManageInventory ? [{ label: "Archive", icon: "archive", onClick: pDelete, danger: true }] : []),
          ]} />
          <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
            <DataTable<Product>
              columns={pColPrefs.columns}
              columnWidths={pColPrefs.columnWidths}
              onResize={pColPrefs.onResize}
              onReorder={pColPrefs.onReorder}
              allColumns={pColPrefs.allColumns}
              hidden={pColPrefs.hidden}
              onToggleColumn={pColPrefs.toggleColumn}
              rows={pageProducts}
              rowKey={(p) => p.id}
              sort={pSort.sort}
              onSort={pSort.onSort}
              loading={!listed}
              error={listedFailed ? <div className="py-14 px-5"><StockLoadError onRetry={loadProducts} /></div> : undefined}
              onRowClick={(p) => setDrawer({ kind: "product", id: p.id })}
              selection={{ count: psel.size, onClear: pClear, label: "Selected products", actions: <>
                <button onClick={() => openLabelDlg("product")} disabled={pBusy} className={bulkBtn}><M n="print" c="text-sm" />Print labels</button>
                {canManageInventory && <button onClick={() => setBulkAdj(true)} disabled={pBusy} className={bulkBtn}><M n="tune" c="text-sm" />Adjust qty</button>}
                {canManageInventory && canPrice && <button onClick={pMarkup} disabled={pBusy} className={bulkBtn}><M n="percent" c="text-sm" />Adjust price</button>}
                {canMergeProducts && <button onClick={() => setMergeOpen(true)} disabled={pBusy || psel.size < 2 || psel.size > 10}
                  title={psel.size < 2 ? "Select two or more products to merge them" : psel.size > 10 ? "Merge up to 10 products at once" : "Merge duplicates into one product"}
                  className={bulkBtn}><M n="merge" c="text-sm" />Merge</button>}
                {(canExportProducts || canManageInventory) && <MoreMenu align="start" label="More bulk actions" items={[
                  ...(canExportProducts ? [{ label: "Export", icon: "download", onClick: pExport, disabled: pBusy }] : []),
                  ...(canManageInventory ? [{ label: "Add barcodes", icon: "barcode", onClick: () => pAddBarcodes(true), disabled: pBusy }, { label: "Write off", icon: "delete_sweep", onClick: () => setAction({ kind: "write-off" }), disabled: pBusy }] : []),
                ]} />}
                {canArchiveProducts && canManageInventory && <button onClick={pDelete} disabled={pBusy} className={bulkDanger}><M n="archive" c="text-sm" />Archive</button>}
              </> }}
              onRowContextMenu={(p, e) => { if (psel.has(p.id) && !pBusy) pMenu.openAt(e); }}
              rowClassName={(p) => psel.has(p.id) ? "bg-primary/5" : ""}
              tableAttrs={{ "data-density": density }}
              emptyState={linkLow && products?.length !== 0 ? (
                  <div className="py-14 px-5"><div className="flex flex-col items-center text-center gap-3 max-w-sm mx-auto">
                    <M n="check_circle" c="text-2xl text-ink-tertiary" />
                    <div><div className="font-semibold text-ink-primary text-sm">{lowList?.length ? "No low-stock products match these filters" : "Nothing is low on stock"}</div>
                      <div className="text-ink-tertiary mt-0.5">{lowList?.length ? "Change the search, category or location, or show all your stock." : "Every product with a reorder level has enough on hand."}</div></div>
                    <button onClick={clearLink} className={`${ghostBtn} mt-1`}><M n="filter_alt_off" c="text-sm" />Show all stock</button>
                  </div></div>
                ) : products?.length === 0 ? (
                  canManageInventory ? (
                    <EmptyState size="section" icon={<M n="inventory_2" c="text-lg" />} title="No stock yet"
                      body="Add your first product, or paste a stock sheet to bring your inventory in."
                      action={<div className="flex gap-2">
                        {can("can_create_products") && <button aria-label="New product" onClick={() => setDrawer({ kind: "product" })} className={primaryBtn}><M n="add" c="text-sm" />Product</button>}
                        <button onClick={() => setPostingOpen(true)} className={ghostBtn}><M n="add" c="text-sm" />Stock posting</button>
                      </div>} />
                  ) : (
                    <EmptyState size="section" icon={<M n="inventory_2" c="text-lg" />} title="No stock yet"
                      body="Products and how many are in stock show here once they're added." />
                  )
                ) : (
                  <div className="py-14 px-5"><div className="flex flex-col items-center text-center gap-3 max-w-sm mx-auto">
                    <M n="search_off" c="text-2xl text-ink-tertiary" />
                    {hiddenByAvail > 0 ? (
                      <>
                        <div><div className="font-semibold text-ink-primary text-sm">{hiddenByAvail === 1 ? "1 product matches, but it isn't shown" : `${hiddenByAvail} products match, but they aren't shown`}</div><div className="text-ink-tertiary mt-0.5">The availability filter is set to {AVAIL_LABEL[avail].toLowerCase()}.</div></div>
                        <button onClick={() => setAvail("all")} className={`${primaryBtn} mt-1`}><M n="visibility" c="text-sm" />Show all matches</button>
                      </>
                    ) : (
                      <>
                        <div className="font-semibold text-ink-primary text-sm">No products match these filters</div>
                        <button onClick={() => { setAvail("in"); setCat(""); setWh(""); setBin(""); setPq(""); }} className={`${ghostBtn} mt-1`}><M n="filter_alt_off" c="text-sm" />Clear filters</button>
                      </>
                    )}
                  </div></div>
                )}
            />
            {listed && !listedFailed && <TableCount total={shownProducts.length - shownLoose} noun="products in stock" note={shownLoose > 0 && `${shownLoose} not tracked`} />}
            <Pager total={shownProducts.length} page={Math.min(pPage, pPages)} pageSize={PAGE_SIZE} onPage={setPPage} noun={shownLoose ? "products" : "products in stock"} />
          </div>
        </>)}

        {/* DEVICES & ASSETS */}
        {tab === "devices" && (<>
          <div className="flex items-center gap-3 mb-5 flex-wrap">
            <button aria-label={`New ${term.asset}`} onClick={() => setAssetCreate(true)} className={primaryBtn}><M n="add" c="text-sm" />{term.asset}</button>
            <AssetStateTabs value={aState} onChange={setAState} counts={ap.extra?.counts} />
            <TeklySelect value={aOwner} onChange={(e) => setAOwner(e.target.value as "" | "company" | "client")} aria-label="Ownership" className={`${filterSel(!!aOwner)} shrink-0`}>
              <option value="">Ownership: All</option><option value="company">Company-owned</option><option value="client">Customer-owned</option>
            </TeklySelect>
            {searchBar("Search serial, VIN, IMEI, plate, customer…", aq, setAq)}
          </div>
          <SelectionMenu menu={aMenu} count={asel.size} onClear={() => setAsel(new Set())} items={[{ label: "Print labels", icon: "print", onClick: () => openLabelDlg("asset") }]} />
          <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
            <DataTable<Asset>
              columns={aColPrefs.columns}
              columnWidths={aColPrefs.columnWidths}
              onResize={aColPrefs.onResize}
              onReorder={aColPrefs.onReorder}
              allColumns={aColPrefs.allColumns}
              hidden={aColPrefs.hidden}
              onToggleColumn={aColPrefs.toggleColumn}
              rows={aSort.sorted(pageAssets, (row, field) => row[field as keyof Asset])}
              rowKey={(a) => a.id}
              sort={aSort.sort}
              onSort={aSort.onSort}
              loading={!assets}
              onRowClick={(a) => setAssetOpen(a.id)}
              selection={{ count: asel.size, onClear: () => setAsel(new Set()), label: "Selected assets", actions: <>
                <button onClick={() => openLabelDlg("asset")} className={bulkBtn}><M n="print" c="text-sm" />Print labels</button>
              </> }}
              onRowContextMenu={(a, e) => { if (asel.has(a.id)) aMenu.openAt(e); }}
              rowClassName={(a) => asel.has(a.id) ? "bg-primary/5" : ""}
              emptyState={<div className="py-6 px-5 text-ink-tertiary">{daq ? `Nothing matches “${daq}”.` : aState === "written_off" ? `No written-off ${term.assets.toLowerCase()}.` : `No ${term.assets.toLowerCase()} registered.`}</div>}
            />
            {assets && <TableCount total={ap.total} noun="devices & assets" />}
            <Pager total={ap.total} page={ap.page} pageSize={ap.pageSize} onPage={ap.setPage} noun="devices & assets" />
          </div>
        </>)}

        {/* Services & Bundles live under My company (CompanyHub), not Inventory. */}

        {/* PURCHASE ORDERS */}
        {tab === "purchase-orders" && (<>
          <div className="flex items-center gap-3 mb-5 flex-wrap">{canManageInventory && <button aria-label="New purchase order" onClick={() => setNewPo(true)} className={primaryBtn}><M n="add" c="text-sm" />Purchase order</button>}{canManageInventory && <button onClick={() => setReorderOpen(true)} className={ghostBtn} title="Suggest POs for products below minimum stock"><M n="sync_alt" c="text-sm text-ink-tertiary" />Reorder suggestions</button>}<button onClick={() => setCockpitOpen(true)} className={ghostBtn} title="What needs attention: overdue, arriving, recost, invoices, low stock"><M n="target" c="text-sm text-ink-tertiary" />Cockpit</button>{searchBar("Search purchase orders, supplier, PO#…", poQ, (v) => { setPoQ(v); setSecPage(1); })}</div>
          <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
            <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left border-collapse">
              <thead><tr className={`${theadRowClass} ${posel.size ? pickingRowClass : ""}`}>
                {canCreatePOs && <th className="py-3.5 pl-5 pr-1 w-8"><span className="sr-only">Select draft POs to merge</span></th>}
                <th className={`py-3.5 ${canCreatePOs ? "pl-2" : "pl-5"} px-3`}>PO number
                  {posel.size > 0 && <SelectionBarOverlay><SelectionBar count={posel.size} onClear={() => setPosel(new Set())} label="Selected purchase orders">
                      <button onClick={() => mergePOs(poChosen)} disabled={poBusy || !!poWhy} title={poWhy || undefined} className={bulkBtn}><M n="merge" c="text-sm" />{poBusy ? "Merging…" : "Merge POs"}</button>
                      {poWhy && <span data-testid="po-merge-why" className="min-w-0 truncate font-normal text-ink-tertiary pl-1">{poWhy}</span>}
                    </SelectionBar></SelectionBarOverlay>}
                </th><th className="py-3.5 px-3">Supplier</th><th className="py-3.5 px-3">Expected</th><th className="py-3.5 px-3 text-right">Total ({currencySymbol()})</th><th className="py-3.5 px-3 text-center">Status</th><th className="py-3.5 pr-5 pl-2 w-12"><span className="sr-only">Print</span></th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100 text-xs">
                {!pos && <SkeletonRows cols={canCreatePOs ? 7 : 6} />}
                {pos?.length === 0 && <TableEmpty cols={canCreatePOs ? 7 : 6} icon={<M n="local_shipping" c="text-lg" />} title="No purchase orders yet." />}
                {!!pos?.length && shownPos.length === 0 && <tr><td colSpan={canCreatePOs ? 7 : 6} className="py-6 px-5 text-ink-tertiary">No purchase orders match "{poQ.trim()}".</td></tr>}
                {pagePos.map((po) => {
                  const st = (po.status || "draft").toLowerCase();
                  const cls = st === "received" ? "bg-emerald-50 text-emerald-700 border-emerald-200/60" : st === "partial" || st === "ordered" ? "bg-amber-50 text-amber-700 border-amber-200/60" : "bg-slate-100 text-slate-600 border-slate-200";
                  return (
                    <tr key={po.id} {...clickableRow(() => setPoOpen(po.id))} className={`hover:bg-slate-50 transition-colors cursor-pointer ${posel.has(po.id) ? "bg-primary/5" : ""}`}>
                      {canCreatePOs && <td className="py-3.5 pl-5 pr-1" onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" aria-label={`Select ${po.po_number || "PO"} to merge`} checked={posel.has(po.id)} disabled={!isDraftPO(po)}
                          title={isDraftPO(po) ? undefined : NOT_DRAFT_REASON}
                          onChange={() => setPosel((s) => { const n = new Set(s); n.has(po.id) ? n.delete(po.id) : n.add(po.id); return n; })}
                          className="w-4 h-4 rounded border-slate-300 accent-primary cursor-pointer disabled:cursor-not-allowed disabled:opacity-40" />
                      </td>}
                      <td className={`py-3.5 ${canCreatePOs ? "pl-2" : "pl-5"} px-3 font-mono font-semibold text-primary`}>{po.po_number || po.id}</td>
                      <td className="py-3.5 px-3 font-semibold text-ink-primary">{supName[po.supplier_id || ""] || <span className="text-ink-tertiary font-normal">—</span>}</td>
                      <td className="py-3.5 px-3 text-ink-secondary">{po.expected_at ? fmtDay(po.expected_at) : <span className="text-ink-tertiary">—</span>}</td>
                      <td className="py-3.5 px-3 text-right tabular-nums font-semibold text-ink-primary">{canCost ? money(po.total) : <span className="text-ink-tertiary font-normal">—</span>}</td>
                      <td className="py-3.5 px-3 text-center"><span className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs font-semibold border ${cls}`}>{sentence(st)}</span></td>
                      <td className="py-3.5 pr-5 pl-2 text-right" onClick={(e) => e.stopPropagation()}><button aria-label="Print / PDF" onClick={() => openAuthedDoc(`/print/purchase-order/${po.id}`).catch(() => alertDialog("Couldn't open the PO PDF. Try again."))} title="Print / PDF" className="p-1.5 rounded-lg text-ink-tertiary hover:text-primary hover:bg-slate-100 align-middle"><M n="print" c="text-sm" /></button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
            {shownPos.length > 0 && <Pager total={shownPos.length} page={Math.min(secPage, poPages)} pageSize={PAGE_SIZE} onPage={setSecPage} noun="purchase orders" />}
          </div>
        </>)}

        {/* AUDIT tabs — live data tables */}
        {AUDIT[tab] && (
          <>
            <div className="mb-4 flex flex-col items-start gap-3">
              <div><h3 className="text-sm font-semibold text-ink-primary">{AUDIT[tab].title}</h3><p className="text-xs text-ink-tertiary">{AUDIT[tab].sub}</p></div>
              {tab === "transfers" && canManageInventory && <button aria-label="New transfer" onClick={() => setAction({ kind: "transfer" })} className={`${primaryBtn} whitespace-nowrap`}><M n="add" c="text-sm" />Transfer</button>}
              {tab === "write-offs" && canManageInventory && <button aria-label="New write-off" onClick={() => setAction({ kind: "write-off" })} className={`${primaryBtn} whitespace-nowrap`}><M n="add" c="text-sm" />Write-off</button>}
              {tab === "returns" && canManageInventory && <button aria-label="New return to supplier" onClick={() => setAction({ kind: "return" })} className={`${primaryBtn} whitespace-nowrap`}><M n="add" c="text-sm" />Return to supplier</button>}
              {tab === "conversions" && can("can_convert_asset_to_product") && <button aria-label="New conversion" onClick={() => setConv(true)} className={`${primaryBtn} whitespace-nowrap`}><M n="add" c="text-sm" />Conversion</button>}
              {tab === "stock-takes" && canManageInventory && <button aria-label="New stock take" onClick={() => setStk({})} className={`${primaryBtn} whitespace-nowrap`}><M n="add" c="text-sm" />Stock take</button>}
            </div>
            <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
              <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left border-collapse text-xs">
                <thead><tr className={theadRowClass}>
                  {(AUDIT_COLS[tab] || []).map(([h]) => <th key={h} className={`py-3 px-4 ${AUDIT_NUM.has(h) ? "text-right" : ""}`}>{h}</th>)}
                </tr></thead>
                <tbody className="divide-y divide-slate-100 text-ink-secondary">
                  {auditRows[tab] == null && <SkeletonRows cols={8} />}
                  {auditRows[tab]?.length === 0 && <tr><td colSpan={8} className="py-12 px-4"><AuditEmpty tab={tab} title={AUDIT[tab].title} sub={AUDIT[tab].sub} onStart={AUDIT_START[tab]} /></td></tr>}
                  {pageAudit.map((row: any, i: number) => (
                    <tr key={row?.id || i} {...clickableRow(row?.id && tab === "stock-takes" ? () => setStk({ id: row.id }) : row?.id && tab === "transfers" ? () => setTransferOpen(row.id) : tab === "postings" && row?.posting_id && canManageInventory ? () => setPostingView(row.posting_id) : undefined)} className={`hover:bg-blue-50/30 ${tab === "stock-takes" || tab === "transfers" || (tab === "postings" && row?.posting_id && canManageInventory) ? "cursor-pointer" : ""}`}>
                      {(AUDIT_COLS[tab] || []).map(([h, fn], j) => <td key={h} className={`py-2.5 px-4 ${j === 0 ? "font-semibold text-ink-primary" : ""} ${AUDIT_NUM.has(h) ? "text-right tabular-nums" : ""}`}>{fn(row)}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
              {auditAll.length > 0 && <Pager total={auditAll.length} page={Math.min(secPage, auditPages)} pageSize={PAGE_SIZE} onPage={setSecPage} noun={AUDIT[tab].title.toLowerCase()} />}
            </div>
          </>
        )}

        {tab === "bins" && <BinsPanel scanned={scannedBin} />}
      </div>

      {labelDlg && (
        <Dialog title="Print labels" onClose={() => setLabelDlg(false)} size="sm" z={50}
          footer={<>
            <button onClick={printLabels} disabled={!labelTplId} className={buttonClass("primary", "md")}><M n="print" c="text-[15px]" /> Print {labelSelCount * labelCopies} label{labelSelCount * labelCopies === 1 ? "" : "s"}</button>
            <button onClick={() => setLabelDlg(false)} className={buttonClass("secondary", "md")}>Cancel</button>
          </>}>
          <div>
            <p className="text-xs text-ink-tertiary mb-3">{labelSelCount} {labelMode === "asset" ? "asset" : "product"}{labelSelCount === 1 ? "" : "s"} selected. Each prints at the template's exact label size.</p>
            <label className="block text-xs font-semibold text-ink-tertiary mb-1">Label template</label>
            <TeklySelect value={labelTplId} onChange={(e) => setLabelTplId(e.target.value)} className="w-full glass-input h-9 rounded-xl px-3 text-xs mb-3">
              {labelTpls.length === 0 && <option value="">No label templates. Create one in Settings.</option>}
              {labelTpls.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </TeklySelect>
            <label className="block text-xs font-semibold text-ink-tertiary mb-1">Copies each</label>
            <input type="number" min={1} max={500} value={labelCopies} onChange={(e) => setLabelCopies(Math.max(1, +e.target.value || 1))} className="w-full glass-input h-9 rounded-xl px-3 text-xs" />
            {labelErr && <div role="alert" className="mt-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{labelErr}</div>}
          </div>
        </Dialog>
      )}
      {newPo && <NewPODrawer products={products || []} onClose={() => setNewPo(false)} onCreated={() => { setNewPo(false); api.get<{ items: PO[] }>("/inventory/po").then((r) => setPos(r.items || [])).catch(loadFailed("purchase orders")); }} />}
      {poOpen && <PODrawer poId={poOpen} onClose={() => setPoOpen(null)} onChanged={() => { api.get<{ items: PO[] }>("/inventory/po").then((r) => setPos(r.items || [])).catch(loadFailed("purchase orders")); loadProducts(); }} />}
      {drawer && <InventoryDrawer kind={drawer.kind} id={drawer.id} initial={drawer.initial} onClose={() => setDrawer(null)} onSaved={() => { if (drawer.kind === "product") loadProducts(); if (drawer.kind === "service") loadServices(); }} />}
      {assetOpen && <AssetDrawer assetId={assetOpen} onClose={() => { setAssetOpen(null); ap.reload(); }} />}
      {assetCreate && <AssetDrawer onClose={() => setAssetCreate(false)} onSaved={() => ap.reload()} />}
      {action?.kind === "return" && <SupplierReturnModal products={stocked} preselected={pselStocked} leftOut={psel.size - pselStocked.length} onClose={() => setAction(null)}
        onDone={() => { setAction(null); pClear(); loadProducts(); api.get<any>("/stock-docs/returns").then((r) => setAuditRows((s) => ({ ...s, returns: r.items || [] }))).catch(() => setAuditRows((s) => ({ ...s, returns: undefined as any }))); setTab("returns"); }} />}
      {action && action.kind !== "return" && <ActionModal kind={action.kind} products={stocked} preselected={pselStocked} leftOut={psel.size - pselStocked.length}
        onClose={() => setAction(null)}
        onDone={() => {
          const next: Tab = action.kind === "transfer" ? "transfers" : action.kind === "return" ? "returns" : "write-offs";
          setAction(null); pClear(); setAuditRows((s) => ({ ...s, transfers: undefined as any, "write-offs": undefined as any, returns: undefined as any })); loadProducts();
          // already on that tab: the tab effect won't run again, so load its list here (else it sits on the skeleton)
          if (next === tab && AUDIT_URL[next]) api.get<any>(AUDIT_URL[next]).then((r) => setAuditRows((s) => ({ ...s, [next]: r.items || r || [] }))).catch(() => setAuditRows((s) => ({ ...s, [next]: [] })));
          setTab(next);
        }} />}
      {postingView && <PostingDrawer id={postingView} onClose={() => setPostingView(null)}
        onChanged={() => { api.get<any>("/inventory/movements").then((r) => setAuditRows((s) => ({ ...s, postings: r.items || [] }))).catch(() => { /* the list keeps what it had */ }); loadProducts(); }} />}
      {transferOpen && <TransferDrawer id={transferOpen} onClose={() => setTransferOpen(null)}
        onChanged={() => { api.get<any>("/transfers").then((r) => setAuditRows((s) => ({ ...s, transfers: r.items || [] }))).catch(() => { /* the list keeps what it had */ }); loadProducts(); }} />}
      {stk && <StocktakeDrawer id={stk.id} products={products || []}
        onClose={() => setStk(null)}
        onDone={() => { setStk(null); setAuditRows((s) => ({ ...s, "stock-takes": undefined as any })); loadProducts(); setTab("stock-takes"); }} />}
      {conv && <ConversionModal onClose={() => setConv(false)} onDone={() => { setConv(false); setAuditRows((s) => ({ ...s, conversions: undefined as any })); loadProducts(); setTab("conversions"); }} />}
      {mergeOpen && <MergeProductsDialog
        products={(products || []).filter((p) => psel.has(p.id)).map((p) => ({ id: p.id, name: p.name || "Product", sku: p.sku }))}
        onClose={() => setMergeOpen(false)}
        onMerged={(name, n) => { setMergeOpen(false); pClear(); loadProducts(); setMergedMsg(`Merged ${n} product${n === 1 ? "" : "s"} into ${name}.`); }} />}
      {reorderOpen && <ReorderModal onClose={() => setReorderOpen(false)} onCreated={() => { setReorderOpen(false); setPos(null); setTab("purchase-orders"); }} />}
      {cockpitOpen && <PurchasingCockpit onClose={() => setCockpitOpen(false)} onOpenPO={(id) => { setCockpitOpen(false); setPoOpen(id); }} onReorder={canManageInventory ? () => { setCockpitOpen(false); setReorderOpen(true); } : undefined} />}
      {postingOpen && <PostingModal products={products || []} onClose={() => setPostingOpen(false)} onDone={() => { setPostingOpen(false); loadProducts(); setAuditRows((s) => ({ ...s, postings: undefined as any })); setTab("postings"); }} />}
      {bulkAdj && <BulkAdjustModal items={stocked.filter((p) => psel.has(p.id))} leftOut={psel.size - pselStocked.length} onClose={() => setBulkAdj(false)} onDone={() => { setBulkAdj(false); pClear(); loadProducts(); }} />}
      {toOrderOpen && <PartsToOrderModal onClose={() => setToOrderOpen(false)} onCreated={() => { setToOrderOpen(false); setPos(null); setTab("purchase-orders"); }} />}
      {scanStock && <ScanStockPanel onClose={() => setScanStock(false)} onPosted={loadProducts} />}
    </Shell>
  );
}

type StockLine = { key: number; part_id: string; qty: number; serials?: string[]; bins?: PickedLine };
let lineKey = 0;      // a line keeps its key when one above it goes, so its bins stay with it
const blankLine = (part_id = ""): StockLine => ({ key: ++lineKey, part_id, qty: 1 });

/* ── Stock action modal: Transfer + Write-off with a line builder ─────────── */
function ActionModal({ kind, products, preselected, leftOut = 0, onClose, onDone }:
  { kind: "transfer" | "stocktake" | "write-off" | "return" | "conversion"; products: Product[]; preselected: string[]; leftOut?: number; onClose: () => void; onDone: () => void }) {
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [fromLoc, setFromLoc] = useState(""); const [toLoc, setToLoc] = useState("");
  const [reason, setReason] = useState(""); const [note, setNote] = useState("");
  const [lines, setLines] = useState<StockLine[]>(() => preselected.length ? preselected.map((id) => blankLine(id)) : [blankLine()]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const saveKey = useRef(idempotencyKey());
  const binsOn = useBinsEnabled();
  const intoBins = useLocationBins(toLoc, binsOn && kind === "transfer");
  const [reload, setReload] = useState(0);
  const [intoBin, setIntoBin] = useState("");   // "" = the destination's default bin
  // A write-off leaves the location's default warehouse, so only that one's bins are offered.
  const [warehouses, setWarehouses] = useState<{ id: string; location_id?: string; is_default?: boolean }[]>([]);
  useEffect(() => {
    if (binsOn && kind === "write-off") api.get<any>("/settings/warehouses?kind=product").then((r) => setWarehouses(r.items || [])).catch(loadFailed("warehouses"));
  }, [binsOn, kind]);
  const atFrom = warehouses.filter((w) => w.location_id === fromLoc);
  const fromWarehouse = (atFrom.find((w) => w.is_default) || atFrom[0])?.id;

  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const items = r.items || r || [];
      setLocations(items); if (items[0]) { setFromLoc(items[0].id); setToLoc(items[1]?.id || items[0].id); }
    }).catch(() => setLocations([]));
  }, []);

  const title = kind === "transfer" ? "New stock transfer" : "New write-off";
  const setLine = (i: number, k: string, v: any) => setLines((ls) => ls.map((l, j) => j === i ? { ...l, [k]: v } : l));
  const addLine = () => setLines([...lines, blankLine()]);
  const rmLine = (i: number) => setLines(lines.filter((_, j) => j !== i));

  // QA F2: a serialized product's line names the IMEI / serial of each unit that moves
  const isSerialized = (pid: string) => !!products.find((p) => p.id === pid)?.serialized;
  const nameOf = (pid: string) => products.find((p) => p.id === pid)?.name || "this product";
  async function save() {
    const used = lines.filter((l) => l.part_id && l.qty > 0);
    const clean = used.map((l) => isSerialized(l.part_id) ? { part_id: l.part_id, qty: l.qty, serialized: true, serials: l.serials || [] }
      : { part_id: l.part_id, qty: l.qty, ...(binsOn && l.bins ? { bins: l.bins.picks } : {}) });
    if (!clean.length) { setErr("Add at least one product line."); return; }
    const wrong = binsOn && binsProblem(used.filter((l) => !isSerialized(l.part_id)).map((l) => ({ name: nameOf(l.part_id), bins: l.bins })));
    if (wrong) { setErr(wrong); return; }
    const unnamed = unnamedUnits(clean as any[]);
    if (unnamed.length) { setErr("Scan the IMEI / serial of each serialized unit."); return; }
    const body = clean.map(({ serialized: _s, ...l }: any) => l);
    setBusy(true); setErr(null);
    try {
      if (kind === "transfer") {
        if (fromLoc === toLoc) { setErr("Source and destination must differ."); setBusy(false); return; }
        await api.post("/transfers", { from_location_id: fromLoc, to_location_id: toLoc, note, lines: body, ...(intoBin ? { to_bin_id: intoBin } : {}) });
      } else {
        // a write-off document takes one line per serialized unit, naming it
        const out: any[] = [];
        for (const l of body) {
          if (!l.serials) { out.push(l); continue; }
          const r = await api.get<{ items: { id: string; serial_number: string; status: string }[] }>(`/serials?part_id=${encodeURIComponent(l.part_id)}&status=in_stock`);
          for (const sn of l.serials) {
            const u = (r.items || []).find((x) => x.serial_number === sn && x.status === "in_stock");
            if (!u) { setErr(`${sn} isn't in stock.`); setBusy(false); return; }
            out.push({ part_id: l.part_id, qty: 1, serialized_item_id: u.id });
          }
        }
        await api.postOnce("/stock-docs/write-offs", { location_id: fromLoc, reason, note, lines: out }, saveKey.current);   // a retry writes off once
      }
      onDone();
    } catch (e: any) { setErr(e.message || "Could not save"); setBusy(false); if (binsChanged(e)) setReload((n) => n + 1); }
  }

  return (
    <Drawer title={title} label={title} onClose={onClose}
      footer={<>
          <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : title.replace("New ", "Create ")}</button>
          <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {kind === "transfer" ? (
            <div className="grid grid-cols-2 gap-3">
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">From location</label>
                <TeklySelect value={fromLoc} onChange={(e) => setFromLoc(e.target.value)} className="w-full glass-input h-9 rounded-xl px-3 text-xs">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">To location</label>
                <TeklySelect value={toLoc} onChange={(e) => { setToLoc(e.target.value); setIntoBin(""); }} className="w-full glass-input h-9 rounded-xl px-3 text-xs">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
              {intoBins.length > 0 && (
                <div className="col-start-2"><label htmlFor="transfer-into-bin" className="block text-xs font-semibold text-ink-tertiary mb-1">Into bin</label>
                  <BinSelect id="transfer-into-bin" aria-label="Into bin" bins={intoBins} value={intoBin} onChange={setIntoBin} /></div>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Location</label>
                <TeklySelect value={fromLoc} onChange={(e) => setFromLoc(e.target.value)} className="w-full glass-input h-9 rounded-xl px-3 text-xs">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Reason</label>
                <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Damaged / lost / expired" className="w-full glass-input h-9 rounded-xl px-3 text-xs" /></div>
            </div>
          )}
          <div>
            <div className="flex items-center justify-between mb-1"><label className="text-xs font-semibold text-ink-tertiary ">Lines</label>
              <button onClick={addLine} className="text-primary text-xs font-semibold flex items-center gap-1"><M n="add" c="text-sm" />Add line</button></div>
            <LeftOut n={leftOut} />
            <div className="space-y-2">
              {lines.map((l, i) => (
                <div key={l.key}>
                <div className="flex items-center gap-2">
                  <TeklySelect value={l.part_id} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, part_id: e.target.value, serials: [], bins: undefined } : x))} className="flex-1 min-w-0 glass-input h-9 rounded-xl px-3 text-xs">
                    <option value="">Select product…</option>
                    {products.map((p) => <option key={p.id} value={p.id}>{p.name}{p.sku ? ` (${p.sku})` : ""}</option>)}
                  </TeklySelect>
                  <input type="number" min={0} value={l.qty} onChange={(e) => setLine(i, "qty", Number(e.target.value))} className="w-20 glass-input h-9 rounded-xl px-3 text-xs text-right" />
                  <button aria-label="Remove line" onClick={() => rmLine(i)} className="w-8 h-8 rounded-lg hover:bg-rose-50 text-ink-tertiary hover:text-rose-600 flex items-center justify-center"><M n="delete" c="text-sm" /></button>
                </div>
                {l.part_id && isSerialized(l.part_id) && (
                  <UnitSerials partId={l.part_id} need={Math.max(0, Math.floor(l.qty))} value={l.serials || []}
                    status="in_stock" showBins={binsOn}
                    label={nameOf(l.part_id)}
                    onChange={(v) => setLine(i, "serials", v)} />
                )}
                {binsOn && l.part_id && !isSerialized(l.part_id) && (
                  <LineBins partId={l.part_id} locationId={fromLoc} warehouseId={fromWarehouse} reload={reload} qty={l.qty} value={l.bins} label={nameOf(l.part_id)}
                    onPicked={(v) => setLine(i, "bins", v)} onQty={(n) => setLine(i, "qty", n)} />
                )}
                </div>
              ))}
            </div>
          </div>
          <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Note</label>
            <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} className="w-full glass-input rounded-xl px-3 py-2 text-xs" /></div>
    </Drawer>
  );
}

/* ── Reorder suggestions — min-stock list + velocity forecast → one-click draft POs ── */
export const NO_SUPPLIER_REASON = "No default supplier. Set one on the product to reorder it here.";
// F19: both lists need "Manage inventory", so the hub only offers this panel to roles that have it.
// If the server still refuses (403), the table says there's nothing to show and no button is offered.
export function ReorderModal({ onClose, onCreated }: { onClose: () => void; onCreated?: () => void }) {
  const { me, can } = useMe();
  const [mode, setMode] = useState<"forecast" | "min">("forecast");
  const [items, setItems] = useState<ReorderRow[] | null>(null);   // the reorder list, for one branch (P3-10)
  const [locs, setLocs] = useState<{ id: string; name: string }[] | null>(null);
  const [loc, setLoc] = useState("");
  const [lsel, setLsel] = useState<Record<string, boolean>>({});
  const [picked, setPicked] = useState<Record<string, string>>({});   // supplier picked for a row with none
  const [suppliers, setSuppliers] = useState<{ id: string; name: string }[]>([]);
  const [listErr, setListErr] = useState("");
  const [listMsg, setListMsg] = useState("");
  const canPO = can("can_create_purchase_orders");
  const listReq = useRef(0);                     // only the latest branch's answer is shown
  const draftKey = useRef(idempotencyKey());     // one key per "Make draft" until it goes through
  const [fc, setFc] = useState<any[] | null>(null);              // velocity forecast
  const [sel, setSel] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [denied, setDenied] = useState(false);
  const onErr = (set: (v: any[]) => void) => (e: any) => { if (e?.status === 403) setDenied(true); set([]); };
  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const its = r.items || r || []; setLocs(its);
      // the branch picked in the header, else this person's own branch, else the first
      const want = [getLocationScope(), me?.location_id].find((id) => id && its.some((l: any) => l.id === id));
      setLoc(want || its[0]?.id || "");
    }).catch(() => setLocs([]));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  function loadList() {
    if (locs == null) return;
    const req = ++listReq.current;
    setItems(null); setLsel({}); setListErr("");
    api.get<any>(`/inventory/reorder-list${loc ? `?location_id=${encodeURIComponent(loc)}` : ""}`).then((r) => {
      if (req !== listReq.current) return;      // a branch switched since: drop the old answer
      const its: ReorderRow[] = r.items || []; setItems(its);
      setLsel(Object.fromEntries(its.map((i) => [i.id, orderable(i) && !!i.supplier_id])));
      if (its.some((i) => !i.supplier_id) && !suppliers.length)
        api.get<any>("/inventory/suppliers").then((s) => setSuppliers(s.items || [])).catch(loadFailed("the suppliers"));
    }).catch((e: any) => {
      if (req !== listReq.current) return;
      // the right is missing: the table says so; a branch out of reach: say which (the server's words)
      const branch = /don't have access to stock at/.test(e?.message || "");
      if (e?.status === 403 && !branch) setDenied(true);
      else setListErr(e?.message || "Couldn't load the reorder list. Try again.");
      setItems([]);
    });
  }
  useEffect(loadList, [locs, loc]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    api.get<any>("/inventory/reorder-forecast").then((r) => {
      const its = r.items || []; setFc(its);
      // P2-06: a product with no default supplier can't become a PO here: it starts unticked and greyed
      setSel(Object.fromEntries(its.map((i: any) => [i.part_id, !!i.supplier_id])));
    }).catch(onErr(setFc));
  }, []);
  const chosen = (fc || []).filter((i) => sel[i.part_id] && i.supplier_id);
  const noSupplier = (fc || []).filter((i) => !i.supplier_id).length;
  const poCount = chosen.length;   // every chosen row has a supplier (P2-06)
  const listRows = items || [];
  const drafts = draftCount(listRows, lsel, picked);
  const chosenLines = listRows.filter((r) => lsel[r.id] && orderable(r) && rowSupplier(r, picked));
  async function makeDrafts() {
    setBusy(true); setListMsg("");
    try {
      const r = await api.postOnce<any>("/inventory/reorder-list/draft-pos", {
        location_id: loc,
        items: chosenLines.map((i) => ({ part_id: i.id, qty: i.suggested_qty, ...(i.supplier_id ? {} : { supplier_id: picked[i.id] }) })),
      }, draftKey.current);
      draftKey.current = idempotencyKey();
      const made = (r.created || []).map((c: any) => c.po_number);
      const parts = [made.length ? `Made ${made.join(", ")} as draft${made.length === 1 ? "" : "s"}. Nothing was sent.` : "No new drafts."];
      if ((r.already_on_draft || []).length) parts.push(`${r.already_on_draft.length} already on a draft.`);
      if ((r.needs_supplier || []).length) parts.push(`${r.needs_supplier.length} need a supplier.`);
      setListMsg(parts.join(" "));
      setPicked({});
      loadList();
    } catch (e: any) { setListMsg(e.message || "Could not make the draft."); } finally { setBusy(false); }
  }
  async function createPOs() {
    setBusy(true); setMsg("");
    try {
      const r = await api.post<any>("/inventory/reorder-forecast/create-pos", {
        items: chosen.map((i) => ({ part_id: i.part_id, qty: i.suggest_qty })),
      });
      const skipped = (r.skipped_no_supplier || []).length;
      setMsg(`Created ${r.po_count} draft PO${r.po_count === 1 ? "" : "s"}${skipped ? ` · ${skipped} skipped (no supplier)` : ""}.`);
      setTimeout(() => onCreated?.(), 900);
    } catch (e: any) { setMsg(e.message || "Could not create POs"); } finally { setBusy(false); }
  }
  return (
    <Drawer title="Reorder" label="Reorder" onClose={onClose} flush
      tabs={<div className="pt-3 flex gap-1.5">
          {(["forecast", "min"] as const).map((m) => (
            <button key={m} onClick={() => setMode(m)} className={`hit44 px-3 min-h-8 py-1 rounded-xl text-xs ${mode === m ? "bg-blue-50 text-primary font-semibold" : "text-ink-secondary hover:text-ink-primary font-semibold"}`}>{m === "forecast" ? "Velocity forecast" : "Reorder list"}</button>
          ))}
      </div>}
      footer={<>
          <div className="flex gap-2">
            {mode === "min" && canPO && !denied && <button onClick={makeDrafts} disabled={busy || !loc || drafts === 0} className={buttonClass("primary", "md")}>{busy ? "Making…" : makeDraftLabel(drafts)}</button>}
            {mode === "forecast" && canPO && !denied && <button onClick={createPOs} disabled={busy || chosen.length === 0} className={buttonClass("primary", "md")}>{busy ? "Creating…" : poCount ? `Create draft POs (${poCount})` : "Create draft POs"}</button>}
            <button onClick={onClose} className={buttonClass("secondary", "md")}>Close</button>
          </div>
          <span data-testid="reorder-msg" className="ml-auto text-xs text-ink-tertiary text-right">{mode === "min" ? (listMsg || (canPO && !denied ? "Drafts are never sent. You send them from the purchase order." : "")) : msg || (mode === "forecast" && noSupplier ? `${noSupplier} greyed out: no default supplier yet.` : "")}</span>
      </>}>
        <div data-testid="reorder-body" className="p-5">
          {mode === "min" ? (
            <>
              {locs && locs.length > 1 && (
                <div className="flex items-center gap-2 mb-3">
                  <label htmlFor="reorder-branch" className="text-xs text-ink-secondary">Branch</label>
                  <TeklySelect id="reorder-branch" aria-label="Branch" value={loc} onChange={(e) => { setLoc(e.target.value); setListMsg(""); setPicked({}); }} className={filterSel(false)}>
                    {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                  </TeklySelect>
                </div>
              )}
              <p className="text-xs text-ink-tertiary mb-3">Parts that jobs are waiting for, and products at or below their minimum stock. What's already on order is taken off.</p>
              {listErr && <LockNote className="mb-3" testId="reorder-branch-denied">{listErr}</LockNote>}
              <table className="w-full text-xs">
                <thead><tr className={theadRowClass}>{canPO && <th className="py-2 w-6"></th>}<th className="text-left py-2">Product</th><th className="text-right py-2 pl-3">Available</th><th className="text-right py-2 pl-4">Buy</th><th className="text-left py-2 pl-4">Supplier</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {denied && <tr data-testid="reorder-denied"><td colSpan={5} className="py-6 text-center text-ink-tertiary">Your role doesn't see reorder suggestions.</td></tr>}
                  {items == null && <SkeletonRows cols={5} />}
                  {items?.length === 0 && !denied && !listErr && <tr><td colSpan={5} className="py-6 text-center text-ink-tertiary">Nothing to reorder. No job is waiting for a part and everything is above its minimum.</td></tr>}
                  {items?.map((p) => {
                    const sup = rowSupplier(p, picked);
                    const none = !orderable(p);
                    const why = blockedReason(p, picked);
                    const coming = onOrderNote(p);
                    return (
                      <tr key={p.id} data-testid="reorder-row" className={none ? "text-ink-tertiary" : ""}>
                        {canPO && <td className="py-2 align-top"><input type="checkbox" aria-label={`Order ${p.name}`} checked={!!lsel[p.id] && !none && !!sup} disabled={none || !sup} title={why} onChange={(e) => setLsel((s) => ({ ...s, [p.id]: e.target.checked }))} className="w-4 h-4 rounded border-slate-300 text-primary disabled:opacity-40 disabled:cursor-not-allowed" /></td>}
                        <td className="py-2 align-top">
                          <span className={`font-semibold ${none ? "text-ink-tertiary" : "text-ink-primary"}`}>{p.name}{p.sku ? ` · ${p.sku}` : ""}</span>
                          {p.waiting_jobs.length > 0 && (
                            <span data-testid="reorder-jobs" className="block text-xs leading-snug text-ink-secondary">
                              {jobsReason(p)}:{" "}
                              {p.waiting_jobs.map((j, k) => <span key={j.id}>{k > 0 && ", "}<a href={`/orders?open=${j.id}`} className="text-primary hover:underline whitespace-nowrap">{j.order_number}</a></span>)}
                            </span>
                          )}
                          {p.reasons.includes("low") && <span className="block text-xs leading-snug text-ink-secondary">{lowReason(p)}</span>}
                          {coming && <span className="block text-xs leading-snug text-ink-tertiary">{coming}</span>}
                        </td>
                        <td className="py-2 pl-3 text-right align-top">{p.available}</td>
                        <td className={`py-2 pl-4 text-right align-top font-semibold ${none ? "text-ink-tertiary" : "text-primary"}`}>{p.suggested_qty}</td>
                        <td className="py-2 pl-4 align-top text-ink-secondary">
                          {p.supplier_id ? p.supplier_name : !canPO ? "No supplier" : (
                            <TeklySelect aria-label={`Supplier for ${p.name}`} value={picked[p.id] || ""} disabled={none}
                              onChange={(e) => { const v = e.target.value; setPicked((s) => ({ ...s, [p.id]: v })); setLsel((s) => ({ ...s, [p.id]: !!v })); }}
                              className={filterSel(false)}>
                              <option value="">Pick a supplier</option>
                              {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                            </TeklySelect>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </>
          ) : (
            <>
              <p className="text-xs text-ink-tertiary mb-3">Based on 28-day sales velocity. Suggested qty covers each supplier's lead time plus a 14-day buffer, netting off what's already on order. Check the ones to buy, then create draft POs grouped by supplier.</p>
              <table className="w-full text-xs">
                <thead><tr className={theadRowClass}>{canPO && <th className="py-2 w-6"></th>}<th className="text-left py-2">Product</th><th className="text-right py-2">Free</th><th className="text-right py-2">Days left</th><th className="text-right py-2">Order</th><th className="text-left py-2 pl-2">Supplier</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {denied && <tr data-testid="reorder-denied"><td colSpan={6} className="py-6 text-center text-ink-tertiary">Your role doesn't see reorder suggestions.</td></tr>}
                  {fc == null && <SkeletonRows cols={6} />}
                  {fc?.length === 0 && !denied && <tr><td colSpan={6} className="py-6 text-center text-ink-tertiary">Nothing is forecast to run out.</td></tr>}
                  {fc?.map((p) => (
                    <tr key={p.part_id} className={p.supplier_id ? "" : "text-ink-tertiary"} data-testid={p.supplier_id ? undefined : "reorder-no-supplier"}>
                      {canPO && <td className="py-2"><input type="checkbox" aria-label="Select row" checked={!!sel[p.part_id] && !!p.supplier_id} disabled={!p.supplier_id} title={p.supplier_id ? undefined : NO_SUPPLIER_REASON} onChange={(e) => setSel((s) => ({ ...s, [p.part_id]: e.target.checked }))} className="w-4 h-4 rounded border-slate-300 text-primary disabled:opacity-40 disabled:cursor-not-allowed" /></td>}
                      <td className={`py-2 font-semibold ${p.supplier_id ? "text-ink-primary" : "text-ink-tertiary"}`}>{p.name}{p.sku ? ` · ${p.sku}` : ""}{!p.supplier_id && <span className="block font-normal text-xs leading-snug">{NO_SUPPLIER_REASON}</span>}</td>
                      <td className="py-2 text-right">{p.free}</td>
                      <td className={`py-2 text-right font-semibold ${p.days_left != null && p.days_left <= 7 ? "text-rose-600" : "text-ink-secondary"}`}>{p.days_left != null ? `${p.days_left}d` : ""}</td>
                      <td className="py-2 text-right font-semibold text-primary">{p.suggest_qty}</td>
                      <td className={`py-2 pl-2 ${p.supplier_id ? "text-ink-secondary" : "text-ink-tertiary"}`}>{p.supplier_name || "No supplier"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
    </Drawer>
  );
}

/* ── New stock posting: bulk stock inflow → POST /inventory/postings ── */
type PType = "standard" | "serialized" | "expiry";
type ReviewRow = Omit<PostRow, "serials"> & {
  match_status: "matched" | "unsure" | "new"; part_id: string | null; part_name?: string | null; sku?: string | null;
  track_inventory?: boolean;
  candidates?: { id: string; name: string; sku?: string; track_inventory?: boolean; serialized?: boolean; expiry_tracking?: boolean; last_cost?: number | null; has_last_cost?: boolean }[]; chosen: string;
  serialized?: boolean; expiry_tracking?: boolean; ptype: PType;          // 16a: type for a new product
  serials: string[]; serialState?: { blocked: number; checking: boolean }; expiry_date?: string;
  bin_id?: string;                                  // this row's own bin; none = the posting's
  last_cost?: number | null;                        // the matched product's last known cost (blank → this)
  src?: PostRow;                                    // the typed row it came from
};
// Is this review row serial-tracked, given what the user picked? (a match keeps its own type)
const rowSerialized = (r: ReviewRow) => !r.chosen || r.chosen === "__new__" ? r.ptype === "serialized"
  : r.chosen === r.part_id ? !!r.serialized : !!r.candidates?.find((c) => c.id === r.chosen)?.serialized;
const rowExpiry = (r: ReviewRow) => !r.chosen || r.chosen === "__new__" ? r.ptype === "expiry"
  : r.chosen === r.part_id ? !!r.expiry_tracking : !!r.candidates?.find((c) => c.id === r.chosen)?.expiry_tracking;
const rowLoose = (r: ReviewRow) => r.chosen !== "" && (r.chosen === r.part_id ? r : r.candidates?.find((c) => c.id === r.chosen))?.track_inventory === false;
const unitsOf = (r: ReviewRow) => Math.ceil(Number(r.qty) || 0);
function PostingModal({ onClose, onDone }: { products: Product[]; onClose: () => void; onDone: () => void }) {
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [suppliers, setSuppliers] = useState<{ id: string; name: string }[]>([]);
  const [locId, setLocId] = useState(""); const [supplierId, setSupplierId] = useState(""); const [note, setNote] = useState("");
  const [putBin, setPutBin] = useState<ScannedBin | null>(null);    // ii144c: put the delivery away into a bin
  const binsOn = useBinsEnabled();
  const bins = useLocationBins(locId, binsOn);
  const blank = (): PostRow => ({ code: "", mpn: "", name: "", qty: 1, purchase_price: "", markup_pct: 0 });
  const [rows, setRows] = useState<PostRow[]>([blank()]);
  const [review, setReview] = useState<ReviewRow[] | null>(null);
  // B2: keyed by the source ROW object, not by code/MPN/name — two rows that share all three used
  // to collide here (the last one won), so after Back they swapped products. Identity keeps them apart.
  type Kept = { serials: string[]; ptype: PType; expiry_date?: string; chosen: string };
  const [kept, setKept] = useState<Map<PostRow, Kept>>(new Map());
  const backToEdit = () => {
    if (review) {
      // The bin stays on the typed row, so removing or adding another row can't move or lose it.
      const nextRows = rows.map((x) => { const r = review.find((v) => v.src === x); return r ? { ...x, bin_id: r.bin_id } : x; });
      const km = new Map<PostRow, Kept>();
      review.forEach((r) => { const i = r.src ? rows.indexOf(r.src) : -1; if (i >= 0) km.set(nextRows[i], { serials: r.serials, ptype: r.ptype, expiry_date: r.expiry_date, chosen: r.chosen }); });
      setKept(km); setRows(nextRows);
    }
    setReview(null);
  };
  const [pasteOpen, setPasteOpen] = useState(false); const [pasteText, setPasteText] = useState("");
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null); const [info, setInfo] = useState<string | null>(null);
  const [mapCols, setMapCols] = useState<PasteField[] | null>(null); const [dataGrid, setDataGrid] = useState<string[][] | null>(null);
  const [fileHeaders, setFileHeaders] = useState<string[] | null>(null);   // set when rows came from an uploaded sheet
  const [genSerials, setGenSerials] = useState(false);
  const commitKey = useRef(idempotencyKey());     // one per opened posting: a double click or retry posts once
  const fileRef = useRef<HTMLInputElement>(null);
  const sheetRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); if (it[0]) setLocId(it[0].id); }).catch(loadFailed("locations"));
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(loadFailed("suppliers"));
  }, []);
  const fld = "glass-input h-9 rounded-xl px-3 text-xs";
  const lbl2 = "block text-xs font-semibold text-ink-tertiary  mb-1";
  const setRow = (i: number, k: keyof PostRow, v: any) => setRows(rows.map((r, j) => j === i ? { ...r, [k]: v } : r));

  function applyPaste() {
    const { grid, map, hadHeader } = analyzePaste(pasteText, loadRememberedMap());
    const parsed = gridToRows(grid, map);
    if (!parsed.length) { setErr("Couldn't read any rows from that paste."); return; }
    setErr(null);
    setRows(parsed); setDataGrid(grid); setMapCols(map); setFileHeaders(null); setPasteOpen(false); setPasteText("");
    setInfo(hadHeader ? "Found a header row and mapped the columns. Check the mapping below." : "Mapped the columns. Check the mapping below if one looks wrong.");
  }
  const clearMap = () => { setMapCols(null); setDataGrid(null); setFileHeaders(null); };
  const supQ = () => (supplierId ? `&supplier_id=${encodeURIComponent(supplierId)}` : "");
  function remap(col: number, field: PasteField) {
    if (!mapCols || !dataGrid) return;
    // a field can only map to one column: clear it elsewhere first
    const next = mapCols.map((f, c) => (field !== "ignore" && f === field && c !== col ? "ignore" : f)) as PasteField[];
    next[col] = field;
    // mergeRemap keeps any cell the user hand-edited while the mapping bar is open
    setMapCols(next); setRows(mergeRemap(dataGrid, mapCols, next, rows));
    // a sheet's mapping is remembered per supplier on the server; a paste's in this browser
    if (fileHeaders) api.put(`/imports/posting/mapping${supplierId ? `?supplier_id=${encodeURIComponent(supplierId)}` : ""}`, { mapping: mapByHeader(fileHeaders, next) }).catch(() => { /* silent: remembering the column mapping is only a convenience */ });
    else saveRememberedMap(next);
  }
  async function onSheet(e: any) {
    const f = e.target.files?.[0]; if (!f) return;
    setBusy(true); setErr(null); setInfo(null);
    try {
      const fd = new FormData(); fd.append("file", f);
      const r = await api.postForm<any>(`/imports/parse?kind=posting${supQ()}`, fd);
      const { grid, map } = fileToGrid(r.headers || [], r.rows || [], r.suggested || {});
      const parsed = gridToRows(grid, map);
      if (!parsed.length) { setErr("Couldn't find any product rows in that file — check the column mapping."); }
      setRows(parsed.length ? parsed : [blank()]); setDataGrid(grid); setMapCols(map); setFileHeaders(r.headers || []);
      setInfo(`Read ${parsed.length} line${parsed.length === 1 ? "" : "s"} from ${r.file_name || "the file"}. Check the column mapping below — it's remembered${supplierId ? " for this supplier" : ""}.`);
    } catch (e: any) { setErr(e.message || "Could not read file"); }
    finally { setBusy(false); if (sheetRef.current) sheetRef.current.value = ""; }
  }
  async function onFile(e: any) {
    const f = e.target.files?.[0]; if (!f) return;
    setBusy(true); setErr(null); setInfo(null);
    try {
      const fd = new FormData(); fd.append("file", await shrinkImageFile(f));
      const r = await api.postForm<any>("/inventory/postings/extract", fd);
      const rws: PostRow[] = (r.rows || []).map((x: any) => ({ code: x.code || "", mpn: x.mpn || "", name: x.name || "", qty: Number(x.qty) || 1, purchase_price: x.purchase_price ? Number(x.purchase_price) : "", markup_pct: 0 }));
      if (rws.length) { setRows(rws); setMapCols(null); setDataGrid(null); setInfo(`Read ${rws.length} line${rws.length === 1 ? "" : "s"} from the file. Check each one before posting.`); }
      else setInfo(r.note || "Nothing detected in that file. Paste or type the rows instead.");
    } catch (e: any) { setErr(e.message || "Could not read file"); }
    finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  }
  async function doPreview() {
    const clean = rows.filter((r) => (r.code.trim() || r.mpn.trim() || r.name.trim()) && r.qty > 0);
    if (!clean.length) { setErr("Add at least one row (code, MPN or name + qty)."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.post<any>("/inventory/postings/preview", { rows: clean.map((x) => ({ code: x.code || null, mpn: x.mpn || null, name: x.name || null, qty: Number(x.qty), purchase_price: postingCost(x.purchase_price), markup_pct: x.markup_pct ? Number(x.markup_pct) : null, product_type: x.product_type || null, ...(splitSerials(x.serials).length ? { serials: splitSerials(x.serials) } : {}) })) });
      // Back → edit → review again keeps what was scanned and chosen for the same row.
      setReview((r.rows || []).map((rr: any) => {
        const src = clean[rr.index ?? -1];
        const k = src ? kept.get(src) : undefined;
        return { ...rr, src, bin_id: src?.bin_id, ptype: (k?.ptype || rr.product_type || "standard") as PType, serials: k?.serials?.length ? k.serials : (rr.serials?.length ? rr.serials : splitSerials(clean[rr.index ?? -1]?.serials)),
          // B-01 follow-up: the cost the person typed, read from the row they entered — the preview
          // response strips it for a role that can't see prices, which would wrongly block posting.
          purchase_price: src?.purchase_price ?? "",
          // A similar ("unsure") name starts with nothing chosen — the user must pick. Only an exact
          // match chooses itself, and a genuinely new name is "__new__". A kept choice (unchanged row,
          // back→edit→review) wins so the pick survives a round trip.
          expiry_date: k?.expiry_date,
          chosen: initialChoice(rr.match_status, rr.part_id, k?.chosen) };
      }));
    } catch (e: any) { setErr(e.message || "Could not match rows"); } finally { setBusy(false); }
  }
  const extras = (r: ReviewRow) => ({
    ...(rowSerialized(r) ? { serials: r.serials } : {}),
    ...(rowExpiry(r) && r.expiry_date ? { expiry_date: r.expiry_date } : {}),
    ...(r.bin_id ? { bin_id: r.bin_id } : {}),
  });
  const setReviewRow = (i: number, patch: Partial<ReviewRow>) => setReview((rv) => rv && rv.map((x, j) => j === i ? { ...x, ...patch } : x));
  // 16b: serial-tracked rows need one good serial per unit before stock can move.
  const needSerials = (review || []).filter((r) => rowSerialized(r) && (r.serials.length !== unitsOf(r) || unitsOf(r) !== Number(r.qty)));
  const badSerials = (review || []).filter((r) => rowSerialized(r) && (r.serialState?.blocked || r.serialState?.checking));
  // B-01 follow-up: a new product with no cost to fall back on can't be posted — enter a cost, or 0 for free stock.
  // A similar-name row must have a product chosen before it can post — never guess, never auto-create.
  const needChoice = (review || []).filter(needsChoice);
  // Cost is only "needed" once a product is settled; an unchosen row is covered by needChoice instead.
  const needCost = (review || []).filter((r) => !needsChoice(r) && costSource(r) === "needed");
  async function doCommit() {
    if (!review) return;
    if (needSerials.length && !genSerials) { setErr(`${needSerials.length} row${needSerials.length === 1 ? " still needs" : "s still need"} a serial for each unit.`); return; }
    if (badSerials.length) { setErr("Fix the serials marked in red first."); return; }
    if (needCost.length) { setErr(`${needCost.length} row${needCost.length === 1 ? " needs" : "s need"} a cost. Type it, or 0 for free stock.`); return; }
    if (needChoice.length) { setErr(`${needChoice.length} row${needChoice.length === 1 ? " still needs" : "s still need"} a product chosen.`); return; }
    setBusy(true); setErr(null);
    try {
      const body = {
        location_id: locId, supplier_id: supplierId || null, note: note || null, bin_id: putBin?.id || null, generate_serials: genSerials,
        // B1: only an explicit "__new__" creates a product. A real part id posts onto that product;
        // an empty choice can't reach here (needChoice blocks it) and must never fall through to new_name.
        rows: review.map((r) => isNewChoice(r.chosen)
          ? { new_name: (r.name || r.code || r.mpn || "").trim(), new_sku: r.code || null, new_mpn: r.mpn || null, new_type: r.ptype, qty: Number(r.qty), purchase_price: postingCost(r.purchase_price), markup_pct: r.markup_pct ? Number(r.markup_pct) : null, ...extras(r) }
          : { part_id: r.chosen, qty: Number(r.qty), purchase_price: postingCost(r.purchase_price), markup_pct: r.markup_pct ? Number(r.markup_pct) : null, ...extras(r) }),
      };
      await api.postOnce("/inventory/postings/commit", body, commitKey.current);   // a retry posts the stock once
      onDone();
    } catch (e: any) { setErr(e.message || "Could not post"); setBusy(false); }
  }
  const stBadge = (s: string) => s === "matched" ? "bg-emerald-50 text-emerald-700" : s === "unsure" ? "bg-amber-50 text-amber-700" : "bg-blue-50 text-primary";
  const newCount = review?.filter((r) => isNewChoice(r.chosen)).length || 0;
  // B4: why "Post stock" is greyed, shown on screen (not just a hover title) so a phone sees it too.
  const plural = (n: number) => (n === 1 ? "" : "s");
  const postBlock = !review ? "" :
    needChoice.length ? `Choose a product for ${needChoice.length} row${plural(needChoice.length)} first.` :
    (needSerials.length && !genSerials) ? `Enter a serial for each unit on ${needSerials.length} row${plural(needSerials.length)}.` :
    badSerials.length ? "Fix the serials marked in red first." :
    needCost.length ? `Enter a cost for ${needCost.length} row${plural(needCost.length)} (0 for free stock).` : "";

  return (
    <Drawer title={review ? "Review stock posting" : "New stock posting"} label={review ? "Review stock posting" : "New stock posting"} onClose={onClose}
      footer={<>
          {!review
            ? <button onClick={doPreview} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Matching…" : "Review and match"}</button>
            : <button onClick={doCommit} disabled={busy || (!genSerials && needSerials.length > 0) || badSerials.length > 0 || needCost.length > 0 || needChoice.length > 0} title={postBlock || undefined} className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold disabled:opacity-60">{busy ? "Posting…" : "Post stock"}</button>}
          <button onClick={review ? backToEdit : onClose} className={buttonClass("secondary", "md")}>{review ? "Back" : "Cancel"}</button>
          {postBlock && !busy && <span className="text-xs text-amber-700 font-medium self-center">{postBlock}</span>}
      </>}>
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {info && <div className="rounded-lg bg-blue-50 border border-blue-200 text-primary text-xs px-3 py-2">{info}</div>}
          <div className="grid grid-cols-2 gap-3">
            <div><label className={lbl2}>Location</label><TeklySelect value={locId} onChange={(e) => { setLocId(e.target.value); setPutBin(null); setRows(rows.map((r) => ({ ...r, bin_id: undefined }))); setReview((rv) => rv && rv.map((r) => ({ ...r, bin_id: undefined }))); }} className={`${fld} w-full`}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
            <div><label className={lbl2}>Supplier (optional)</label><TeklySelect value={supplierId} onChange={(e) => setSupplierId(e.target.value)} className={`${fld} w-full`}><option value="">None</option>{suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</TeklySelect></div>
          </div>
          {binsOn && <div><span className={lbl2}>Put away into a bin (optional, otherwise the default bin)</span>
            <BinScanField label="Into" current={putBin} locationId={locId} onBin={setPutBin} onClear={() => setPutBin(null)} /></div>}

          {!review ? (<>
            <input ref={fileRef} type="file" accept="image/*,application/pdf" className="hidden" onChange={onFile} />
            <input ref={sheetRef} type="file" accept=".xlsx,.csv,text/csv" className="hidden" onChange={onSheet} />
            <div className="flex items-center justify-between flex-wrap gap-2">
              <label className={lbl2} style={{ marginBottom: 0 }}>Rows: code/SKU, MPN, name, qty, cost, markup %, serials</label>
              <div className="flex gap-2 flex-wrap">
                <button onClick={() => sheetRef.current?.click()} disabled={busy} className="text-primary text-xs font-semibold flex items-center gap-1 disabled:opacity-50"><M n="upload" c="text-sm" />Excel / CSV file</button>
                <button onClick={() => fileRef.current?.click()} disabled={busy} className="text-primary text-xs font-semibold flex items-center gap-1 disabled:opacity-50"><M n="document_scanner" c="text-sm" />Scan invoice / photo</button>
                <button onClick={() => setPasteOpen((o) => !o)} className="text-primary text-xs font-semibold flex items-center gap-1"><M n="content_paste" c="text-sm" />Paste from Excel</button>
                <button onClick={() => { setRows([...rows, blank()]); clearMap(); }} className="text-primary text-xs font-semibold">+ Add row</button>
              </div>
            </div>
            {pasteOpen && (
              <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-3">
                <p className="text-xs text-ink-tertiary mb-2">Paste tab- or comma-separated rows, with or without a header row. Columns are matched for you and you can fix the mapping after.</p>
                <textarea value={pasteText} onChange={(e) => setPasteText(e.target.value)} rows={4} placeholder={"SCR-IP13\tiPhone 13 Screen\t10\t60\t40\nBAT-GS22\t\t5\t14\t50"} className={`${fld} w-full tabular-nums text-xs !h-auto py-2`} />
                <div className="flex justify-end mt-2"><button onClick={applyPaste} className={buttonClass("primary", "sm")}>Fill {pasteText.split(/\r?\n/).filter((x) => x.trim()).length || 0} rows</button></div>
              </div>
            )}
            {mapCols && dataGrid && (
              <div className="rounded-lg border border-blue-200 bg-blue-50/50 p-3">
                <p className="text-xs font-semibold text-primary mb-2 flex items-center gap-1"><M n="tune" c="text-sm" />Column mapping. Fix any that are wrong.</p>
                <div className="flex gap-2 overflow-x-auto pb-1">
                  {mapCols.map((f, c) => (
                    <div key={c} className="shrink-0">
                      <TeklySelect value={f} onChange={(e) => remap(c, e.target.value as PasteField)} className={`${fld} w-32`}>
                        {FIELD_ORDER.map((opt) => <option key={opt} value={opt}>{FIELD_LABELS[opt]}</option>)}
                      </TeklySelect>
                      <div className="text-xs text-ink-tertiary mt-1 px-1 truncate w-32" title={dataGrid[0]?.[c] || ""}>{dataGrid[0]?.[c] || ""}</div>
                    </div>
                  ))}
                </div>
                <p className="text-xs text-ink-tertiary mt-1.5">{fileHeaders && supplierId ? "Remembered for this supplier." : "Remembered for next time."}</p>
              </div>
            )}
            <div className="space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-ink-tertiary px-1"><span className="w-24">Code/SKU</span><span className="w-24">MPN</span><span className="flex-1">Name</span><span className="w-12 text-right">Qty</span><span className="w-16 text-right">Cost</span><span className="w-12 text-right">Mk%</span><span className="w-8" /></div>
              {rows.map((r, i) => (
                <div key={i} className="flex items-center gap-1.5 flex-wrap">
                  <input value={r.code} onChange={(e) => setRow(i, "code", e.target.value)} placeholder="SKU" aria-label="Code or SKU" className={`${fld} w-24 min-w-0`} />
                  <input value={r.mpn} onChange={(e) => setRow(i, "mpn", e.target.value)} placeholder="MPN" aria-label="MPN" className={`${fld} w-24 min-w-0`} />
                  <input value={r.name} onChange={(e) => setRow(i, "name", e.target.value)} placeholder="Product name (if new)" className={`${fld} flex-1`} />
                  <input type="number" min={0} value={r.qty} onChange={(e) => setRow(i, "qty", Number(e.target.value))} className={`${fld} w-12 text-right`} />
                  <input type="number" min={0} value={r.purchase_price} placeholder="avg" title="Leave blank to use the product's average cost; type 0 for free stock" onChange={(e) => setRow(i, "purchase_price", e.target.value === "" ? "" : Number(e.target.value))} className={`${fld} w-16 text-right`} />
                  <input type="number" min={0} value={r.markup_pct} onChange={(e) => setRow(i, "markup_pct", Number(e.target.value))} className={`${fld} w-12 text-right`} />
                  <button aria-label="Remove line" onClick={() => { setRows(rows.filter((_, j) => j !== i)); clearMap(); }} className="w-8 h-8 rounded-lg hover:bg-rose-50 text-ink-tertiary hover:text-rose-600 flex items-center justify-center"><M n="delete" c="text-sm" /></button>
                  {r.serials !== undefined && <input value={r.serials} onChange={(e) => setRow(i, "serials", e.target.value)} placeholder="Serials, comma-separated" aria-label="Serial numbers" className={`${fld} basis-full text-xs font-mono`} />}
                </div>
              ))}
            </div>
            <div><label className={lbl2}>Note / reference</label><textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={`${fld} w-full !h-auto py-2`} /></div>
          </>) : (<>
            <p className="text-xs text-ink-secondary">Confirm each row before stock moves. {newCount > 0 && <b className="text-primary">{newCount} new product{newCount === 1 ? "" : "s"} will be created.</b>}</p>
            {needSerials.length > 0 && !genSerials && (
              <div className="rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-xs px-3 py-2 flex items-center gap-1.5">
                <M n="barcode_scanner" c="text-sm" />{needSerials.length} row{needSerials.length === 1 ? " still needs" : "s still need"} a serial for each unit. Scan them below.
              </div>
            )}
            <label className="flex items-center gap-2 text-xs text-ink-secondary"><input type="checkbox" checked={genSerials} onChange={(e) => setGenSerials(e.target.checked)} />Generate the missing serial numbers for me</label>
            <div className="space-y-1.5">
              {review.map((r, i) => {
                const ser = rowSerialized(r), exp = rowExpiry(r), isNew = isNewChoice(r.chosen);
                const unchosen = needsChoice(r);   // similar name, no product picked yet
                const units = unitsOf(r), missing = ser ? Math.max(0, units - r.serials.length) : 0;
                return (
                <div key={i} className="border border-slate-100 rounded-lg px-2.5 py-2 space-y-2">
                  <div className="flex items-center gap-2">
                    <span className={`text-xs font-semibold  px-1.5 py-0.5 rounded ${stBadge(isNew ? "new" : unchosen ? "unsure" : "matched")}`}>{isNew ? "new" : unchosen ? "Not sure" : "match"}</span>
                    <div className="flex-1 min-w-0">
                      <div className="text-xs font-semibold text-ink-primary truncate">{r.part_name || r.name || r.code || r.mpn || ""}</div>
                      {(r.candidates && r.candidates.length > 0) ? (
                        <TeklySelect value={r.chosen} aria-label={`Product for ${r.name || r.code || r.mpn || "this row"}`} onChange={(e) => setReviewRow(i, { chosen: e.target.value })} className="mt-1 glass-input h-9 rounded-xl text-xs px-2 w-full">
                          <option value="">Choose a product</option>
                          {r.candidates.map((c) => <option key={c.id} value={c.id}>{c.name}{c.sku ? ` (${c.sku})` : ""}</option>)}
                          <option value="__new__">+ Create new: {r.name || r.code}</option>
                        </TeklySelect>
                      ) : (
                        <div className="text-xs text-ink-tertiary">{r.part_id ? (r.sku ? `SKU ${r.sku}` : "") : `New product${r.code ? ` · SKU ${r.code}` : ""}${r.mpn ? ` · MPN ${r.mpn}` : ""}`}</div>
                      )}
                      {rowLoose(r) && <div className="text-xs text-amber-700">Not tracked in stock. Go back and remove this row, or turn on Track inventory on the product.</div>}
                    </div>
                    {isNew ? (
                      <TeklySelect value={r.ptype} onChange={(e) => setReviewRow(i, { ptype: e.target.value as PType })} aria-label="Product type" className="glass-input h-9 rounded-xl text-xs px-2">
                        <option value="standard">Standard</option><option value="serialized">Serial-tracked</option><option value="expiry">Expiry-tracked</option>
                      </TeklySelect>
                    ) : (ser || exp) && <span className="text-xs font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-ink-secondary">{ser ? "Serial-tracked" : "Expiry-tracked"}</span>}
                    <span className="text-xs text-ink-tertiary">×{r.qty}</span>
                    {(() => {
                      if (unchosen) return <span className="text-xs text-ink-tertiary w-24 text-right" title="Choose a product first.">—</span>;
                      const src = costSource(r), booked = bookedCost(r);
                      if (src === "needed") return <span className="text-xs font-semibold text-rose-700 w-24 text-right" title="A new product with no earlier cost. Enter one, or 0 for free stock.">Enter a cost</span>;
                      if (src === "last_cost") return <span className="text-xs tabular-nums w-24 text-right text-amber-700" title="No cost entered, so the product's average cost will be used.">
                        {booked != null ? <>{money(booked)}<span className="font-semibold"> · avg</span></> : "Average cost"}</span>;
                      return <span className="text-xs tabular-nums w-24 text-right text-ink-secondary">{booked != null ? money(booked) : "—"}</span>;
                    })()}
                  </div>
                  {bins.length > 0 && (
                    <div className="flex items-center gap-2 text-xs">
                      <label htmlFor={`post-bin-${i}`} className="shrink-0 text-ink-secondary">Into bin</label>
                      <div className="flex-1 max-w-[220px]"><BinSelect id={`post-bin-${i}`} aria-label={`Bin for ${r.part_name || r.name || r.code || "this row"}`} bins={bins} value={r.bin_id || ""}
                        onChange={(v) => setReviewRow(i, { bin_id: v || undefined })} auto={putBin ? `${putBin.name} (as above)` : undefined} /></div>
                    </div>
                  )}
                  {ser && (
                    <div className="ml-1 pl-2 border-l-2 border-primary/20 space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-ink-secondary">Serials / IMEIs</span>
                        {missing > 0 ? <span className="text-amber-700 font-semibold">Needs {missing} more</span>
                          : units !== Number(r.qty) ? <span className="text-rose-700 font-semibold">Quantity must be a whole number</span>
                          : <span className="text-emerald-700 font-semibold flex items-center gap-0.5"><M n="check" c="text-xs" />All units entered</span>}
                      </div>
                      <SerialEntry value={r.serials} target={units} partId={isNew ? null : r.chosen}
                        others={review.flatMap((x, j) => j !== i && rowSerialized(x) ? x.serials : [])}
                        onChange={(v) => setReviewRow(i, { serials: v })}
                        onState={(st) => setReviewRow(i, { serialState: { blocked: st.blocked, checking: st.checking } })} />
                    </div>
                  )}
                  {exp && (
                    <div className="ml-1 pl-2 border-l-2 border-primary/20 flex items-center gap-2 text-xs text-ink-secondary">
                      <span className="whitespace-nowrap">Use by (optional)</span>
                      <div className="w-44"><DateField value={r.expiry_date || ""} onChange={(v) => setReviewRow(i, { expiry_date: v })} /></div>
                    </div>
                  )}
                </div>
              ); })}
            </div>
          </>)}
    </Drawer>
  );
}

/* ── Bulk quantity adjust across selected parts (ShopMonkey-style) ─────────── */
export function BulkAdjustModal({ items, leftOut = 0, onClose, onDone }: { items: Product[]; leftOut?: number; onClose: () => void; onDone: () => void }) {
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [locId, setLocId] = useState("");
  const [mode, setMode] = useState<"set" | "delta">("set");
  // An empty box means "leave this product alone", so it is "" — NOT 0. Number("") is 0, which would
  // make a cleared "Set to" box write off the whole stock; only a typed 0 is a real zero.
  const [vals, setVals] = useState<Record<string, number | "">>({});
  const [note, setNote] = useState("");
  // On-hand AT the chosen location (not p.qty_available, which totals every location). Without this a
  // "Set to" sent an unchanged product's grand total to one location and invented stock there.
  const [onHand, setOnHand] = useState<Record<string, number>>({});
  const [loadingStock, setLoadingStock] = useState(false);   // the on-hand read is in flight…
  const [stockErr, setStockErr] = useState<string | null>(null);   // …or it failed
  const [reload, setReload] = useState(0);                   // "Try again" bumps this to refetch
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  // One Idempotency-Key per attempt: kept while the same unchanged batch is retried (a lost reply),
  // and remade whenever the person changes the location, mode or a quantity. NOT on a note edit —
  // the note is not a stock change, so renewing the key there would let a lost-reply retry double-count.
  const idem = useRef(idempotencyKey());
  // After a failure with no clear answer (lost connection, timeout, 5xx) the attempt is "unsure": the
  // server may or may not have saved it. While unsure we hold the SAME key, so re-applying the SAME
  // rows replays that one attempt (adds once) and a DIFFERENT number trips the "different request"
  // guard. A working On-hand reload clears it, since the shown number is then the truth.
  const unsure = useRef(false);
  // Guards against a late async result: a stock-at reload (or a save's success) that arrives after the
  // person switched location or closed the drawer must be ignored, so it can't drop another location's
  // figures onto the screen or clear the wrong attempt. locRef always holds the current location.
  const locRef = useRef(locId); locRef.current = locId;
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  // Only the locations this person can actually use — a location they can't reach would just read 0
  // here and refuse the save, so it is left out of the list entirely.
  useEffect(() => { api.get<any>("/staff/locations?reachable=1").then((r) => { const it = r.items || r || []; setLocations(it); if (it[0]) setLocId(it[0].id); }).catch(loadFailed("locations")); }, []);
  // Load — and refresh on every location change — the on-hand at that location for these products.
  // Clear the old location's numbers and typed quantities at once, so a slow or failed read can never
  // leave the previous location's figures (or real-looking zeros) on screen while a new one loads.
  useEffect(() => {
    if (!locId) { setOnHand({}); setLoadingStock(false); setStockErr(null); return; }
    let live = true;
    setOnHand({}); setVals({}); setLoadingStock(true); setStockErr(null);
    api.get<any>(`/inventory/stock-at?location_id=${encodeURIComponent(locId)}&part_ids=${items.map((p) => p.id).join(",")}`)
      .then((r) => { if (!live) return; setOnHand(r.levels || {}); setLoadingStock(false); idem.current = idempotencyKey(); unsure.current = false; })
      .catch(() => { if (!live) return; setStockErr("Couldn't load the on-hand for this location."); setLoadingStock(false); });
    return () => { live = false; };
  }, [locId, reload]);
  const modeClass = (on: boolean) => `hit44 flex-1 h-9 rounded-xl border px-3 text-xs font-semibold whitespace-nowrap transition-colors ${on ? "border-primary bg-primary/5 text-primary" : "border-slate-200 text-ink-secondary hover:bg-slate-50"}`;
  const ready = !!locId && !loadingStock && !stockErr;  // on-hand is loaded — safe to show and edit
  const here = (id: string) => onHand[id] ?? 0;         // on-hand at the chosen location
  // A change starts a new attempt — UNLESS the last attempt is unsure, when the key must hold so that
  // re-applying the same rows replays it (adds once) rather than counting as a fresh adjustment.
  const touch = () => { if (!unsure.current) idem.current = idempotencyKey(); };
  async function save() {
    // Send ONLY the rows the person actually changed. An empty box is left out (leave the product
    // alone); in "Set to", a value equal to the current on-hand is a no-op; a zero delta is a no-op.
    // Sending unchanged rows is what let "Set to" rewrite other locations' stock.
    const rows: { part_id: string; set_qty?: number; delta?: number; note: string | null }[] = [];
    for (const p of items) {
      const v = vals[p.id];
      if (v === undefined || v === "") continue;        // empty = leave this product alone
      // "Set to" a negative number is not a write-off of more than on-hand — it's simply invalid.
      if (mode === "set" && (v as number) < 0) { setErr("The quantity can't be below 0."); return; }
      if (mode === "set") { if (v !== here(p.id)) rows.push({ part_id: p.id, set_qty: v, note: note || null }); }
      else if (v !== 0) { rows.push({ part_id: p.id, delta: v, note: note || null }); }
    }
    if (!rows.length) { setErr("Nothing to adjust. No quantities changed."); return; }
    setBusy(true); setErr(null);
    const at = locId;   // the location this attempt is for; a later switch must ignore its late results
    // A reload that lands after the person switched location (or closed the drawer) must be dropped —
    // otherwise the old location's figures overwrite the new one's. Returns false when ignored, so the
    // unsure flag is never cleared by a stale answer.
    const reloadOnHand = () => api.get<any>(`/inventory/stock-at?location_id=${encodeURIComponent(at)}&part_ids=${items.map((p) => p.id).join(",")}`)
      .then((r) => { if (!alive.current || locRef.current !== at) return false; setOnHand(r.levels || {}); return true; })
      .catch(() => false);
    try {
      await api.postOnce("/inventory/parts/bulk-adjust", { location_id: at, rows }, idem.current);
      // Ignore a save that only comes back after a location switch or close — don't yank the drawer shut
      // on a different location; the adjustment at `at` still went through.
      if (alive.current && locRef.current === at) onDone(); else setBusy(false);
    }
    catch (e: any) {
      const m = e?.message || "";
      const st = typeof e?.status === "number" ? e.status : -1;
      if (/idempotency|different request/i.test(m)) {
        // Same key, a DIFFERENT request body (a changed number re-applied while unsure): the earlier
        // attempt may already have saved. A clear 4xx — tell them to check, and refresh. Once the reload
        // has shown the truth, stop being unsure and take a fresh key, so the next change isn't refused
        // with this same message forever; if the reload fails, stay unsure and keep the key.
        setErr("This may already have gone through. Check the stock at this location, then start again if it still needs changing.");
        setBusy(false);
        reloadOnHand().then((ok) => { if (ok) { unsure.current = false; idem.current = idempotencyKey(); } });
      } else if (st === 0 || st >= 500) {
        // No clear answer (lost connection, timeout, 5xx): the server may or may not have saved. Stay
        // UNSURE and keep the key, so re-applying the SAME rows replays the one attempt rather than
        // adding again. Reload On hand (keeping what they typed and this message); a working reload
        // shows the truth and clears unsure, so the next edit is a fresh change against the real number.
        unsure.current = true;
        setErr("The connection dropped, so this may already have been saved. Check On hand before you try again.");
        setBusy(false);
        reloadOnHand().then((ok) => { if (ok) unsure.current = false; });
      } else {
        // A clear refusal (4xx): its own message, key unchanged.
        setErr(m || "Could not adjust");
        setBusy(false);
      }
    }
  }
  return (
    <Drawer title={<>Adjust quantity of {items.length} product{items.length === 1 ? "" : "s"}</>} label="Adjust quantity" onClose={onClose}
      footer={<>
        <button onClick={save} disabled={busy || !ready} className={buttonClass("primary", "md")}>{busy ? "Adjusting…" : "Apply adjustments"}</button><button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {stockErr && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2 flex items-center justify-between gap-3"><span>{stockErr}</span><button onClick={() => setReload((n) => n + 1)} className={buttonClass("secondary", "sm")}>Try again</button></div>}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="Location" htmlFor="bulk-adjust-location"><TeklySelect id="bulk-adjust-location" value={locId} onChange={(e) => setLocId(e.target.value)} className={fieldClass()}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></Field>
            <Field label="Mode">
              <div className="flex gap-2" role="group" aria-label="Mode">
                <button type="button" aria-pressed={mode === "set"} onClick={() => { setMode("set"); setVals({}); touch(); }} className={modeClass(mode === "set")}>Set to</button>
                <button type="button" aria-pressed={mode === "delta"} onClick={() => { setMode("delta"); setVals({}); touch(); }} className={modeClass(mode === "delta")}>Add / subtract</button>
              </div>
            </Field>
          </div>
          <LeftOut n={leftOut} />
          <div className="space-y-2">
            <div className="flex items-center gap-3 text-xs font-semibold text-ink-secondary"><span className="flex-1">Product</span><span className="w-14 text-right">On hand</span><span className="w-20 sm:w-24 pr-3 text-right">{mode === "set" ? "New qty" : "± Delta"}</span></div>
            {items.map((p) => (
              <div key={p.id} className="flex items-center gap-3">
                <span className="flex-1 min-w-0"><span className="block text-sm font-semibold text-ink-primary break-words">{p.name}</span>{p.sku ? <span className="block text-xs text-ink-tertiary break-words">{p.sku}</span> : null}</span>
                <span className="w-14 text-right text-sm tabular-nums text-ink-secondary">{ready ? here(p.id) : "—"}</span>
                <input type="number" disabled={!ready} aria-label={`${mode === "set" ? "New quantity" : "Change"} for ${p.name}`}
                  value={!ready ? "" : (vals[p.id] ?? (mode === "set" ? here(p.id) : 0))}
                  onChange={(e) => { const raw = e.target.value; setVals({ ...vals, [p.id]: raw === "" ? "" : Number(raw) }); touch(); }}
                  className={fieldClass("w-20 sm:w-24 text-right tabular-nums disabled:bg-slate-50")} />
              </div>
            ))}
          </div>
          <Field label="Reason / note" htmlFor="bulk-adjust-note"><input id="bulk-adjust-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Recount, correction…" className={fieldClass()} /></Field>
    </Drawer>
  );
}

/* ── Products to order: what open jobs need, netted vs stock + on-order, grouped by supplier ── */
type ToOrderRow = { part_id: string; name: string; sku?: string; needed: number; on_hand: number; on_order: number; shortfall: number; unit_cost: number; supplier_id: string | null; supplier_name: string; jobs: string[]; stalled_days: number };
function PartsToOrderModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [rows, setRows] = useState<ToOrderRow[] | null>(null);
  const [summary, setSummary] = useState<{ parts: number; jobs_waiting: number; shortfall_units: number } | null>(null);
  const [locId, setLocId] = useState(""); const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(""); const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<any>("/inventory/to-order").then((r) => { setRows(r.items || []); setSummary(r.summary || null); }).catch(() => setRows([]));
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); if (it[0]) setLocId(it[0].id); }).catch(loadFailed("locations"));
  }, []);
  // group by supplier
  const groups: Record<string, { name: string; sid: string | null; rows: ToOrderRow[] }> = {};
  (rows || []).forEach((r) => { const k = r.supplier_id || "__none__"; (groups[k] ||= { name: r.supplier_name, sid: r.supplier_id, rows: [] }).rows.push(r); });
  async function createPO(g: { name: string; sid: string | null; rows: ToOrderRow[] }) {
    if (!g.sid) { setErr(`Products from "${g.name}" have no default supplier. Set one on each product first.`); return; }
    if (!locId) { setErr("Pick a location."); return; }
    setBusy(g.sid); setErr(null);
    try {
      await api.post("/inventory/po", { supplier_id: g.sid, location_id: locId, draft: true, on_credit: true,
        // B6 #1: only send a cost we actually know is positive. A never-priced product — or any product
        // when a role can't see prices (the cost field is redacted to undefined) — is left blank, so the
        // server books it at the product's own average on receipt instead of coercing it to 0 (free).
        lines: g.rows.map((r) => ({ part_id: r.part_id, qty_ordered: Math.ceil(r.shortfall),
          ...(typeof r.unit_cost === "number" && r.unit_cost > 0 ? { unit_cost: r.unit_cost } : {}) })) });
      onCreated();
    } catch (e: any) { setErr(e.message || "Could not create PO"); setBusy(""); }
  }
  return (
    <Drawer title="Products to order" sub="What open jobs need, minus stock on hand and already on order." label="Products to order" onClose={onClose}
      footer={<>
        <button onClick={onClose} className={buttonClass("secondary", "md")}>Close</button>
      </>}>
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {summary && (rows?.length ?? 0) > 0 && (
            <div className="flex items-center gap-4 text-xs">
              <span className="font-semibold text-ink-primary">{summary.parts} product{summary.parts === 1 ? "" : "s"} short</span>
              <span className="text-ink-tertiary">{summary.jobs_waiting} job{summary.jobs_waiting === 1 ? "" : "s"} waiting</span>
              <div className="ml-auto flex items-center gap-2"><span className="text-xs text-ink-tertiary">Order into</span>
                <TeklySelect value={locId} onChange={(e) => setLocId(e.target.value)} className="glass-input h-9 rounded-xl px-3 text-xs">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
            </div>
          )}
          {rows == null && <p className="text-xs text-ink-tertiary">Loading…</p>}
          {rows?.length === 0 && <div className="flex flex-col items-center gap-2 py-10 text-center text-ink-tertiary text-sm"><M n="check_circle" c="text-3xl text-ink-tertiary" /><span>Nothing to order. Every open job has what it needs.</span></div>}
          {Object.entries(groups).map(([k, g]) => (
            <div key={k} className="rounded-xl border border-slate-200 overflow-hidden">
              <div className="flex items-center justify-between px-3 py-2 bg-slate-50/70 border-b border-slate-100">
                <div className="text-xs font-semibold text-ink-primary flex items-center gap-1.5"><M n="local_shipping" c="text-sm text-ink-tertiary" />{g.name}<span className="text-ink-tertiary font-normal">· {g.rows.length} line{g.rows.length === 1 ? "" : "s"}</span></div>
                <button onClick={() => createPO(g)} disabled={!!busy} className="h-[28px] px-3 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-60 flex items-center gap-1"><M n="receipt_long" c="text-sm" />{busy === g.sid ? "Creating…" : "Create PO"}</button>
              </div>
              <table className="w-full text-left text-xs">
                <thead><tr className={theadRowClass}><th className="py-1.5 px-3">Product</th><th className="py-1.5 px-2 text-right">Need</th><th className="py-1.5 px-2 text-right">Have</th><th className="py-1.5 px-2 text-right">On order</th><th className="py-1.5 px-2 text-right">Order</th><th className="py-1.5 px-3">Jobs</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {g.rows.map((r) => (
                    <tr key={r.part_id}>
                      <td className="py-2 px-3"><div className="font-semibold text-ink-primary">{r.name}</div><div className="text-xs text-ink-tertiary">{r.sku || ""}{r.stalled_days > 0 ? <span className="text-amber-600 font-semibold"> · stalled {r.stalled_days}d</span> : null}</div></td>
                      <td className="py-2 px-2 text-right tabular-nums">{r.needed}</td>
                      <td className="py-2 px-2 text-right tabular-nums text-ink-tertiary">{r.on_hand}</td>
                      <td className="py-2 px-2 text-right tabular-nums text-ink-tertiary">{r.on_order || ""}</td>
                      <td className="py-2 px-2 text-right tabular-nums font-semibold text-primary">{Math.ceil(r.shortfall)}</td>
                      <td className="py-2 px-3 text-xs text-ink-tertiary">{r.jobs.slice(0, 3).join(", ")}{r.jobs.length > 3 ? ` +${r.jobs.length - 3}` : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
    </Drawer>
  );
}

