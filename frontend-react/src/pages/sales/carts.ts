// The sale being rung up lives on this device, not in the page: leaving, a reload or a second tab finds
// the same cart. Each cart has its own id, and that id is the once-only key its sale is sent with, so
// one cart can only ever become one sale. Before it is sent the cart is marked as such right here; until
// the server has said what became of it, nothing can change, clear or replace it.
// One set per person, forgotten after two days. Gift card codes stay in memory only.
import { useCallback, useEffect, useRef, useState } from "react";
import { idempotencyKey } from "../../api/client";
import { CART_PREFIX as PREFIX, cartKeys as keys } from "../../lib/savedCarts";
import type { CartLine, ClientLite } from "./types";

export type CartState = "open" | "sending" | "unsure";
export type Cart = {
  id: string; state: CartState; at: number;
  lines: CartLine[]; client: ClientLite | null; discount: number; coupon: string; points: number;
  /** The branch picked on this device, and the one these items' stock and prices were read for. */ place?: string; from?: string;
  /** A gift card was entered. Its code is never stored, so after a reload it has to be entered again. */
  gift?: boolean;
  /** What was sent (without the gift card's code), while its answer isn't known. */
  request?: Record<string, unknown>;
};
const HOUR = 3600 * 1000;
// The server remembers a sale's key for 48 hours: an unanswered cart must not outlive that.
const KEEP_MS = 48 * HOUR, KEEP_SENT_MS = 47 * HOUR;
const nowKey = (who: string) => `${PREFIX}now_${who}`, heldKey = (who: string) => `${PREFIX}held_${who}`;
const codes = new Map<string, string>();             // cart id → gift card code

