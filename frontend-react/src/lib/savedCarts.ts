// Where the counter's carts are kept on this device (pages/sales/carts.ts). On its own, without imports,
// so that the API client can use it when a session ends.
export const CART_PREFIX = "pos_cart_";
export const cartKeys = () => { try { return Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i) || "").filter((k) => k.startsWith(CART_PREFIX)); } catch { return []; } };

/** The session ended by itself: the carts stay for the person who made them, without their customers'
 *  names and contact details. The customer's id stays, and the counter reads the name again. */
export function forgetCartNames() {
  const strip = (c: any) => (c?.client ? { ...c, client: c.client.id ? { id: c.client.id } : null } : c);
  for (const k of cartKeys()) {
    try {
      const v = JSON.parse(localStorage.getItem(k) || "null");
      localStorage.setItem(k, JSON.stringify(Array.isArray(v) ? v.map(strip) : strip(v)));
    } catch { try { localStorage.removeItem(k); } catch { /* storage is blocked: nothing is kept */ } }
  }
}
