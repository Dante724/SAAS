// What the Sales page's parts share: the server's answers and a cart line.
import { money } from "../orders/types";
import { fitPicks, heldAt, type BinPick, type HeldBin } from "../../lib/stockBins";
import type { BadgeTone } from "../../components/Card";

/** A cashbox the till may take money into (GET /sales/till). */
export type Account = { id: string; name?: string; payment_option?: string; location_id?: string | null; currency_code?: string | null; allowed_actions?: string[]; drawer_closed?: boolean };
export type Till = {
  location: { id: string; name: string }; branches: { id: string; name: string }[];
  /** The branch asked for, when nothing can be sold there. */ not_here?: { id: string; name: string; closed: boolean } | null;
  accounts: Account[]; account_id: string | null; take_payments: boolean; services: boolean;
  today: { date: string; count: number; amount: number } | null;
};
/** A product or service the till sells (GET /sales/items, /sales/lookup). */
export type Item = {
  id: string; kind?: "product" | "service"; name: string; sku?: string | null; barcode?: string | null; code?: string | null; mpn?: string | null;
  category?: string | null; sell_price: number; qty_available?: number; qty_reserved?: number; low_stock?: boolean; track_inventory?: boolean; whole?: boolean;
  serialized?: boolean; serial?: string | null; bins?: HeldBin[]; image_data?: string | null; matched_on?: string | null;
};
export type ClientLite = { id: string; name?: string; phone?: string | null };
export type CartLine = {
  key: string; kind: "product" | "service"; ref_id: string; description: string; unit_price: number; qty: number; discount: number;
  /** The price was typed here, so the price list no longer moves it. */
  typed?: boolean;
  stock?: number | null;                       // at the branch that sells; null = not counted
  whole?: boolean;
  gone?: boolean;                              // archived since it was put in the sale
  serialized?: boolean; serials?: string[];    // one IMEI / serial per unit of a serialized product
  held?: HeldBin[]; picks?: BinPick[];         // where the product is at this branch, and what the line takes from
};
/** POST /sales/quote: the sale priced exactly as the charge will save it. */
export type Quote = {
  subtotal: number; discount: number; coupon: number; loyalty: number; discount_total: number;
  taxes: { name: string; rate: number; mode: string; amount: number }[]; tax_total: number; tax_included: number;
  total: number; gift_card: number; due: number;
  /** The price list's price of each line at its quantity; null for one typed by hand. */
  list_prices?: (number | null)[];
  problems: Partial<Record<"coupon" | "gift_card" | "loyalty", string>>;
  // Only over the seller's limit. `denied` = the role may not do this at all.
  approval?: { needed: boolean; denied?: boolean; code?: string; message?: string; action?: string; requested_pct?: number | null; max_pct?: number | null };
};
export type SaleRow = {
  id: string; sale_number: string; total: number; due?: number; paid: boolean; refunded?: number; created_at?: string | null;
  voided_at?: string | null; void_reason?: string | null; client_id?: string | null; client_name?: string | null;
  seller_name?: string | null; location_name?: string | null; items?: string; kinds?: string[]; profit?: number; total_cost?: number;
};
export type SaleDetail = SaleRow & {
  account_id?: string | null; gift_card: number; location_id?: string | null; subtotal?: number; discount?: number; tax?: number;
  tax_lines?: { name: string; rate: number; amount: number; included: boolean }[]; voided_by?: string | null;
  payments?: { account_id: string; account_name: string; amount: number; room: number; refunded?: number; payment_option?: string; closed?: boolean }[];   // one per method
  refund_anywhere?: boolean;                   // its branch or a cashbox of it is closed: any open cashbox may give the money back
  returns?: { id: string; created_at?: string | null; by?: string | null; amount?: number | null; reason?: string | null; to_pay: number;
    to_pay_by?: { account_id: string; account_name: string; amount: number; room: number; closed?: boolean }[];      // of a split payment: what each way of paying still owes
    refunds: { id: string; amount: number; account_name: string; voided: boolean }[] }[];
  /** What returns can still give back: the items' worth, and of that the gift card's and the money's part. */
  left?: { value: number; gift_card: number; money: number };
  whole_units?: boolean;                       // a currency without decimals
  lines: { id: string; kind: string; description: string; qty: number; unit_price?: number; discount?: number; total: number; returned?: number; returnable: number;
    serials?: string[]; serials_out?: string[]; sold_from?: string[]; sold_loose?: boolean }[];
};

