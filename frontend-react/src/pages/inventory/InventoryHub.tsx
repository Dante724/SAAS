import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Dialog from "../../components/Dialog";
import { useEffect, useState, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import EmptyState, { TableEmpty } from "../../components/EmptyState";
import ScanStockPanel from "../../components/ScanStockPanel";
import { api, downloadAuthed, idempotencyKey, openAuthedDoc } from "../../api/client";
import { missingBarcodesMessage } from "../../lib/barcodes";
import { shrinkImageFile } from "../../lib/files";
import { Product, PO, Service, Bundle, Asset, money } from "./types";
import { analyzePaste, gridToRows, mergeRemap, loadRememberedMap, saveRememberedMap, fileToGrid, mapByHeader, splitSerials, postingCost, bookedCost, costSource, initialChoice, needsChoice, isNewChoice, FIELD_LABELS, FIELD_ORDER } from "./pasteMap";
import type { PasteField, PostRow } from "./pasteMap";
import InventoryDrawer, { DrawerKind } from "./InventoryDrawer";
import PODrawer from "./PODrawer";
import NewPODrawer from "./NewPODrawer";
import PurchasingCockpit from "./PurchasingCockpit";
import MergeProductsDialog from "./MergeProductsDialog";
import { isDraftPO, poMergeBlock } from "./poMerge";
import BinsPanel from "./BinsPanel";
import BinScanField, { ScannedBin } from "../../components/BinScanField";
import StocktakeDrawer from "./StocktakeDrawer";
import LeftOut from "./LeftOut";
import SupplierReturnModal from "./SupplierReturnModal";
import ConversionModal from "./ConversionModal";
import PostingDrawer from "./PostingDrawer";
import TransferDrawer from "./TransferDrawer";
import DocDrawer from "./DocDrawer";
import StockDocForm from "./StockDocForm";
import StockLevel from "./StockLevel";
import History, { HISTORY, type HistoryTab } from "./history";
import { OrderStrip, StockStrip, useSummary, type PoView } from "./strip";
import StockBarDrawer from "./StockBarDrawer";
import { saveMine, shownIn, type FigureId, type Side } from "./bar";
import { productsById } from "./products";
import { Lines, MAYBE_SAVED, NumberLink, OpenList, Said, SheetDrawer, homePlace, saveError, warehouseName } from "./ui";
import { LABEL, Segments } from "../orders/jobSheet";
import { TEXT_BTN } from "../timesheets/parts";
import Tabs from "../../components/Tabs";
import FloatingMenu from "../../components/FloatingMenu";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { Badge, type BadgeTone } from "../../components/Card";
import { BODY, HEAD, LoadFailed, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { useMedia } from "../../hooks/useMedia";
import AssetDrawer from "../orders/AssetDrawer";
import { useTerminology, assetNoun } from "../../lib/useTerminology";
import { assetStatusTone } from "./statusTone";
import { cachedPref, loadPref, savePref } from "../../lib/userPref";
import Pager from "../../components/Pager";
import SerialEntry from "../../components/SerialEntry";
import DateField from "../../components/DateField";
import AssetStateTabs, { AssetCounts, useAssetState } from "../../components/AssetStateTabs";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { useMe, hasFeature } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import { alertDialog, confirmDialog, promptDialog } from "../../lib/dialog";
import { type BlockedItem, keptMessage, splitBlocked, writeOffPrompt } from "./archiveBlocked";
import { printHtmlInFrame } from "../../lib/safeHtml";
import { MoreMenu } from "../invoices/billing";
import { humanize } from "../../lib/humanize";
import { unitMarginPct } from "../../lib/margin";
import { fmtDay } from "../../lib/serverTime";
import { RowMenu } from "../../components/RowMenu";
import { loadFailed } from "../../lib/notice";
import { clickableRow } from "../../lib/clickable";
import { useClientSort } from "../../components/Table";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import SelectionBar, { SelectionBarOverlay, pickingRowClass } from "../../components/SelectionBar";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { BinSelect } from "../../components/BinPicker";
import StockBinsPeek from "../../components/StockBinsPeek";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import type { Bin } from "../../lib/stockBins";
import LockNote from "../../components/LockNote";
import { type ReorderRow, blockedReason, draftCount, orderable, jobsReason, lowReason, makeDraftLabel, onOrderNote, rowSupplier } from "./reorderList";

type Tab = "stock" | "devices" | "services" | "bundles" | "purchase-orders"
  | "postings" | "reservations" | "conversions" | "transfers" | "stock-takes" | "write-offs" | "returns" | "bins";

const TABS: { id: Tab; label: string }[] = [
  { id: "stock", label: "Stock" }, { id: "devices", label: "Devices" }, { id: "purchase-orders", label: "Purchase orders" },
  { id: "transfers", label: "Transfers" }, { id: "stock-takes", label: "Stock takes" }, { id: "write-offs", label: "Write-offs" },
  { id: "returns", label: "Return to supplier" }, { id: "postings", label: "Stock postings" }, { id: "reservations", label: "Reservations" },
  { id: "conversions", label: "Conversions" }, { id: "bins", label: "Bins" },
];
// Three daily tabs; the records are behind More.
const PRIMARY: Tab[] = ["stock", "devices", "purchase-orders"];

const PO_LIST = { tab: "purchase-orders", word: "purchase orders" };

const menuItem = "flex min-h-[34px] w-full items-center gap-2.5 rounded-md px-2.5 py-1 text-left text-sm font-medium text-ink-primary outline-none hover:bg-slate-50 focus:bg-slate-50 max-sm:min-h-[44px]";
const toolBtn = controlClass("plain", false, "max-sm:h-11");
// One width for every tab's main button, so the one beside it never shifts when the tab changes.
const MAIN = "min-w-[10.5rem] max-sm:h-11 max-sm:min-w-0";
/** On a phone only the icon shows, so the buttons keep to one row. */
// Between a phone and a wide desktop, what narrows the list has a row of its own on Stock and on Purchase
// orders, whatever buttons the role has: the numbers under it stay where they are when the tab changes.
const SECOND_ROW = "sm:max-xl:flex sm:max-xl:w-full sm:max-xl:justify-end";
const ICON_ON_PHONE = `${toolBtn} max-sm:w-11 max-sm:!px-0`;
const PO_TONE: Record<string, BadgeTone> = { received: "success", partial: "warning", ordered: "info" };
const PO_WORD: Record<string, string> = { draft: "Draft", ordered: "Ordered", partial: "Part received", received: "Received", cancelled: "Canceled", canceled: "Canceled", grouped: "Merged" };
const sentence = (s?: string | null) => { const h = humanize(s).toLowerCase(); return h ? h[0].toUpperCase() + h.slice(1) : ""; };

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

// A failed load must not look like an empty shop: "No stock yet" after a server error sent
// people to re-enter stock they already had (launch review B9).
export function StockLoadError({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center text-center gap-3 max-w-sm mx-auto">
      <M n="cloud_off" c="text-2xl text-ink-tertiary" />
      <div><div className="font-semibold text-ink-primary text-sm">Couldn't load your stock</div><div className="text-ink-tertiary mt-0.5">Your products are safe. Check your connection and try again.</div></div>
      <ControlButton onClick={onRetry} className="mt-1">Try again</ControlButton>
    </div>
  );
}


const Plus = ({ name, word, run }: { name: string; word: string; run: () => void }) => <ControlButton variant="main" className={MAIN} aria-label={name} onClick={run} icon={<M n="add" c="text-base" />}>{word}</ControlButton>;

export default function InventoryHub() {
  const term = useTerminology();
  const keepsAssets = useAssets();
  const { can, me } = useMe();
  const [sp, setSp] = useSearchParams();
  const [tab, setTab] = useState<Tab>(() => TABS.find((t) => t.id === sp.get("tab"))?.id || "stock");   // a link opens its tab at once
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
  const [poOpen, setPoOpen] = useState<string | null>(null);
  const [newPo, setNewPo] = useState(false);
  const [drawer, setDrawer] = useState<{ kind: DrawerKind; id?: string | null; initial?: any } | null>(null);
  const [assetOpen, setAssetOpen] = useState<string | null>(null);
  const [scanStock, setScanStock] = useState(false);
  const [assetCreate, setAssetCreate] = useState(false);
  const [changed, setChanged] = useState(0);          // goes up after every save: the strip and the record lists load again
  const [doc, setDoc] = useState<{ kind: "write-off" | "return"; id: string } | null>(null);
  const [psel, setPsel] = useState<Set<string>>(new Set());
  const [asel, setAsel] = useState<Set<string>>(new Set());   // asset selection
  const PAGE_SIZE = 50;                 // numbered pagination — 50 rows/page (Stock + Devices)
  const [poQ, setPoQ] = useState("");   // purchase orders search
  const dpo = useDebounced(poQ.trim());
  const [poView, setPoView] = useState<PoView | "">("");   // the strip's filter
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
  const [merging, setMerging] = useState<Product[] | null>(null);   // P2-06: merge the selected products
  const [mergedMsg, setMergedMsg] = useState<string | null>(null);
  const [posel, setPosel] = useState<Set<string>>(new Set());    // P2-06: draft POs picked to merge
  const [poBusy, setPoBusy] = useState(false);
  const [action, setAction] = useState<null | { kind: "transfer" | "write-off" | "return"; /** the ticked products */ items: Product[] }>(null);
  const [stk, setStk] = useState<null | { id?: string }>(null);
  const [transferOpen, setTransferOpen] = useState<string | null>(null);   // a transfer's detail: Send / Receive
  const [conv, setConv] = useState(false);
  const [menu, setMenu] = useState<"" | "stock" | "filter" | "views">("");
  const closeMenu = () => setMenu("");
  const [navMore, setNavMore] = useState(false);   // Phase 2: overflow menu for secondary tabs
  const [pq, setPq] = useState("");
  const [ownAvail, setOwnAvail] = useState<"all" | "in" | "low" | "out">("in");
  // ?avail=low comes with a link from Home ("Reorder"). It wins while it is in the address and
  // leaves the person's own Availability choice as it was, so clearing it brings that back.
  const [linkSp, setLinkSp] = useSearchParams();
  const linkLow = linkSp.get("avail") === "low";
  const linkWorth = linkSp.get("avail") === "worth" && can("can_view_purchase_price");   // the strip's "Stock worth"
  const linkSide = (["idle", "held"] as const).find((v) => v === linkSp.get("avail"));     // figures only Customize puts there
  const sideView: Side | null = linkLow ? "low" : linkWorth ? "worth" : linkSide || null;
  const clearLink = () => setLinkSp((p) => { p.delete("avail"); return p; }, { replace: true });
  useEffect(() => { if (sideView) setTab("stock"); }, [sideView]);   // eslint-disable-line react-hooks/exhaustive-deps
  const avail = linkLow ? "low" : sideView ? "in" : ownAvail;
  const showSide = (v: Side) => setLinkSp((p) => { p.set("avail", v); return p; }, { replace: true });
  // "Low stock" is the server's list (what Home and the strip count); choosing anything else ends the link's filter.
  const setAvail = (v: "all" | "in" | "low" | "out") => { if (v === "low") { showSide("low"); return; } setOwnAvail(v); if (sideView) clearLink(); };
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
  const [adjusting, setAdjusting] = useState<{ items: Product[]; leftOut: number } | null>(null);
  const [toOrderOpen, setToOrderOpen] = useState(false);
  // Inventory settings gate which tabs/columns show — the legacy enable_bins / enable_reservations reveal.
  const [cfg, setCfg] = useState<{ enable_bins?: boolean; enable_reservations?: boolean }>({});
  useEffect(() => { api.get<any>("/staff/inventory-settings").then(setCfg).catch(() => setCfg({})); }, []);
  // The server shows purchase orders to whoever makes, receives or approves them.
  const canPOs = hasFeature(me, "purchase_orders") && (can("can_manage_inventory") || can("can_create_purchase_orders") || can("can_approve_purchase_orders"));
  const visibleTabs = TABS.filter((t) =>
    (t.id !== "devices" || (can("can_view_asset_info") && keepsAssets)) &&
    (t.id !== "conversions" || keepsAssets) &&
    (t.id !== "reservations" || cfg.enable_reservations) &&
    (t.id !== "bins" || cfg.enable_bins) &&
    // Pro plan: purchase orders, and stock transfers between locations
    (t.id !== "purchase-orders" || canPOs) &&
    (t.id !== "transfers" || hasFeature(me, "multi_location")));
  const moreTabs = visibleTabs.filter((t) => !PRIMARY.includes(t.id));
  const inMore = moreTabs.find((t) => t.id === tab);
  // A link to a tab this person doesn't have shows the stock (bins and reservations wait for the settings above).
  const noTab = !!me && tab !== "bins" && tab !== "reservations" && !visibleTabs.some((t) => t.id === tab);
  useEffect(() => { if (noTab) setTab("stock"); }, [noTab]);

  function loadServices() { api.get<{ items: Service[] }>("/catalog/services").then((r) => setServices(r.items || [])).catch(() => setServices([])); }
  const [allBins, setAllBins] = useState<Bin[]>([]);
  useEffect(() => {
    if (cfg.enable_bins) api.get<{ items: Bin[] }>("/bins").then((r) => setAllBins(r.items || [])).catch(loadFailed("bins"));
  }, [cfg.enable_bins]);
  // With a location picked, only its bins; otherwise each bin names its location.
  const whLoc = warehouses.find((w) => w.id === wh)?.location_id;
  const binOptions = allBins.filter((b) => !wh || (b.warehouse_id ? b.warehouse_id === wh : b.location_id === whLoc));
  // Every location's own warehouse is called "Main stock", so the location says which one it is.
  const [places, setPlaces] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => { api.get<any>("/staff/locations").then((r) => setPlaces(r.items || [])).catch(loadFailed("locations")); }, []);
  const placeOf = (locId?: string) => places.find((l) => l.id === locId)?.name;
  const pickWh = (id: string) => { setWh(id); setBin((b) => (b === "none" ? b : "")); };
  // One page of stock, and only while its tab is open. The server searches ("scrip12" finds SCR-IP12), filters
  // and sorts the whole list. The low-stock link shows the server's own list of what Home counts as low.
  const dpq = useDebounced(pq.trim());
  const nameSort = useClientSort<Product>({ field: "name", dir: "asc" }), worthSort = useClientSort<Product>({ field: "stock_value", dir: "desc" }), heldSort = useClientSort<Product>({ field: "qty_reserved", dir: "desc" });
  const byWorth = linkWorth || (linkSide === "idle" && can("can_view_purchase_price"));
  const pSort = byWorth ? worthSort : linkSide === "held" ? heldSort : nameSort;   // "Stock worth" opens with the most money first
  const pFilter = { search: dpq, category_id: cat, warehouse_id: wh, bin_id: cfg.enable_bins ? bin : "",
    low_stock: linkLow ? "true" : "", in_stock: linkWorth ? "true" : "", side: linkSide || "", avail: sideView || avail === "all" ? "" : avail };
  const pl = useServerPage<Product, { matches?: number }>("/catalog/products",
    { ...pFilter, sort: pSort.sort.field || "name", dir: pSort.sort.dir || "asc" }, { pageSize: PAGE_SIZE, enabled: tab === "stock" });
  // deep-open from a scan (?open=<part id>, or ?tab=bins&open=<bin id>), also when already on this page; then clear the params
  const openParam = sp.get("open"), tabParam = sp.get("tab");
  const [scannedBin, setScannedBin] = useState<string | null>(null);
  useEffect(() => {
    if (!openParam && !tabParam) return;
    if (tabParam === "bins") { setTab("bins"); setScannedBin(openParam); }
    else if (tabParam && !openParam) { if (TABS.some((t) => t.id === tabParam)) setTab(tabParam as Tab); }   // e.g. a form's "Open transfers"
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
    setMenu("");
    if (tab === "services" && !services) loadServices();
    if (tab === "bundles" && !bundles) api.get<{ items: Bundle[] }>("/bundles").then((r) => setBundles(r.items || [])).catch(() => setBundles([]));
  }, [tab]);

  const poList = useServerPage<PO>("/inventory/po", { show: poView || undefined, search: dpo || undefined }, { pageSize: PAGE_SIZE, enabled: tab === "purchase-orders" && canPOs });
  const { sum, failed: sumFailed, bar: savedBar, reload: reloadBar } = useSummary(changed, tab === "stock" || tab === "purchase-orders", me?.id);
  const [barOpen, setBarOpen] = useState(false);
  const mayShow = (id: FigureId) => (id === "open" || id === "late" ? canPOs : id === "worth" ? can("can_view_purchase_price") : id === "held" ? cfg.enable_reservations !== false : true);
  const figures = shownIn(savedBar, mayShow);
  const [covering, setCovering] = useState<boolean | null>(null);       // the eye, pressed on this page
  const covered = covering ?? !!savedBar?.covered;
  const cover = async (v: boolean) => {
    setCovering(v);
    try { await saveMine({ covered: v }); }
    catch (e: any) { await alertDialog(`${v ? "The amount is covered" : "The amount shows"} for now, but that didn't save. ${e?.message || "Check your connection and try again."}`); }
  };
  // A figure taken out of the bar can't be clicked again to end its filter, so the filter ends with it
  // (Running out is also a link from Home and a choice under Availability, where it can be ended).
  useEffect(() => { if (sideView && sideView !== "low" && savedBar && !figures.includes(sideView)) clearLink(); }, [savedBar, sideView]);   // eslint-disable-line react-hooks/exhaustive-deps
  /** Stock moved or a document was saved: the products, the strip and the open list all load again. */
  const moved = () => { pl.reload(); setChanged((n) => n + 1); poList.reload(); };
  const catName = Object.fromEntries(cats.map((c) => [c.id, c.name]));

  // ── Products bulk-select ──────────────────────────────────────────
  // "Select all" means every row matching the current filters, on other pages too: the server names them.
  const pKey = JSON.stringify(pFilter);
  const [allOf, setAllOf] = useState("");       // the filters "Select all" was pressed for
  function pToggle(id: string) { const n = new Set(psel); n.has(id) ? n.delete(id) : n.add(id); setPsel(n); setAllOf(""); }
  const pRows = pl.rows || [], onPage = pRows.every((p) => psel.has(p.id));
  const pAllSel = pRows.length > 0 && onPage && (pl.total <= pRows.length || allOf === pKey);
  async function pSelectAll() {
    if (pl.total <= pRows.length) { setPsel(new Set(pRows.map((p) => p.id))); return; }
    try {
      const r = await api.get<{ ids: string[] }>(`/catalog/products?ids_only=true&${new URLSearchParams(Object.entries(pFilter).filter(([, v]) => v))}`);
      setPsel(new Set(r.ids || [])); setAllOf(pKey);
    } catch (e: any) { await alertDialog(e.message || "Couldn't select the whole list. Try again."); }
  }
  function pToggleAll() { if (pAllSel) pClear(); else pSelectAll(); }
  /** The ticked products themselves: those seen on a page, the others from the server. */
  async function withTicked(run: (items: Product[]) => void) {
    try {
      const missing = [...psel].filter((id) => !pl.seen.has(id));
      if (missing.length) (await productsById(missing)).forEach((p) => pl.seen.set(p.id, p));
      run([...psel].map((id) => pl.seen.get(id)).filter((p): p is Product => !!p));
    } catch (e: any) { await alertDialog(e.message || "Couldn't load the selected products. Try again."); }
  }
  const tracked = (items: Product[]) => items.filter((p) => p.track_inventory !== false);     // stock moves only for these
  const openAction = (kind: "transfer" | "write-off" | "return") => withTicked((items) => setAction({ kind, items }));
  const openAdjust = () => withTicked((items) => setAdjusting({ items: tracked(items), leftOut: items.length - tracked(items).length }));
  const openMerge = () => withTicked(setMerging);
  const poChosen = [...posel].map((id) => poList.seen.get(id)).filter((po): po is PO => !!po), poWhy = poMergeBlock(poChosen);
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
      moved();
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
      moved();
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
      pl.reload();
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
  const poCols = 6 + (canCreatePOs ? 1 : 0) + (canCost ? 1 : 0);
  const nFilters = [cat, warehouses.length > 1 && wh, cfg.enable_bins && bin].filter(Boolean).length;
  // A figure in the strip opens exactly the list it counts, so the search and filters are cleared first.
  const openSide = (v: Side) => {
    if (sideView === v) { clearLink(); return; }
    setPq(""); setCat(""); setWh(""); setBin(""); showSide(v);
  };
  // The one main button of each record list. Undefined = this role can't add one, so there is no button.
  const HISTORY_ADD: Partial<Record<Tab, { word: string; name: string; run: () => void }>> = canManageInventory ? {
    transfers: { word: "Transfer", name: "New transfer", run: () => openAction("transfer") },
    "stock-takes": { word: "Stock take", name: "New stock take", run: () => setStk({}) },
    "write-offs": { word: "Write-off", name: "New write-off", run: () => openAction("write-off") },
    returns: { word: "Return to supplier", name: "New return to supplier", run: () => openAction("return") },
    postings: { word: "Stock posting", name: "New stock posting", run: () => setPostingOpen(true) },
  } : {};
  if (can("can_convert_asset_to_product")) HISTORY_ADD.conversions = { word: "Conversion", name: "New conversion", run: () => setConv(true) };
  const act = (icon: string, label: string, run: () => void) => <button type="button" onClick={() => { closeMenu(); run(); }} className={menuItem}><M n={icon} c="text-base text-ink-tertiary" />{label}</button>;

  const AVAIL_LABEL = { all: "All", in: "In stock", low: "Low stock", out: "Out of stock" } as const;
  const matches = pl.extra?.matches ?? pl.total;
  // A searched part that exists but is hidden by the availability filter (e.g. an MPN with no stock
  // yet) used to look like "no such part"; the empty state offers to show those matches instead.
  const hiddenByAvail = dpq && avail !== "all" && !sideView ? matches - pl.total : 0;
  const narrowed = !!(dpq || cat || wh || bin);
  // the last row of the last page went: show the page before it
  useEffect(() => { if (pl.rows && !pl.rows.length && pl.total > 0 && pl.page > 1) pl.setPage(Math.ceil(pl.total / PAGE_SIZE)); }, [pl.rows, pl.total, pl.page]); // eslint-disable-line react-hooks/exhaustive-deps
  const phone = useMedia("(max-width: 639.98px)");
  const pageAssets = assets || [];
  const stockColDefs: ColumnDef<Product>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={pAllSel} onChange={pToggleAll} />, width: 48, resizable: false, draggable: false,
      render: (p) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={psel.has(p.id)} onChange={() => pToggle(p.id)} /></span> },
    { key: "name", label: "Product", sortField: "name", width: phone ? 190 : 220, render: (p) => {
      const codes = [p.sku || p.code, p.mpn ? `MPN ${p.mpn}` : "", p.barcode].filter(Boolean).join(" · ");
      return (
        <div className="flex items-center gap-3">
          {p.image_data && <img src={p.image_data} alt="" className="h-8 w-8 shrink-0 rounded-md object-cover shadow-control" />}
          <div className="min-w-0"><span className="block truncate font-medium text-ink-primary">{p.name}</span><span className="text-xs text-ink-tertiary block truncate">{codes && <span className="font-mono">{codes}</span>}{codes && p.brand ? " · " : ""}{p.brand}</span></div>
        </div>
      );
    } },
    { key: "category", label: "Category", sortField: "category", width: 116, render: (p) => p.category_id ? <span className="block truncate">{catName[p.category_id] || ""}</span> : <span className="text-ink-tertiary">Uncategorized</span> },
    { key: "unit", label: "Unit", width: 64, render: (p) => <span className="text-ink-tertiary">{p.uom || "pcs"}</span> },
    ...(canCost ? [{ key: "cost", label: "Cost", sortField: "cost_price", num: true, width: 100, render: (p) => money(p.unit_cost ?? (p.avg_cost || p.cost_price)) } as ColumnDef<Product>] : []),
    ...(canPrice ? [{ key: "sell", label: "Sell price", sortField: "sell_price", num: true, width: 104, render: (p) => <span className="font-medium text-ink-primary">{money(p.sell_price)}</span> } as ColumnDef<Product>] : []),
    ...(canPrice && canCost ? [{ key: "margin", label: "Margin", sortField: "margin", num: true, width: 84, render: (p) => { const m = marginOf(p); return <span data-testid="margin" className={m == null ? "text-ink-tertiary" : m < 0 ? "text-rose-600 font-semibold" : "text-ink-secondary"}>{m != null ? `${m < 0 ? "−" : ""}${Math.abs(m)}%` : ""}</span>; } } as ColumnDef<Product>] : []),
    { key: "stock", label: "In stock", sortField: "qty_available", num: true, width: 130, render: (p) => {
      if (p.track_inventory === false) return <span className="text-ink-tertiary">Not tracked</span>;
      const shown = <StockLevel p={p} />;
      return cfg.enable_bins && p.bins?.some((b) => b.bin_id) ? <StockBinsPeek name={p.name} bins={p.bins} locName={placeOf} locationId={whLoc}>{shown}</StockBinsPeek> : shown;
    } },
    ...(byWorth ? [{ key: "worth", label: "Worth", sortField: "stock_value", num: true, width: 110, render: (p: Product) => <span className="font-medium text-ink-primary">{covered ? "••••" : money(p.stock_value)}</span> }] : []),
    ...(cfg.enable_reservations ? [{ key: "reserved", label: "Reserved", sortField: "qty_reserved", num: true, width: 96, render: (p: Product) => p.qty_reserved ? <span className="font-medium text-amber-800">{p.qty_reserved}</span> : <span className="text-ink-tertiary">—</span> }] : []),
    { key: "actions", label: <span className="sr-only">Actions</span>, width: 56, resizable: false, draggable: false, render: (p) => <span onClick={(e) => e.stopPropagation()}><RowMenu label={`More actions for ${p.name}`} items={[
      { label: "Open", icon: "edit", onClick: () => setDrawer({ kind: "product", id: p.id }) },
      ...(canManageInventory && p.track_inventory !== false ? [{ label: "Adjust quantity", icon: "tune", onClick: () => { setPsel(new Set([p.id])); setAdjusting({ items: [p], leftOut: 0 }); } }] : []),
      { label: "Print label", icon: "print", onClick: () => { setPsel(new Set([p.id])); openLabelDlg("product"); } },
    ]} /></span> },
  ];
  // A phone shows the name and how many: the rest is one tap away, and nothing scrolls sideways.
  const pColPrefs = useColumnPrefs("inventory-stock", phone ? stockColDefs.filter((c) => c.key === "name" || c.key === (byWorth ? "worth" : linkSide === "held" && cfg.enable_reservations ? "reserved" : "stock")) : stockColDefs);

  const assetColDefs: ColumnDef<Asset>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={!!assets?.length && assets.every((a) => asel.has(a.id))} onChange={(e) => setAsel((s) => { const n = new Set(s); (assets || []).forEach((a) => (e.target.checked ? n.add(a.id) : n.delete(a.id))); return n; })} />, width: 48, resizable: false, draggable: false,
      render: (a) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={asel.has(a.id)} onChange={() => aToggle(a.id)} /></span> },
    { key: "device", label: "Device / Model", sortField: "model", width: 240, render: (a) => <><div className="font-medium text-ink-primary">{[a.brand, a.model].filter(Boolean).join(" ") || a.asset_type || assetNoun(a, term)}</div><span className="text-xs text-ink-tertiary font-normal block">{a.asset_type && a.asset_type !== "Device" ? a.asset_type : assetNoun(a, term)}</span></> },
    { key: "serial", label: "Serial / VIN / IMEI", sortField: "imei", width: 180, render: (a) => <span className="font-mono text-xs text-ink-secondary">{a.imei || a.serial || a.vin || a.hin || ""}</span> },
    { key: "owner", label: "Ownership", width: 120, render: (a) => a.owner_type === "company" ? "Company" : "Customer" },
    { key: "status", label: "Status", width: 130, render: (a) => { const tone = assetStatusTone(a.asset_status); return <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border ${tone.cls}`}><span className={`w-1.5 h-1.5 rounded-full ${tone.dot}`} />{sentence(tone.label)}</span>; } },
  ];
  const aSort = useClientSort<Asset>({ field: "model", dir: "asc" });
  const aColPrefs = useColumnPrefs("inventory-assets", phone ? assetColDefs.filter((c) => c.key === "device" || c.key === "status") : assetColDefs);

  return (
    <Shell title="Inventory">
      {/* The daily tabs, then every other record behind More. */}
      <div className="flex flex-shrink-0 gap-6 border-b border-hairline px-6 pt-3 max-sm:px-4">
        <Tabs label="Inventory sections" className="!border-b-0" value={tab} onChange={setTab}
          tabs={visibleTabs.filter((t) => PRIMARY.includes(t.id)).map((t) => ({ id: t.id, label: t.id === "devices" ? term.assets : t.label }))} />
        {moreTabs.length > 0 && (
          <div className="relative">
            <button type="button" data-inv-menu="more" onClick={() => setNavMore((o) => !o)} aria-haspopup="menu" aria-expanded={navMore}
              className={`hit44 -mb-px inline-flex items-center gap-1 whitespace-nowrap border-b-2 py-3 text-sm font-semibold transition-colors ${inMore ? "border-primary text-primary" : "border-transparent text-ink-secondary hover:text-ink-primary"}`}>
              {inMore ? inMore.label : "More"}<M n="expand_more" c="text-base" />
            </button>
            {navMore && (
              <FloatingMenu anchorSel='[data-inv-menu="more"]' onClose={() => setNavMore(false)} width={340} label="More inventory records">
                {moreTabs.map((t) => (
                  <button key={t.id} type="button" role="menuitem" aria-current={tab === t.id || undefined} onClick={() => { setTab(t.id); setNavMore(false); }}
                    className={`block w-full rounded-md px-2.5 py-2 text-left outline-none ${tab === t.id ? "bg-blue-50" : "hover:bg-slate-50 focus:bg-slate-50"}`}>
                    <span className={`block text-sm font-medium ${tab === t.id ? "text-primary" : "text-ink-primary"}`}>{t.label}</span>
                    <span className="block text-xs text-ink-tertiary">{t.id === "bins" ? "Shelves and drawers, and what is in each." : HISTORY[t.id as HistoryTab].sub}</span>
                  </button>
                ))}
              </FloatingMenu>
            )}
          </div>
        )}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5 max-sm:px-4">
        {/* STOCK */}
        {tab === "stock" && (<>
          <Toolbar label="Stock">
            {can("can_create_products") && <Plus name="New product" word="Product" run={() => setDrawer({ kind: "product" })} />}
            {canManageInventory && <button type="button" onClick={() => setScanStock(true)} title="Scan to stock" className={ICON_ON_PHONE}><M n="qr_code_scanner" c="text-base text-ink-tertiary" /><span className="max-sm:sr-only">Scan to stock</span></button>}
            {canManageInventory && <button type="button" data-inv-menu="stock" aria-expanded={menu === "stock"} onClick={() => setMenu((m) => (m === "stock" ? "" : "stock"))} className={toolBtn}>Actions<M n="expand_more" c="text-base text-ink-tertiary" /></button>}
            {/* On a phone the box dissolves: saved views join the buttons, the list's own filters and the search share the next row. */}
            <div className={`ml-auto flex items-center gap-2.5 max-sm:contents ${SECOND_ROW}`}>
              <div className="w-36 max-sm:order-1 max-sm:w-[124px]"><TeklySelect aria-label="Availability" value={avail} onChange={(e) => setAvail(e.target.value as any)} className="glass-input w-full">
                {(["in", "low", "out", "all"] as const).map((k) => <option key={k} value={k}>{AVAIL_LABEL[k]}</option>)}
              </TeklySelect></div>
              <button type="button" data-inv-menu="filter" aria-expanded={menu === "filter"} aria-label="Filter" onClick={() => setMenu((m) => (m === "filter" ? "" : "filter"))} className={`${ICON_ON_PHONE} max-sm:order-1 ${nFilters ? "!bg-blue-50 !text-primary" : ""}`}>
                <span className="grid h-[18px] w-[18px] place-items-center">{nFilters ? <span className="grid h-full w-full place-items-center rounded bg-primary text-xs leading-none text-white tabular-nums">{nFilters}</span> : <M n="filter_list" c="text-base text-ink-tertiary" />}</span><span className="max-sm:hidden">Filter</span>
              </button>
              <button type="button" data-inv-menu="views" aria-expanded={menu === "views"} aria-label="Saved views" title="Saved views" onClick={() => setMenu((m) => (m === "views" ? "" : "views"))} className={ICON_ON_PHONE}><M n="bookmark" c="text-base text-ink-tertiary" /></button>
              <div className="max-sm:order-1 max-sm:min-w-0 max-sm:flex-1"><SearchBox value={pq} onChange={setPq} label="Search name, SKU, barcode" placeholder="Search name, SKU, barcode…" /></div>
            </div>
          </Toolbar>
          {menu === "stock" && (
            <FloatingMenu anchorSel='[data-inv-menu="stock"]' onClose={closeMenu} width={240}>
              {act("assignment_late", "Products to order for jobs", () => setToOrderOpen(true))}
              {act("sync_alt", "Reorder list", () => setReorderOpen(true))}
              {act("add", "Stock posting", () => setPostingOpen(true))}
              <div className="my-1 border-t border-hairline" />
              {act("checklist", "Select all in this list", pSelectAll)}
              {act("barcode", "Add missing barcodes", () => pAddBarcodes(false))}
              {act("delete_sweep", "Write off damaged stock", () => openAction("write-off"))}
            </FloatingMenu>
          )}
          {menu === "filter" && (
            <FloatingMenu anchorSel='[data-inv-menu="filter"]' align="end" onClose={closeMenu} width={264}>
              <div className="form-sheet space-y-3.5 p-2">
                <div className="flex items-center justify-between"><span className="text-sm font-medium text-ink-primary">Filter stock</span>{nFilters ? <button type="button" onClick={() => { setCat(""); setWh(""); setBin(""); }} className={TEXT_BTN}>Clear</button> : null}</div>
                <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Category</span>
                  <TeklySelect aria-label="Category" value={cat} onChange={(e) => setCat(e.target.value)} className="glass-input w-full">
                    <option value="">All categories</option>
                    {cats.map((c) => <option key={c.id} value={c.id}>{`${"  ".repeat(c.depth)}${c.name}`}</option>)}
                  </TeklySelect></label>
                {warehouses.length > 1 && <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Location</span>
                  <TeklySelect aria-label="Location" value={wh} onChange={(e) => pickWh(e.target.value)} className="glass-input w-full">
                    <option value="">All locations</option>
                    {warehouses.map((w) => <option key={w.id} value={w.id}>{warehouseName(w, warehouses, placeOf)}</option>)}
                  </TeklySelect></label>}
                {cfg.enable_bins && allBins.length > 0 && <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Bin</span>
                  <TeklySelect aria-label="Bin" value={bin} onChange={(e) => setBin(e.target.value)} className="glass-input w-full">
                    <option value="">All bins</option>
                    <option value="none">Not in a bin</option>
                    {binOptions.map((b) => <option key={b.id} value={b.id}>{!wh && places.length > 1 && placeOf(b.location_id) ? `${b.name}, ${placeOf(b.location_id)}` : b.name}</option>)}
                  </TeklySelect></label>}
              </div>
            </FloatingMenu>
          )}
          {menu === "views" && (
            <FloatingMenu anchorSel='[data-inv-menu="views"]' align="end" onClose={closeMenu} width={240}>
              <button type="button" onClick={() => { closeMenu(); saveCurrentView(); }} className={`${menuItem} !text-primary`}><M n="add" c="text-base" />Save view</button>
              <div className="my-1 border-t border-hairline" />
              <button type="button" onClick={() => { closeMenu(); setAvail("all"); setCat(""); setWh(""); setBin(""); }} className={menuItem}><M n={avail === "all" && !nFilters ? "check" : "inventory_2"} c="text-base text-ink-tertiary" />All stock</button>
              {savedViews.map((v) => (
                <div key={v.name} className="flex items-center rounded-md hover:bg-slate-50">
                  <button type="button" onClick={() => { closeMenu(); applyView(v); }} className={`${menuItem} min-w-0 flex-1`}><M n={viewActive(v) ? "check" : "bookmark_added"} c="text-base text-ink-tertiary" /><span className="truncate">{v.name}</span></button>
                  <button type="button" aria-label={`Delete view ${v.name}`} title="Delete view" onClick={() => deleteView(v.name)} className="hit44 mr-1 grid h-7 w-7 place-items-center rounded-md text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>
                </div>
              ))}
              <div className="my-1 border-t border-hairline" />
              <div className="form-sheet flex items-center justify-between gap-2 px-2.5 py-1.5"><span className="text-sm text-ink-secondary">Rows</span>
                <Segments label="Row height" value={density} options={[{ v: "comfortable", t: "Roomy" }, { v: "compact", t: "Compact" }]} onChange={(v) => setDens(v as "comfortable" | "compact")} /></div>
              {sum?.bar && act("tune", "Customize the bar", () => setBarOpen(true))}
            </FloatingMenu>
          )}
          <StockStrip sum={sum} failed={sumFailed} view={sideView} figures={figures} covered={covered} onCover={cover} onSide={openSide}
            onOrders={(v) => { setPoQ(""); setPoView(v); setTab("purchase-orders"); }} onCustomize={sum?.bar ? () => setBarOpen(true) : undefined} />
          {barOpen && sum?.bar && <StockBarDrawer bar={sum.bar} onSaved={reloadBar} onClose={() => setBarOpen(false)} />}
          {mergedMsg && (
            <div role="status" className="flex items-center gap-2 rounded-md bg-emerald-50 py-1 pl-3 pr-1 text-sm text-emerald-800">
              <span className="flex-1">{mergedMsg}</span>
              <button type="button" aria-label="Close" onClick={() => setMergedMsg(null)} className="hit44 grid h-7 w-7 place-items-center rounded-md hover:bg-emerald-100"><M n="close" c="text-sm" /></button>
            </div>
          )}
          <SelectionMenu menu={pMenu} count={psel.size} onClear={pClear} items={[
            { label: "Print labels", icon: "print", onClick: () => openLabelDlg("product") },
            ...(canManageInventory ? [{ label: "Adjust qty", icon: "tune", onClick: () => openAdjust() }] : []),
            ...(canManageInventory && canPrice ? [{ label: "Adjust price", icon: "percent", onClick: pMarkup }] : []),
            ...(canMergeProducts && psel.size > 1 && psel.size <= 10 ? [{ label: "Merge", icon: "merge", onClick: () => openMerge() }] : []),
            ...(canExportProducts ? [{ label: "Export", icon: "download", onClick: pExport }] : []),
            ...(canManageInventory ? [{ label: "Add barcodes", icon: "barcode", onClick: () => pAddBarcodes(true) }, { label: "Write off", icon: "delete_sweep", onClick: () => openAction("write-off") }] : []),
            ...(canArchiveProducts && canManageInventory ? [{ label: "Archive", icon: "archive", onClick: pDelete, danger: true }] : []),
          ]} />
          <TableSheet tight={density === "compact"} footer={pl.rows && !pl.err && pl.total > 0 && <Pager sheet total={pl.total} page={pl.page} pageSize={PAGE_SIZE} onPage={pl.setPage} noun={sideView && sum?.own_places ? "products in your locations" : "products"} />}>
            <DataTable<Product>
              columns={pColPrefs.columns}
              columnWidths={pColPrefs.columnWidths}
              onResize={pColPrefs.onResize}
              onReorder={pColPrefs.onReorder}
              {...(phone ? {} : { allColumns: pColPrefs.allColumns, hidden: pColPrefs.hidden, onToggleColumn: pColPrefs.toggleColumn })}
              rows={pRows}
              rowKey={(p) => p.id}
              sort={pSort.sort}
              onSort={pSort.onSort}
              loading={!pl.rows}
              error={pl.err ? <div className="py-14 px-5"><StockLoadError onRetry={pl.reload} /></div> : undefined}
              onRowClick={(p) => setDrawer({ kind: "product", id: p.id })}
              selection={{ count: psel.size, onClear: pClear, label: "Selected products", actions: <>
                <button onClick={() => openLabelDlg("product")} disabled={pBusy} className={bulkBtn}><M n="print" c="text-sm" />Print labels</button>
                {canManageInventory && <button onClick={() => openAdjust()} disabled={pBusy} className={bulkBtn}><M n="tune" c="text-sm" />Adjust qty</button>}
                {canManageInventory && canPrice && <button onClick={pMarkup} disabled={pBusy} className={bulkBtn}><M n="percent" c="text-sm" />Adjust price</button>}
                {canMergeProducts && <button onClick={() => openMerge()} disabled={pBusy || psel.size < 2 || psel.size > 10}
                  title={psel.size < 2 ? "Select two or more products to merge them" : psel.size > 10 ? "Merge up to 10 products at once" : "Merge duplicates into one product"}
                  className={bulkBtn}><M n="merge" c="text-sm" />Merge</button>}
                {(canExportProducts || canManageInventory) && <MoreMenu align="start" label="More bulk actions" items={[
                  ...(canExportProducts ? [{ label: "Export", icon: "download", onClick: pExport, disabled: pBusy }] : []),
                  ...(canManageInventory ? [{ label: "Add barcodes", icon: "barcode", onClick: () => pAddBarcodes(true), disabled: pBusy }, { label: "Write off", icon: "delete_sweep", onClick: () => openAction("write-off"), disabled: pBusy }] : []),
                ]} />}
                {canArchiveProducts && canManageInventory && <button onClick={pDelete} disabled={pBusy} className={bulkDanger}><M n="archive" c="text-sm" />Archive</button>}
              </> }}
              onRowContextMenu={(p, e) => { if (psel.has(p.id) && !pBusy) pMenu.openAt(e); }}
              rowClassName={(p) => psel.has(p.id) ? "bg-primary/5" : ""}
              tableAttrs={{ "data-density": density }}
              emptyState={linkLow ? (
                  <EmptyState icon={<M n="check_circle" c="text-lg" />} title={narrowed ? "No low-stock products match these filters" : "Nothing is low on stock"}
                    body={narrowed ? "Change the search, category or location, or show all your stock." : "Every product with a reorder level has enough on hand."}
                    action={<ControlButton onClick={clearLink}>Show all stock</ControlButton>} />
                ) : linkSide && !narrowed ? (
                  <EmptyState icon={<M n="check_circle" c="text-lg" />} title={linkSide === "idle" ? "Everything in stock sold in the last 90 days" : "Nothing is reserved for a job"}
                    action={<ControlButton onClick={clearLink}>Show all stock</ControlButton>} />
                ) : matches === 0 && !narrowed ? (
                  canManageInventory ? (
                    <EmptyState size="section" icon={<M n="inventory_2" c="text-lg" />} title="No stock yet"
                      body="Add your first product, or paste a stock sheet to bring your inventory in."
                      action={<ControlButton onClick={() => setPostingOpen(true)} icon={<M n="add" c="text-base" />}>Stock posting</ControlButton>} />
                  ) : (
                    <EmptyState size="section" icon={<M n="inventory_2" c="text-lg" />} title="No stock yet"
                      body="Products and how many are in stock show here once they're added." />
                  )
                ) : hiddenByAvail > 0 ? (
                  <EmptyState icon={<M n="search_off" c="text-lg" />} title={hiddenByAvail === 1 ? "1 product matches, but it isn't shown" : `${hiddenByAvail} products match, but they aren't shown`}
                    body={`The list shows only: ${AVAIL_LABEL[avail].toLowerCase()}.`} action={<ControlButton variant="main" onClick={() => setAvail("all")}>Show all matches</ControlButton>} />
                ) : (
                  <EmptyState icon={<M n="search_off" c="text-lg" />} title="No products match these filters"
                    action={<ControlButton onClick={() => { setAvail("in"); setCat(""); setWh(""); setBin(""); setPq(""); }}>Clear filters</ControlButton>} />
                )}
            />
          </TableSheet>
        </>)}

        {/* DEVICES */}
        {tab === "devices" && (<>
          <Toolbar>
            <Plus name={`New ${term.asset}`} word={term.asset} run={() => setAssetCreate(true)} />
            {/* On a phone: the button and the search, then the two filters (the counts stay on larger screens). */}
            <div className="ml-auto flex items-center gap-2.5 max-sm:contents">
              <div className="max-sm:order-1 max-sm:[&_button>span]:hidden"><AssetStateTabs value={aState} onChange={setAState} counts={ap.extra?.counts} /></div>
              <div className="w-40 max-sm:order-1 max-sm:w-auto max-sm:min-w-0 max-sm:flex-1"><TeklySelect value={aOwner} onChange={(e) => setAOwner(e.target.value as "" | "company" | "client")} aria-label="Ownership" className="glass-input w-full">
                <option value="">Any owner</option><option value="company">Company-owned</option><option value="client">Customer-owned</option>
              </TeklySelect></div>
              <div className="max-sm:min-w-0 max-sm:flex-1 max-sm:basis-40"><SearchBox value={aq} onChange={setAq} label="Search serial, VIN, IMEI, plate, customer" placeholder="Search serial, IMEI, customer…" /></div>
            </div>
          </Toolbar>
          <SelectionMenu menu={aMenu} count={asel.size} onClear={() => setAsel(new Set())} items={[{ label: "Print labels", icon: "print", onClick: () => openLabelDlg("asset") }]} />
          <TableSheet tight={false} footer={!ap.err && ap.total > 0 && <Pager sheet total={ap.total} page={ap.page} pageSize={ap.pageSize} onPage={ap.setPage} noun={term.assets.toLowerCase()} />}>
            <DataTable<Asset>
              columns={aColPrefs.columns}
              columnWidths={aColPrefs.columnWidths}
              onResize={aColPrefs.onResize}
              onReorder={aColPrefs.onReorder}
              {...(phone ? {} : { allColumns: aColPrefs.allColumns, hidden: aColPrefs.hidden, onToggleColumn: aColPrefs.toggleColumn })}
              rows={aSort.sorted(pageAssets, (row, field) => row[field as keyof Asset])}
              rowKey={(a) => a.id}
              sort={aSort.sort}
              onSort={aSort.onSort}
              loading={!assets}
              error={ap.err ? <LoadFailed what={term.assets.toLowerCase()} onRetry={ap.reload} className="p-4" /> : undefined}
              onRowClick={(a) => setAssetOpen(a.id)}
              selection={{ count: asel.size, onClear: () => setAsel(new Set()), label: "Selected assets", actions: <>
                <button onClick={() => openLabelDlg("asset")} className={bulkBtn}><M n="print" c="text-sm" />Print labels</button>
              </> }}
              onRowContextMenu={(a, e) => { if (asel.has(a.id)) aMenu.openAt(e); }}
              rowClassName={(a) => asel.has(a.id) ? "bg-primary/5" : ""}
              emptyState={<EmptyState icon={<M n="devices" c="text-lg" />} title={daq ? `Nothing matches "${daq}"` : aState === "written_off" ? `No written-off ${term.assets.toLowerCase()}` : `No ${term.assets.toLowerCase()} yet`} />}
            />
          </TableSheet>
        </>)}

        {/* PURCHASE ORDERS */}
        {tab === "purchase-orders" && (<>
          <Toolbar>
            {canCreatePOs && <Plus name="New purchase order" word="Purchase order" run={() => setNewPo(true)} />}
            {canManageInventory && <button type="button" onClick={() => setReorderOpen(true)} title="Products to buy, as draft orders" className={ICON_ON_PHONE}><M n="sync_alt" c="text-base text-ink-tertiary" /><span className="max-sm:sr-only">Reorder suggestions</span></button>}
            {canManageInventory && <button type="button" onClick={() => setCockpitOpen(true)} title="What needs attention: late, arriving, waiting for an invoice, low stock" className={ICON_ON_PHONE}><M n="target" c="text-base text-ink-tertiary" /><span className="max-sm:sr-only">Cockpit</span></button>}
            <div className={`ml-auto max-sm:w-full ${SECOND_ROW}`}><SearchBox value={poQ} onChange={setPoQ} label="Search number, supplier or product" placeholder="Number, supplier or product" /></div>
          </Toolbar>
          <OrderStrip sum={sum} failed={sumFailed} view={poView} onPick={(v) => { setPoQ(""); setPoView((x) => (x === v ? "" : v)); }} />
          <TableSheet tight={false} footer={!poList.err && poList.total > 0 && <Pager sheet total={poList.total} page={poList.page} pageSize={PAGE_SIZE} onPage={poList.setPage} noun="purchase orders" />}>
            <table className={`${TABLE} fit-phone sm:min-w-[720px]`}>
              <thead><tr className={`${HEAD} ${posel.size ? pickingRowClass : ""}`}>
                {canCreatePOs && <th className="w-10 max-sm:hidden"><span className="sr-only">Select draft POs to merge</span></th>}
                <th>Number
                  {posel.size > 0 && <SelectionBarOverlay><SelectionBar count={posel.size} onClear={() => setPosel(new Set())} label="Selected purchase orders">
                      <button onClick={() => mergePOs(poChosen)} disabled={poBusy || !!poWhy} title={poWhy || undefined} className={bulkBtn}><M n="merge" c="text-sm" />{poBusy ? "Merging…" : "Merge POs"}</button>
                      {poWhy && <span data-testid="po-merge-why" className="min-w-0 truncate font-normal text-ink-tertiary pl-1">{poWhy}</span>}
                    </SelectionBar></SelectionBarOverlay>}
                </th><th className="max-sm:hidden">Supplier</th><th className="max-sm:hidden">Products</th><th className="max-sm:hidden">Expected</th>{canCost && <th className="text-right">Total</th>}<th>Status</th><th className="w-12 max-sm:hidden"><span className="sr-only">Actions</span></th>
              </tr></thead>
              <tbody className={BODY}>
                {poList.err ? <RowsFailed cols={poCols} what="purchase orders" onRetry={poList.reload} /> : !poList.rows && <SkeletonRows cols={poCols} />}
                {!poList.err && poList.rows?.length === 0 && (dpo || poView
                  ? <TableEmpty cols={poCols} icon={<M n="search_off" c="text-lg" />} title={dpo ? `No purchase orders match "${dpo}"` : poView === "late" ? "Nothing is late" : poView === "open" ? "Nothing is on its way" : "No drafts"} />
                  : <TableEmpty cols={poCols} icon={<M n="local_shipping" c="text-lg" />} title="No purchase orders yet." body="Order from a supplier here, then receive it when the box arrives." />)}
                {!poList.err && poList.rows?.map((po) => {
                  const st = (po.status || "draft").toLowerCase(), first = po.lines?.[0]?.part, more = (po.lines?.length || 0) - 1;
                  return (
                    <tr key={po.id} {...clickableRow(() => setPoOpen(po.id))} className={`cursor-pointer hover:bg-slate-50 ${posel.has(po.id) ? "bg-primary/5" : ""}`}>
                      {canCreatePOs && <td className="max-sm:hidden" onClick={(e) => e.stopPropagation()}>
                        {isDraftPO(po) && <input type="checkbox" aria-label={`Select ${po.po_number || "PO"} to merge`} checked={posel.has(po.id)}
                          onChange={() => setPosel((s) => { const n = new Set(s); n.has(po.id) ? n.delete(po.id) : n.add(po.id); return n; })} />}
                      </td>}
                      <td><NumberLink onClick={() => setPoOpen(po.id)}>{po.po_number || "Purchase order"}</NumberLink>
                        <span className="block text-xs text-ink-tertiary sm:hidden">{po.supplier_name}</span>
                        {places.length > 1 && po.location_name && <span className="block text-xs text-ink-tertiary max-sm:hidden">{po.location_name}</span>}</td>
                      <td className="max-sm:hidden">{po.supplier_name || "—"}</td>
                      <td className="max-w-[240px] truncate max-sm:hidden">{first ? `${first}${more > 0 ? ` +${more} more` : ""}` : "—"}</td>
                      <td className={`max-sm:hidden ${po.late ? "font-medium text-rose-600" : ""}`}>{po.expected_at ? fmtDay(po.expected_at) : "—"}</td>
                      {canCost && <td className="text-right font-medium tabular-nums text-ink-primary">{money(po.total)}</td>}
                      <td><Badge tone={po.late ? "danger" : PO_TONE[st] || "neutral"}>{po.late ? "Late" : PO_WORD[st] || sentence(st)}</Badge></td>
                      <td className="text-right max-sm:hidden"><RowMenu label={`More actions for ${po.po_number || "this order"}`} items={[
                        { label: "Open", icon: "edit", onClick: () => setPoOpen(po.id) },
                        { label: "Print or PDF", icon: "print", onClick: () => { openAuthedDoc(`/print/purchase-order/${po.id}`).catch(() => alertDialog("Couldn't open the PO PDF. Try again.")); } },
                      ]} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </TableSheet>
        </>)}

        {/* Every other record: one list layout. */}
        {tab in HISTORY && <History tab={tab as HistoryTab} refresh={changed} bins={!!cfg.enable_bins} costs={canCost} add={HISTORY_ADD[tab]}
          onOpen={(r) => tab === "stock-takes" ? () => setStk({ id: r.id }) : tab === "transfers" ? () => setTransferOpen(r.id)
            : tab === "write-offs" ? () => setDoc({ kind: "write-off", id: r.id }) : tab === "returns" ? () => setDoc({ kind: "return", id: r.id })
            : tab === "postings" && r.posting_id && canManageInventory ? () => setPostingView(r.posting_id) : undefined} />}

        {tab === "bins" && <BinsPanel scanned={scannedBin} />}
      </div>

      {labelDlg && (
        <Dialog title="Print labels" onClose={() => setLabelDlg(false)} size="sm" z={50}
          footer={<>
            <button onClick={printLabels} disabled={!labelTplId} className={controlClass("main")}><M n="print" c="text-[15px]" /> Print {labelSelCount * labelCopies} label{labelSelCount * labelCopies === 1 ? "" : "s"}</button>
            <button onClick={() => setLabelDlg(false)} className={controlClass("plain")}>Cancel</button>
          </>}>
          <div className="form-sheet space-y-4">
            <p className="text-sm text-ink-secondary">{labelSelCount} {labelMode === "asset" ? "asset" : "product"}{labelSelCount === 1 ? "" : "s"} selected. Each prints at the template's exact label size.</p>
            <label className="block"><span className={LABEL}>Label template</span>
            <TeklySelect value={labelTplId} onChange={(e) => setLabelTplId(e.target.value)} className="glass-input w-full">
              {labelTpls.length === 0 && <option value="">No label templates. Create one in Settings.</option>}
              {labelTpls.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </TeklySelect></label>
            <label className="block"><span className={LABEL}>Copies each</span>
            <input type="number" min={1} max={500} value={labelCopies} onChange={(e) => setLabelCopies(Math.max(1, +e.target.value || 1))} className="glass-input w-full" /></label>
            <Said err={labelErr} />
          </div>
        </Dialog>
      )}
      {newPo && <NewPODrawer onClose={() => setNewPo(false)} onCreated={() => { setNewPo(false); moved(); }} />}
      {poOpen && <PODrawer poId={poOpen} onClose={() => setPoOpen(null)} onChanged={moved} />}
      {drawer && <InventoryDrawer kind={drawer.kind} id={drawer.id} initial={drawer.initial} onClose={() => setDrawer(null)} onSaved={() => { if (drawer.kind === "product") moved(); if (drawer.kind === "service") loadServices(); }} />}
      {assetOpen && <AssetDrawer assetId={assetOpen} onClose={() => { setAssetOpen(null); ap.reload(); }} />}
      {assetCreate && <AssetDrawer onClose={() => setAssetCreate(false)} onSaved={() => ap.reload()} />}
      {action?.kind === "return" && <SupplierReturnModal products={tracked(action.items)} preselected={tracked(action.items).map((p) => p.id)} leftOut={action.items.length - tracked(action.items).length} onClose={() => setAction(null)}
        onDone={() => { setAction(null); pClear(); moved(); setTab("returns"); }} />}
      {(action?.kind === "transfer" || action?.kind === "write-off") && <StockDocForm kind={action.kind} products={tracked(action.items)} preselected={tracked(action.items).map((p) => p.id)} leftOut={action.items.length - tracked(action.items).length}
        onClose={() => setAction(null)}
        onDone={() => { const next: Tab = action.kind === "transfer" ? "transfers" : "write-offs"; setAction(null); pClear(); moved(); setTab(next); }} />}
      {doc && <DocDrawer kind={doc.kind} id={doc.id} onClose={() => setDoc(null)} onChanged={moved} />}
      {postingView && <PostingDrawer id={postingView} onClose={() => setPostingView(null)} onChanged={moved} />}
      {transferOpen && <TransferDrawer id={transferOpen} onClose={() => setTransferOpen(null)} onChanged={moved} />}
      {stk && <StocktakeDrawer id={stk.id} onClose={() => setStk(null)}
        onDone={() => { setStk(null); moved(); setTab("stock-takes"); }} />}
      {conv && <ConversionModal onClose={() => setConv(false)} onDone={() => { setConv(false); moved(); setTab("conversions"); }} />}
      {merging && <MergeProductsDialog
        products={merging.map((p) => ({ id: p.id, name: p.name || "Product", sku: p.sku }))}
        onClose={() => setMerging(null)}
        onMerged={(name, n) => { setMerging(null); pClear(); moved(); setMergedMsg(`Merged ${n} product${n === 1 ? "" : "s"} into ${name}.`); }} />}
      {reorderOpen && <ReorderModal onClose={() => setReorderOpen(false)} onCreated={() => { setReorderOpen(false); moved(); setTab("purchase-orders"); }} />}
      {cockpitOpen && <PurchasingCockpit onClose={() => setCockpitOpen(false)} onOpenPO={(id) => { setCockpitOpen(false); setPoOpen(id); }} onReorder={canManageInventory ? () => { setCockpitOpen(false); setReorderOpen(true); } : undefined} />}
      {postingOpen && <PostingModal onClose={() => setPostingOpen(false)} onDone={() => { setPostingOpen(false); moved(); setTab("postings"); }} />}
      {adjusting && <BulkAdjustModal items={adjusting.items} leftOut={adjusting.leftOut} onClose={() => setAdjusting(null)} onDone={() => { setAdjusting(null); pClear(); moved(); }} />}
      {toOrderOpen && <PartsToOrderModal onClose={() => setToOrderOpen(false)} onCreated={() => { setToOrderOpen(false); moved(); setTab("purchase-orders"); }} />}
      {scanStock && <ScanStockPanel onClose={() => setScanStock(false)} onPosted={moved} />}
    </Shell>
  );
}

/* ── Reorder suggestions: min-stock list + velocity forecast → one-click draft POs ── */
export const NO_SUPPLIER_REASON = "No default supplier. Set one on the product to reorder it here.";
// F19: both lists need "Manage inventory", so the hub only offers this panel to roles that have it.
// If the server still refuses (403), the table says there's nothing to show and no button is offered.
export function ReorderModal({ onClose, onCreated }: { onClose: () => void; onCreated?: () => void }) {
  const { me, can } = useMe();
  const [mode, setMode] = useState<"forecast" | "min" | null>(null);   // null until both lists are in: then the one that has something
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
  const [fcErr, setFcErr] = useState(""), [fcAgain, setFcAgain] = useState(0);
  const fcKey = useRef(idempotencyKey());        // one key per "Create draft POs" until it goes through
  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const its = r.items || r || []; setLocs(its);
      // the branch picked in the header, else this person's own branch, else the first
      setLoc(homePlace(its, me?.location_id));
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
    setFc(null); setFcErr("");
    api.get<any>("/inventory/reorder-forecast").then((r) => {
      const its = r.items || []; setFc(its);
      // P2-06: a product with no default supplier can't become a PO here: it starts unticked and greyed
      setSel(Object.fromEntries(its.map((i: any) => [i.part_id, !!i.supplier_id])));
    }).catch((e: any) => { if (e?.status === 403) setDenied(true); else setFcErr(e?.message || "Couldn't load the forecast. Try again."); setFc([]); });
  }, [fcAgain]);
  const firstReady = !!fc && !!items;
  useEffect(() => { if (firstReady) setMode((m) => m ?? (!fc?.length && items?.length ? "min" : "forecast")); }, [firstReady]);   // eslint-disable-line react-hooks/exhaustive-deps
  const under = (items || []).filter((i) => i.reasons.includes("low")).length;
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
    } catch (e: any) { setListMsg(saveError(e, draftKey, "Couldn't make the draft. Try again.")); } finally { setBusy(false); }
  }
  async function createPOs() {
    setBusy(true); setMsg("");
    try {
      const r = await api.postOnce<any>("/inventory/reorder-forecast/create-pos", {
        ...(loc ? { location_id: loc } : {}),
        items: chosen.map((i) => ({ part_id: i.part_id, qty: i.suggest_qty })),
      }, fcKey.current);
      fcKey.current = idempotencyKey();
      const skipped = (r.skipped_no_supplier || []).length;
      setMsg(`Created ${r.po_count} draft PO${r.po_count === 1 ? "" : "s"}${skipped ? ` · ${skipped} skipped (no supplier)` : ""}.`);
      setTimeout(() => onCreated?.(), 900);
    } catch (e: any) { setMsg(saveError(e, fcKey, "Couldn't create the drafts. Try again.")); } finally { setBusy(false); }
  }
  const branch = (label: string) => locs && locs.length > 1 && (
    <div className="mb-4 w-64 max-sm:w-full">
      <label htmlFor="reorder-branch" className={LABEL}>{label}</label>
      <TeklySelect id="reorder-branch" aria-label={label} value={loc} onChange={(e) => { setLoc(e.target.value); setListMsg(""); setMsg(""); setPicked({}); }} className="glass-input w-full">
        {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
      </TeklySelect>
    </div>
  );
  return (
    <SheetDrawer title="Reorder" label="Reorder" onClose={onClose}
      tabs={<Tabs label="Reorder lists" value={mode ?? "forecast"} onChange={setMode} tabs={[{ id: "forecast", label: "Forecast" }, { id: "min", label: "Reorder list" }]} />}
      footer={<>
          <div className="flex gap-2">
            {mode === "min" && canPO && !denied && <button onClick={makeDrafts} disabled={busy || !loc || drafts === 0} className={controlClass("main")}>{busy ? "Making…" : makeDraftLabel(drafts)}</button>}
            {mode !== "min" && canPO && !denied && <button onClick={createPOs} disabled={busy || chosen.length === 0} className={controlClass("main")}>{busy ? "Creating…" : poCount ? `Create draft POs (${poCount})` : "Create draft POs"}</button>}
            <button onClick={onClose} className={controlClass("plain")}>Close</button>
          </div>
          <span data-testid="reorder-msg" className="ml-auto text-xs text-ink-tertiary text-right">{mode === "min" ? (listMsg || (canPO && !denied ? "Drafts are never sent. You send them from the purchase order." : "")) : msg || (noSupplier ? `${noSupplier} without a default supplier, so not ticked.` : "")}{(mode === "min" ? listMsg : msg) === MAYBE_SAVED && <> <OpenList {...PO_LIST} /></>}</span>
      </>}>
        <div data-testid="reorder-body">
          {mode === "min" ? (
            <>
              {branch("Branch")}
              <p className="mb-3 text-sm text-ink-secondary">Products that jobs are waiting for, and products at or below their minimum stock. What's already on order is taken off.</p>
              {listErr && <LockNote className="mb-3" testId="reorder-branch-denied">{listErr}</LockNote>}
              <Lines>
                <thead><tr className={HEAD}>{canPO && <th className="w-10"></th>}<th>Product</th><th className="text-right">Available</th><th className="text-right">Buy</th><th>Supplier</th></tr></thead>
                <tbody className={BODY}>
                  {denied && <tr data-testid="reorder-denied"><td colSpan={5} className="py-6 text-center text-ink-tertiary">Your role doesn't see reorder suggestions.</td></tr>}
                  {items == null && <SkeletonRows cols={5} />}
                  {items?.length === 0 && !denied && !listErr && <tr><td colSpan={5} className="py-6 text-center text-ink-tertiary">Nothing to reorder. No job is waiting for a product and everything is above its minimum.</td></tr>}
                  {items?.map((p) => {
                    const sup = rowSupplier(p, picked);
                    const none = !orderable(p);
                    const why = blockedReason(p, picked);
                    const coming = onOrderNote(p);
                    return (
                      <tr key={p.id} data-testid="reorder-row" className={none ? "text-ink-tertiary" : ""}>
                        {canPO && <td className="align-top"><input type="checkbox" aria-label={`Order ${p.name}`} checked={!!lsel[p.id] && !none && !!sup} disabled={none || !sup} title={why} onChange={(e) => setLsel((s) => ({ ...s, [p.id]: e.target.checked }))} className="disabled:cursor-not-allowed disabled:opacity-40" /></td>}
                        <td className="align-top">
                          <span className={`font-medium ${none ? "text-ink-tertiary" : "text-ink-primary"}`}>{p.name}{p.sku ? ` · ${p.sku}` : ""}</span>
                          {p.waiting_jobs.length > 0 && (
                            <span data-testid="reorder-jobs" className="block text-xs leading-snug text-ink-secondary">
                              {jobsReason(p)}:{" "}
                              {p.waiting_jobs.map((j, k) => <span key={j.id}>{k > 0 && ", "}<a href={`/orders?open=${j.id}`} className="text-primary hover:underline whitespace-nowrap">{j.order_number}</a></span>)}
                            </span>
                          )}
                          {p.reasons.includes("low") && <span className="block text-xs leading-snug text-ink-secondary">{lowReason(p)}</span>}
                          {coming && <span className="block text-xs leading-snug text-ink-tertiary">{coming}</span>}
                        </td>
                        <td className="text-right align-top">{p.available}</td>
                        <td className={`text-right align-top font-medium ${none ? "text-ink-tertiary" : "text-ink-primary"}`}>{p.suggested_qty}</td>
                        <td className="align-top text-ink-secondary">
                          {p.supplier_id ? p.supplier_name : !canPO ? "No supplier" : (
                            <TeklySelect aria-label={`Supplier for ${p.name}`} value={picked[p.id] || ""} disabled={none}
                              onChange={(e) => { const v = e.target.value; setPicked((s) => ({ ...s, [p.id]: v })); setLsel((s) => ({ ...s, [p.id]: !!v })); }}
                              className="glass-input">
                              <option value="">Pick a supplier</option>
                              {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                            </TeklySelect>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </Lines>
            </>
          ) : (
            <>
              {canPO && !denied && branch("Order into")}
              <p className="mb-3 text-sm text-ink-secondary">From what you sold in the last 28 days. Each amount covers the supplier's delivery time plus 14 days, less what is already on order. Tick what to buy: each supplier gets one draft order.</p>
              <Lines>
                <thead><tr className={HEAD}>{canPO && <th className="w-10"></th>}<th>Product</th><th className="text-right">Free</th><th className="text-right">Days left</th><th className="text-right">Order</th><th>Supplier</th></tr></thead>
                <tbody className={BODY}>
                  {denied && <tr data-testid="reorder-denied"><td colSpan={6} className="py-6 text-center text-ink-tertiary">Your role doesn't see reorder suggestions.</td></tr>}
                  {(fc == null || (!mode && !fc.length && !denied && !fcErr)) && <SkeletonRows cols={6} />}
                  {fcErr && <RowsFailed cols={6} what="the forecast" onRetry={() => setFcAgain((n) => n + 1)} />}
                  {mode && fc?.length === 0 && !denied && !fcErr && <tr><td colSpan={6} className="py-6 text-center text-ink-tertiary">Nothing is forecast to run out.
                    {under > 0 && <span className="mt-1 block">{under === 1 ? "1 product is" : `${under} products are`} at or under {under === 1 ? "its" : "their"} minimum{locs && locs.length > 1 ? ` at ${locs.find((l) => l.id === loc)?.name}` : ""}. <button type="button" onClick={() => setMode("min")} className={TEXT_BTN}>Show {under === 1 ? "it" : "them"}</button></span>}</td></tr>}
                  {fc?.map((p) => (
                    <tr key={p.part_id} className={p.supplier_id ? "" : "text-ink-tertiary"} data-testid={p.supplier_id ? undefined : "reorder-no-supplier"}>
                      {canPO && <td><input type="checkbox" aria-label="Select row" checked={!!sel[p.part_id] && !!p.supplier_id} disabled={!p.supplier_id} title={p.supplier_id ? undefined : NO_SUPPLIER_REASON} onChange={(e) => setSel((s) => ({ ...s, [p.part_id]: e.target.checked }))} className="disabled:cursor-not-allowed disabled:opacity-40" /></td>}
                      <td className={`font-medium ${p.supplier_id ? "text-ink-primary" : "text-ink-tertiary"}`}>{p.name}{p.sku ? ` · ${p.sku}` : ""}{!p.supplier_id && <span className="block font-normal text-xs leading-snug">{NO_SUPPLIER_REASON}</span>}</td>
                      <td className="text-right">{p.free}</td>
                      <td className={`text-right font-medium ${p.days_left != null && p.days_left <= 7 ? "text-rose-600" : "text-ink-secondary"}`}>{p.days_left != null ? `${p.days_left}d` : ""}</td>
                      <td className="text-right font-medium text-ink-primary">{p.suggest_qty}</td>
                      <td className={`${p.supplier_id ? "text-ink-secondary" : "text-ink-tertiary"}`}>{p.supplier_name || "No supplier"}</td>
                    </tr>
                  ))}
                </tbody>
              </Lines>
            </>
          )}
        </div>
    </SheetDrawer>
  );
}

// The posting's typed rows: a grid, so the headings sit over their fields. On a phone each row stacks in two columns.
const POST_GRID = (markup: boolean) => `grid items-center gap-2 max-sm:grid-cols-2 ${markup ? "sm:grid-cols-[6.5rem_6.5rem_minmax(0,1fr)_4rem_5.5rem_5rem_2rem]" : "sm:grid-cols-[6.5rem_6.5rem_minmax(0,1fr)_4rem_5.5rem_2rem]"}`;

/* ── Stock posting: bulk stock inflow → POST /inventory/postings ── */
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
function PostingModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const { can, me } = useMe();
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
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); setLocId(homePlace(it, me?.location_id)); }).catch(loadFailed("locations"));
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(loadFailed("suppliers"));
  }, []);
  const fld = "glass-input";
  // A markup sets the selling price, so it is only for a role that sees and sets one. Anyone who posts
  // stock may type the cost on the supplier's paper.
  const canMarkup = (can("can_view_item_prices") || can("can_create_sales")) && can("can_edit_products");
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
      if (!parsed.length) { setErr("Couldn't find any product rows in that file. Check the column mapping."); }
      setRows(parsed.length ? parsed : [blank()]); setDataGrid(grid); setMapCols(map); setFileHeaders(r.headers || []);
      setInfo(`Read ${parsed.length} line${parsed.length === 1 ? "" : "s"} from ${r.file_name || "the file"}. Check the column mapping below; it's remembered${supplierId ? " for this supplier" : ""}.`);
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
    } catch (e: any) { setErr(saveError(e, commitKey, "Couldn't post this. Try again.")); setBusy(false); }
  }
  const newCount = review?.filter((r) => isNewChoice(r.chosen)).length || 0;
  // B4: why "Post stock" is greyed, shown on screen (not just a hover title) so a phone sees it too.
  const plural = (n: number) => (n === 1 ? "" : "s");
  const postBlock = !review ? "" :
    needChoice.length ? `Choose a product for ${needChoice.length} row${plural(needChoice.length)} first.` :
    (needSerials.length && !genSerials) ? `Enter a serial for each unit on ${needSerials.length} row${plural(needSerials.length)}.` :
    badSerials.length ? "Fix the serials marked in red first." :
    needCost.length ? `Enter a cost for ${needCost.length} row${plural(needCost.length)} (0 for free stock).` : "";

  return (
    <SheetDrawer title={review ? "Review stock posting" : "Stock posting"} label={review ? "Review stock posting" : "Stock posting"} onClose={onClose}
      footer={<>
          {!review
            ? <button onClick={doPreview} disabled={busy} className={controlClass("main")}>{busy ? "Matching…" : "Review and match"}</button>
            : <button onClick={doCommit} disabled={busy || (!genSerials && needSerials.length > 0) || badSerials.length > 0 || needCost.length > 0 || needChoice.length > 0} title={postBlock || undefined} className={controlClass("main")}>{busy ? "Posting…" : "Post stock"}</button>}
          <button onClick={review ? backToEdit : onClose} className={controlClass("plain")}>{review ? "Back" : "Cancel"}</button>
          {postBlock && !busy && <span className="self-center text-sm text-amber-800">{postBlock}</span>}
      </>}>
          <Said err={err} list={{ tab: "postings", word: "stock postings" }} />
          {info && <p role="status" className="rounded-md bg-blue-50 px-3 py-2 text-sm text-primary">{info}</p>}
          <div className="grid grid-cols-2 gap-5 max-sm:grid-cols-1">
            <div><label className={LABEL}>Location</label><TeklySelect aria-label="Location" value={locId} onChange={(e) => { setLocId(e.target.value); setPutBin(null); setRows(rows.map((r) => ({ ...r, bin_id: undefined }))); setReview((rv) => rv && rv.map((r) => ({ ...r, bin_id: undefined }))); }} className={`${fld} w-full`}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
            <div><label className={LABEL}>Supplier (optional)</label><TeklySelect aria-label="Supplier" value={supplierId} onChange={(e) => setSupplierId(e.target.value)} className={`${fld} w-full`}><option value="">None</option>{suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</TeklySelect></div>
          </div>
          {binsOn && <div><span className={LABEL}>Put away into a bin (optional, otherwise the default bin)</span>
            <BinScanField label="Into" current={putBin} locationId={locId} onBin={setPutBin} onClear={() => setPutBin(null)} /></div>}

          {!review ? (<>
            <input ref={fileRef} type="file" accept="image/*,application/pdf" className="hidden" onChange={onFile} />
            <input ref={sheetRef} type="file" accept=".xlsx,.csv,text/csv" className="hidden" onChange={onSheet} />
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="mr-auto text-base font-semibold text-ink-primary">Products</h3>
              <ControlButton onClick={() => sheetRef.current?.click()} disabled={busy} icon={<M n="upload" c="text-base" />}>Excel or CSV file</ControlButton>
              <ControlButton onClick={() => fileRef.current?.click()} disabled={busy} icon={<M n="document_scanner" c="text-base" />}>Scan an invoice</ControlButton>
              <ControlButton onClick={() => setPasteOpen((o) => !o)} aria-expanded={pasteOpen} icon={<M n="content_paste" c="text-base" />}>Paste rows</ControlButton>
            </div>
            {pasteOpen && (
              <div>
                <p className="mb-2 text-sm text-ink-secondary">Paste tab- or comma-separated rows, with or without a header row. Columns are matched for you and you can fix the mapping after.</p>
                <textarea value={pasteText} onChange={(e) => setPasteText(e.target.value)} rows={4} placeholder={"SCR-IP13\tiPhone 13 Screen\t10\t60\t40\nBAT-GS22\t\t5\t14\t50"} className={`${fld} w-full tabular-nums`} />
                <div className="mt-2"><button onClick={applyPaste} className={controlClass("main")}>Fill {pasteText.split(/\r?\n/).filter((x) => x.trim()).length || 0} rows</button></div>
              </div>
            )}
            {mapCols && dataGrid && (
              <div className="rounded-md bg-slate-50 p-3">
                <p className="mb-2 text-sm font-medium text-ink-primary">Column mapping. Fix any that are wrong.</p>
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
              <div className={`${POST_GRID(canMarkup)} text-label font-medium text-ink-tertiary max-sm:hidden`}><span>Code or SKU</span><span>MPN</span><span>Name</span><span className="text-right">Qty</span><span className="text-right">Cost</span>{canMarkup && <span className="text-right">Markup %</span>}<span /></div>
              {rows.map((r, i) => (
                <div key={i} className={`${POST_GRID(canMarkup)} max-sm:border-b max-sm:border-hairline max-sm:py-3`}>
                  <input value={r.code} onChange={(e) => setRow(i, "code", e.target.value)} placeholder="SKU" aria-label="Code or SKU" className={`${fld} w-full min-w-0`} />
                  <input value={r.mpn} onChange={(e) => setRow(i, "mpn", e.target.value)} placeholder="MPN" aria-label="MPN" className={`${fld} w-full min-w-0`} />
                  <input value={r.name} onChange={(e) => setRow(i, "name", e.target.value)} placeholder="Product name (if new)" aria-label="Product name" className={`${fld} w-full min-w-0 max-sm:col-span-2`} />
                  <span className="min-w-0"><span aria-hidden className="mb-1 block text-label text-ink-tertiary sm:hidden">Qty</span><input type="number" min={0} aria-label="Quantity" value={r.qty} onChange={(e) => setRow(i, "qty", Number(e.target.value))} className={`${fld} w-full min-w-0 text-right`} /></span>
                  <span className="min-w-0"><span aria-hidden className="mb-1 block text-label text-ink-tertiary sm:hidden">Cost</span><input type="number" min={0} aria-label="Cost" value={r.purchase_price} placeholder="avg" title="Leave blank to use the product's average cost; type 0 for free stock" onChange={(e) => setRow(i, "purchase_price", e.target.value === "" ? "" : Number(e.target.value))} className={`${fld} w-full min-w-0 text-right`} /></span>
                  {canMarkup && <span className="min-w-0"><span aria-hidden className="mb-1 block text-label text-ink-tertiary sm:hidden">Markup %</span><input type="number" min={0} aria-label="Markup %" title="Sets the selling price this much above the cost" value={r.markup_pct} onChange={(e) => setRow(i, "markup_pct", Number(e.target.value))} className={`${fld} w-full min-w-0 text-right`} /></span>}
                  <button type="button" aria-label="Remove line" onClick={() => { setRows(rows.filter((_, j) => j !== i)); clearMap(); }} className="hit44 grid h-[34px] w-8 place-items-center rounded-md text-ink-tertiary hover:bg-rose-50 hover:text-rose-600"><M n="delete" c="text-base" /></button>
                  {r.serials !== undefined && <input value={r.serials} onChange={(e) => setRow(i, "serials", e.target.value)} placeholder="Serials, comma-separated" aria-label="Serial numbers" className={`${fld} col-span-full w-full font-mono`} />}
                </div>
              ))}
              <button type="button" onClick={() => { setRows([...rows, blank()]); clearMap(); }} className={`${TEXT_BTN} pt-1`}>+ Add row</button>
            </div>
            <div><label className={LABEL}>Note or reference</label><textarea aria-label="Note or reference" value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={`${fld} w-full`} /></div>
          </>) : (<>
            <p className="text-sm text-ink-secondary">Check each row before stock moves. {newCount > 0 && <b className="font-medium text-ink-primary">{newCount} new product{newCount === 1 ? "" : "s"} will be created.</b>}</p>
            {needSerials.length > 0 && !genSerials && (
              <div className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
                {needSerials.length} row{needSerials.length === 1 ? " still needs" : "s still need"} a serial for each unit. Scan them below.
              </div>
            )}
            <label className="flex items-center gap-2 text-sm text-ink-primary"><input type="checkbox" checked={genSerials} onChange={(e) => setGenSerials(e.target.checked)} />Generate the missing serial numbers for me</label>
            <div className="divide-y divide-[rgb(var(--c-hairline))] border-y border-hairline">
              {review.map((r, i) => {
                const ser = rowSerialized(r), exp = rowExpiry(r), isNew = isNewChoice(r.chosen);
                const unchosen = needsChoice(r);   // similar name, no product picked yet
                const units = unitsOf(r), missing = ser ? Math.max(0, units - r.serials.length) : 0;
                return (
                <div key={i} className="space-y-2 py-3">
                  <div className="flex items-center gap-2">
                    <Badge tone={isNew ? "info" : unchosen ? "warning" : "success"}>{isNew ? "To add" : unchosen ? "Not sure" : "Match"}</Badge>
                    <div className="flex-1 min-w-0">
                      <div className="truncate text-sm font-medium text-ink-primary">{r.part_name || r.name || r.code || r.mpn || ""}</div>
                      {(r.candidates && r.candidates.length > 0) ? (
                        <TeklySelect value={r.chosen} aria-label={`Product for ${r.name || r.code || r.mpn || "this row"}`} onChange={(e) => setReviewRow(i, { chosen: e.target.value })} className="glass-input mt-1 w-full">
                          <option value="">Choose a product</option>
                          {r.candidates.map((c) => <option key={c.id} value={c.id}>{c.name}{c.sku ? ` (${c.sku})` : ""}</option>)}
                          <option value="__new__">Add as a product: {r.name || r.code}</option>
                        </TeklySelect>
                      ) : (
                        <div className="text-xs text-ink-tertiary">{r.part_id ? (r.sku ? `SKU ${r.sku}` : "") : `New product${r.code ? ` · SKU ${r.code}` : ""}${r.mpn ? ` · MPN ${r.mpn}` : ""}`}</div>
                      )}
                      {rowLoose(r) && <div className="text-xs text-amber-700">Not tracked in stock. Go back and remove this row, or turn on Track inventory on the product.</div>}
                    </div>
                    {isNew ? (
                      <TeklySelect value={r.ptype} onChange={(e) => setReviewRow(i, { ptype: e.target.value as PType })} aria-label="Product type" className="glass-input w-40">
                        <option value="standard">Standard</option><option value="serialized">Serial-tracked</option><option value="expiry">Expiry-tracked</option>
                      </TeklySelect>
                    ) : (ser || exp) && <span className="text-xs text-ink-tertiary">{ser ? "Serial-tracked" : "Expiry-tracked"}</span>}
                    <span className="text-sm tabular-nums text-ink-secondary">×{r.qty}</span>
                    {(() => {
                      if (unchosen) return <span className="text-sm text-ink-tertiary w-24 text-right" title="Choose a product first.">—</span>;
                      const src = costSource(r), booked = bookedCost(r);
                      if (src === "needed") return <span className="text-sm font-medium text-rose-700 w-24 text-right" title="A new product with no earlier cost. Enter one, or 0 for free stock.">Enter a cost</span>;
                      if (src === "last_cost") return <span className="text-sm tabular-nums w-24 text-right text-amber-700" title="No cost entered, so the product's average cost will be used.">
                        {booked != null ? <>{money(booked)}<span> avg</span></> : "Average cost"}</span>;
                      return <span className="text-sm tabular-nums w-24 text-right text-ink-secondary">{booked != null ? money(booked) : "—"}</span>;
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
                    <div className="space-y-1.5">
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
                    <div className="flex items-center gap-2 text-sm text-ink-secondary">
                      <span className="whitespace-nowrap">Use by (optional)</span>
                      <div className="w-44"><DateField value={r.expiry_date || ""} onChange={(v) => setReviewRow(i, { expiry_date: v })} /></div>
                    </div>
                  )}
                </div>
              ); })}
            </div>
          </>)}
    </SheetDrawer>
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
    <SheetDrawer title={<>Adjust quantity of {items.length} product{items.length === 1 ? "" : "s"}</>} label="Adjust quantity" onClose={onClose}
      footer={<>
        <button onClick={save} disabled={busy || !ready} className={controlClass("main")}>{busy ? "Adjusting…" : "Apply adjustments"}</button><button onClick={onClose} className={controlClass("plain")}>Cancel</button>
      </>}>
          <Said err={err} />
          {stockErr && <div role="alert" className="flex items-center justify-between gap-3 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700"><span>{stockErr}</span><button onClick={() => setReload((n) => n + 1)} className={controlClass("plain")}>Try again</button></div>}
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            <div><label htmlFor="bulk-adjust-location" className={LABEL}>Location</label><TeklySelect id="bulk-adjust-location" value={locId} onChange={(e) => setLocId(e.target.value)} className="glass-input w-full">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
            <div><span className={LABEL}>How</span>
              <Segments label="Mode" value={mode} toggle options={[{ v: "set", t: "Set to" }, { v: "delta", t: "Add / subtract" }]} onChange={(v) => { setMode(v as "set" | "delta"); setVals({}); touch(); }} /></div>
          </div>
          <LeftOut n={leftOut} />
          <div className="divide-y divide-[rgb(var(--c-hairline))]">
            <div className="flex items-center gap-3 pb-2 text-label font-medium text-ink-tertiary"><span className="flex-1">Product</span><span className="w-14 text-right">On hand</span><span className="w-20 sm:w-24 pr-3 text-right">{mode === "set" ? "Set to" : "Change"}</span></div>
            {items.map((p) => (
              <div key={p.id} className="flex items-center gap-3 py-2">
                <span className="flex-1 min-w-0"><span className="block text-sm font-medium text-ink-primary break-words">{p.name}</span>{p.sku ? <span className="block text-xs text-ink-tertiary break-words">{p.sku}</span> : null}</span>
                <span className="w-14 text-right text-sm tabular-nums text-ink-secondary">{ready ? here(p.id) : "—"}</span>
                <input type="number" disabled={!ready} aria-label={`${mode === "set" ? "New quantity" : "Change"} for ${p.name}`}
                  value={!ready ? "" : (vals[p.id] ?? (mode === "set" ? here(p.id) : 0))}
                  onChange={(e) => { const raw = e.target.value; setVals({ ...vals, [p.id]: raw === "" ? "" : Number(raw) }); touch(); }}
                  className="glass-input w-20 text-right tabular-nums disabled:bg-slate-50 sm:w-24" />
              </div>
            ))}
          </div>
          <div><label htmlFor="bulk-adjust-note" className={LABEL}>Reason or note</label><input id="bulk-adjust-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Recount, correction…" className="glass-input w-full" /></div>
    </SheetDrawer>
  );
}

/* ── Products to order: what open jobs need, netted vs stock + on-order, grouped by supplier ── */
type ToOrderRow = { part_id: string; name: string; sku?: string; needed: number; on_hand: number; on_order: number; shortfall: number; unit_cost: number; supplier_id: string | null; supplier_name: string; jobs: string[]; stalled_days: number; open_drafts?: { id: string; po_number?: string }[] };
function PartsToOrderModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const { can, me } = useMe();
  const canPO = can("can_create_purchase_orders");
  const [rows, setRows] = useState<ToOrderRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [summary, setSummary] = useState<{ parts: number; jobs_waiting: number; shortfall_units: number } | null>(null);
  const [locId, setLocId] = useState(""); const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(""); const [err, setErr] = useState<string | null>(null);
  const keys = useRef<Record<string, string>>({});   // one per supplier's order: a retry makes it once
  const load = () => {
    setRows(null); setFailed(false);
    api.get<any>("/inventory/to-order").then((r) => { setRows(r.items || []); setSummary(r.summary || null); }).catch(() => setFailed(true));
  };
  useEffect(() => {
    load();
    api.get<any>("/staff/locations?reachable=1").then((r) => { const it = r.items || r || []; setLocations(it); setLocId(homePlace(it, me?.location_id)); }).catch(loadFailed("locations"));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const groups: Record<string, { name: string; sid: string | null; rows: ToOrderRow[] }> = {};
  (rows || []).forEach((r) => { const k = r.supplier_id || "__none__"; (groups[k] ||= { name: r.supplier_name, sid: r.supplier_id, rows: [] }).rows.push(r); });
  async function createPO(g: { name: string; sid: string | null; rows: ToOrderRow[] }) {
    if (!g.sid) return;
    if (!locId) { setErr("Pick a location."); return; }
    setBusy(g.sid); setErr(null);
    try {
      await api.postOnce("/inventory/po", { supplier_id: g.sid, location_id: locId, draft: true, on_credit: true,
        // B6 #1: only send a cost we actually know is positive. A never-priced product — or any product
        // when a role can't see prices (the cost field is redacted to undefined) — is left blank, so the
        // server books it at the product's own average on receipt instead of coercing it to 0 (free).
        lines: g.rows.map((r) => ({ part_id: r.part_id, qty_ordered: Math.ceil(r.shortfall),
          ...(typeof r.unit_cost === "number" && r.unit_cost > 0 ? { unit_cost: r.unit_cost } : {}) })) },
        keys.current[`${g.sid}:${locId}`] ||= idempotencyKey());
      onCreated();
    } catch (e: any) {
      const k = `${g.sid}:${locId}`, key = { current: keys.current[k] };
      setErr(saveError(e, key, "Couldn't create the purchase order. Try again.")); keys.current[k] = key.current; setBusy("");
    }
  }
  return (
    <SheetDrawer title="Products to order" sub="What open jobs need, minus what is in stock and already on order." label="Products to order" onClose={onClose}
      footer={<button onClick={onClose} className={controlClass("plain")}>Close</button>}>
      <Said err={err} list={PO_LIST} />
      {failed && <LoadFailed what="what your jobs need" onRetry={load} />}
      {summary && !!rows?.length && (
        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <p className="text-sm text-ink-secondary"><span className="font-medium text-ink-primary">{summary.parts} product{summary.parts === 1 ? "" : "s"} short</span>, {summary.jobs_waiting} job{summary.jobs_waiting === 1 ? "" : "s"} waiting</p>
          {canPO && locations.length > 1 && (
            <div className="ml-auto w-56 max-sm:ml-0 max-sm:w-full"><label htmlFor="to-order-into" className={LABEL}>Order into</label>
              <TeklySelect id="to-order-into" value={locId} onChange={(e) => setLocId(e.target.value)} className="glass-input w-full">{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
          )}
        </div>
      )}
      {!rows && !failed && <p role="status" className="text-sm text-ink-tertiary">Loading…</p>}
      {rows?.length === 0 && <EmptyState icon={<M n="check_circle" c="text-lg" />} title="Nothing to order" body="What open jobs need is in stock or already on order." />}
      {Object.entries(groups).map(([k, g]) => (
        <section key={k} aria-label={g.name}>
          <div className="flex min-h-[34px] items-center gap-3">
            {canPO && g.sid && <button onClick={() => createPO(g)} disabled={!!busy} className={controlClass("main", false, "order-last ml-auto")}>{busy === g.sid ? "Creating…" : "Create draft PO"}</button>}
            <h3 className="text-base font-semibold text-ink-primary">{g.sid ? g.name : "No supplier"}</h3>
            {!g.sid && <span className="text-label text-ink-tertiary">Set a default supplier on these products to order them here.</span>}
          </div>
          <Lines>
            <thead><tr className={HEAD}><th>Product</th><th className="text-right">Need</th><th className="text-right max-sm:hidden">Have</th><th className="text-right max-sm:hidden">On order</th><th className="text-right">Order</th><th className="max-sm:hidden">Jobs</th></tr></thead>
            <tbody className={BODY}>
              {g.rows.map((r) => (
                <tr key={r.part_id}>
                  <td><span className="block font-medium text-ink-primary">{r.name}</span>
                    <span className="block text-xs text-ink-tertiary">{[r.sku, r.stalled_days > 0 ? `waiting ${r.stalled_days} day${r.stalled_days === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ")}</span>
                    {!!r.open_drafts?.length && <span className="block text-xs text-amber-800">Already on draft {r.open_drafts.map((d) => d.po_number).filter(Boolean).join(", ")}</span>}</td>
                  <td className="text-right tabular-nums">{r.needed}</td>
                  <td className="text-right tabular-nums max-sm:hidden">{r.on_hand}</td>
                  <td className="text-right tabular-nums max-sm:hidden">{r.on_order || ""}</td>
                  <td className="text-right font-medium tabular-nums text-ink-primary">{Math.ceil(r.shortfall)}</td>
                  <td className="text-xs max-sm:hidden">{r.jobs.slice(0, 3).join(", ")}{r.jobs.length > 3 ? ` +${r.jobs.length - 3}` : ""}</td>
                </tr>
              ))}
            </tbody>
          </Lines>
        </section>
      ))}
    </SheetDrawer>
  );
}
