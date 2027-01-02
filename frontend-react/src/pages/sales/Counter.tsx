// The counter: search or scan on the left, the sale on the right with one total and one main button, and
// the receipt in the same place once it is paid.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ControlButton from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import EmptyState from "../../components/EmptyState";
import Dialog from "../../components/Dialog";
import Pager from "../../components/Pager";
import { LoadFailed } from "../../components/Sheet";
import { M } from "../../components/Shell";
import NewClientDrawer from "../../components/NewClientDrawer";
import AutoPrintPicker from "../../components/AutoPrintPicker";
import ScanButton from "../../components/ScanButton";
import UnitSerials, { unnamedUnits } from "../../components/UnitSerials";
import BinPicker from "../../components/BinPicker";
import ProductPicture, { DrawnSymbol, TradeContext } from "../../components/ProductPicture";
import ReaderCharge from "../../components/ReaderCharge";
import { SetUpCashbox } from "../../components/AccountPicker";
import { Avatar } from "../orders/look";
import { currencySymbol } from "../orders/types";
import { api, getLocationScope, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { useClientSearchState } from "../../hooks/useClientSearch";
import { useCategories, type FlatCategory } from "../../hooks/useCategories";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { useBinsEnabled } from "../../hooks/useBins";
import { autoPrintForSale } from "../../lib/autoPrint";
import { scanBeep, useWedgeScanner } from "../../lib/scanner";
import { approvalNeeded, managerApprovalDialog } from "../../lib/dialog";
import { binsBlock, binsChanged, chosen, heldAt, pickedQty, type BinPick } from "../../lib/stockBins";
import { cachedPref, loadPref, savePref } from "../../lib/userPref";
import { shopTrade } from "../../lib/productSymbol";
import { useTerminology } from "../../lib/useTerminology";
import Items, { Groups, type View } from "./Items";
import PictureCard, { usePictureCard } from "./PictureCard";
import { PlaceLine, movedText } from "./Place";
import PaymentBox from "./PaymentBox";
import { usePayment } from "./usePayment";
import { ReceiptActions } from "./Receipt";
import { signedIn, useCart, type Cart } from "./carts";
import { useNumberFieldScan } from "./fieldScan";
import { cash, lineProblem, lineTotal, newLine, qtyText, stockChip, taxLabel, withQty, type CartLine, type ClientLite, type Item, type Quote, type Till } from "./types";

// Payment goes into the cashbox used last on this device, else the branch's own cash drawer.
const LAST_ACCT = "pos_last_account";
const lastAccount = () => { try { return localStorage.getItem(LAST_ACCT) || ""; } catch { return ""; } };
const LINK = "hit44 text-label font-medium text-primary hover:underline disabled:opacity-50";
const STEP = "hit44 grid h-[32px] w-8 shrink-0 place-items-center rounded-md text-ink-secondary hover:bg-slate-50 hover:text-ink-primary disabled:opacity-40 disabled:hover:bg-transparent max-sm:h-11 max-sm:w-11";
const PAGE = 24;
const VIEW = "listview:counter";                     // tiles or list, remembered per person
type Kind = "" | "product" | "service";
// A saved sale the card reader didn't take the money for: the cart stays, locked, until it is paid.
type Pending = { id: string; number: string; total: number; due: number; cart: Cart; code: string };
type Done = { id: string; number: string; total: number; due: number; paid: boolean; change: number | null; place: string };

export default function Counter({ onFlash: flash, readerOk, onOpenSale, onTill }: {
  onFlash: (m: string) => void; readerOk: boolean; onOpenSale: (id: string) => void; onTill: (t: Till) => void;
}) {
  const { can, me, refresh: readMe } = useMe();
  const who = me?.id || "me";
  const binsOn = useBinsEnabled();
  // "Needs approval" counts as allowed here: the server asks for a manager's PIN when it is charged.
  const mayDiscount = can("can_set_discount") || me?.levels?.sale_discount === "approval";
  const mayPrice = can("can_edit_sale_price") || me?.levels?.sale_price === "approval";

  // ── where it is sold, and the cashboxes there ──
  const box = useCart(who);
  const { change, look } = box;
  const alive = useRef(true);                        // an answer that comes after this page is left is asked for again when it is back
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const scope = getLocationScope();                  // picking another one in the top bar loads the page again
  const [till, setTill] = useState<Till | null>(null);
  const [tillFailed, setTillFailed] = useState(false);
  const loadTill = useCallback((place?: string) => {
    setTillFailed(false);
    // the branch in the top bar, else the one picked here last, else what the server says; a sale that
    // is waiting for its answer keeps the branch it was sent from
    const c = look(), at = place ?? ((c.state !== "open" && c.from) || scope || c.place);
    const ask = (id?: string) => api.get<Till>(`/sales/till?today_at=${scope}${id ? `&location_id=${id}` : ""}`);
    return ask(at).then(async (t) => {
      if (!t.not_here || place || c.state !== "open") return t;
      if (!scope) { change((x) => ({ ...x, place: t.location.id })); return t; }      // the one picked here last is gone: said once
      // the top bar's branch can't sell: the one picked here last does, if it can
      return c.place && c.place !== t.location.id && t.branches.some((b) => b.id === c.place) ? { ...await ask(c.place), not_here: t.not_here } : t;
    }).then((t) => { setTill(t); onTill(t); return t; }, () => { setTillFailed(true); return null; });
  }, [change, look, onTill, scope]);
  useEffect(() => { void loadTill(); }, [loadTill]);
  async function pickPlace(id: string) {
    setBusy(true);
    const t = await loadTill(id);
    setBusy(false);
    if (t) change((c) => ({ ...c, place: t.location.id })); else flash("Couldn't open that branch. Try again.");
  }
  const here = till?.location.id || "", hereName = (till?.branches.length || 0) > 1 ? till!.location.name : "";
  const accounts = useMemo(() => till?.accounts || [], [till]);
  const mayTake = !!till?.take_payments;
  const canPay = mayTake && accounts.length > 0;
  const [accountId, setAccountId] = useState("");
  useEffect(() => {
    if (!till) return;
    setAccountId((now) => [now, lastAccount(), till.account_id || ""].find((id) => till.accounts.some((a) => a.id === id)) || "");
  }, [till]);

  // ── what is for sale ──
  const [group, setGroup] = useState("");            // "service", or a category of products or services
  const cats = useCategories("product").cats, [{ work, template }, setLater] = useState<Read>({ work: [], template: "" });
  const trade = useMemo(() => shopTrade(template, [...cats, ...work].map((c) => c.name)), [template, cats, work]);
  const kind: Kind = group === "service" || work.some((c) => c.id === group) ? "service" : group ? "product" : "", cat = group === "service" ? "" : group;
  const [view, setView] = useState<View>(() => cachedPref<{ view?: View }>(VIEW, {}).view || "tiles");
  useEffect(() => { void loadPref<{ view?: View }>(VIEW, {}).then((p) => { if (alive.current && p.view) setView(p.view); }); }, []);
  const show = (v: View) => { setView(v); savePref(VIEW, { view: v }); };
  const [q, setQ] = useState("");
  const words = useDebounced(q.trim(), 200);
  const list = useServerPage<Item>("/sales/items", { q: words, kind, category_id: cat, location_id: here }, { pageSize: PAGE, enabled: !!here });
  const shownOnce = useRef(false); if (list.rows || list.err) shownOnce.current = true;
  const itemsBox = useRef<HTMLDivElement>(null), insideBox = useCallback(() => itemsBox.current, []);
  const card = usePictureCard(list.rows || []);
  // Pictures of the items in the sale: read with them, never stored with the cart.
  const [pics, setPics] = useState<Record<string, Item>>({});
  const seePics = useCallback((its: Item[]) => setPics((m) => ({ ...m, ...Object.fromEntries(its.map((x) => [x.id, x])) })), []);

  // ── the sale ──
  const [pending, setPending] = useState<Pending | null>(null);
  const shown = pending ? pending.cart : box.cart;
  const { lines: cart, client, discount, coupon, points } = shown;
  const giftCard = pending ? pending.code : box.gift;
  const giftAgain = !pending && !!shown.gift && !giftCard;      // used before the page was reloaded; the code isn't kept
  const [showDiscount, setShowDiscount] = useState(!!discount), [showCodes, setShowCodes] = useState(!!(coupon || shown.gift || points));
  const [editing, setEditing] = useState("");        // the line whose price and discount are open
  const [done, setDone] = useState<Done | null>(null);
  const [busy, setBusy] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);   // phones: the sale is a full screen over the items
  const { held } = box;
  const [heldOpen, setHeldOpen] = useState(false);
  const waiting = !pending && shown.state !== "open";           // sent, and its answer isn't known yet
  const locked = !!pending || waiting;
  const pendingRef = useRef(false); pendingRef.current = !!pending;
  /** Why nothing can be added or changed now, or "". */
  const closed = useCallback(() => pendingRef.current ? "Finish or delete the unpaid sale first"
    : ({ open: "", sending: "This sale is being charged. Nothing was added to it.", unsure: "Check the last sale first. Nothing was added to it." })[look().state], [look]);
  // Another cart is on the screen (the next sale, a held one, another tab's): its own boxes are open.
  useEffect(() => {
    setShowDiscount(!!discount); setShowCodes(!!(coupon || shown.gift || points)); setEditing("");
  }, [shown.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  function clearSale() { if (!closed()) { box.drop(look().id); pay.reset(); payLater.reset(); } }
  const edit = (key: string, fn: (l: CartLine) => CartLine) => change((c) => ({ ...c, lines: c.lines.map((l) => (l.key === key ? fn(l) : l)) }));
  const setQty = (key: string, qty: number) => edit(key, (l) => ({ ...withQty(l, qty), serials: (l.serials || []).slice(0, Math.max(0, qty)) }));
  const setPicks = (key: string, picks: BinPick[]) => edit(key, (l) => ({ ...l, picks, qty: pickedQty(picks) || l.qty }));
  // Phone numbers are shown but not kept on the device; nor are names once a session has expired: read them again.
  const [people, setPeople] = useState<Record<string, ClientLite>>({});
  const nameOf = (c: ClientLite) => c.name || people[c.id]?.name || "Customer";
  const unnamed = [...new Set([client, ...box.held.map((h) => h.client)].filter((c) => c && !c.name && !people[c.id]).map((c) => c!.id))].join(",");
  useEffect(() => {
    for (const id of unnamed ? unnamed.split(",") : [])
      api.get<ClientLite>(`/clients/${id}`).then((c) => { if (alive.current && c.name) setPeople((m) => ({ ...m, [id]: { id, name: c.name, phone: c.phone } })); }).catch(() => undefined);
  }, [unnamed]);
  const setClient = (client: ClientLite | null) => { if (client) setPeople((m) => ({ ...m, [client.id]: client })); return change((c) => ({ ...c, client: client && { id: client.id, name: client.name } })); };
  const setDiscount = (discount: number) => change((c) => ({ ...c, discount }));
  const setCoupon = (coupon: string) => change((c) => ({ ...c, coupon }));
  const setPoints = (points: number) => change((c) => ({ ...c, points }));

  const [lit, setLit] = useState("");                // the line that just changed
  const litTimer = useRef<ReturnType<typeof setTimeout>>(), lineList = useRef<HTMLUListElement>(null);
  useEffect(() => { if (lit) lineList.current?.querySelector("[data-lit]")?.scrollIntoView?.({ block: "nearest" }); }, [lit, cart.length]);
  /** Put an item in the sale. Returns why it couldn't be, or "". */
  const add = useCallback((it: Item): string => {
    const k = it.kind === "service" ? "service" : "product", serial = it.serial || null;
    let why = closed();
    if (!why) change((c) => {
      const ex = c.lines.find((l) => l.ref_id === it.id && l.kind === k);
      if (!ex) return { ...c, from: (c.lines.length && c.from) || here, lines: [...c.lines, newLine(it, here)] };
      if (serial && (ex.serials || []).includes(serial)) { why = `${serial} is already in this sale`; return c; }      // the same phone scanned twice
      // a scanned IMEI first fills a unit still waiting for one (row tapped, then the phone scanned)
      const fills = !!serial && (ex.serials || []).length < ex.qty;
      return { ...c, lines: c.lines.map((l) => (l === ex ? { ...withQty(l, fills ? l.qty : l.qty + 1), serials: serial ? [...(l.serials || []), serial] : l.serials } : l)) };
    });
    if (why) return why;
    seePics([it]);
    setDone(null);                                   // the next customer: the last receipt makes room
    setLit(it.id); clearTimeout(litTimer.current); litTimer.current = setTimeout(() => setLit(""), 900);
    return "";
  }, [change, closed, here, seePics]);
  const addScanned = useCallback((it: Item) => { const why = add(it); scanBeep(!why); flash(why || `Added ${it.name}`); }, [add, flash]);
  // Read what is in the cart again: the stock and bins move while it waits, and with the branch.
  const refresh = useCallback(async (lines: CartLine[], at: string) => {
    const ids = [...new Set(lines.map((l) => l.ref_id))];
    if (!ids.length || !at) return;
    try {
      const r = await api.get<{ items: Item[] }>(`/sales/items?location_id=${at}&limit=200&ids=${ids.join(",")}`);
      const now = new Map((r.items || []).map((x) => [x.id, x]));
      seePics(r.items || []);
      const asked = new Set(ids);
      change((c) => ({ ...c, from: at, lines: c.lines.map((l) => {
        const it = now.get(l.ref_id);
        if (!it) return asked.has(l.ref_id) && !l.gone ? { ...l, gone: true } : l;      // archived since it was put in
        if (l.kind === "service") return l.gone ? { ...l, gone: false } : l;
        const next = { ...l, gone: false, stock: it.track_inventory === false ? null : it.qty_available ?? 0, held: l.serialized || !it.bins ? undefined : heldAt(it.bins, at) };
        // bins the till filled in follow the shelves; bins a person chose stay, and the picker says if one ran out
        return next.held && !chosen(l.picks) && JSON.stringify(next.held) !== JSON.stringify(l.held) ? withQty({ ...next, picks: undefined }, l.qty) : next;
      }) }));
      setMoved((m) => (m && m.at === at ? { ...m, ready: true } : m));
    } catch { /* the charge still checks the stock */ }
  }, [change, seePics]);
  // The sale goes on in another branch: what is different there is said once the stock and prices are read.
  const [moved, setMoved] = useState<{ cart: string; at: string; ready: boolean; prices?: number } | null>(null);
  const readAt = useCallback((at: string) => {
    const c = look();
    setMoved(c.state === "open" && c.lines.length && c.from && c.from !== at ? { cart: c.id, at, ready: false } : null);
    void refresh(c.lines, at);
  }, [look, refresh]);
  useEffect(() => { if (here) readAt(here); }, [here, readAt]);
  // a sale that kept its branch while it waited is open again: back to the branch of this device
  useEffect(() => {
    const want = scope || look().place;
    if (!locked && till && want && want !== here && till.branches.some((b) => b.id === want)) void loadTill();
  }, [locked]);   // eslint-disable-line react-hooks/exhaustive-deps

  // ── scan ──
  const [matches, setMatches] = useState<{ code: string; items: Item[] } | null>(null);
  const [miss, setMiss] = useState(false);
  const scan = useCallback(async (raw: string, fromSearch = false) => {
    const code = raw.trim();
    if (!code) return;
    // the box is emptied at once, so the next scan doesn't land behind this one; words come back below
    const back = () => { if (fromSearch) setQ((now) => now || raw); };
    if (fromSearch) setQ("");
    try {
      const r = await api.get<{ items: Item[]; sale?: { id: string; sale_number: string } | null }>(`/sales/lookup?code=${encodeURIComponent(code)}${here ? `&location_id=${here}` : ""}`);
      const items = r.items || [];
      if (items.length === 1) { addScanned(items[0]); return; }
      if (items.length > 1) { setMatches({ code, items }); return; }
      if (r.sale) { scanBeep(true); onOpenSale(r.sale.id); return; }         // the code on a receipt
      if (fromSearch) {
        // words, not a code: the one thing they find is what Enter means
        const found = await api.get<{ items: Item[]; total: number }>(`/sales/items?limit=2&q=${encodeURIComponent(code)}${kind ? `&kind=${kind}` : ""}${here ? `&location_id=${here}` : ""}`);
        if (found.total === 1) { addScanned(found.items[0]); return; }
        if (found.total > 1) { back(); return; }
      }
      scanBeep(false); back(); setMiss(true); setTimeout(() => setMiss(false), 900);
      flash(`Nothing here has the code "${code}"`);
    } catch (e: any) { scanBeep(false); back(); flash(e.message || "Couldn't look up that code"); }
  }, [addScanned, flash, here, kind, onOpenSale]);
  // a scan into a quantity box changed the line while it was typed: the sale goes back to what it was before
  const inNumber = useNumberFieldScan((c) => void scan(c), () => { const was = look(); return () => change((c) => (c.id === was.id ? was : c)); });

  // ── price: the server prices every change, and the charge sends the amount shown back ──
  const body = useMemo(() => cart.length === 0 || cart.some((l) => !(l.qty > 0)) ? null : {
    client_id: client?.id || null, discount, coupon_code: coupon.trim() || null, gift_card_code: giftCard.trim() || null, redeem_points: points || 0, location_id: here || null,
    lines: cart.map((l) => ({ kind: l.kind, ref_id: l.ref_id, description: l.description, qty: l.qty, unit_price: l.unit_price, discount: l.discount })),
  }, [cart, client, discount, coupon, giftCard, points, here]);
  const sig = body ? JSON.stringify(body) : "";
  const [quoted, setQuoted] = useState<{ sig: string; q: Quote } | null>(null);
  const [quoteErr, setQuoteErr] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    if (!body || !here) { setQuoted(null); setQuoteErr(null); return; }
    let live = true;      // a slower, older quote never overwrites a newer one
    const t = setTimeout(() => {
      api.post<Quote>("/sales/quote", body).then((r) => {
        if (!live) return;
        setQuoted({ sig, q: r }); setQuoteErr(null);
        // the price list may ask another price at this quantity; a price typed here stays
        const list = r.list_prices || [];
        const other = cart.filter((l, i) => !l.typed && list[i] != null && Math.abs(list[i]! - l.unit_price) > 0.004).length;
        setMoved((m) => (m && m.at === here && m.prices == null ? { ...m, prices: other } : m));
        if (other)
          change((c) => ({ ...c, lines: c.lines.map((l, i) => (!l.typed && list[i] != null && cart[i]?.key === l.key ? { ...l, unit_price: list[i]! } : l)) }));
      }).catch((e: any) => { if (live) setQuoteErr(e.message || "Couldn't price this sale"); });
    }, 150);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig, again, here]);
  const quote = quoted && quoted.sig === sig ? quoted.q : null;
  const subtotal = cart.reduce((s, l) => s + lineTotal(l), 0), count = cart.reduce((n, l) => n + l.qty, 0);
  const due = quote ? quote.due : Math.max(subtotal - discount, 0), total = quote ? quote.total : Math.max(subtotal - discount, 0);
  const pay = usePayment(accounts, accountId, due, !!quote);
  const payLater = usePayment(accounts, accountId, pending?.due || 0);
  const wrong = new Map(cart.map((l) => [l.key, lineProblem(l, hereName)]));
  const blocked = giftAgain || !quote || Object.keys(quote.problems || {}).length > 0 || [...wrong.values()].some(Boolean) || (binsOn && cart.some((l) => !!l.held && !!binsBlock(l.held, l.picks, l.qty)));

  // ── charge ──
  // The cart's id is its sale's key, and the cart is marked as sent on this device before it goes out. When
  // the answer gets lost the server is asked what became of that key; if it has no sale, it also refuses
  // one that arrives later. So a cart is charged once, however often it is sent, reloaded or open twice.
  const [reader, setReader] = useState<Pending | null>(null);
  const sending = useRef("");                        // the cart this page is sending now
  function finish(r: any, paid = !!r.paid) {
    pay.reset(); payLater.reset();
    setDone({ id: r.id, number: r.sale_number, total: r.total, due: r.due, paid, change: r.change_due && r.change_due > 0 ? r.change_due : null, place: hereName });
    void autoPrintForSale(r.id);                     // whatever is switched on to print when a sale is made
    list.reload(); void loadTill();
  }
  // Another person may have signed in on this device, in another tab, while this page is still the first one's.
  const [others, setOthers] = useState("");          // the unsure cart whose sale this sign-in can't be told about
  /** Make this page the counter of whoever is signed in now. The cart here stays, as it is, for the person it belongs to. */
  async function handOver() {
    setBusy(true);
    try {
      const now = await api.get<{ id: string; name?: string }>("/auth/me");
      if (now.id === who) { await checkAgain(); return; }      // the first person is back
      await readMe();
      flash(`${now.name || "Someone else"} is signed in on this device now. This is their own sale.`);
    } catch { flash("Couldn't open your own sale. Try again."); } finally { setBusy(false); }
  }
  /** Ask the server what became of a sale whose answer never came. "none": it wasn't made, and never
   *  will be. "other": another person made it; only they are told, so the cart and its key stay. */
  async function settle(id: string): Promise<"done" | "none" | "other" | "unknown"> {
    box.doubt(id);
    let r: { state: "done" | "none" | "other" | "running" | "check"; deleted?: boolean; sale?: any };
    try { r = await api.post(`/sales/sent/${id}`); } catch { return "unknown"; }      // still no connection
    if (alive.current) setOthers(r.state === "other" ? id : "");
    if (r.state === "other") return "other";
    if (!alive.current || !["done", "none", "check"].includes(r.state)) return "unknown";      // the server is still at it
    if (r.state === "none") { box.reopen(id); return "none"; }
    if (r.state === "done" && r.deleted) { box.reopen(id); flash(`Sale ${r.sale.sale_number} went through and was deleted since. Charge again only if it is still wanted.`); return "done"; }
    const here = look().id === id;                    // another tab may have shown its receipt already
    box.drop(id);
    if (!here) flash("That sale went through");
    else if (r.state === "check") { pay.reset(); list.reload(); flash("The sale went through. Its receipt is in Recent sales."); }
    else { flash(`Sale ${r.sale.sale_number} went through`); finish(r.sale); }
    return "done";
  }
  const asking = useRef(false);
  const checkAgain = async (quiet = false) => {
    const c = look();
    if (c.state === "open" || asking.current || sending.current) return;
    asking.current = true;
    if (!quiet) setBusy(true);
    const r = await settle(c.id);
    asking.current = false;
    if (!alive.current) return;
    if (!quiet) setBusy(false);
    if (r === "none") flash(c.lines.length ? "That sale wasn't made. You can charge it now." : "Your last sale before you signed out wasn't made.");
    else if (r === "unknown" && !quiet) flash("No answer yet. Try again in a moment.");
  };
  const check = useRef(checkAgain); check.current = checkAgain;
  // The page was left or reloaded while a sale was on its way: ask before anything else. Then again when
  // the connection is back, and every few seconds while the server is still at it.
  const waitingHere = waiting && sending.current !== shown.id;
  useEffect(() => { void check.current(true); }, []);
  useEffect(() => {
    if (!waitingHere) return;
    const ask = () => void check.current(true), t = setInterval(ask, 5000);
    window.addEventListener("online", ask);
    return () => { clearInterval(t); window.removeEventListener("online", ask); };
  }, [waitingHere, shown.id]);

  const working = useRef(false);                     // a second click lands before the button greys
  async function charge(how: "pay" | "later" | "reader" = "pay") {
    if (!body || !quote || blocked || working.current || locked) return;
    if (how === "pay" && canPay && quote.due > 0 && (!accountId || pay.short || pay.bad)) return;
    const unnamed = unnamedUnits(cart);
    if (unnamed.length) { flash(`Scan the IMEI / serial of each ${unnamed[0].description}`); return; }
    if (me && signedIn() && signedIn() !== who) { await handOver(); return; }      // a cart is only ever its own person's sale
    const ask = quote.approval;
    if (ask?.needed && ask.denied) { flash(ask.message || "Your role can't do this. Ask a manager."); return; }
    const out: Record<string, unknown> = {
      ...body, ...(how === "pay" && mayTake ? pay.body() : { account_id: null, cash_tendered: null }), expected_due: quote.due,
      // the charge also names each serialized unit sold and the bins it comes from
      lines: cart.map((l) => ({ kind: l.kind, ref_id: l.ref_id, description: l.description, qty: l.qty, unit_price: l.unit_price, discount: l.discount,
        ...(l.serialized ? { serials: l.serials || [] } : binsOn && l.picks?.length ? { bins: l.picks } : {}) })),
    };
    const code = giftCard;
    let seen = shown;
    working.current = true;
    try {
      let need = ask?.needed ? { message: ask.message || "This needs a manager's PIN.", action: ask.action || "sale.discount", pct: ask.requested_pct } : null;
      for (;;) {
        if (need) {
          const ok = await managerApprovalDialog({ message: need.message, action: need.action, body: out, pct: need.pct });
          if (!ok) return;
          out.approval_id = ok;
        }
        const id = box.begin(seen, out);
        if (!id) { flash("This sale changed in the meantime. Check it and charge it again."); return; }
        sending.current = id; setBusy(true);
        try {
          const r = await api.postOnce<any>("/sales", out, id);
          if (!alive.current) return;                // the cart is still marked as sent: its receipt shows when the page is back
          try { if (accountId && how === "pay") localStorage.setItem(LAST_ACCT, accountId); } catch { /* ignore */ }
          box.drop(id);
          if (how === "reader" && r.due > 0) {
            const p: Pending = { id: r.id, number: r.sale_number, total: r.total, due: r.due, cart: seen, code };
            setPending(p); setReader(p);
          } else finish(r);
          return;
        } catch (e: any) {
          if (!alive.current) return;
          // now over the limit after all: ask once, then send it again (the refused one did nothing)
          need = out.approval_id ? null : approvalNeeded(e);
          if (need) { seen = box.reopen(id); setBusy(false); continue; }
          const lost = e.status === 0 || e.status === 408 || e.status >= 500;
          // 409 and 422 may also be about the key itself (the other tab was first): the server knows
          if (lost || e.status === 409 || e.status === 422) {
            if (await settle(id) !== "none") return;
            if (!alive.current) return;
          } else box.reopen(id);
          flash(lost ? "That sale wasn't made. You can charge it now." : e.message || "Couldn't make the sale. Try again.");
          setAgain((n) => n + 1);
          if (e.status === 409 || binsChanged(e)) { void refresh(cart, here); list.reload(); }
          return;
        }
      }
    } finally { sending.current = ""; working.current = false; setBusy(false); }
  }

  const paidKey = useRef({ sig: "", key: "" });
  const lostChange = useRef<number | null>(null);    // the change of a payment whose answer got lost
  async function takePending() {
    if (!pending || working.current || payLater.short || payLater.bad || !accountId) return;
    const p = pending, paid = (due: number, change: number | null) => { setPending(null); finish({ id: p.id, sale_number: p.number, total: p.total, due, change_due: change }, true); };
    working.current = true; setBusy(true);
    try {
      const b = payLater.body(), s = p.id + JSON.stringify(b);
      if (paidKey.current.sig !== s) paidKey.current = { sig: s, key: idempotencyKey() };
      const r = await api.postOnce<{ due: number; change_due: number | null }>(`/sales/${p.id}/pay`, b, paidKey.current.key);
      paid(r.due, r.change_due);
    } catch (e: any) {
      // it may be paid already: by a request whose answer got lost, or by somebody else
      const lost = e.status === 0 || e.status === 408 || e.status >= 500;
      if (lost) lostChange.current = payLater.change;
      if (lost || e.status === 409) {
        const now = await api.get<{ paid: boolean; voided_at?: string | null }>(`/sales/${p.id}`).catch(() => null);
        if (now?.voided_at) { setPending(null); flash(`Sale ${p.number} was deleted`); return; }
        if (now?.paid) { paid(p.due, lostChange.current); return; }
      }
      flash(e.message || "Couldn't take the payment");
    } finally { working.current = false; setBusy(false); }
  }
  async function deletePending() {
    if (!pending) return;
    setBusy(true);
    try { await api.del(`/sales/${pending.id}?reason=${encodeURIComponent("Not paid")}`); flash(`Sale ${pending.number} deleted. The items are still in the sale.`); box.putBack(pending.cart, pending.code); setPending(null); list.reload(); void refresh(cart, here); }
    catch (e: any) { flash(e.message || "Couldn't delete the sale"); } finally { setBusy(false); }
  }

  // ── hold ──
  function hold() { if (box.hold()) { pay.reset(); flash("Sale on hold"); } }
  async function resume(h: Cart) {
    const got = box.resume(h.id);
    if (!got) { flash(closed() || "That sale was opened or removed in another tab"); return; }
    pay.reset(); setDone(null); setHeldOpen(false);
    const at = scope ? "" : got.place || got.from;    // the top bar's branch is the place, also for a sale put aside elsewhere
    if (at && at !== here) await pickPlace(at); else readAt(here);
  }
  const drop = (h: Cart) => { box.dropHeld(h.id); if (held.length <= 1) setHeldOpen(false); };

  // ── customer ──
  const [clientQ, setClientQ] = useState(""), [finding, setFinding] = useState(false), [adding, setAdding] = useState(false);
  const { items: found, state: search, retry } = useClientSearchState<ClientLite>(clientQ, finding && !client, 6);

  useWedgeScanner((c) => void scan(c), { enabled: !reader && !adding && !matches && !heldOpen });
  const next = () => { setDone(null); setCartOpen(false); };

  const figure = (label: string, value: string) => <div className="flex items-center justify-between text-label"><span className="text-ink-secondary">{label}</span><span className="tabular-nums text-ink-primary">{value}</span></div>;
  const problem = (m?: string) => (m ? <p role="alert" className="text-label text-rose-600">{m}</p> : null);
  const rows = list.rows || [];
  const taxes = (quote?.taxes || []).filter((t) => t.amount), countText = count ? `${qtyText(count)} ${count === 1 ? "item" : "items"}` : "";
  const free = !!quote && quote.due <= 0;            // nothing left to pay (a gift card, or a discount)
  const main = !canPay || free ? `Save sale${quote ? ` ${cash(quote.due)}` : ""}` : quote ? `Charge ${cash(quote.due)}` : "Charge";
  const mainOff = busy || locked || blocked || (canPay && !free && (!accountId || pay.short || pay.bad));

  return (<TradeContext.Provider value={trade}>{shownOnce.current && <Later onRead={setLater} />}
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <div ref={itemsBox} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-6 py-4 max-sm:px-4">
          <div className="form-sheet flex flex-wrap items-center gap-2.5">
            <div className="relative min-w-[180px] max-w-md flex-1 max-sm:max-w-none">
              <M n="search" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
              <input autoFocus={typeof window !== "undefined" && window.innerWidth >= 768} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search or scan" placeholder="Search or scan"
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void scan(q, true); } if (e.key === "Escape") setQ(""); }}
                aria-invalid={miss || undefined} className="glass-input w-full !pl-9" />
            </div>
            <ScanButton onScan={(c) => void scan(c)} title="Scan with the camera" />
            <div className="ml-auto"><ViewSwitch label="Show items as" value={view} onChange={show} tight views={[{ id: "tiles", label: "Tiles", icon: "grid_view" }, { id: "list", label: "List", icon: "table_rows" }]} /></div>
          </div>
          <Groups cats={cats} work={till?.services ? work : []} value={group} services={!!till?.services} onPick={setGroup} />

          {tillFailed && !till ? <LoadFailed what="the counter" onRetry={() => void loadTill()} /> : list.err ? <LoadFailed what="products and services" onRetry={list.reload} /> : (
            <section aria-label="Items" className={view === "list" || rows.length === 0 && list.rows ? "overflow-hidden rounded-lg bg-white shadow-control" : "space-y-3"}>
              {list.rows && rows.length === 0
                ? <EmptyState icon={<M n={words || cat ? "search_off" : "inventory_2"} c="text-lg" />} title={words ? `Nothing matches "${words}"` : cat ? "Nothing in this category" : "Nothing to sell yet"}
                    body={words ? "Check the spelling, or scan the barcode." : cat ? "Pick another category." : "Products and services from the Catalog show here."} />
                : <div {...card.on}><Items rows={list.rows} view={view} place={hereName} count={(it) => cart.find((l) => l.ref_id === it.id && l.kind === (it.kind || "product"))?.qty || 0}
                    onAdd={(it) => { const why = add(it); if (why) { scanBeep(false); flash(why); } }} /></div>}
              {list.total > PAGE && <Pager total={list.total} page={list.page} pageSize={PAGE} onPage={list.setPage} noun="items" sheet />}
            </section>)}
        </div>
        {/* phones: the total and the way to pay, always in reach */}
        <div className="flex items-center gap-3 border-t border-hairline bg-white px-4 py-3 md:hidden">
          <span className="min-w-0 flex-1"><span className="block text-xs text-ink-tertiary">{done ? done.number : countText || "No items yet"}</span>
            <span className="block text-lg font-semibold tabular-nums text-ink-primary">{cash(done ? done.total : pending ? pending.due : total)}</span></span>
          <ControlButton touch variant="main" onClick={() => setCartOpen(true)} disabled={!cart.length && !done && !pending}>{done ? "Receipt" : canPay ? "Review and pay" : "Review sale"}</ControlButton>
        </div>
      </div>

      <aside aria-label="Current sale" onKeyDownCapture={inNumber}
        className={`w-[340px] shrink-0 flex-col border-l border-hairline bg-white lg:w-[380px] max-md:w-full max-md:border-0 ${cartOpen ? "flex max-md:fixed max-md:inset-0 max-md:z-[60]" : "hidden md:flex"}`}>
        <div className="flex min-h-[54px] items-center gap-3 border-b border-hairline px-5 py-2 max-sm:px-4">
          <div className="min-w-0"><div className="flex items-baseline gap-2 whitespace-nowrap"><h2 className="text-base font-semibold text-ink-primary">{done ? "Receipt" : "Sale"}</h2>{!done && count > 0 && <span data-testid="sale-count" className="text-xs tabular-nums text-ink-tertiary">{countText}</span>}</div>
            {!done && till && <PlaceLine till={till} scope={scope} disabled={locked || busy} onPick={(id) => void pickPlace(id)} />}</div>
          <span className="ml-auto flex shrink-0 items-center gap-3">
            {held.length > 0 && !pending && <button type="button" onClick={() => setHeldOpen(true)} disabled={busy || waiting} className={`${LINK} whitespace-nowrap`}>{held.length} on hold</button>}
            {cart.length > 0 && !pending && !done && <button type="button" onClick={clearSale} disabled={busy || waiting} className="hit44 text-label font-medium text-ink-secondary enabled:hover:text-ink-primary disabled:opacity-50">Clear</button>}
            <button type="button" onClick={() => setCartOpen(false)} aria-label="Back to items" className="hit44 grid h-9 w-9 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 md:hidden"><M n="close" c="text-base" /></button>
          </span>
        </div>

        {done ? (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5 max-sm:px-4">
              <div>
                <p className="flex items-center gap-2 text-sm font-medium text-ink-primary"><M n={done.paid ? "check_circle" : "schedule"} c={`text-lg ${done.paid ? "text-emerald-600" : "text-amber-700"}`} />{done.paid ? `Sale ${done.number} is paid` : `Sale ${done.number} is saved, not paid`}</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink-primary">{cash(done.paid ? done.total : done.due)}{!done.paid && <span className="text-sm font-normal text-ink-secondary"> to pay</span>}</p>
                {done.place && <p className="text-xs text-ink-tertiary">{done.place}</p>}
              </div>
              {done.change != null && <div data-testid="receipt-change" className="flex items-baseline justify-between border-y border-hairline py-3"><span className="text-sm font-medium text-ink-primary">Give change</span><span className="text-lg font-semibold tabular-nums text-emerald-700">{cash(done.change)}</span></div>}
              {!done.paid && <p data-testid="receipt-unpaid" className="text-sm text-amber-800">Nothing was charged. Take the payment from Recent sales when the customer pays.</p>}
              <ReceiptActions key={done.id} saleId={done.id} onFlash={flash} beside={<AutoPrintPicker event="sale" />} />
            </div>
            <div className="flex items-center gap-2.5 border-t border-hairline px-5 py-3.5 max-sm:px-4">
              <ControlButton touch variant="main" onClick={next}>Next sale</ControlButton>
              <ControlButton touch onClick={() => onOpenSale(done.id)}>Open sale</ControlButton>
            </div>
          </div>
        ) : (<>
          <div className="form-sheet border-b border-hairline px-5 py-2.5 max-sm:px-4">
            {client ? (
              <div className="flex min-h-[34px] items-center gap-2.5"><Avatar name={nameOf(client)} size={28} />
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{nameOf(client)}</span>{people[client.id]?.phone && <span className="block text-xs tabular-nums text-ink-tertiary">{people[client.id].phone}</span>}</span>
                {!locked && <button type="button" onClick={() => { setClient(null); setClientQ(""); }} className={LINK}>Change</button>}</div>
            ) : (
              <div className="relative">
                <M n="person" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
                <input value={clientQ} onChange={(e) => { setClientQ(e.target.value); setFinding(true); }} onFocus={() => setFinding(true)} onKeyDown={(e) => { if (e.key === "Escape") setFinding(false); }}
                  autoComplete="off" disabled={locked} aria-label="Customer" placeholder="Customer (optional)" className="glass-input w-full !pl-9" />
                {finding && (<>
                  <div className="fixed inset-0 z-[9]" aria-hidden="true" onClick={() => setFinding(false)} />
                  <div className="absolute inset-x-0 z-10 mt-1 max-h-72 overflow-y-auto rounded-lg bg-white p-1.5 shadow-clay-drawer ring-1 ring-[rgb(var(--c-hairline))]">
                    {search === "failed" ? <div role="alert" className="px-2.5 py-2 text-label text-rose-600">Couldn't search, <button type="button" onClick={retry} className={LINK}>try again</button></div>
                      : found.length === 0 && search === "searching" ? <div className="px-2.5 py-2 text-label text-ink-tertiary">Searching…</div>
                      : clientQ.trim() && found.length === 0 && <div className="px-2.5 py-2 text-label text-ink-tertiary">No customer matches "{clientQ.trim()}"</div>}
                    {found.map((r) => <button key={r.id} type="button" onClick={() => { setClient(r); setFinding(false); }} className="flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm hover:bg-slate-50"><Avatar name={r.name} size={24} /><span className="truncate font-medium text-ink-primary">{r.name}</span><span className="ml-auto text-xs tabular-nums text-ink-tertiary">{r.phone}</span></button>)}
                    <button type="button" onClick={() => { setAdding(true); setFinding(false); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm font-medium text-primary hover:bg-slate-50"><M n="person_add" c="text-base" />+ Customer{clientQ.trim() ? ` "${clientQ.trim()}"` : ""}</button>
                  </div></>)}
              </div>)}
          </div>

          {moved?.ready && moved.cart === shown.id && moved.at === here && cart.length > 0 && !locked && (
            <div role="status" className="flex items-start gap-2 border-b border-hairline bg-slate-50 px-5 py-2 text-label text-ink-primary max-sm:px-4"><span className="min-w-0 flex-1">{movedText(till!.location.name, cart, moved.prices)}</span>
              <button type="button" aria-label="Close this note" onClick={() => setMoved(null)} className="hit44 text-ink-tertiary hover:text-ink-primary"><M n="close" c="text-sm" /></button></div>)}
          <div className="min-h-0 flex-1 overflow-y-auto">
            {cart.length === 0 ? <EmptyState icon={<DrawnSymbol name="cart" size={40} line={1.1} className="text-primary" />} title="No items yet" body="Tap an item, or scan its barcode." /> : (
              <ul ref={lineList} className="divide-y divide-[rgb(var(--c-hairline))]">
                {cart.map((l) => (
                  <li key={l.key} data-testid="cart-line" data-lit={lit === l.ref_id || undefined} className={`flex gap-3 px-5 py-2 transition-colors duration-300 max-sm:px-4 ${lit === l.ref_id ? "bg-blue-50" : ""}`}>
                    <ProductPicture of={{ name: l.description, kind: l.kind, category: pics[l.ref_id]?.category, image_data: pics[l.ref_id]?.image_data }} size="line" />
                    <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-3">
                      <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink-primary" title={l.description}>{l.description}</span>
                      <span className="text-sm font-medium tabular-nums text-ink-primary">{cash(lineTotal(l))}</span>
                    </div>
                    <div className="mt-1 flex items-center gap-2">
                      <div className="flex items-center rounded-md bg-white shadow-control">
                        <button type="button" aria-label="Decrease quantity" disabled={locked || l.qty <= 1} onClick={() => setQty(l.key, l.qty - 1)} className={STEP}><M n="remove" c="text-sm" /></button>
                        <input type="number" min={0} step={l.whole ? 1 : "any"} inputMode={l.whole ? "numeric" : "decimal"} aria-label={`Quantity of ${l.description}`} disabled={locked} value={l.qty || ""} onFocus={(e) => e.target.select()}
                          onChange={(e) => setQty(l.key, Math.max(0, Number(e.target.value) || 0))} className="h-[32px] w-11 bg-transparent text-center text-sm font-medium tabular-nums text-ink-primary outline-none focus-visible:ring-2 focus-visible:ring-primary/30" />
                        <button type="button" aria-label="Increase quantity" disabled={locked} onClick={() => setQty(l.key, l.qty + 1)} className={STEP}><M n="add" c="text-sm" /></button>
                      </div>
                      {mayDiscount || mayPrice
                        ? <button type="button" disabled={locked} aria-expanded={editing === l.key} aria-label={`Change price of ${l.description}`} onClick={() => setEditing(editing === l.key ? "" : l.key)} className="hit44 min-w-0 truncate text-label tabular-nums text-ink-secondary underline decoration-slate-300 underline-offset-2 hover:text-primary">{cash(l.unit_price)} each{l.discount ? `, ${qtyText(l.discount)}% off` : ""}</button>
                        : <span className="min-w-0 truncate text-label tabular-nums text-ink-tertiary">{cash(l.unit_price)} each</span>}
                      <button type="button" aria-label="Remove item" title="Remove item" disabled={locked} onClick={() => change((c) => ({ ...c, lines: c.lines.filter((x) => x.key !== l.key) }))} className={`${STEP} -mr-2 ml-auto !text-ink-tertiary hover:!bg-rose-50 hover:!text-rose-600 focus-visible:!text-rose-600`}><M n="close" c="text-sm" /></button>
                    </div>
                    {editing === l.key && !locked && (
                      <div className="form-sheet mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
                        {mayPrice && <label className="flex items-center gap-2 text-label text-ink-secondary">Price
                          <input type="number" min={0} step="any" inputMode="decimal" aria-label={`Price of ${l.description}`} value={l.unit_price || ""} placeholder="0" onChange={(e) => edit(l.key, (x) => ({ ...x, typed: true, unit_price: Math.max(0, Number(e.target.value) || 0) }))} className="glass-input w-24 text-right tabular-nums" /></label>}
                        {mayDiscount && <label className="flex items-center gap-2 text-label text-ink-secondary">% off
                          <input type="number" min={0} max={100} step="any" inputMode="decimal" aria-label={`Percent off ${l.description}`} value={l.discount || ""} placeholder="0" onChange={(e) => edit(l.key, (x) => ({ ...x, discount: Math.min(100, Math.max(0, Number(e.target.value) || 0)) }))} className="glass-input w-16 text-right tabular-nums" /></label>}
                      </div>)}
                    {wrong.get(l.key) && <p role="alert" className="mt-1 text-label text-rose-600">{wrong.get(l.key)}</p>}
                    {l.serialized && <UnitSerials partId={l.ref_id} need={l.qty} value={l.serials || []} label={l.description} onChange={(v) => edit(l.key, (x) => ({ ...x, serials: v }))} disabled={locked} showBins={binsOn} locationId={here} />}
                    {binsOn && l.held && <BinPicker folded held={l.held} picks={l.picks || []} qty={l.qty} label={l.description} onChange={(v) => setPicks(l.key, v)} disabled={locked} />}
                    </div>
                  </li>))}
              </ul>)}
          </div>

          <div className="max-h-[70%] shrink-0 space-y-2.5 overflow-y-auto border-t border-slate-200 bg-slate-50 px-5 py-3.5 max-sm:px-4">
            {pending ? (
              <div data-testid="pending-sale" className="space-y-3">
                <p className="text-sm text-amber-800">Sale {pending.number} isn't paid yet. The items stay here until it is.</p>
                <div className="flex items-baseline justify-between"><span className="text-sm font-medium text-ink-primary">To pay</span><span className="text-lg font-semibold tabular-nums text-ink-primary">{cash(pending.due)}</span></div>
                {canPay && <PaymentBox pay={payLater} picked={accountId} onPick={setAccountId} due={pending.due} disabled={busy} onEnter={() => void takePending()} />}
                {mayTake && accounts.length === 0 && <SetUpCashbox option="cash" onCreated={() => void loadTill()} />}
                <div className="flex flex-wrap items-center gap-2.5">
                  {canPay && <ControlButton touch variant="main" onClick={takePending} busy={busy} disabled={!accountId || payLater.short || payLater.bad} className="tabular-nums">Take payment {cash(pending.due)}</ControlButton>}
                  {readerOk && <ControlButton touch onClick={() => setReader(pending)} disabled={busy}>Try the card again</ControlButton>}
                  {can("can_delete_sales") && <ControlButton touch onClick={deletePending} disabled={busy} className="enabled:text-rose-600">Delete sale</ControlButton>}
                </div>
              </div>
            ) : (<>
              {quote && (quote.discount_total > 0 || taxes.length > 0) && figure("Items", cash(quote.subtotal))}
              {!!quote?.coupon && figure("Coupon", `−${cash(quote.coupon)}`)}
              {!!quote?.loyalty && figure("Loyalty points", `−${cash(quote.loyalty)}`)}
              {taxes.map((t) => <div key={`${t.name}-${t.rate}-${t.mode}`}>{figure(taxLabel(t.name, t.rate, t.mode === "included"), cash(t.amount))}</div>)}
              {mayDiscount && showDiscount && (
                <div className="form-sheet flex items-center justify-between gap-3"><label htmlFor="pos-discount" className="text-label text-ink-secondary">Discount ({currencySymbol()})</label>
                  <input id="pos-discount" type="number" min={0} step="any" inputMode="decimal" value={discount || ""} placeholder="0" disabled={locked} onChange={(e) => setDiscount(Math.max(0, Number(e.target.value) || 0))} className="glass-input w-28 text-right tabular-nums" /></div>)}
              {(showCodes || giftAgain) && (
                <div className="form-sheet space-y-2">
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-coupon" className="text-label text-ink-secondary">Coupon code</label><input id="pos-coupon" value={coupon} disabled={locked} onChange={(e) => setCoupon(e.target.value.toUpperCase())} className="glass-input w-40" /></div>
                  {problem(quote?.problems.coupon)}
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-gift" className="text-label text-ink-secondary">Gift card</label><input id="pos-gift" value={giftCard} disabled={locked} onChange={(e) => box.setGift(e.target.value.toUpperCase())} placeholder="GC-XXXX-XXXX" className="glass-input w-52" /></div>
                  {giftAgain && !waiting ? <p role="alert" className="text-label text-amber-800">Enter the gift card code again. It isn't kept on this device. <button type="button" onClick={() => box.setGift("")} className={LINK}>Go without it</button></p> : problem(quote?.problems.gift_card)}
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-points" className="text-label text-ink-secondary">Loyalty points</label><input id="pos-points" type="number" min={0} value={points || ""} placeholder="0" title={client ? undefined : "Add the customer first"} onChange={(e) => setPoints(Math.max(0, Number(e.target.value) || 0))} disabled={!client || locked} className="glass-input w-28 text-right tabular-nums disabled:opacity-50" /></div>
                  {problem(quote?.problems.loyalty)}
                </div>)}
              {cart.length > 0 && (!showCodes || (mayDiscount && !showDiscount)) && <div className="flex flex-wrap gap-x-5">
                {mayDiscount && !showDiscount && <button type="button" onClick={() => setShowDiscount(true)} className={LINK}>Discount</button>}
                {!showCodes && <button type="button" onClick={() => setShowCodes(true)} className={LINK}>Coupon, gift card or points</button>}
              </div>}
              <div className="flex items-baseline justify-between"><span className="min-w-0 truncate text-sm font-medium text-ink-primary">Total{hereName && <span className="text-xs font-normal text-ink-tertiary"> at {hereName}</span>}</span><span data-testid="sale-total" className="text-2xl font-semibold leading-8 tabular-nums text-ink-primary">{cash(total)}</span></div>
              {!!quote?.gift_card && <>{figure("Gift card pays", `−${cash(quote.gift_card)}`)}{figure("To pay", cash(quote.due))}</>}
              {canPay && cart.length > 0 && !free && <PaymentBox pay={pay} picked={accountId} onPick={setAccountId} due={due} disabled={busy || waiting} onEnter={() => void charge()} />}
              {till && mayTake && accounts.length === 0 && <SetUpCashbox option="cash" onCreated={() => void loadTill()} />}
              {problem(quoteErr || undefined)}
              {waitingHere && others === shown.id && <div role="alert" className="text-sm text-amber-800">This sale was started by someone else. They have to sign in to check it. <button type="button" onClick={() => void handOver()} disabled={busy} className={LINK}>Start my own sale</button></div>}
              {waitingHere && others !== shown.id && <div role="alert" className="text-sm text-amber-800">{shown.state === "sending" ? "This sale is being charged, maybe in another tab." : "The connection dropped before the answer came, so this sale may have gone through."} Check before charging again. <button type="button" onClick={() => void checkAgain()} disabled={busy} className={LINK}>Check now</button></div>}
              {quote?.approval?.needed && <p className="text-label text-ink-tertiary">{quote.approval.denied ? quote.approval.message : "Needs a manager's PIN"}</p>}
              <div className="flex flex-wrap items-center gap-2.5">
                <ControlButton touch variant="main" onClick={() => void charge()} busy={busy} disabled={mainOff} className="min-w-[132px] flex-[3_0_auto] tabular-nums">{busy ? "One moment…" : main}</ControlButton>
                {canPay && !free && <ControlButton touch className="flex-[1_0_auto]" onClick={() => void charge("later")} disabled={busy || waiting || blocked} title="Save the sale now and take the payment later">Pay later</ControlButton>}
                <ControlButton touch className="flex-[1_0_auto]" onClick={hold} disabled={busy || waiting || !cart.length} title="Put this sale aside on this device and serve someone else">Hold</ControlButton>
                {readerOk && <ControlButton touch className="flex-[1_0_auto]" onClick={() => void charge("reader")} disabled={busy || waiting || blocked || free || pay.split}>Charge on reader</ControlButton>}
              </div>
            </>)}
          </div>
        </>)}
      </aside>

      {card.shown && !cartOpen && <PictureCard shown={card.shown} who={who} place={till?.location.name} bins={binsOn} inside={insideBox} />}
      {matches && <MatchPicker code={matches.code} items={matches.items} onPick={(m) => { addScanned(m); setMatches(null); setQ(""); }} onClose={() => setMatches(null)} />}
      {heldOpen && (
        <Dialog size="form" title="Sales on hold" sub="Kept on this device for two days" onClose={() => setHeldOpen(false)}>
          <ul className="divide-y divide-[rgb(var(--c-hairline))] border-y border-hairline">
            {held.map((h) => (
              <li key={h.id} className="flex items-center gap-3 py-2.5">
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{h.client ? nameOf(h.client) : h.lines[0]?.description}</span>
                  <span className="block text-xs tabular-nums text-ink-tertiary">{h.lines.length} {h.lines.length === 1 ? "line" : "lines"}, {cash(h.lines.reduce((s, l) => s + lineTotal(l), 0) - h.discount)}</span></span>
                <ControlButton onClick={() => resume(h)}>Open</ControlButton>
                <button type="button" aria-label="Remove this sale" title="Remove this sale" onClick={() => drop(h)} className={STEP}><M n="close" c="text-sm" /></button>
              </li>))}
          </ul>
        </Dialog>)}
      {readerOk && reader && <ReaderCharge saleId={reader.id} amount={reader.due} accountId={accounts.find((a) => a.id === accountId && a.payment_option !== "cash")?.id} title={`Sale ${reader.number}`}
        onApproved={() => undefined}
        onClose={(c) => {
          const p = reader;
          setReader(null);
          if (c?.status === "succeeded") { setPending(null); finish({ id: p.id, sale_number: p.number, total: p.total, due: p.due, change_due: null }, true); }
          else flash(`Sale ${p.number} wasn't paid. Try the card again or take payment another way.`);
        }} />}
      {adding && <NewClientDrawer asks prefillName={clientQ.trim()} onClose={() => setAdding(false)} onUse={(c) => { setClient(c); setAdding(false); setClientQ(""); }} onCreated={(c) => { setClient(c); setAdding(false); setClientQ(""); flash(`${c.name} added to the sale`); }} />}
    </div>
  </TradeContext.Provider>);
}

// The groups of services and the shop's trade: the first list doesn't wait for them, they are read after it.
type Read = { work: FlatCategory[]; template: string };
function Later({ onRead }: { onRead: (x: Read) => void }) {
  const work = useCategories("service").cats, template = useTerminology().key;
  useEffect(() => { onRead({ work, template }); }, [work, template, onRead]);
  return null;
}

// Several products share the scanned code: let the cashier pick the right one.
function MatchPicker({ code, items, onPick, onClose }: { code: string; items: Item[]; onPick: (m: Item) => void; onClose: () => void }) {
  return (
    <Dialog size="form" z={70} title="Which product?" label="Choose a product" onClose={onClose} sub={`${items.length} products have the code ${code}`}>
      <ul className="max-h-80 divide-y divide-[rgb(var(--c-hairline))] overflow-y-auto border-y border-hairline">
        {items.map((m) => (
          <li key={m.id}><button type="button" onClick={() => onPick(m)} className="flex w-full items-center gap-3 py-2.5 text-left hover:bg-slate-50">
            <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{m.name}</span>
              <span className="block truncate text-xs text-ink-tertiary">{[m.sku && `SKU ${m.sku}`, m.barcode && `Barcode ${m.barcode}`, stockChip(m.qty_available, m.low_stock, m.track_inventory !== false).label].filter(Boolean).join(", ")}</span></span>
            <span className="text-sm font-medium tabular-nums text-ink-primary">{cash(m.sell_price)}</span>
          </button></li>))}
      </ul>
    </Dialog>
  );
}
