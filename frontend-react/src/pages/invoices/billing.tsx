import { useEffect, useRef, useState, type ReactNode } from "react";
import { M } from "../../components/Shell";
import { hueText, tint } from "../../lib/tint";
import { money } from "../orders/types";
import { api } from "../../api/client";
import { deliveryText, deliveryTone, type Delivery, type Tone } from "../../lib/delivery";
import { buttonClass } from "../../components/Button";
import SharedDrawer from "../../components/Drawer";
import { fmtDay } from "../../lib/serverTime";

/* Shared bits for the billing drawers (invoice view, record payment, credit notes). */

export type Payment = { id?: string; method: string; kind?: string; amount: number; reference?: string | null; paid_at?: string };
export type CreditNoteRef = { id: string; number?: string | null; status: string; total: number; issued_at?: string | null };
export type InvoiceLine = { description?: string; qty?: number; unit_price?: number; total?: number; item?: string | null };
export type InvoiceDetail = {
  id: string; invoice_number?: string; status?: string; display_mode?: string; bundle_display?: string; has_folded_kits?: boolean;
  subtotal?: number; discount?: number; tax?: number; total?: number;
  amount_paid?: number; credited?: number; balance_due?: number;
  issued_at?: string | null; due_at?: string | null; comment?: string;
  client_id?: string | null; location_id?: string | null; customer?: { id: string; name?: string; email?: string } | null;
  payer?: { id: string; name?: string; email?: string } | null;
  lines?: InvoiceLine[]; orders?: { id: string; order_number?: string }[];
  payments?: Payment[]; credit_notes?: CreditNoteRef[];
};

export const DISPLAY_MODES: { key: string; label: string; hint: string }[] = [
  { key: "detailed", label: "Detailed", hint: "Every service and product as its own line" },
  { key: "simplified", label: "Simplified", hint: "One line per work order" },
  { key: "one_line", label: "One line", hint: "A single line for the whole invoice" },
];

// For kits that print as one line; amounts never change.
export const KIT_DISPLAYS: { key: string; label: string; hint: string }[] = [
  { key: "grouped", label: "As on the job", hint: "Kits print the way they're set on the job" },
  { key: "ungrouped", label: "Item by item", hint: "Every service and product in a kit as its own line" },
];

/** I6 — email or text an invoice to the customer. Returns the sentence to show: the server's
 *  delivery message, so the screen never says "sent" when it wasn't. Throws on an API error. */
export async function sendInvoice(id: string, channel?: "auto" | "email" | "sms"): Promise<{ text: string; tone?: Tone }> {
  const r = await api.post<{ ok: boolean; status?: string; error?: string | null; recipient?: string | null; delivery?: Delivery }>(
    `/finance/invoices/${id}/send`, channel && channel !== "auto" ? { channel } : {});
  const fallback = r?.ok === false ? (r.error || "The invoice wasn't sent.") : "Invoice sent to the customer.";
  return { text: deliveryText(r?.delivery, fallback), tone: deliveryTone(r?.delivery) ?? (r?.ok === false ? "warn" : undefined) };
}

export const isVoid = (s?: string) => ["cancelled", "canceled", "void", "voided"].includes(s || "");

// Money in the org currency, always with cents (the shared money() formatter, sign in front).
export function cash(n?: number | null) {
  const v = Number(n || 0);
  return `${v < 0 ? "−" : ""}${money(Math.abs(v))}`;
}

// Mirrors services/money.d2: round half-up to the cent.
export const round2 = (n: number) => Math.round((n + Number.EPSILON) * 100) / 100;

export const todayIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export const fmtDate = (iso?: string | null) => fmtDay(iso) || "—";

export const inputCls = "w-full bg-white border border-slate-200 rounded-xl text-sm px-3 h-9 outline-none focus:border-primary focus:ring-2 focus:ring-primary/10";
export const labelCls = "block text-xs font-medium text-ink-secondary mb-1";

/* Days an invoice is late: only once it has a due date in the past and still owes money.
   This is the one thing on an invoice that turns red. */
export function daysLate(inv: { due_at?: string | null; balance_due?: number | null; status?: string; days_late?: number | null }): number {
  // The server counts the days on the branch's calendar (0 for a draft, a paid or cancelled one, or a dropped job): its word goes.
  if (typeof inv.days_late === "number") return Math.max(0, Math.round(inv.days_late));
  if (!inv.due_at || isVoid(inv.status) || round2(inv.balance_due || 0) <= 0) return 0;
  const due = new Date(inv.due_at); due.setHours(0, 0, 0, 0);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  return Math.max(0, Math.round((today.getTime() - due.getTime()) / 86400000));
}
export const lateText = (n: number) => `${n} day${n === 1 ? "" : "s"} late`;

/* One pill for invoices and credit notes, list and drawer alike: a soft tint of the status
   hue (lib/tint keeps it readable in dark mode), sentence case, semibold. */
