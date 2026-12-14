// Reads an amount someone typed into a money field. One reader for every money input, so "1,500"
// means the same thing everywhere.
//
// The rule, in order:
//   - a leading currency sign and spaces are ignored; anything else that isn't a digit, "." or ","
//     (or a space between digit groups) makes the input unreadable;
//   - with both "." and ",", the last one is the decimal mark and the other separates thousands
//     ("1,500.25", "1.500,25");
//   - a single "," or "." followed by one or two digits is the decimal mark ("12,50", "12.5");
//   - a single "," followed by three digits separates thousands ("1,500" is 1500);
//   - a single "." followed by three digits is refused: it is 1.5 to some people and 1500 to others;
//   - a separator that appears more than once separates thousands ("1,234,567", "1.500.000");
//   - thousands groups must be exactly three digits, and money has at most two decimals.
// Anything that doesn't fit returns null, so the field can refuse it instead of saving a different
// amount than the one typed.
export function parseMoneyInput(raw: string | null | undefined): number | null {
  const s = String(raw ?? "").trim().replace(/^[\p{Sc}\s]+/u, "");
  if (!s || !/^[\d.,\s]+$/.test(s) || !/\d/.test(s)) return null;
  const marks = s.replace(/[\d\s]/g, "");
  const dots = marks.split(".").length - 1;
  const commas = marks.split(",").length - 1;
  const last = Math.max(s.lastIndexOf("."), s.lastIndexOf(","));
  let decimal: "." | "," | null = null;
  if (dots && commas) {
    decimal = s[last] as "." | ",";
    if ((decimal === "." ? dots : commas) !== 1) return null;
  } else if (dots + commas === 1) {
    const after = s.length - last - 1;
    if (after === 1 || after === 2) decimal = s[last] as "." | ",";
    else if (!(after === 3 && s[last] === ",")) return null;
  }
  let intPart = s, decPart = "";
  if (decimal) {
    intPart = s.slice(0, last);
    decPart = s.slice(last + 1);
    if (!/^\d{1,2}$/.test(decPart)) return null;
  }
  // Whatever is left in the whole-number part separates thousands: one kind of mark (space allowed).
  const groupMarks = new Set(intPart.replace(/\d/g, ""));
  groupMarks.delete(" ");
  if (groupMarks.size > 1) return null;
  const groups = intPart.split(/[.,\s]/);
  if (groups.length > 1) {
    if (!/^\d{1,3}$/.test(groups[0]) || groups.slice(1).some((g) => !/^\d{3}$/.test(g))) return null;
  } else if (!/^\d*$/.test(intPart) || (!intPart && !decimal)) return null;
  const n = Number(`${groups.join("") || "0"}.${decPart || "0"}`);
  return Number.isFinite(n) ? n : null;
}
