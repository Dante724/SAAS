import { escapeHtml as esc } from "../../lib/safeHtml";
import { fmtDay } from "../../lib/serverTime";
import { showNotice } from "../../lib/notice";
import { Order, deviceName, money } from "./types";

const row = (label: string, value?: string | null) => value ? `<div class="row"><span class="label">${esc(label)}</span><span class="value">${esc(value)}</span></div>` : "";

/** One receipt page per work order. Names and notes are customer text, so every value is escaped. */
export function receiptsHtml(orders: Order[], statusName: (o: Order) => string | undefined): string {
  return `<!DOCTYPE html><html><head><title>Work order receipts</title><style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #111; }
    .receipt { page-break-after: always; padding: 24px; max-width: 400px; margin: 0 auto; }
    .receipt:last-child { page-break-after: auto; }
    .header { text-align: center; border-bottom: 2px solid #111; padding-bottom: 12px; margin-bottom: 16px; }
    .header h1 { font-size: 18px; } .sub { font-size: 12px; color: #555; margin-top: 4px; }
    .number { font-family: monospace; font-size: 14px; letter-spacing: 2px; text-align: center; margin: 12px 0; padding: 8px; border: 1px solid #ddd; }
    .row { display: flex; justify-content: space-between; gap: 12px; padding: 4px 0; font-size: 14px; }
    .label { color: #555; } .value { font-weight: 600; text-align: right; }
    .section { margin-top: 12px; padding-top: 8px; border-top: 1px dashed #bbb; }
    .total { border-top: 2px solid #111; margin-top: 12px; padding-top: 8px; }
    .footer { margin-top: 20px; text-align: center; font-size: 12px; color: #555; }
  </style></head><body>${orders.map((o) => `<div class="receipt">
    <div class="header"><h1>Work order receipt</h1><div class="sub">Printed ${esc(new Date().toLocaleString())}</div></div>
    <div class="number">${esc(o.order_number || o.id)}</div>
    ${row("Status", statusName(o) || o.status)}${row("Technician", o.assigned_to?.name)}${row("Due", fmtDay(o.due_at))}${row("Scheduled", fmtDay(o.scheduled_for))}
    <div class="section">${row("Customer", o.client?.name || "Walk-in")}${row("Phone", o.client?.phone)}</div>
    ${o.device ? `<div class="section">${row("Device", deviceName(o.device) === "—" ? "" : deviceName(o.device))}${row("Serial", o.device.serial)}</div>` : ""}
    <div class="total">${row("Total", money(o.total))}</div>
    <div class="footer">Thank you for your business</div>
  </div>`).join("")}</body></html>`;
}

export function printReceipts(orders: Order[], statusName: (o: Order) => string | undefined) {
  if (!orders.length) return;
  const w = window.open("", "_blank");
  if (!w) { showNotice("Your browser blocked the print window. Allow pop-ups for this site and try again."); return; }
  w.document.write(receiptsHtml(orders, statusName));
  w.document.close();
  w.onload = () => w.print();
}
