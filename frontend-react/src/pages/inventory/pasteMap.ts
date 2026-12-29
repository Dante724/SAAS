// 144bn — smart paste for bulk posting. Pure, testable column-mapping logic:
// header auto-detect → content heuristics → caller shows a correctable mapping bar.
// No UI, no network — just text in, {grid, map, rows} out, so it can be unit-tested.

export type PasteField = "code" | "mpn" | "name" | "qty" | "cost" | "markup" | "type" | "serials" | "ignore";
// product_type (16a): the sheet's "Type" cell — serialized / expiry-tracked; only shapes new products.
// serials: one cell per line, comma / semicolon / newline separated (only set when a column maps to it)
// purchase_price is "" when nobody has typed a cost (blank) — kept apart from a typed 0 (free stock
// entered on purpose), so an untouched row defaults to the product's last known cost on the server
// instead of silently booking free stock (blocker B-01 follow-up).
export type PostRow = { code: string; mpn: string; name: string; qty: number; purchase_price: number | ""; markup_pct: number; product_type?: string; serials?: string; bin_id?: string };

// ── Blocker B-01 follow-up: a blank cost is not a free one ───────────────────
// A blank cost ("") is sent as null so the server falls back to the product's last known cost (or
// refuses a brand-new product); a typed 0 is sent as 0 (free stock on purpose). Never `Number(x) ||
// null`, which turns a deliberate 0 into a blank and silently books free stock. These live here, in
// the pure module, so the posting screen and its test share them with no UI/network dependencies.
export const postingCost = (v: number | "" | null | undefined): number | null =>
  v === "" || v === null || v === undefined ? null : Number(v);

// Picking a product on a purchase-order line prefills its cost ONLY when there is a real one to
// prefill — the first positive of cost_price / avg_cost. A product with no cost yet (0 or unset),
// or one whose cost is hidden from a role that can't see prices (undefined), leaves the line BLANK
// ("") so it is never saved — and received — at a silent 0. A deliberate free line is a typed 0.
export const knownCost = (p?: { cost_price?: number | null; avg_cost?: number | null } | null): number | "" => {
  for (const v of [p?.cost_price, p?.avg_cost]) {
    const n = Number(v);
    if (Number.isFinite(n) && n > 0) return n;
  }
  return "";
};

export type CostCand = { id: string; last_cost?: number | null; has_last_cost?: boolean };
// `purchase_price` is the cost the person TYPED (read from the entered row, never from the preview
// response — a role that can't see prices has it stripped there). last_cost / has_last_cost are the
// matched product's; candidates carry their own, so a blank row follows the product now chosen.
export type CostRow = {
  purchase_price: number | "" | null | undefined;
  last_cost?: number | null; has_last_cost?: boolean;
  chosen?: string; part_id?: string | null; candidates?: CostCand[];
};
// The last cost (and whether one exists) of the product this row is actually set to: the matched
// part, the chosen candidate for an "unsure" row, or none for a new product. has_last_cost is a
// yes/no that survives cost redaction; cost is the amount (undefined when the role can't see it).
const chosenLast = (r: CostRow): { has: boolean; cost: number | null | undefined } => {
  if (!r.chosen || r.chosen === "__new__") return { has: false, cost: undefined };   // new product
  if (r.part_id && r.chosen === r.part_id) return { has: !!r.has_last_cost, cost: r.last_cost };
  const c = r.candidates?.find((x) => x.id === r.chosen);
  if (c) return { has: !!c.has_last_cost, cost: c.last_cost };
  return { has: !!r.has_last_cost, cost: r.last_cost };
};
// The cost the review shows will really be booked: the typed cost, else the chosen product's last
// cost. Null when the role can't see the amount (show the "last cost" wording without a number) or
// when there's nothing to fall back on.
export const bookedCost = (r: CostRow): number | null => {
  const typed = postingCost(r.purchase_price);
  return typed !== null ? typed : (chosenLast(r).cost ?? null);
};
// Why that cost: "typed" (entered, incl. 0), "last_cost" (blank → the chosen product's last known
// cost, warn), or "needed" (nothing to fall back on — the commit refuses it until a cost is set).
export const costSource = (r: CostRow): "typed" | "last_cost" | "needed" => {
  if (postingCost(r.purchase_price) !== null) return "typed";
  return chosenLast(r).has ? "last_cost" : "needed";
};