const empty = (place?: string): Cart => ({ id: idempotencyKey(), state: "open", at: Date.now(), lines: [], client: null, discount: 0, coupon: "", points: 0, place });
const fresh = (c: Cart) => Date.now() - c.at < (c.state === "open" ? KEEP_MS : KEEP_SENT_MS);
function parse(raw: string | null): any { try { return JSON.parse(raw || "null"); } catch { return null; } }
function raw(k: string): string | null { try { return localStorage.getItem(k); } catch { return null; } }
function write(k: string, v: unknown) {
  try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode: nothing is kept */ }
}
/** A cart as it was stored, by this version or the one before it (which had no state and kept the code). */
function cartOf(v: any): Cart | null {
  if (!v || !Array.isArray(v.lines) || !(v.at > 0)) return null;
  const { giftCard, ...rest } = v;
  const c: Cart = { ...empty(), ...rest, state: v.state || "open", gift: v.gift || !!giftCard || undefined };
  return fresh(c) ? c : null;
}
/** What a cart sells and for how much: the stock beside it may be read again at any time. */
const sold = (c: Cart) => JSON.stringify([c.client?.id || null, c.discount, c.coupon, c.points, c.lines.map((l) => [l.kind, l.ref_id, l.qty, l.unit_price, l.discount, l.serials || [], l.picks || []])]);
const readNow = (who: string) => cartOf(parse(raw(nowKey(who))));
const readHeld = (who: string): Cart[] => { const v = parse(raw(heldKey(who))); return Array.isArray(v) ? v.map(cartOf).filter((c): c is Cart => !!c) : []; };
/** Whose sign-in requests from this device go out with now: another tab may have changed it. "" = can't tell. */
export function signedIn(): string {
  try { return JSON.parse(atob((localStorage.getItem("ros_tok") || "").split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).sub || ""; } catch { return ""; }
}

/** Forget what is out of date, whoever it belongs to, and write what an older version left without its gift card code. */
export function tidyCarts() {
  for (const k of keys()) {
    const v = parse(raw(k));
    const keep = Array.isArray(v) ? v.map(cartOf).filter(Boolean) : cartOf(v);
    const next = Array.isArray(keep) ? (keep.length ? keep : null) : keep;
    if (JSON.stringify(next) !== raw(k)) write(k, next);
  }
}
/** Signing out leaves no names or items on a shared device. A sale whose answer never came keeps its key
 *  and nothing else, so it can still be looked up when that person is back. */
export function forgetCarts() {
  codes.clear();
  for (const k of keys()) {
    const c = k.startsWith(`${PREFIX}now_`) ? cartOf(parse(raw(k))) : null;
    write(k, c && c.state !== "open" ? { ...empty(), id: c.id, at: c.at, state: "unsure" } : null);
  }
}

/** The cart of this person, shared by every tab: read again before each change. */
export function useCart(who: string) {
  const [view, setView] = useState(() => { tidyCarts(); return { raw: raw(nowKey(who)), cart: readNow(who) || empty() }; });
  const at = useRef(view);
  const [held, setHeld] = useState(() => readHeld(who));
  const [, setTick] = useState(0);

  /** What is stored now. Without storage (private mode) the page's own copy is all there is. */
  const look = useCallback((): Cart => {
    const r = raw(nowKey(who));
    if (r !== at.current.raw) { at.current = { raw: r, cart: readNow(who) || empty(at.current.cart.place) }; setView(at.current); }
    return at.current.cart;
  }, [who]);
  const put = useCallback((c: Cart) => {
    write(nowKey(who), c);
    at.current = { raw: raw(nowKey(who)), cart: c };
    setView(at.current);
  }, [who]);
  const putHeld = useCallback((fn: (all: Cart[]) => Cart[]) => {
    const all = fn(readHeld(who));
    write(heldKey(who), all.length ? all : null); setHeld(all);
  }, [who]);

  useEffect(() => {
    const on = (e: StorageEvent) => { if (!e.key || e.key === nowKey(who) || e.key === heldKey(who)) { look(); setHeld(readHeld(who)); } };
    window.addEventListener("storage", on);           // another tab changed it
    return () => window.removeEventListener("storage", on);
  }, [who, look]);

  const cart = view.cart;
  return {
    cart, held, gift: codes.get(cart.id) || "", look,
    /** Change the cart. False, and nothing changes, while its sale is on its way or its answer isn't known. */
    change: useCallback((fn: (c: Cart) => Cart): boolean => {
      const c = look();
      if (c.state !== "open") return false;
      const n = fn(c);
      if (n !== c) put({ ...n, at: Date.now() });
      return true;
    }, [look, put]),
    setGift: useCallback((code: string) => {
      const c = look();
      if (c.state !== "open") return;
      if (code) codes.set(c.id, code); else codes.delete(c.id);
      if (!!c.gift !== !!code.trim()) put({ ...c, gift: !!code.trim() || undefined, at: Date.now() });
      setTick((n) => n + 1);
    }, [look, put]),
    /** Mark the cart as sent, before it is. Null when it isn't the cart that was on the screen any more. */
    begin: useCallback((seen: Cart, request: Record<string, unknown>): string | null => {
      const c = look();
      if (c.state !== "open" || c.id !== seen.id || sold(c) !== sold(seen)) return null;
      const { gift_card_code: _code, ...rest } = request;
      put({ ...c, state: "sending", request: rest, at: Date.now() });
      return c.id;
    }, [look, put]),
    /** Nobody knows yet whether the sale with this id was made. */
    doubt: useCallback((id: string) => { const c = look(); if (c.id === id && c.state === "sending") put({ ...c, state: "unsure" }); }, [look, put]),
    /** The server said that the sale wasn't made: the cart is open again, with a new id for the next try. */
    reopen: useCallback((id: string): Cart => {
      const c = look();
      if (c.id !== id) return c;
      const next: Cart = { ...c, id: idempotencyKey(), state: "open", request: undefined, at: Date.now() }, code = codes.get(id);
      if (code) { codes.set(next.id, code); codes.delete(id); }
      put(next);
      return next;
    }, [look, put]),
    /** The sale was made, or its cart is dropped: the next one starts empty, with an id of its own. */
    drop: useCallback((id: string) => {
      const c = look();
      codes.delete(id);
      if (c.id === id) put(empty(c.place));
      if (readHeld(who).some((h) => h.id === id)) putHeld((all) => all.filter((h) => h.id !== id));
    }, [look, put, putHeld, who]),
    /** Put a cart that was taken out of the way back: on the screen, or on hold when another one is there. */
    putBack: useCallback((old: Cart, code: string) => {
      const c = look(), back: Cart = { ...old, id: idempotencyKey(), state: "open", request: undefined, at: Date.now() };
      if (code) codes.set(back.id, code);
      if (c.state === "open" && !c.lines.length) { codes.delete(c.id); put(back); } else putHeld((all) => [...all, back]);
    }, [look, put, putHeld]),
    hold: useCallback((): boolean => {
      const c = look();
      if (c.state !== "open" || !c.lines.length) return false;
      putHeld((all) => [...all, { ...c, at: Date.now() }]); put(empty(c.place));
      return true;
    }, [look, put, putHeld]),
    /** Open a held sale; what was open changes places with it. Null when another tab took it, or the cart can't move now. */
    resume: useCallback((id: string): Cart | null => {
      const c = look(), h = readHeld(who).find((x) => x.id === id);
      if (c.state !== "open" || !h) { setHeld(readHeld(who)); return null; }
      putHeld((all) => [...all.filter((x) => x.id !== id), ...(c.lines.length ? [{ ...c, at: Date.now() }] : [])]);
      const next: Cart = { ...h, at: Date.now() };
      put(next);
      return next;
    }, [look, put, putHeld, who]),
    dropHeld: useCallback((id: string) => { codes.delete(id); putHeld((all) => all.filter((h) => h.id !== id)); }, [putHeld]),
  };
}
