import { Bar } from "../timesheets/parts";
import type { Product } from "./types";

/** How many are on the shelf, with a thin bar against the minimum: the minimum sits at half, so a full
 *  bar is twice the minimum (what a reorder brings it back to). The words say it too, not only the color. */
export default function StockLevel({ p }: { p: Pick<Product, "qty_available" | "min_stock" | "low_stock"> }) {
  const q = p.qty_available ?? 0, min = p.min_stock ?? 0;
  const word = q <= 0 ? <span className="text-rose-600">Out of stock</span>
    : p.low_stock ? <span className="text-amber-800">{q} left</span> : <span className="text-ink-primary">{q}</span>;
  return (
    <span className="inline-flex flex-col items-end gap-1 align-middle" title={min > 0 ? `Minimum ${min}` : undefined}>
      <span className="font-medium leading-5 tabular-nums">{word}</span>
      {min > 0 && <Bar className="w-16" parts={[{ share: q / (min * 2), cls: q <= 0 ? "bg-rose-500" : p.low_stock ? "bg-amber-500" : "bg-emerald-500" }]} />}
    </span>
  );
}
