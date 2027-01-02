// A product or service as a picture: its photo, else its drawn symbol in the color of its group. One
// component for every size: fill (a tile's field), row (36px), line (28px) and card (the large one).
import { SYMBOLS, type SymbolName } from "./productSymbols";
import { symbolOf, tintOf, type Pictured } from "../lib/productSymbol";

/** A symbol by name. `draw`: its lines draw themselves once (less motion asked for: it is simply there). */
export function DrawnSymbol({ name, size, line = 1.5, draw = false, className = "" }: { name: SymbolName; size: number; line?: number; draw?: boolean; className?: string }) {
  const s = SYMBOLS[name];
  return (
    <svg aria-hidden data-symbol={name} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={line} strokeLinecap="round" strokeLinejoin="round"
      className={`shrink-0 ${draw ? "symbol-draw" : ""} ${className}`}>
      <path d={s.fill} fill="currentColor" fillOpacity={0.14} fillRule="evenodd" stroke="none" data-fill="" />
      {s.lines.map((d, i) => <path key={i} d={d} pathLength={1} style={draw ? { animationDelay: `${Math.round((i * 160) / s.lines.length)}ms` } : undefined} />)}
    </svg>
  );
}

export type PictureOf = Pictured & { image_data?: string | null };
const SIZES = {
  fill: { box: "h-full w-full", symbol: 44, line: 1.15 },
  row: { box: "h-9 w-9 rounded-md", symbol: 24, line: 1.5 },
  line: { box: "h-7 w-7 rounded", symbol: 18, line: 1.5 },
  card: { box: "h-full w-full", symbol: 104, line: 0.75 },
};

export default function ProductPicture({ of, size = "row", muted = false, plain = false, draw = false, photo }: {
  of: PictureOf; size?: keyof typeof SIZES;
  /** Out of stock: grey, and a paler photo. */ muted?: boolean;
  /** No tinted field behind the symbol. */ plain?: boolean;
  draw?: boolean;
  /** The whole photo, once it is here. */ photo?: string | null;
}) {
  const s = SIZES[size], src = photo || of.image_data;
  if (src) return <img src={src} alt="" draggable={false} className={`${s.box} shrink-0 ${size === "row" || size === "line" ? "object-cover" : "bg-white object-contain"} ${muted ? "opacity-60 grayscale" : ""}`} />;
  return (
    <span aria-hidden className={`grid shrink-0 place-items-center overflow-hidden ${s.box} tint-${muted ? "slate" : tintOf(of)} ${plain ? "" : "bg-[rgb(var(--tint-field))]"} ${muted ? "text-slate-400" : "text-[rgb(var(--tint-line))]"}`}>
      <DrawnSymbol name={symbolOf(of)} size={s.symbol} line={s.line} draw={draw} />
    </span>
  );
}
