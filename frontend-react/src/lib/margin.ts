// One margin everywhere (owner decision; the server's backend/services/margin.py says the same):
// margin % = (sell price − unit cost) / sell price × 100, one decimal. Unit cost is the average
// cost, or the cost price for a product never bought in (no average yet). No sell price: no margin.
export function unitMarginPct(sell?: number | string | null, avgCost?: number | string | null, costPrice?: number | string | null): number | null {
  const s = Number(sell) || 0;
  if (s <= 0) return null;
  const cost = Number(avgCost) || Number(costPrice) || 0;
  return Math.round(((s - cost) / s) * 1000) / 10;
}
