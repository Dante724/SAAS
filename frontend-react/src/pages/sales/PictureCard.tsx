// The picture card: resting the cursor on an item (or reaching it with the keyboard, or a long press)
// shows its picture large beside it. It only shows: it never takes a click or the focus, and it stays
// inside the list, so the sale and its buttons are never covered.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import ProductPicture from "../../components/ProductPicture";
import { api } from "../../api/client";
import { cash, qtyText, stockChip, type Item } from "./types";

const WAIT = 120, NEXT = 90, PRESS = 450, MOVED = 10, WIDTH = 220, GAP = 8;
// Whole photos already fetched, for the person signed in; the list only brings small ones.
const photos = new Map<string, string>();
const KEEP = 40;

type Shown = { item: Item; at: HTMLElement };

/** Which item's card is open, and the handlers for the box around the items (each has data-item). */
export function usePictureCard(items: Item[]) {
  const [shown, setShown] = useState<Shown | null>(null);
  const now = useRef<Shown | null>(null); now.current = shown;
  const list = useRef(items); list.current = items;
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const at = useRef<string>();                       // the item the cursor is on
  const seen = useRef({ x: NaN, y: NaN });           // where the cursor was: a list that changes under it opens nothing
  const press = useRef<{ x: number; y: number } | null>(null);
  const pressed = useRef(false);                     // the tap that ends a long press adds nothing
  const wait = (fn: () => void, ms: number) => { clearTimeout(timer.current); timer.current = setTimeout(fn, ms); };
  const close = useCallback(() => { clearTimeout(timer.current); press.current = null; setShown(null); }, []);
  const find = (t: EventTarget | null): Shown | null => {
    const at = t instanceof Element ? t.closest<HTMLElement>("[data-item]") : null, item = at && list.current.find((x) => x.id === at.dataset.item);
    return at && item ? { item, at } : null;
  };
  const open = (s: Shown) => { if (now.current?.item.id === s.item.id) clearTimeout(timer.current); else wait(() => setShown(s), now.current ? 0 : WAIT); };

  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => { if (now.current && !now.current.at.isConnected) close(); }, [items, close]);
  useEffect(() => {
    if (!shown) return;
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    const down = (e: PointerEvent) => { if (e.pointerType !== "mouse") close(); };
    document.addEventListener("keydown", key, true); document.addEventListener("pointerdown", down, true);
    window.addEventListener("scroll", close, true); window.addEventListener("resize", close);
    return () => { document.removeEventListener("keydown", key, true); document.removeEventListener("pointerdown", down, true); window.removeEventListener("scroll", close, true); window.removeEventListener("resize", close); };
  }, [shown, close]);

  return { shown, close, on: {
    onPointerMove: (e: React.PointerEvent) => {
      if (e.pointerType !== "mouse") { if (press.current && Math.hypot(e.clientX - press.current.x, e.clientY - press.current.y) > MOVED) close(); return; }
      if (e.clientX === seen.current.x && e.clientY === seen.current.y) return;
      seen.current = { x: e.clientX, y: e.clientY };
      const s = find(e.target);
      if (s?.item.id === at.current) return;
      at.current = s?.item.id;
      if (s) open(s); else wait(() => setShown(null), NEXT);
    },
    onPointerLeave: (e: React.PointerEvent) => { if (e.pointerType === "mouse") { at.current = undefined; wait(() => setShown(null), NEXT); } },
    onPointerDown: (e: React.PointerEvent) => {
      pressed.current = false;
      if (e.pointerType === "mouse") return;
      const s = find(e.target);
      if (!s) return;
      press.current = { x: e.clientX, y: e.clientY };
      wait(() => { press.current = null; pressed.current = true; setShown(s); }, PRESS);
    },
    onPointerUp: () => { if (press.current) { press.current = null; clearTimeout(timer.current); } },
    onPointerCancel: () => { if (press.current) { press.current = null; clearTimeout(timer.current); } },
    onContextMenu: (e: React.MouseEvent) => { if (press.current || pressed.current) e.preventDefault(); },
    onClickCapture: (e: React.MouseEvent) => { if (pressed.current && e.detail !== 0) { pressed.current = false; e.preventDefault(); e.stopPropagation(); } },
    onFocus: (e: React.FocusEvent) => { const s = find(e.target); if (s && byKeyboard(e.target)) open(s); },
    onBlur: () => close(),
  } };
}
const byKeyboard = (t: Element) => { try { return t.matches(":focus-visible"); } catch { return false; } };