export const round2 = (n: number) => Math.round(n * 100) / 100;
/** Half up on the written number, as the server rounds: 1.005 is 1.01, which plain Math.round on cents misses. */
export const roundTo = (n: number, whole?: boolean) => (whole ? Math.round(n) : Math.abs(n) < 1e-6 ? 0 : Number(`${Math.round(Number(`${n}e2`))}e-2`));
/** What bringing these quantities back refunds, worked out as the server does it. */
export function returnWorth(sale: SaleDetail, qty: Record<string, number>): { refund: number; gift: number } {
  const base = roundTo(sale.lines.reduce((s, l) => s + l.total, 0)), left = sale.left || { value: sale.total, gift_card: sale.gift_card, money: sale.total - sale.gift_card };
  if (!base || !sale.total || !sale.lines.some((l) => qty[l.id] > 0)) return { refund: 0, gift: 0 };
  let value = roundTo((sale.lines.reduce((s, l) => s + (qty[l.id] ? (l.total * qty[l.id]) / l.qty : 0), 0) * sale.total) / base, sale.whole_units);
  let gift = Math.min(roundTo((value * sale.gift_card) / sale.total, sale.whole_units), left.gift_card);
  if (sale.lines.every((l) => l.returnable - (qty[l.id] || 0) <= 1e-9)) { value = left.value; gift = left.gift_card; }      // the last items take what is left
  value = Math.min(value, left.value); gift = Math.min(gift, value);
  return { refund: Math.min(roundTo(value - gift), left.money), gift };
}
/** The ways a split sale was paid whose cashbox is closed since: their part comes out of an open one. */
export const closedWays = (sale?: SaleDetail | null) => ((sale?.payments?.length || 0) > 1 ? sale!.payments!.filter((p) => p.closed && p.room > 0) : []);
export const closedLabel = (ways: { account_name: string }[]) => `${ways.map((p) => p.account_name).join(" and ")} ${ways.length > 1 ? "are" : "is"} closed. ${ways.length > 1 ? "Their" : "Its"} part comes from`;
/** The cashbox a refund comes out of unless another is picked: the one that was paid into, else one of the same kind. */
export function refundBox(sale: SaleDetail | null, accounts: Account[]): string {
  const ways = sale?.payments || [], of = closedWays(sale)[0] || ways[0];
  return ((ways.length > 1 ? undefined : accounts.find((a) => a.id === sale?.account_id)) || accounts.find((a) => a.payment_option === of?.payment_option)
    || accounts.find((a) => a.payment_option === "cash") || accounts[0])?.id || "";
}
export const cash = (n?: number | null) => money(n ?? 0);
export const qtyText = (n: number) => String(Math.round(n * 10000) / 10000);

const KIND: Record<string, string> = { cash: "cash", card: "card", cashless: "bank transfer", gift_card: "gift card" };
/** How a sale was paid, in words: "Cash and card". The cashboxes themselves are in the sale. */
export function paidBy(kinds?: string[]): string {
  const w = (kinds || []).map((k) => KIND[k] || k);
  const s = w.length > 1 ? `${w.slice(0, -1).join(", ")} and ${w[w.length - 1]}` : w[0] || "";
  return s && s[0].toUpperCase() + s.slice(1);
}

/** A sale's state in a word or two, and its color. */
export function saleState(s: Pick<SaleRow, "paid" | "voided_at" | "refunded" | "total">): { label: string; tone: BadgeTone } {
  if (s.voided_at) return { label: "Deleted", tone: "danger" };
  if (!s.paid) return { label: "Not paid", tone: "warning" };
  const back = s.refunded || 0;
  if (back <= 0) return { label: "Paid", tone: "success" };
  return { label: back >= (s.total || 0) - 0.005 ? "Refunded" : "Partly refunded", tone: "neutral" };
}

/** Stock on an item row: a quiet count, amber only when it is running low (the product's own limit) or gone. */
export function stockChip(qty?: number | null, low?: boolean, tracked = true) {
  if (!tracked) return { label: "Not tracked", warn: false };
  const q = qty ?? 0;
  if (q <= 0) return { label: "Out of stock", warn: true };
  return low ? { label: `${qtyText(q)} left`, warn: true } : { label: `${qtyText(q)} in stock`, warn: false };
}

export const withQty = (l: CartLine, qty: number): CartLine => ({ ...l, qty, picks: l.held && fitPicks(l.picks, l.held, qty) });
export const lineTotal = (l: CartLine) => l.unit_price * l.qty * (1 - l.discount / 100);

/** A new cart line for an item, one of it. */
export function newLine(it: Item, placeId?: string): CartLine {
  const product = it.kind !== "service";
  return withQty({
    key: Math.random().toString(36).slice(2), kind: product ? "product" : "service", ref_id: it.id, description: it.name, unit_price: it.sell_price || 0,
    qty: 1, discount: 0, stock: product && it.track_inventory !== false ? it.qty_available ?? 0 : null, whole: product && it.whole !== false,
    serialized: !!it.serialized, serials: it.serial ? [it.serial] : [],
    held: it.serialized || !product || !it.bins ? undefined : heldAt(it.bins, placeId),
  }, 1);
}

/** Why this line can't be sold as it is, or null. A bin's trouble is told by the bin picker itself. */
export function lineProblem(l: CartLine, place: string): string | null {
  if (l.gone) return "No longer sold. Take it off the sale.";
  if (!(l.qty > 0)) return "Enter a quantity";
  if (l.whole && !Number.isInteger(l.qty)) return "Sold in whole pieces";
  if (l.stock != null && l.qty > l.stock) return l.stock > 0 ? `Only ${qtyText(l.stock)} in stock${place ? ` at ${place}` : ""}` : `Out of stock${place ? ` at ${place}` : ""}`;
  return null;
}

/** "GST 18%": the rate is added only when the tax's own name doesn't say it. */
export const taxLabel = (name: string, rate: number, included: boolean) => `${name.includes(`${qtyText(rate)}%`) ? name : `${name} ${qtyText(rate)}%`}${included ? ", in the price" : ""}`;
