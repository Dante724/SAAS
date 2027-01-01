// The counter: search or scan on the left, the sale on the right with one total and one main button, and
// the receipt in the same place once it is paid.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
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
import ReaderCharge from "../../components/ReaderCharge";
import { SetUpCashbox } from "../../components/AccountPicker";
import { Avatar } from "../orders/look";
import { currencySymbol } from "../orders/types";
import { api, getLocationScope, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { useClientSearch } from "../../hooks/useClientSearch";
import { useCategories } from "../../hooks/useCategories";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { useBinsEnabled } from "../../hooks/useBins";
import { autoPrintForSale } from "../../lib/autoPrint";
import { scanBeep, useWedgeScanner } from "../../lib/scanner";
import { approvalNeeded, managerApprovalDialog } from "../../lib/dialog";
import { binsBlock, binsChanged, chosen, heldAt, pickedQty, type BinPick } from "../../lib/stockBins";
import PaymentBox from "./PaymentBox";
import { usePayment } from "./usePayment";
import { ReceiptActions } from "./Receipt";
import { heldCarts, keepCart, loadCart, saveHeld, type HeldCart } from "./carts";
import { useNumberFieldScan } from "./fieldScan";
import { cash, lineProblem, lineTotal, newLine, qtyText, stockChip, taxLabel, withQty, type CartLine, type ClientLite, type Item, type Quote, type Till } from "./types";

// Payment goes into the cashbox used last on this device, else the branch's own cash drawer.
const LAST_ACCT = "pos_last_account";
const lastAccount = () => { try { return localStorage.getItem(LAST_ACCT) || ""; } catch { return ""; } };
const LINK = "hit44 text-label font-medium text-primary hover:underline disabled:opacity-50";
const STEP = "hit44 grid h-[32px] w-8 shrink-0 place-items-center rounded-md text-ink-secondary hover:bg-slate-50 hover:text-ink-primary disabled:opacity-40 disabled:hover:bg-transparent max-sm:h-11 max-sm:w-11";
const PAGE = 24;
type Kind = "" | "product" | "service";
// A saved sale the card reader didn't take the money for: the cart stays, locked, until it is paid.
type Pending = { id: string; number: string; due: number };
type Done = { id: string; number: string; total: number; due: number; paid: boolean; change: number | null };

export default function Counter({ onFlash: flash, readerOk, onOpenSale, onTill }: {
  onFlash: (m: string) => void; readerOk: boolean; onOpenSale: (id: string) => void; onTill: (t: Till) => void;
}) {
  const { can, me } = useMe();
  const who = me?.id || "me";
  const binsOn = useBinsEnabled();
  // "Needs approval" counts as allowed here: the server asks for a manager's PIN when it is charged.
  const mayDiscount = can("can_set_discount") || me?.levels?.sale_discount === "approval";
  const mayPrice = can("can_edit_sale_price") || me?.levels?.sale_price === "approval";

  // ── where it is sold, and the cashboxes there ──
  const [place, setPlace] = useState("");            // a branch picked here; "" = what the server says
  const [till, setTill] = useState<Till | null>(null);
  const [tillFailed, setTillFailed] = useState(false);
  const loadTill = useCallback(() => {
    setTillFailed(false);
    return api.get<Till>(`/sales/till?today_at=${getLocationScope() || ""}${place ? `&location_id=${place}` : ""}`).then((t) => { setTill(t); onTill(t); }).catch(() => setTillFailed(true));
  }, [place, onTill]);
  useEffect(() => { void loadTill(); }, [loadTill]);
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
  const [kind, setKind] = useState<Kind>("");
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const words = useDebounced(q.trim(), 200);
  const list = useServerPage<Item>("/sales/items", { q: words, kind, category_id: cat, location_id: here }, { pageSize: PAGE, enabled: !!here });
  const cats = useCategories(kind === "service" ? "service" : "product").cats;

  // ── the sale ──
  const [saved] = useState(() => loadCart(who));
  const [cart, setCart] = useState<CartLine[]>(saved?.lines || []);
  const [client, setClient] = useState<ClientLite | null>(saved?.client || null);
  const [discount, setDiscount] = useState(saved?.discount || 0);
  const [coupon, setCoupon] = useState(saved?.coupon || ""), [giftCard, setGiftCard] = useState(saved?.giftCard || ""), [points, setPoints] = useState(saved?.points || 0);
  const [showDiscount, setShowDiscount] = useState(!!saved?.discount), [showCodes, setShowCodes] = useState(!!(saved?.coupon || saved?.giftCard || saved?.points));
  const [editing, setEditing] = useState("");        // the line whose price and discount are open
  const [pending, setPending] = useState<Pending | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [busy, setBusy] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);   // phones: the sale is a full screen over the items
  const [held, setHeld] = useState<HeldCart[]>(() => heldCarts(who));
  const [heldOpen, setHeldOpen] = useState(false);
  const locked = !!pending;
  const lockedRef = useRef(false); lockedRef.current = locked;
  const snapshot = { lines: cart, client: client && { id: client.id, name: client.name }, discount, coupon, giftCard, points, place };
  const shot = JSON.stringify(snapshot);
  useEffect(() => { keepCart(who, locked ? null : JSON.parse(shot)); }, [who, shot, locked]);

  function clearSale() {
    setCart([]); setClient(null); setDiscount(0); setCoupon(""); setGiftCard(""); setPoints(0); setShowDiscount(false); setShowCodes(false); setEditing("");
    pay.reset(); payLater.reset(); setUnsure(false);
  }
  const edit = (key: string, fn: (l: CartLine) => CartLine) => setCart((c) => c.map((l) => (l.key === key ? fn(l) : l)));
  const setQty = (key: string, qty: number) => edit(key, (l) => ({ ...withQty(l, qty), serials: (l.serials || []).slice(0, Math.max(0, qty)) }));
  const setPicks = (key: string, picks: BinPick[]) => edit(key, (l) => ({ ...l, picks, qty: pickedQty(picks) || l.qty }));

  const [lit, setLit] = useState("");                // the line that just changed
  const litTimer = useRef<ReturnType<typeof setTimeout>>();
  const add = useCallback((it: Item) => {
    if (lockedRef.current) { flash("Finish or delete the unpaid sale first"); return; }
    const k = it.kind === "service" ? "service" : "product", serial = it.serial || null;
    setDone(null);                                   // the next customer: the last receipt makes room
    setCart((c) => {
      const ex = c.find((l) => l.ref_id === it.id && l.kind === k);
      if (!ex) return [...c, newLine(it, here)];
      if (serial && (ex.serials || []).includes(serial)) return c;            // the same phone scanned twice
      // a scanned IMEI first fills a unit still waiting for one (row tapped, then the phone scanned)
      const fills = !!serial && (ex.serials || []).length < ex.qty;
      return c.map((l) => (l === ex ? { ...withQty(l, fills ? l.qty : l.qty + 1), serials: serial ? [...(l.serials || []), serial] : l.serials } : l));
    });
    setLit(it.id); clearTimeout(litTimer.current); litTimer.current = setTimeout(() => setLit(""), 900);
  }, [here, flash]);
  // Read what is in the cart again: the stock and bins move while it waits, and with the branch.
  const refresh = useCallback(async (lines: CartLine[], at: string) => {
    const ids = [...new Set(lines.map((l) => l.ref_id))];
    if (!ids.length || !at) return;
    try {
      const r = await api.get<{ items: Item[] }>(`/sales/items?location_id=${at}&limit=200&ids=${ids.join(",")}`);
      const now = new Map((r.items || []).map((x) => [x.id, x]));
      setCart((c) => c.map((l) => {
        const it = now.get(l.ref_id);
        if (!it || l.kind === "service") return l;
        const next = { ...l, stock: it.track_inventory === false ? null : it.qty_available ?? 0, held: l.serialized || !it.bins ? undefined : heldAt(it.bins, at) };
        // bins the till filled in follow the shelves; bins a person chose stay, and the picker says if one ran out
        return next.held && !chosen(l.picks) && JSON.stringify(next.held) !== JSON.stringify(l.held) ? withQty({ ...next, picks: undefined }, l.qty) : next;
      }));
    } catch { /* the charge still checks the stock */ }
  }, []);
  useEffect(() => { if (here) void refresh(cart, here); }, [here]);   // eslint-disable-line react-hooks/exhaustive-deps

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
      if (items.length === 1) { add(items[0]); scanBeep(true); flash(`Added ${items[0].name}`); return; }
      if (items.length > 1) { setMatches({ code, items }); return; }
      if (r.sale) { scanBeep(true); onOpenSale(r.sale.id); return; }         // the code on a receipt
      if (fromSearch) {
        // words, not a code: the one thing they find is what Enter means
        const found = await api.get<{ items: Item[]; total: number }>(`/sales/items?limit=2&q=${encodeURIComponent(code)}${kind ? `&kind=${kind}` : ""}${here ? `&location_id=${here}` : ""}`);
        if (found.total === 1) { add(found.items[0]); flash(`Added ${found.items[0].name}`); return; }
        if (found.total > 1) { back(); return; }
      }
      scanBeep(false); back(); setMiss(true); setTimeout(() => setMiss(false), 900);
      flash(`Nothing here has the code "${code}"`);
    } catch (e: any) { scanBeep(false); back(); flash(e.message || "Couldn't look up that code"); }
  }, [add, flash, here, kind, onOpenSale]);
  const inNumber = useNumberFieldScan((c) => void scan(c));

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
        if (cart.some((l, i) => !l.typed && list[i] != null && Math.abs(list[i]! - l.unit_price) > 0.004))
          setCart((c) => c.map((l, i) => (!l.typed && list[i] != null && cart[i]?.key === l.key ? { ...l, unit_price: list[i]! } : l)));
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
  const blocked = !quote || Object.keys(quote.problems || {}).length > 0 || [...wrong.values()].some(Boolean) || (binsOn && cart.some((l) => !!l.held && !!binsBlock(l.held, l.picks, l.qty)));

  // ── charge ──
  // One key per sale as it is sent: a double click or a retry makes one sale, a changed cart is another.
  const sent = useRef({ sig: "", key: "" });
  const [unsure, setUnsure] = useState(false);       // the connection dropped before the answer came
  const [reader, setReader] = useState<Pending | null>(null);
  function finish(r: any, paid = !!r.paid) {
    sent.current = { sig: "", key: "" };
    clearSale();
    setDone({ id: r.id, number: r.sale_number, total: r.total, due: r.due, paid, change: r.change_due && r.change_due > 0 ? r.change_due : null });
    void autoPrintForSale(r.id);                     // whatever is switched on to print when a sale is made
    list.reload(); void loadTill();
  }
  /** No answer came back: ask the server whether the sale went through. True = it did, or nobody knows yet. */
  async function settled(): Promise<boolean> {
    setUnsure(true);
    try {
      const r = await api.get<{ state: "done" | "none" | "running" | "check"; sale?: any }>(`/sales/sent/${sent.current.key}`);
      if (r.state === "done") { flash(`Sale ${r.sale.sale_number} went through`); finish(r.sale); return true; }
      if (r.state === "check") { clearSale(); sent.current = { sig: "", key: "" }; flash("The sale went through. Its receipt is in Recent sales."); return true; }
      if (r.state === "none") { setUnsure(false); sent.current = { sig: "", key: "" }; return false; }
    } catch { /* still no connection */ }
    return true;
  }
  const checkAgain = async () => { setBusy(true); try { if (!(await settled())) flash("That sale wasn't made. You can charge it now."); } finally { setBusy(false); } };
  const working = useRef(false);                     // a second click lands before the button greys
  async function charge(how: "pay" | "later" | "reader" = "pay") {
    if (!body || !quote || blocked || working.current || unsure) return;
    if (how === "pay" && canPay && quote.due > 0 && (!accountId || pay.short || pay.bad)) return;
    const unnamed = unnamedUnits(cart);
    if (unnamed.length) { flash(`Scan the IMEI / serial of each ${unnamed[0].description}`); return; }
    const ask = quote.approval;
    if (ask?.needed && ask.denied) { flash(ask.message || "Your role can't do this. Ask a manager."); return; }
    const out: Record<string, unknown> = {
      ...body, ...(how === "pay" && mayTake ? pay.body() : { account_id: null, cash_tendered: null }), expected_due: quote.due,
      // the charge also names each serialized unit sold and the bins it comes from
      lines: cart.map((l) => ({ kind: l.kind, ref_id: l.ref_id, description: l.description, qty: l.qty, unit_price: l.unit_price, discount: l.discount,
        ...(l.serialized ? { serials: l.serials || [] } : binsOn && l.picks?.length ? { bins: l.picks } : {}) })),
    };
    working.current = true;
    try {
      if (ask?.needed) {
        const id = await managerApprovalDialog({ message: ask.message || "This needs a manager's PIN.", action: ask.action || "sale.discount", body: out, pct: ask.requested_pct });
        if (!id) return;
        out.approval_id = id;
      }
      setBusy(true);
      const s = JSON.stringify(out);
      if (sent.current.sig !== s) sent.current = { sig: s, key: idempotencyKey() };
      let r: any;
      try { r = await api.postOnce<any>("/sales", out, sent.current.key); }
      catch (e) {
        // now over the limit after all: ask once, then send it as a new request (the refused one did nothing)
        const need = !out.approval_id ? approvalNeeded(e) : null;
        if (!need) throw e;
        const id = await managerApprovalDialog({ message: need.message, action: need.action, body: out, pct: need.pct });
        if (!id) { setAgain((n) => n + 1); return; }
        sent.current = { sig: "", key: idempotencyKey() };
        r = await api.postOnce<any>("/sales", { ...out, approval_id: id }, sent.current.key);
      }
      try { if (accountId && how === "pay") localStorage.setItem(LAST_ACCT, accountId); } catch { /* ignore */ }
      if (how === "reader" && r.due > 0) {
        sent.current = { sig: "", key: "" };
        const p = { id: r.id, number: r.sale_number, due: r.due };
        setPending(p); setReader(p);
        return;
      }
      finish(r);
    } catch (e: any) {
      if ((e.status === 0 || e.status === 408 || e.status >= 502) && sent.current.key && await settled()) return;
      flash(e.message || "Couldn't make the sale. Try again."); setAgain((n) => n + 1);
      if (e.status === 409 || binsChanged(e)) { void refresh(cart, here); list.reload(); }
    } finally { working.current = false; setBusy(false); }
  }

  const paidKey = useRef({ sig: "", key: "" });
  async function takePending() {
    if (!pending || working.current || payLater.short || payLater.bad || !accountId) return;
    working.current = true; setBusy(true);
    try {
      const b = payLater.body(), s = pending.id + JSON.stringify(b);
      if (paidKey.current.sig !== s) paidKey.current = { sig: s, key: idempotencyKey() };
      const r = await api.postOnce<{ due: number; change_due: number | null }>(`/sales/${pending.id}/pay`, b, paidKey.current.key);
      setPending(null); finish({ id: pending.id, sale_number: pending.number, total: r.due, due: r.due, change_due: r.change_due }, true);
    } catch (e: any) { flash(e.message || "Couldn't take the payment"); } finally { working.current = false; setBusy(false); }
  }
  async function deletePending() {
    if (!pending) return;
    setBusy(true);
    try { await api.del(`/sales/${pending.id}?reason=${encodeURIComponent("Not paid")}`); flash(`Sale ${pending.number} deleted. The items are still in the sale.`); setPending(null); list.reload(); void refresh(cart, here); }
    catch (e: any) { flash(e.message || "Couldn't delete the sale"); } finally { setBusy(false); }
  }

  // ── hold ──
  function hold() {
    const all = [...held, { ...snapshot, id: idempotencyKey(), at: Date.now() }];
    setHeld(all); saveHeld(who, all); clearSale(); flash("Sale on hold");
  }
  function resume(h: HeldCart) {
    const rest = held.filter((x) => x.id !== h.id);
    const all = cart.length ? [...rest, { ...snapshot, id: idempotencyKey(), at: Date.now() }] : rest;      // what was open changes places with it
    setHeld(all); saveHeld(who, all);
    setCart(h.lines); setClient(h.client); setDiscount(h.discount); setCoupon(h.coupon); setGiftCard(h.giftCard); setPoints(h.points);
    setShowDiscount(!!h.discount); setShowCodes(!!(h.coupon || h.giftCard || h.points)); pay.reset(); setDone(null); setHeldOpen(false);
    void refresh(h.lines, here);
  }
  const drop = (h: HeldCart) => { const all = held.filter((x) => x.id !== h.id); setHeld(all); saveHeld(who, all); if (!all.length) setHeldOpen(false); };

  // ── customer ──
  const [clientQ, setClientQ] = useState(""), [finding, setFinding] = useState(false), [adding, setAdding] = useState(false);
  const found = useClientSearch<ClientLite>(clientQ, finding && !client, 6);

  useWedgeScanner((c) => void scan(c), { enabled: !reader && !adding && !matches && !heldOpen });
  const next = () => { setDone(null); setCartOpen(false); };

  const figure = (label: string, value: string) => <div className="flex items-center justify-between text-label"><span className="text-ink-secondary">{label}</span><span className="tabular-nums text-ink-primary">{value}</span></div>;
  const problem = (m?: string) => (m ? <p role="alert" className="text-label text-rose-600">{m}</p> : null);
  const rows = list.rows || [];
  const free = !!quote && quote.due <= 0;            // nothing left to pay (a gift card, or a discount)
  const main = !canPay || free ? `Save sale${quote ? ` ${cash(quote.due)}` : ""}` : quote ? `Charge ${cash(quote.due)}` : "Charge";
  const mainOff = busy || unsure || blocked || (canPay && !free && (!accountId || pay.short || pay.bad));

  return (
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-6 max-sm:p-4">
          <div className="form-sheet flex flex-wrap items-center gap-2.5">
            <div className="relative min-w-[180px] max-w-md flex-1 max-sm:max-w-none">
              <M n="search" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
              <input autoFocus={typeof window !== "undefined" && window.innerWidth >= 768} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search or scan" placeholder="Search or scan"
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void scan(q, true); } if (e.key === "Escape") setQ(""); }}
                aria-invalid={miss || undefined} className="glass-input w-full !pl-9" />
            </div>
            <ScanButton onScan={(c) => void scan(c)} title="Scan with the camera" />
            {till?.services && <ViewSwitch label="What to show" value={kind || "all"} onChange={(k) => { setKind(k === "all" ? "" : k); setCat(""); }}
              views={[{ id: "all", label: "All" }, { id: "product", label: "Products" }, { id: "service", label: "Services" }]} />}
            {(kind || !till?.services) && cats.length > 0 && <div className="w-44 max-sm:w-full"><TeklySelect aria-label="Category" value={cat} onChange={(e) => setCat(e.target.value)} className="glass-input w-full">
              <option value="">All categories</option>{cats.map((c) => <option key={c.id} value={c.id}>{`${"\u00a0\u00a0".repeat(c.depth)}${c.name}`}</option>)}
            </TeklySelect></div>}
          </div>

          {tillFailed && !till ? <LoadFailed what="the counter" onRetry={() => void loadTill()} /> : list.err ? <LoadFailed what="products and services" onRetry={list.reload} /> : (
            <section aria-label="Items" className="overflow-hidden rounded-lg bg-white shadow-control">
              {list.rows && rows.length === 0
                ? <EmptyState icon={<M n={words || cat ? "search_off" : "inventory_2"} c="text-lg" />} title={words ? `Nothing matches "${words}"` : cat ? "Nothing in this category" : "Nothing to sell yet"}
                    body={words ? "Check the spelling, or scan the barcode." : cat ? "Pick another category." : "Products and services from the Catalog show here."} />
                : <div className="grid grid-cols-1 gap-px bg-[rgb(var(--c-hairline))] sm:grid-cols-2 min-[1700px]:grid-cols-3">
                    {!list.rows && Array.from({ length: 8 }, (_, i) => <div key={i} className="h-[60px] bg-white p-4"><div className="h-3 w-2/3 animate-pulse rounded bg-slate-100" /></div>)}
                    {rows.map((it) => {
                      const service = it.kind === "service", chip = service ? null : stockChip(it.qty_available, it.low_stock, it.track_inventory !== false);
                      const inCart = cart.find((l) => l.ref_id === it.id && l.kind === (it.kind || "product"))?.qty || 0;
                      const gone = !service && it.track_inventory !== false && (it.qty_available || 0) <= 0;
                      return (
                        <button key={it.id} type="button" disabled={gone} onClick={() => add(it)} title={gone ? `Out of stock${hereName ? ` at ${hereName}` : ""}` : undefined}
                          className="flex min-h-[60px] min-w-0 items-center gap-3 bg-white px-4 py-2 text-left transition-colors hover:bg-slate-50 active:bg-slate-100 disabled:cursor-not-allowed disabled:hover:bg-white focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40">
                          {it.image_data ? <img src={it.image_data} alt="" className="h-9 w-9 shrink-0 rounded-md object-cover" />
                            : <span aria-hidden className="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-slate-100 text-ink-tertiary"><M n={service ? "build" : "inventory_2"} c="text-base" /></span>}
                          <span className="min-w-0 flex-1">
                            <span className={`block truncate text-sm font-medium ${gone ? "text-ink-tertiary" : "text-ink-primary"}`}>{it.name}</span>
                            <span className="block truncate text-xs text-ink-tertiary">{service ? "Service" : <>{it.sku && `${it.sku}, `}<span data-testid="stock-chip" data-warn={chip!.warn ? "true" : "false"} className={`tabular-nums ${chip!.warn ? "text-amber-800" : ""}`}>{chip!.label}</span></>}</span>
                          </span>
                          <span className="shrink-0 text-right"><span className={`block text-sm font-medium tabular-nums ${gone ? "text-ink-tertiary" : "text-ink-primary"}`}>{cash(it.sell_price)}</span>
                            {inCart > 0 && <span className="block text-xs font-medium tabular-nums text-primary">{qtyText(inCart)} added</span>}</span>
                        </button>);
                    })}
                    {rows.length % 2 === 1 && <div aria-hidden className="hidden bg-white sm:block min-[1700px]:hidden" />}
                    {rows.length % 3 !== 0 && <div aria-hidden className={`hidden bg-white min-[1700px]:block ${rows.length % 3 === 1 ? "col-span-2" : ""}`} />}
                  </div>}
              {list.total > PAGE && <Pager total={list.total} page={list.page} pageSize={PAGE} onPage={list.setPage} noun="items" sheet />}
            </section>)}
        </div>
        {/* phones: the total and the way to pay, always in reach */}
        <div className="flex items-center gap-3 border-t border-hairline bg-white px-4 py-3 md:hidden">
          <span className="min-w-0 flex-1"><span className="block text-xs text-ink-tertiary">{done ? done.number : count ? `${qtyText(count)} ${count === 1 ? "item" : "items"}` : "No items yet"}</span>
            <span className="block text-lg font-semibold tabular-nums text-ink-primary">{cash(done ? done.total : pending ? pending.due : total)}</span></span>
          <ControlButton touch variant="main" onClick={() => setCartOpen(true)} disabled={!cart.length && !done && !pending}>{done ? "Receipt" : canPay ? "Review and pay" : "Review sale"}</ControlButton>
        </div>
      </div>

      <aside aria-label="Current sale" onKeyDownCapture={inNumber}
        className={`w-[340px] shrink-0 flex-col border-l border-hairline bg-white lg:w-[380px] max-md:w-full max-md:border-0 ${cartOpen ? "flex max-md:fixed max-md:inset-0 max-md:z-[60]" : "hidden md:flex"}`}>
        <div className="flex min-h-[54px] items-center gap-3 border-b border-hairline px-5 max-sm:px-4">
          <h2 className="whitespace-nowrap text-base font-semibold text-ink-primary">{done ? "Receipt" : "Sale"}</h2>
          {!done && (till?.branches.length || 0) > 1 && <div className="form-sheet min-w-0 max-w-[170px] flex-1"><TeklySelect aria-label="Selling from" value={here} disabled={locked || busy} onChange={(e) => setPlace(e.target.value)} className="glass-input w-full">
            {till!.branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</TeklySelect></div>}
          <span className="ml-auto flex items-center gap-3">
            {held.length > 0 && !locked && <button type="button" onClick={() => setHeldOpen(true)} className={`${LINK} whitespace-nowrap`}>{held.length} on hold</button>}
            {cart.length > 0 && !locked && !done && <button type="button" onClick={clearSale} disabled={busy} className="hit44 text-label font-medium text-ink-secondary hover:text-ink-primary">Clear</button>}
            <button type="button" onClick={() => setCartOpen(false)} aria-label="Back to items" className="hit44 grid h-9 w-9 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 md:hidden"><M n="close" c="text-base" /></button>
          </span>
        </div>

        {done ? (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5 max-sm:px-4">
              <div>
                <p className="flex items-center gap-2 text-sm font-medium text-ink-primary"><M n={done.paid ? "check_circle" : "schedule"} c={`text-lg ${done.paid ? "text-emerald-600" : "text-amber-700"}`} />{done.paid ? `Sale ${done.number} is paid` : `Sale ${done.number} is saved, not paid`}</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink-primary">{cash(done.paid ? done.total : done.due)}{!done.paid && <span className="text-sm font-normal text-ink-secondary"> to pay</span>}</p>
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
              <div className="flex min-h-[34px] items-center gap-2.5"><Avatar name={client.name} size={28} />
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{client.name}</span>{client.phone && <span className="block text-xs tabular-nums text-ink-tertiary">{client.phone}</span>}</span>
                {!locked && <button type="button" onClick={() => { setClient(null); setClientQ(""); }} className={LINK}>Change</button>}</div>
            ) : (
              <div className="relative">
                <M n="person" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
                <input value={clientQ} onChange={(e) => { setClientQ(e.target.value); setFinding(true); }} onFocus={() => setFinding(true)} onKeyDown={(e) => { if (e.key === "Escape") setFinding(false); }}
                  autoComplete="off" disabled={locked} aria-label="Customer" placeholder="Customer (optional)" className="glass-input w-full !pl-9" />
                {finding && (<>
                  <div className="fixed inset-0 z-[9]" aria-hidden="true" onClick={() => setFinding(false)} />
                  <div className="absolute inset-x-0 z-10 mt-1 max-h-72 overflow-y-auto rounded-lg bg-white p-1.5 shadow-clay-drawer ring-1 ring-[rgb(var(--c-hairline))]">
                    {clientQ.trim() && found.length === 0 && <div className="px-2.5 py-2 text-label text-ink-tertiary">No customer matches "{clientQ.trim()}"</div>}
                    {found.map((r) => <button key={r.id} type="button" onClick={() => { setClient(r); setFinding(false); }} className="flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm hover:bg-slate-50"><Avatar name={r.name} size={24} /><span className="truncate font-medium text-ink-primary">{r.name}</span><span className="ml-auto text-xs tabular-nums text-ink-tertiary">{r.phone}</span></button>)}
                    <button type="button" onClick={() => { setAdding(true); setFinding(false); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm font-medium text-primary hover:bg-slate-50"><M n="person_add" c="text-base" />+ Customer{clientQ.trim() ? ` "${clientQ.trim()}"` : ""}</button>
                  </div></>)}
              </div>)}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto">
            {cart.length === 0 ? <EmptyState icon={<M n="shopping_cart" c="text-lg" />} title="No items yet" body="Tap an item, or scan its barcode." /> : (
              <ul className="divide-y divide-[rgb(var(--c-hairline))]">
                {cart.map((l) => (
                  <li key={l.key} data-testid="cart-line" className={`px-5 py-2.5 transition-colors max-sm:px-4 ${lit === l.ref_id ? "bg-emerald-50" : ""}`}>
                    <div className="flex items-start gap-3">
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
                      <button type="button" aria-label="Remove item" title="Remove item" disabled={locked} onClick={() => setCart((c) => c.filter((x) => x.key !== l.key))} className={`${STEP} -mr-2 ml-auto text-ink-tertiary hover:!text-rose-600`}><M n="close" c="text-sm" /></button>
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
                  </li>))}
              </ul>)}
          </div>

          <div className="max-h-[70%] shrink-0 space-y-2.5 overflow-y-auto border-t border-hairline px-5 py-3.5 max-sm:px-4">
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
              {quote && (quote.discount_total > 0 || quote.taxes.length > 0) && figure("Items", cash(quote.subtotal))}
              {!!quote?.coupon && figure("Coupon", `−${cash(quote.coupon)}`)}
              {!!quote?.loyalty && figure("Loyalty points", `−${cash(quote.loyalty)}`)}
              {quote?.taxes.map((t) => <div key={`${t.name}-${t.rate}-${t.mode}`}>{figure(taxLabel(t.name, t.rate, t.mode === "included"), cash(t.amount))}</div>)}
              {mayDiscount && showDiscount && (
                <div className="form-sheet flex items-center justify-between gap-3"><label htmlFor="pos-discount" className="text-label text-ink-secondary">Discount ({currencySymbol()})</label>
                  <input id="pos-discount" type="number" min={0} step="any" inputMode="decimal" value={discount || ""} placeholder="0" onChange={(e) => setDiscount(Math.max(0, Number(e.target.value) || 0))} className="glass-input w-28 text-right tabular-nums" /></div>)}
              {showCodes && (
                <div className="form-sheet space-y-2">
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-coupon" className="text-label text-ink-secondary">Coupon code</label><input id="pos-coupon" value={coupon} onChange={(e) => setCoupon(e.target.value.toUpperCase())} className="glass-input w-40" /></div>
                  {problem(quote?.problems.coupon)}
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-gift" className="text-label text-ink-secondary">Gift card</label><input id="pos-gift" value={giftCard} onChange={(e) => setGiftCard(e.target.value.toUpperCase())} placeholder="GC-XXXX-XXXX" className="glass-input w-52" /></div>
                  {problem(quote?.problems.gift_card)}
                  <div className="flex items-center justify-between gap-3"><label htmlFor="pos-points" className="text-label text-ink-secondary">Loyalty points</label><input id="pos-points" type="number" min={0} value={points || ""} placeholder="0" title={client ? undefined : "Add the customer first"} onChange={(e) => setPoints(Math.max(0, Number(e.target.value) || 0))} disabled={!client} className="glass-input w-28 text-right tabular-nums disabled:opacity-50" /></div>
                  {problem(quote?.problems.loyalty)}
                </div>)}
              {cart.length > 0 && (!showCodes || (mayDiscount && !showDiscount)) && <div className="flex flex-wrap gap-x-5">
                {mayDiscount && !showDiscount && <button type="button" onClick={() => setShowDiscount(true)} className={LINK}>Discount</button>}
                {!showCodes && <button type="button" onClick={() => setShowCodes(true)} className={LINK}>Coupon, gift card or points</button>}
              </div>}
              <div className="flex items-baseline justify-between"><span className="text-sm font-medium text-ink-primary">Total</span><span data-testid="sale-total" className="text-xl font-semibold tabular-nums text-ink-primary">{cash(total)}</span></div>
              {!!quote?.gift_card && <>{figure("Gift card pays", `−${cash(quote.gift_card)}`)}{figure("To pay", cash(quote.due))}</>}
              {canPay && cart.length > 0 && !free && <PaymentBox pay={pay} picked={accountId} onPick={setAccountId} due={due} disabled={busy} onEnter={() => void charge()} />}
              {till && mayTake && accounts.length === 0 && <SetUpCashbox option="cash" onCreated={() => void loadTill()} />}
              {problem(quoteErr || undefined)}
              {unsure && <div role="alert" className="text-sm text-amber-800">The connection dropped before the answer came, so this sale may have gone through. Check before charging again. <button type="button" onClick={checkAgain} disabled={busy} className={LINK}>Check now</button></div>}
              {quote?.approval?.needed && <p className="text-label text-ink-tertiary">{quote.approval.denied ? quote.approval.message : "Needs a manager's PIN"}</p>}
              <div className="flex flex-wrap items-center gap-2.5">
                <ControlButton touch variant="main" onClick={() => void charge()} busy={busy} disabled={mainOff} className="min-w-[132px] tabular-nums">{busy ? "One moment…" : main}</ControlButton>
                {canPay && !free && <ControlButton touch onClick={() => void charge("later")} disabled={busy || unsure || blocked} title="Save the sale now and take the payment later">Pay later</ControlButton>}
                <ControlButton touch onClick={hold} disabled={busy || unsure || !cart.length} title="Put this sale aside on this device and serve someone else">Hold</ControlButton>
                {readerOk && <ControlButton touch onClick={() => void charge("reader")} disabled={busy || unsure || blocked || free || pay.split}>Charge on reader</ControlButton>}
              </div>
            </>)}
          </div>
        </>)}
      </aside>

      {matches && <MatchPicker code={matches.code} items={matches.items} onPick={(m) => { add(m); flash(`Added ${m.name}`); setMatches(null); setQ(""); }} onClose={() => setMatches(null)} />}
      {heldOpen && (
        <Dialog size="form" title="Sales on hold" sub="Kept on this device for two days" onClose={() => setHeldOpen(false)}>
          <ul className="divide-y divide-[rgb(var(--c-hairline))] border-y border-hairline">
            {held.map((h) => (
              <li key={h.id} className="flex items-center gap-3 py-2.5">
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{h.client?.name || h.lines[0]?.description}</span>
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
          if (c?.status === "succeeded") { setPending(null); finish({ id: p.id, sale_number: p.number, total: p.due, due: p.due, change_due: null }, true); }
          else flash(`Sale ${p.number} wasn't paid. Try the card again or take payment another way.`);
        }} />}
      {adding && <NewClientDrawer asks prefillName={clientQ.trim()} onClose={() => setAdding(false)} onUse={(c) => { setClient(c); setAdding(false); setClientQ(""); }} onCreated={(c) => { setClient(c); setAdding(false); setClientQ(""); flash(`${c.name} added to the sale`); }} />}
    </div>
  );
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
