// The cart stays on this device while it isn't paid: leaving the page or a reload brings it back, and a
// sale put on hold waits for its customer. One set per person, forgotten after two days.
import type { CartLine, ClientLite } from "./types";

export type SavedCart = { lines: CartLine[]; client: ClientLite | null; discount: number; coupon: string; giftCard: string; points: number; place?: string };
export type HeldCart = SavedCart & { id: string; at: number };
const KEEP_MS = 2 * 24 * 3600 * 1000;
const key = (who: string, what: "now" | "held") => `pos_cart_${what}_${who}`;

function read<T>(k: string): T | null { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch { return null; } }
function write(k: string, v: unknown) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode: nothing is kept */ } }

export const loadCart = (who: string): SavedCart | null => {
  const c = read<HeldCart>(key(who, "now"));
  return c && Array.isArray(c.lines) && Date.now() - c.at < KEEP_MS ? c : null;
};
export const keepCart = (who: string, c: SavedCart | null) => write(key(who, "now"), c && c.lines.length ? { ...c, at: Date.now() } : null);
export const heldCarts = (who: string): HeldCart[] => (read<HeldCart[]>(key(who, "held")) || []).filter((c) => c && Array.isArray(c.lines) && Date.now() - c.at < KEEP_MS);
export const saveHeld = (who: string, all: HeldCart[]) => write(key(who, "held"), all.length ? all : null);