// ── B-01 follow-up: never guess the product for a similar ("unsure") name ────
// The review used to preselect an unsure row's first candidate, so stock booked onto the wrong
// product (a new "QA Free thing" landed on "QA Wire"). Now an unsure name starts with nothing
// chosen and must be picked; only an exact match chooses itself, and a genuinely new name is new.
// "" = nothing chosen yet (blocks posting; never creates a product). These are pure so both the
// stock-posting screen and the purchase-order import share them with their tests.
export type MatchStatus = "matched" | "unsure" | "new";
// What a row is set to when the review first opens.
// B1: an exact match ALWAYS wins — even over a kept "" (left unchosen) or a kept "__new__". So
// re-reviewing after creating a product with the same name snaps onto that product instead of
// booking a duplicate. A real earlier pick (an "unsure" row the user actually chose) still survives
// Back → edit → review; an empty kept choice never wins, because "" means "not decided", not a pick.
export const initialChoice = (
  status: MatchStatus, partId: string | null | undefined, keptChosen?: string,
): string => (status === "matched" && partId) ? partId
  : keptChosen ? keptChosen            // only a non-empty kept choice ("" and undefined fall through)
  : status === "new" ? "__new__"
  : "";
// Any row with nothing chosen blocks the post and must never create a product — not just "unsure"
// rows (B1: a "matched" row that was left empty must not slip through as a new product either).
export const needsChoice = (r: { chosen: string }): boolean => !r.chosen;
// Only "__new__" creates a product. An unchosen row ("") is neither new nor matched.
export const isNewChoice = (chosen: string): boolean => chosen === "__new__";

export const FIELD_LABELS: Record<PasteField, string> = {
  code: "Code / SKU", mpn: "MPN", name: "Name", qty: "Qty", cost: "Cost", markup: "Markup %", type: "Product type", serials: "Serials", ignore: "Ignore",
};
export const FIELD_ORDER: PasteField[] = ["code", "mpn", "name", "qty", "cost", "markup", "type", "serials", "ignore"];

// Header synonyms per field (normalised: lowercase, punctuation stripped).
const SYN: Record<Exclude<PasteField, "ignore">, string[]> = {
  code: ["code", "sku", "part", "part#", "partno", "partnumber", "part number", "item", "item#", "itemno", "barcode", "upc", "ref"],
  // opa: the manufacturer's part number has its own product field now, not an alias of code
  mpn: ["mpn", "mfrpn", "mfr pn", "mfrpart", "mfr part", "mfr part#", "mfgpn", "mfg part", "mfg part#",
    "manufacturer part", "manufacturer part number", "manufacturerpartnumber", "manufacturer pn", "oem part", "oem part#", "oempn"],
  name: ["name", "description", "desc", "product", "productname", "item name", "title", "details"],
  qty: ["qty", "quantity", "count", "units", "unit", "onhand", "on hand", "received", "qtyreceived", "qty received", "pcs", "stock"],
  cost: ["cost", "unitcost", "unit cost", "price", "unitprice", "unit price", "buy", "buyprice", "purchase", "purchaseprice", "purchase price", "wholesale", "net", "rate"],
  markup: ["markup", "margin", "markup%", "margin%", "mkup", "uplift"],
  type: ["type", "product type", "producttype", "item type", "tracking", "tracked by", "serialized", "serialised"],
  serials: ["serials", "serial", "serial numbers", "serialnumbers", "serial no", "serialno", "sn", "imei", "imeis"],
};

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9%# ]/g, "").trim();
// A cell is numeric if it is only digits + grouping/decimal marks (and has a digit): "60.50", "42,75", "1,234.56", "10", "-5".
const isNum = (s: string) => { const t = s.trim(); return /\d/.test(t) && /^\$?\s*-?[\d.,]+%?$/.test(t); };
const hasDec = (s: string) => /[.,]\d/.test(s);
// Locale-aware: when both . and , appear, the LAST one is the decimal; a lone comma is a decimal only
// when it leaves 1-2 trailing digits (42,75), otherwise it's a thousands separator (1,234).
// Money columns (`money`): a single "." followed by exactly three digits separates thousands too
// ("1.500" is 1500 in a price list from a "1.500,00" country; no price has three decimals), as do
// repeated dots ("1.500.000"). Quantities are left alone: "1.500" units stays 1.5.
export const toNum = (s: string, money = false): number | null => {
  let t = (s || "").replace(/[^0-9.,\-]/g, "").trim();
  if (!t) return null;
  const hasC = t.includes(","), hasD = t.includes(".");
  if (money && hasD && !hasC) {
    const parts = t.split(".");
    if (parts.length > 2 || parts[1].length === 3) t = parts.join("");
  } else if (hasC && hasD) {
    t = t.lastIndexOf(",") > t.lastIndexOf(".") ? t.replace(/\./g, "").replace(",", ".") : t.replace(/,/g, "");
  } else if (hasC) {
    const parts = t.split(",");
    t = (parts.length === 2 && parts[1].length <= 2) ? parts[0] + "." + parts[1] : t.replace(/,/g, "");
  }
  const n = parseFloat(t);
  return isNaN(n) ? null : n;
};