const STATUS_HUE: Record<string, string> = {
  draft: "#64748b", issued: "#2c72d9", partial: "#BA7517", paid: "#1D9E75",
  canceled: "#64748b", cancelled: "#64748b", void: "#64748b", voided: "#64748b",
};
export function StatusPill({ status, label }: { status?: string; label: string }) {
  const hue = STATUS_HUE[status || ""] || "#64748b";
  return <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold whitespace-nowrap" style={{ background: tint(hue), color: hueText(hue) }}>{label}</span>;
}

/* "⋮" menu for the extra actions on a row or in a drawer footer. Items render only while it
   is open, so the closed menu adds nothing to the page. The list is placed with fixed
   coordinates so a scrolling table or drawer body never clips it; it opens upward when
   there's no room below. */
export type MenuItem = { label: string; icon?: string; onClick: () => void; danger?: boolean; disabled?: boolean; hidden?: boolean; title?: string; note?: string };   // note: a visible sub-line, e.g. why it's greyed
export function MoreMenu({ items, label = "More actions", className = "", align = "end" }: { items: MenuItem[]; label?: string; className?: string; align?: "start" | "end" }) {
  const [pos, setPos] = useState<{ left?: number; right?: number; top?: number; bottom?: number } | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!pos) return;
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setPos(null); };
    // Escape closes just the menu: caught first, so the drawer around it stays open.
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setPos(null); btn.current?.focus(); } };
    const close = () => setPos(null);
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc, true);
    window.addEventListener("resize", close); window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc, true);
      window.removeEventListener("resize", close); window.removeEventListener("scroll", close, true);
    };
  }, [pos]);
  const shown = items.filter((i) => !i.hidden);
  if (!shown.length) return null;
  function toggle() {
    if (pos) { setPos(null); return; }
    const r = btn.current?.getBoundingClientRect();
    const vh = window.innerHeight || 800, vw = window.innerWidth || 1200;
    if (!r) { setPos({ right: 16, top: 16 }); return; }
    const x = align === "start" ? { left: Math.max(8, r.left) } : { right: Math.max(8, vw - r.right) };
    setPos(vh - r.bottom < shown.length * 40 + 24 ? { ...x, bottom: vh - r.top + 4 } : { ...x, top: r.bottom + 4 });
  }
  return (
    <div ref={ref} className={`relative ${className}`} onClick={(e) => e.stopPropagation()}>
      <button ref={btn} type="button" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={!!pos} onClick={toggle}
        className="w-9 h-9 rounded-lg grid place-items-center text-ink-tertiary hover:text-ink-primary hover:bg-slate-100 transition-colors"><M n="more_vert" c="text-lg" /></button>
      {pos && (
        <div role="menu" style={{ position: "fixed", left: pos.left, right: pos.right, top: pos.top, bottom: pos.bottom }}
          className="z-[80] min-w-[200px] bg-white border border-slate-200 rounded-xl shadow-menu p-1.5">
          {shown.map((i) => (
            <button key={i.label} role="menuitem" type="button" disabled={i.disabled} title={i.title} onClick={() => { setPos(null); btn.current?.focus(); i.onClick(); /* a panel it opens hands the keyboard back to this button */ }}
              className={`w-full flex ${i.note ? "items-start" : "items-center"} gap-2.5 px-2.5 py-2 rounded-lg text-left text-sm whitespace-nowrap disabled:text-ink-disabled disabled:cursor-not-allowed disabled:hover:bg-transparent ${i.danger ? "text-rose-700 hover:bg-rose-50" : "text-ink-primary hover:bg-slate-50"}`}>
              {i.icon && <M n={i.icon} c={`text-base ${i.disabled ? "text-ink-disabled" : i.danger ? "" : "text-ink-tertiary"}`} />}
              {i.note ? <span>{i.label}<span className="block text-xs font-normal leading-snug text-ink-tertiary mt-0.5">{i.note}</span></span> : i.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* Right-hand drawer used by every billing panel: a thin wrapper over the shared Drawer, kept so
   the billing screens can keep passing a pixel `width` (snapped to the nearest shared size).
   `z` lets a drawer open on top of another. The footer's main button comes first, on the left. */
export function Drawer({ title, sub, onClose, children, footer, z = 50, width = 560, label }: {
  title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode; z?: number; width?: number; label: string;
}) {
  const size = width <= 500 ? "sm" : width <= 700 ? "md" : "lg";
  return <SharedDrawer title={title} sub={sub} label={label} onClose={onClose} footer={footer} z={z} size={size}>{children}</SharedDrawer>;
}

// Kept as names for the ~14 billing screens that import them; they are the shared Button looks.
export const btnGhost = buttonClass("secondary");
export const btnPrimary = buttonClass("primary");
export const btnDanger = buttonClass("danger");

export function ErrorNote({ msg }: { msg: string | null }) {
  return msg ? <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{msg}</div> : null;
}
