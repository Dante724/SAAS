// P2-20: the printed rota and the per-person, per-day timesheet. Pure functions from the server's
// JSON (/schedules/rota, /schedules/timesheet-days) to a self-contained HTML page, printed through
// the sandboxed frame (lib/safeHtml.printHtmlInFrame). Every value from the server is escaped.

export type RotaPlan = { kind: string; start?: string | null; end?: string | null; note?: string | null; planned_hours: number };
export type Rota = { date_from: string; date_to: string; days: string[]; people: { employee_id: string; name: string; planned_hours: number; days: Record<string, RotaPlan[]> }[] };
export type DayRow = {
  employee_id: string; employee_name: string; date: string; planned?: string | null; planned_hours: number;
  first_in?: string | null; last_out?: string | null; worked_hours: number; job_hours: number; billable_hours: number;
  overtime_hours: number; entries: number; approved: number; running?: boolean;
};
export type DayTotals = { employee_id: string; employee_name: string; planned_hours: number; worked_hours: number; billable_hours: number; overtime_hours: number; days_worked: number };
export type TimesheetDays = { date_from: string; date_to: string; rows: DayRow[]; totals: DayTotals[] };

const ABSENCE: Record<string, string> = { day_off: "Day off", vacation: "Vacation", sick: "Sick" };

export function esc(v: unknown): string {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));
}

/** 7.5 → "7h 30m"; 0 → "—". */
export function hm(h: number): string {
  const m = Math.round((Number(h) || 0) * 60);
  return m ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m` : "—";
}

const day = (iso: string, opts: Intl.DateTimeFormatOptions) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, opts);
const range = (a: string, b: string) => `${day(a, { day: "numeric", month: "short", year: "numeric" })} – ${day(b, { day: "numeric", month: "short", year: "numeric" })}`;

// Stripe-light print styling: Geist, sapphire accents, hairline rules, landscape A4.
const CSS = `
@page { size: A4 landscape; margin: 12mm; }
* { box-sizing: border-box; }
body { font-family: "Geist Variable", "Geist", "Inter", system-ui, sans-serif; color: #14213f; font-size: 10.5px; margin: 0; }
h1 { font-size: 17px; margin: 0 0 2px; font-weight: 700; }
.sub { color: #6c7a99; margin: 0 0 12px; }
table { width: 100%; border-collapse: collapse; table-layout: fixed; }
th { text-align: left; font-weight: 600; color: #435577; border-bottom: 1.5px solid #0059ba; padding: 6px 6px; }
td { border-bottom: 1px solid #e2e8f0; padding: 6px; vertical-align: top; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.name { font-weight: 600; }
.shift { display: block; color: #0059ba; font-weight: 600; font-variant-numeric: tabular-nums; }
.off { display: block; color: #92400e; font-weight: 600; }
.note { display: block; color: #6c7a99; font-size: 9.5px; }
tr.total td { font-weight: 700; white-space: nowrap; border-bottom: 1.5px solid #cbd5e1; background: #f8fafc; }
tr { page-break-inside: avoid; }
.foot { margin-top: 10px; color: #9aa7c4; font-size: 9px; }
`;

function page(title: string, sub: string, body: string): string {
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>${CSS}</style></head>`
    + `<body><h1>${esc(title)}</h1><p class="sub">${esc(sub)}</p>${body}`
    + `<p class="foot">Printed ${esc(new Date().toLocaleString())} · Teckli</p></body></html>`;
}

function planCell(p: RotaPlan): string {
  if (p.kind === "shift") return `<span class="shift">${esc(p.start)}–${esc(p.end)}</span>${p.note ? `<span class="note">${esc(p.note)}</span>` : ""}`;
  return `<span class="off">${esc(ABSENCE[p.kind] || p.kind)}</span>${p.note ? `<span class="note">${esc(p.note)}</span>` : ""}`;
}

/** The rota: a row per person, a column per day, and the planned hours. */
export function rotaHtml(r: Rota, shop = ""): string {
  const head = `<tr><th style="width:16%">Person</th>${r.days.map((d) => `<th>${esc(day(d, { weekday: "short", day: "numeric", month: "short" }))}</th>`).join("")}<th class="num" style="width:8%">Planned</th></tr>`;
  const rows = r.people.map((p) => `<tr><td class="name">${esc(p.name)}</td>${r.days.map((d) => `<td>${(p.days[d] || []).map(planCell).join("")}</td>`).join("")}<td class="num">${hm(p.planned_hours)}</td></tr>`).join("");
  const empty = r.people.length ? "" : `<tr><td colspan="${r.days.length + 2}">Nobody on the rota.</td></tr>`;
  return page(`Rota${shop ? ` · ${shop}` : ""}`, range(r.date_from, r.date_to), `<table><thead>${head}</thead><tbody>${rows}${empty}</tbody></table>`);
}

/** The timesheet: per person, a row per day with what they worked, then their total. */
export function timesheetHtml(t: TimesheetDays, shop = ""): string {
  const head = `<tr><th style="width:15%">Person</th><th style="width:12%">Date</th><th>Planned</th><th>In</th><th>Out</th>`
    + `<th class="num">Worked</th><th class="num">On jobs</th><th class="num">Billable</th><th class="num">Overtime</th><th class="num">Approved</th></tr>`;
  let body = "";
  for (const tot of t.totals) {
    const mine = t.rows.filter((x) => x.employee_id === tot.employee_id);
    body += mine.map((x, i) => `<tr><td class="name">${i === 0 ? esc(x.employee_name) : ""}</td>`
      + `<td>${esc(day(x.date, { weekday: "short", day: "numeric", month: "short" }))}</td><td>${esc(x.planned || "")}</td>`
      + `<td>${esc(x.first_in || "")}</td><td>${esc(x.running ? "running" : x.last_out || "")}</td>`
      + `<td class="num">${hm(x.worked_hours)}</td><td class="num">${hm(x.job_hours)}</td><td class="num">${hm(x.billable_hours)}</td>`
      + `<td class="num">${hm(x.overtime_hours)}</td><td class="num">${x.entries ? `${x.approved}/${x.entries}` : ""}</td></tr>`).join("");
    body += `<tr class="total"><td>${esc(tot.employee_name)}</td><td>${tot.days_worked} day${tot.days_worked === 1 ? "" : "s"}</td>`
      + `<td>${hm(tot.planned_hours)} planned</td><td></td><td></td><td class="num">${hm(tot.worked_hours)}</td><td></td>`
      + `<td class="num">${hm(tot.billable_hours)}</td><td class="num">${hm(tot.overtime_hours)}</td><td></td></tr>`;
  }
  if (!t.totals.length) body = `<tr><td colspan="10">No time or planned shifts in this range.</td></tr>`;
  return page(`Timesheet${shop ? ` · ${shop}` : ""}`, range(t.date_from, t.date_to), `<table><thead>${head}</thead><tbody>${body}</tbody></table>`);
}