export function parseGrid(text: string): string[][] {
  // Per-line delimiter: tab-paste from Excel is tab-delimited, so split on tab when present and leave
  // commas alone (handles "1,234" and names with commas); fall back to comma only for CSV-style lines.
  return text.split(/\r?\n/).map((l) => l.replace(/\s+$/, "")).filter((l) => l.trim().length > 0)
    .map((l) => (l.includes("\t") ? l.split("\t") : l.split(",")).map((c) => c.trim()));
}

export function headerFieldFor(cell: string): PasteField | null {
  const n = norm(cell); if (!n) return null;
  for (const f of ["code", "mpn", "name", "qty", "cost", "markup", "type", "serials"] as const) {
    if (SYN[f].some((s) => n === s || n.replace(/ /g, "") === s.replace(/ /g, ""))) return f;
  }
  return null;
}

// A row is a header if ≥2 cells map to a field AND no cell is a bare number (data rows have numbers).
export function looksLikeHeaderRow(cells: string[]): boolean {
  const hits = cells.filter((c) => headerFieldFor(c) !== null).length;
  const anyNumeric = cells.some((c) => c && isNum(c));
  return hits >= 2 && !anyNumeric;
}

export function headerMap(cells: string[]): PasteField[] {
  const seen = new Set<PasteField>();
  return cells.map((c) => {
    const f = headerFieldFor(c);
    if (f && !seen.has(f)) { seen.add(f); return f; }
    return "ignore";
  });
}

// No header → infer each column from its data.
export function heuristicMap(grid: string[][]): PasteField[] {
  const cols = grid.reduce((m, r) => Math.max(m, r.length), 0);
  const stat = [];
  for (let c = 0; c < cols; c++) {
    const vals = grid.map((r) => (r[c] ?? "").trim()).filter((v) => v !== "");
    const n = vals.length || 1;
    stat.push({
      c,
      numeric: vals.filter(isNum).length / n,
      decimal: vals.filter(hasDec).length / n,
      spaces: vals.filter((v) => /\s/.test(v)).length / n,
      codey: vals.filter((v) => /[-/]/.test(v) || /[a-z]\d|\d[a-z]/i.test(v)).length / n,
      avgLen: vals.reduce((a, v) => a + v.length, 0) / n,
    });
  }
  const map: PasteField[] = new Array(cols).fill("ignore");
  const textCols = stat.filter((s) => s.numeric < 0.5);
  // name = the wordiest text column
  const nameCol = [...textCols].sort((a, b) => (b.spaces - a.spaces) || (b.avgLen - a.avgLen))[0];
  if (nameCol) map[nameCol.c] = "name";
  // code = a code-like text column that isn't the name column
  const codeCol = textCols.filter((s) => s.c !== nameCol?.c).sort((a, b) => b.codey - a.codey)[0];
  if (codeCol) map[codeCol.c] = "code";
  // numeric columns: most-decimal → cost, the other → qty
  const numCols = stat.filter((s) => s.numeric >= 0.5).sort((a, b) => a.c - b.c);
  const costCol = [...numCols].sort((a, b) => b.decimal - a.decimal)[0];
  if (costCol) map[costCol.c] = "cost";
  const qtyCol = numCols.filter((s) => s.c !== costCol?.c)[0];
  if (qtyCol) map[qtyCol.c] = "qty";
  return map;
}