/** `inside`: the box the card stays in (the list). */
export default function PictureCard({ shown, who, place, bins, inside }: { shown: Shown; who: string; place?: string; bins: boolean; inside: () => HTMLElement | null }) {
  const { item, at } = shown, ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    const r = at.getBoundingClientRect(), box = inside()?.getBoundingClientRect(), h = ref.current?.offsetHeight || 300;
    const b = { left: (box?.left ?? 0) + 4, right: (box?.right ?? window.innerWidth) - 4, top: Math.max(box?.top ?? 0, 0) + 4, bottom: Math.min(box?.bottom ?? window.innerHeight, window.innerHeight) - 4 };
    const level = Math.max(b.top, Math.min(r.top, b.bottom - h));
    if (r.right + GAP + WIDTH <= b.right) setPos({ left: r.right + GAP, top: level });
    else if (r.left - GAP - WIDTH >= b.left) setPos({ left: r.left - GAP - WIDTH, top: level });
    else {                                           // no room beside it: under it, or above it
      const left = Math.max(b.left, Math.min(r.left, b.right - WIDTH)), under = r.bottom + GAP;
      setPos({ left, top: under + h <= b.bottom || b.bottom - under >= r.top - b.top ? under : r.top - GAP - h });
    }
  }, [at, inside, item]);

  const key = `${who}|${item.id}|${item.image_data?.length}|${item.image_data?.slice(-24)}`;
  const [, fetched] = useState("");
  useEffect(() => {
    if (!item.image_data || photos.has(key)) return;
    let live = true;
    const t = setTimeout(() => {                     // not for every photo the cursor runs over
      api.get<{ image_data: string }>(`/sales/items/${item.id}/photo`).then((r) => {
        if (photos.size >= KEEP) photos.delete(photos.keys().next().value!);
        photos.set(key, r.image_data); if (live) fetched(key);
      }).catch(() => undefined);                     // the small one stays
    }, WAIT);
    return () => { live = false; clearTimeout(t); };
  }, [key, item.id, item.image_data]);

  const service = item.kind === "service", tracked = item.track_inventory !== false, stock = service ? null : stockChip(item.qty_available, item.low_stock, tracked);
  const spots = bins ? (item.bins || []).filter((b) => b.bin && b.available > 0) : [];
  const where = service ? "" : [place, spots.slice(0, 3).map((b) => (spots.length > 1 ? `${b.bin} (${qtyText(b.available)})` : b.bin)).join(", ")].filter(Boolean).join(", ");
  return createPortal(
    <div ref={ref} aria-hidden data-testid="picture-card" style={{ position: "fixed", width: WIDTH, left: pos?.left ?? 0, top: pos?.top ?? 0, visibility: pos ? undefined : "hidden" }}
      className="animate-menu-in pointer-events-none z-[55] overflow-hidden rounded-lg bg-white shadow-clay-drawer ring-1 ring-[rgb(var(--c-hairline))]">
      <div className={`border-b border-hairline bg-white ${item.image_data ? "h-[220px]" : "h-[152px]"}`}><ProductPicture key={item.id} of={item} size="card" draw photo={photos.get(key)} /></div>
      <div className="px-3.5 py-3">
        <p className="line-clamp-2 text-sm font-medium text-ink-primary">{item.name}</p>
        {item.sell_price != null && <p className="mt-1 text-base font-semibold tabular-nums text-ink-primary">{cash(item.sell_price)}</p>}
        <p className={`mt-0.5 text-xs tabular-nums ${stock?.warn ? "text-amber-800" : "text-ink-secondary"}`}>{service ? "Service" : stock!.label}</p>
        {where && <p className="mt-0.5 truncate text-xs text-ink-tertiary">{where}</p>}
      </div>
    </div>, document.body);
}
