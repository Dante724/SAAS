// A product or service as a picture: its photo, else its drawn symbol in the color of its group. One
// component for every size: fill (a tile's field), row (36px), line (40px) and card (the large one).
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { drawingOf, loadTradeSymbols, SYMBOLS, type SymbolName } from "./productSymbols";
import { symbolOf, tintOf, type Pictured } from "../lib/productSymbol";
import type { Trade } from "../lib/productWords";

/** The shop's trade (shopTrade), for words that mean different things: give it once around a page. */
export const TradeContext = createContext<Trade | undefined>(undefined);

/** A symbol by name. `draw`: its lines draw themselves once (less motion asked for: it is simply there). */
export function DrawnSymbol({ name, size, line = 1.5, draw = false, className = "" }: { name: SymbolName; size: number; line?: number; draw?: boolean; className?: string }) {
  const [loaded, setLoaded] = useState(false), ready = drawingOf(name), waits = !ready && !loaded;
  useEffect(() => {
    if (!waits) return;
    let here = true;
    void loadTradeSymbols().then(() => { if (here) setLoaded(true); });
    return () => { here = false; };
  }, [waits]);
  const s = ready || (loaded ? SYMBOLS.product : { fill: "", lines: [] });   // an empty field for a moment; the box when it can't be loaded
  return (
    <svg aria-hidden data-symbol={name} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={line} strokeLinecap="round" strokeLinejoin="round"
      className={`shrink-0 ${draw ? "symbol-draw" : ""} ${className}`}>
      <path d={s.fill} fill="currentColor" fillOpacity={0.14} fillRule="evenodd" stroke="none" data-fill="" />
      {s.lines.map((d, i) => <path key={i} d={d} pathLength={1} style={draw ? { animationDelay: `${Math.round((i * 160) / s.lines.length)}ms` } : undefined} />)}
    </svg>
  );
}

/** The most of a photo that may be cut off for it to fill its field. */
const CUT = 0.3;
export type Fit = "fill" | "sides" | "ends";
/** How a photo sits in a field: it fills it when little is lost; else it is shown whole, with room left at
    its sides (a tall photo) or above and below (a wide one). `photo` and `field` are width by height. */
export function fitOf(photo: [number, number], field: [number, number]): Fit {
  const p = photo[0] / photo[1], f = field[0] / field[1];
  if (!(p > 0) || !(f > 0) || 1 - Math.min(p / f, f / p) <= CUT) return "fill";
  return p < f ? "sides" : "ends";
}

/** A photo in a wide field. Shown whole, its own edge runs on into the room beside it, so it has no border;
    a white or see-through background becomes the field's own light color. `edge`: the small photo, for that. */
function Photo({ src, edge }: { src: string; edge: string }) {
  const img = useRef<HTMLImageElement>(null), [fit, setFit] = useState<Fit>("sides");
  const look = () => { const i = img.current; if (i?.naturalWidth && i.parentElement) setFit(fitOf([i.naturalWidth, i.naturalHeight], [i.parentElement.clientWidth, i.parentElement.clientHeight])); };
  useLayoutEffect(look, [src]);
  const room = (end: boolean) => (fit === "sides"
    ? { top: "-6%", bottom: "-6%", [end ? "right" : "left"]: "-6%", width: "56%", backgroundSize: "6000% 100%", backgroundPosition: `${end ? 100 : 0}% 0` }
    : { left: "-6%", right: "-6%", [end ? "bottom" : "top"]: "-6%", height: "56%", backgroundSize: "100% 6000%", backgroundPosition: `0 ${end ? 100 : 0}%` });
  return (
    <span data-fit={fit} className="photo-field relative block h-full w-full overflow-hidden"><span className="photo-stack absolute inset-0">
      {fit !== "fill" && [false, true].map((end) => <span key={String(end)} aria-hidden className="photo-room absolute" style={{ ...room(end), backgroundImage: `url("${edge}")` }} />)}
      <img ref={img} src={src} alt="" draggable={false} onLoad={look} className={`absolute inset-0 h-full w-full ${fit === "fill" ? "object-cover" : "object-contain"}`} />
    </span></span>
  );
}

export type PictureOf = Pictured & { image_data?: string | null };
const SIZES = {
  fill: { box: "h-full w-full", symbol: 44, line: 1.15 },
  row: { box: "h-9 w-9 rounded-md", symbol: 24, line: 1.5 },
  line: { box: "h-10 w-10 rounded-md", symbol: 26, line: 1.4 },
  card: { box: "h-full w-full", symbol: 104, line: 0.75 },
};

export default function ProductPicture({ of, size = "row", muted = false, plain = false, draw = false, photo }: {
  of: PictureOf; size?: keyof typeof SIZES;
  /** Out of stock: grey, and a paler photo. */ muted?: boolean;
  /** No tinted field behind the symbol. */ plain?: boolean;
  draw?: boolean;
  /** The whole photo, once it is here. */ photo?: string | null;
}) {
  const trade = useContext(TradeContext);
  const s = SIZES[size], src = photo || of.image_data;
  const pale = muted ? "opacity-60 grayscale" : "";
  if (src && (size === "fill" || size === "card")) return <span className={`block ${s.box} ${pale}`}><Photo src={src} edge={of.image_data || src} /></span>;
  if (src) return <img src={src} alt="" draggable={false} className={`${s.box} shrink-0 object-cover ${pale}`} />;
  return (
    <span aria-hidden className={`grid shrink-0 place-items-center overflow-hidden ${s.box} tint-${muted ? "slate" : tintOf(of)} ${plain ? "" : "bg-[rgb(var(--tint-field))]"} ${muted ? "text-slate-400" : "text-[rgb(var(--tint-line))]"}`}>
      <DrawnSymbol name={symbolOf(of, trade)} size={s.symbol} line={s.line} draw={draw} />
    </span>
  );
}
