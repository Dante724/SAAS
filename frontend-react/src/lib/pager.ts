// Page-number sequence for the inventory Pager: always first + last, a window of ±1
// around the current page, and "…" standing in for each gap. Pure + tested (pager.test.ts).
export function pageNumbers(current: number, pages: number): (number | "…")[] {
  const n = Math.max(1, pages);
  const out: (number | "…")[] = [];
  for (let p = 1; p <= n; p++) {
    if (p === 1 || p === n || (p >= current - 1 && p <= current + 1)) out.push(p);
    else if (out[out.length - 1] !== "…") out.push("…");
  }
  return out;
}

// The pager's noun for a count: "1 transaction", "2 transactions". Callers pass the plural
// ("time entries", "products in stock"); this finds the singular for a count of one.
const ONE: Record<string, string> = { "devices & assets": "device or asset" };
const singularWord = (w: string) =>
  /ies$/i.test(w) ? w.slice(0, -3) + "y" : /(ch|sh|x|ss)es$/i.test(w) ? w.slice(0, -2) : /s$/i.test(w) ? w.slice(0, -1) : w;
export function nounFor(count: number, plural: string): string {
  if (count !== 1) return plural;
  if (ONE[plural.toLowerCase()]) return ONE[plural.toLowerCase()];
  const words = plural.split(" ");
  const i = words.indexOf("in") > 0 ? words.indexOf("in") - 1 : words.length - 1;   // "products in stock"
  words[i] = singularWord(words[i]);
  return words.join(" ");
}