export function gridToRows(grid: string[][], map: PasteField[]): PostRow[] {
  return grid.map((cells) => {
    const row: PostRow = { code: "", mpn: "", name: "", qty: 1, purchase_price: "", markup_pct: 0 };
    map.forEach((f, c) => {
      const v = (cells[c] ?? "").trim(); if (f === "ignore" || !v) return;
      if (f === "code") row.code = v;
      else if (f === "mpn") row.mpn = v;
      else if (f === "name") row.name = v;
      else if (f === "qty") { const n = toNum(v); if (n !== null) row.qty = n; }
      else if (f === "cost") { const n = toNum(v, true); if (n !== null) row.purchase_price = n; }
      else if (f === "markup") { const n = toNum(v); if (n !== null) row.markup_pct = n; }
      else if (f === "type") row.product_type = v;
      else if (f === "serials") row.serials = v;
    });
    return row;
  }).filter((r) => r.code || r.mpn || r.name);
}

// Re-derive rows for a new column mapping while keeping any field the user hand-edited.
// A field is treated as a manual override when the current value differs from what the OLD mapping
// auto-produced for that row; everything else follows the new mapping. Rows stay index-aligned
// because the grid is unchanged (structural row add/delete clears the mapping bar in the caller).
export function mergeRemap(grid: string[][], oldMap: PasteField[], newMap: PasteField[], currentRows: PostRow[]): PostRow[] {
  const oldBase = gridToRows(grid, oldMap);
  const newBase = gridToRows(grid, newMap);
  const keys: (keyof PostRow)[] = ["code", "mpn", "name", "qty", "purchase_price", "markup_pct", "product_type", "serials"];
  return newBase.map((r, i) => {
    const old = oldBase[i], cur = currentRows[i];
    if (!old || !cur) return r;
    const out = { ...r };
    keys.forEach((k) => { if (cur[k] !== old[k]) (out[k] as PostRow[typeof k]) = cur[k]; });
    return out;
  });
}

// Full pipeline: header → remembered map (same column count) → heuristics.
export function analyzePaste(text: string, remembered?: PasteField[] | null): { grid: string[][]; map: PasteField[]; hadHeader: boolean } {
  const g = parseGrid(text);
  if (g.length === 0) return { grid: [], map: [], hadHeader: false };
  if (looksLikeHeaderRow(g[0])) return { grid: g.slice(1), map: headerMap(g[0]), hadHeader: true };
  const cols = g.reduce((m, r) => Math.max(m, r.length), 0);
  if (remembered && remembered.length === cols) return { grid: g, map: remembered, hadHeader: false };
  return { grid: g, map: heuristicMap(g), hadHeader: false };
}

const MAP_KEY = "ros_posting_colmap";
export function loadRememberedMap(): PasteField[] | null {
  try { const s = localStorage.getItem(MAP_KEY); return s ? JSON.parse(s) : null; } catch { return null; }
}
export function saveRememberedMap(map: PasteField[]): void {
  try { localStorage.setItem(MAP_KEY, JSON.stringify(map)); } catch { /* ignore */ }
}

// A spreadsheet read by POST /imports/parse (headers + text rows + the server's suggested mapping,
// which already includes the mapping remembered for this supplier) → the same grid + column map
// the paste flow uses, so file uploads and pastes share one mapping bar and one preview.
export function fileToGrid(headers: string[], rows: string[][], suggested: Record<string, string>): { grid: string[][]; map: PasteField[] } {
  const ok = new Set<string>(FIELD_ORDER);
  // the server's suggestion (incl. the supplier's remembered mapping) wins; header guesses only fill fields it left free
  const used = new Set<string>(headers.map((h) => suggested[h]).filter((f) => f && f !== "ignore" && ok.has(f)));
  const map = headers.map((h) => {
    const s = suggested[h];
    if (s && ok.has(s)) return s as PasteField;
    const g = headerFieldFor(h);
    if (g && !used.has(g)) { used.add(g); return g; }
    return "ignore" as PasteField;
  });
  const seen = new Set<PasteField>();
  const clean = map.map((f) => { if (f === "ignore" || seen.has(f)) return "ignore" as PasteField; seen.add(f); return f; });
  return { grid: rows.map((r) => headers.map((_, c) => String(r[c] ?? ""))), map: clean };
}

// Column map → {header: field}, the shape saved per supplier (PUT /imports/{posting|po}/mapping).
export function mapByHeader(headers: string[], map: PasteField[]): Record<string, string> {
  const out: Record<string, string> = {};
  headers.forEach((h, c) => { out[h] = map[c] || "ignore"; });   // "ignore" is remembered too
  return out;
}

export function splitSerials(s?: string): string[] {
  return (s || "").split(/[,;\n\r|]+/).map((x) => x.trim()).filter(Boolean);
}
