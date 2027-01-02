// The customer's receipt, right after a sale or later from it: print it, email it or send it on WhatsApp.
import { useEffect, useState } from "react";
import Dialog from "../../components/Dialog";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { LoadFailed } from "../../components/Sheet";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { escapeHtml, printHtmlInFrame } from "../../lib/safeHtml";
import { fmtAt, loadShopTz } from "../../lib/shopTime";
import { money } from "../orders/types";
import { cash, saleState, taxLabel } from "./types";

type Receipt = {
  refunded?: number;   // what went back to the customer
  sale_number: string; shop_name: string; total: number; discount?: number; tax?: number; gift_card?: number; paid: boolean; created_at?: string | null;
  lines: { description: string; qty: number; total: number; serials?: string[] }[];
  client_email?: string | null; client_phone?: string | null; has_client_email?: boolean; text: string;
  // GST / VAT inside the prices, and the shop's ABN / VAT number (a tax invoice shows both)
  tax_lines?: { name: string; rate: number; amount: number; included: boolean }[];
  shop_tax_id?: { label: string; value: string } | null;
};

/** The shop's receipt template (Settings › Documents you print) through a hidden frame: no pop-up. Without
 *  a template it falls back to the built-in layout. */
export async function printReceipt(saleId: string, known?: Receipt | null) {
  try {
    const r = await api.get<{ html: string | null }>(`/documents/render-sale/${saleId}`);
    if (r?.html) { printHtmlInFrame(r.html); return; }
  } catch { /* fall back to the built-in receipt */ }
  const rc = known || await api.get<Receipt>(`/sales/${saleId}/receipt`);
  const rows = rc.lines.map((l) => `<tr><td>${l.qty !== 1 ? `${l.qty} × ` : ""}${escapeHtml(l.description)}${(l.serials || []).map((sn) => `<br><small>IMEI / SN ${escapeHtml(sn)}</small>`).join("")}</td><td class="r">${escapeHtml(money(l.total))}</td></tr>`).join("");
  const css = "body{font-family:Inter,system-ui,sans-serif;margin:0;padding:18px;color:#14213f;font-size:13px}h1{font-size:15px;margin:0}p{margin:2px 0 12px;color:#5b6b8c}table{width:100%;border-collapse:collapse}td{padding:4px 0}.r{text-align:right}.t td{border-top:1px dashed #c9d3ea;padding-top:8px;font-weight:700;font-size:15px}";
  const included = (rc.tax_lines || []).filter((t) => t.included).map((t) => `<tr><td><small>Includes ${escapeHtml(taxLabel(t.name, t.rate, false))}</small></td><td class="r"><small>${escapeHtml(money(t.amount))}</small></td></tr>`).join("");
  const state = rc.paid ? `${saleState(rc).label}${rc.refunded ? ` ${cash(rc.refunded)}` : ""}` : "Not paid yet";
  printHtmlInFrame(`<html><head><title>${escapeHtml(rc.sale_number)}</title><style>${css}</style></head><body><h1>${escapeHtml(rc.shop_name)}</h1>`
    + (rc.shop_tax_id ? `<p style="margin:2px 0">${escapeHtml(rc.shop_tax_id.label)} ${escapeHtml(rc.shop_tax_id.value)}</p>` : "")
    + `<p>Receipt ${escapeHtml(rc.sale_number)}${rc.created_at ? " · " + escapeHtml(fmtAt(rc.created_at, await loadShopTz())) : ""}</p>`
    + `<table>${rows}${rc.discount ? `<tr><td>Discount</td><td class="r">−${escapeHtml(money(rc.discount))}</td></tr>` : ""}${rc.tax ? `<tr><td>Tax</td><td class="r">${escapeHtml(money(rc.tax))}</td></tr>` : ""}<tr class="t"><td>Total</td><td class="r">${escapeHtml(money(rc.total))}</td></tr>${included}${rc.gift_card ? `<tr><td>Gift card</td><td class="r">−${escapeHtml(money(rc.gift_card))}</td></tr>` : ""}</table>`
    + `<p style="margin-top:12px">${escapeHtml(state)} · Thank you!</p></body></html>`);
}

/** Print, email or WhatsApp, for one sale. */
export function ReceiptActions({ saleId, onFlash, beside }: { saleId: string; onFlash: (m: string) => void; beside?: React.ReactNode }) {
  const [rc, setRc] = useState<Receipt | null>(null);
  const [failed, setFailed] = useState(false);
  const [email, setEmail] = useState(""), [phone, setPhone] = useState("");
  const [busy, setBusy] = useState<"" | "print" | "email">("");
  const load = () => {
    setFailed(false);
    api.get<Receipt>(`/sales/${saleId}/receipt`).then((r) => { setRc(r); setEmail(r.client_email || ""); setPhone(r.client_phone || ""); }).catch(() => setFailed(true));
  };
  useEffect(load, [saleId]);   // eslint-disable-line react-hooks/exhaustive-deps
  async function print() {
    setBusy("print");
    try { await printReceipt(saleId, rc); } catch (e: any) { onFlash(e.message || "Couldn't print the receipt"); } finally { setBusy(""); }
  }
  async function send() {
    setBusy("email");
    try { const r = await api.post<{ recipient: string }>(`/sales/${saleId}/receipt/email`, { email: email.trim() || null }); onFlash(`Receipt emailed to ${r.recipient}`); }
    catch (e: any) { onFlash(e.message || "Couldn't email the receipt"); } finally { setBusy(""); }
  }
  const digits = phone.replace(/[^0-9]/g, "");
  const href = rc && digits.length >= 7 ? `https://wa.me/${digits}?text=${encodeURIComponent(rc.text)}` : null;
  const onFile = !!rc?.has_client_email && !rc.client_email;      // there is one, this role just can't see it
  if (failed) return <LoadFailed what="the receipt" onRetry={load} />;
  return (
    <div className="form-sheet space-y-2.5">
      <div className="flex flex-wrap items-center gap-2"><ControlButton onClick={print} disabled={!rc} busy={busy === "print"} icon={<M n="print" c="text-base" />} className="max-sm:h-11">Print receipt</ControlButton>{beside}</div>
      <div className="flex gap-2">
        <input value={email} onChange={(e) => setEmail(e.target.value)} type="email" placeholder={onFile ? "The customer's own email" : "Customer email"} aria-label="Customer email" className="glass-input min-w-0 flex-1" />
        <ControlButton onClick={send} disabled={!rc || !(email.includes("@") || (onFile && !email.trim()))} busy={busy === "email"} icon={<M n="mail" c="text-base" />} className="w-[116px] max-sm:h-11">{busy === "email" ? "Sending…" : "Email"}</ControlButton>
      </div>
      <div className="flex gap-2">
        <input value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel" placeholder="Number with country code" aria-label="WhatsApp number" className="glass-input min-w-0 flex-1" />
        {href
          ? <a href={href} target="_blank" rel="noopener noreferrer" className={controlClass("plain", false, "w-[116px] max-sm:h-11")}><M n="chat" c="text-base" />WhatsApp</a>
          : <ControlButton disabled icon={<M n="chat" c="text-base" />} className="w-[116px] max-sm:h-11">WhatsApp</ControlButton>}
      </div>
    </div>
  );
}

export function ReceiptDialog({ saleId, number, onClose, onFlash }: { saleId: string; number: string; onClose: () => void; onFlash: (m: string) => void }) {
  return (
    <Dialog size="form" z={70} title={`Receipt ${number}`} onClose={onClose}>
      <ReceiptActions saleId={saleId} onFlash={onFlash} />
    </Dialog>
  );
}
