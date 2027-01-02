// The drawn symbols of products and services: one 24px grid, one 1.5px line, round ends, and one light
// area (`fill`). Lines are drawn in this order when a symbol draws itself. Which one an item gets is
// decided in lib/productSymbol.ts. The trades' own symbols are in tradeSymbols.ts.
import { box, dot, ring, solid, type Drawing } from "./drawing";
import type { TRADE_SYMBOLS } from "./tradeSymbols";

const WRENCH = "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94z";
const CYLINDER = "M3.5 5.5c0-1.65 3.35-3 7.5-3s7.5 1.35 7.5 3-3.35 3-7.5 3-7.5-1.35-7.5-3z";

export const SYMBOLS = {
  // devices
  phone: solid(box(6.5, 2.5, 11, 19, 2.5), "M10.75 18.5h2.5"),
  allinone: solid(box(2.5, 3, 19, 14, 2), "M2.5 13.5h19", "M10 17l-.75 4M14 17l.75 4", "M7.5 21h9"),
  printer: { fill: box(2.5, 8.5, 19, 9, 2), lines: ["M6.5 8.5v-6h11v6", "M6.5 17.5h-2a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h15a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2", "M6.5 13.5h11v8h-11z", dot(18.25, 11.25)] },
  tablet: solid(box(4, 2.5, 16, 19, 2.5), "M10.5 18.5h3"),
  laptop: { fill: "M4.5 17V6a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v11z", lines: ["M4.5 17V6a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v11", "M2 17h20v.75A2.25 2.25 0 0 1 19.75 20H4.25A2.25 2.25 0 0 1 2 17.75z"] },
  desktop: { fill: box(2.5, 3.5, 7.5, 17, 1.5) + box(12.5, 7, 9, 7.5, 1.25), lines: [box(2.5, 3.5, 7.5, 17, 1.5), "M5 7h2.5M5 10h2.5", dot(6.25, 16.75), box(12.5, 7, 9, 7.5, 1.25), "M17 14.5v4", "M14.5 18.5h5"] },
  monitor: { fill: box(2.5, 3.5, 19, 13, 2), lines: [box(2.5, 3.5, 19, 13, 2), "M12 16.5v4", "M8 20.5h8"] },
  watch: { fill: box(6.5, 6.5, 11, 11, 3), lines: [box(6.5, 6.5, 11, 11, 3), "M8.75 6.5l.75-4h5l.75 4", "M8.75 17.5l.75 4h5l.75-4", "M12 9.75V12l1.5 1.25"] },
  console: { fill: box(2, 6.5, 20, 11, 3.5), lines: [box(2, 6.5, 20, 11, 3.5), "M7.25 6.5v11", "M16.75 6.5v11", "M4.6 9.5v2.5M3.35 10.75h2.5", `${dot(19.4, 10)}${dot(19.4, 13)}`] },
  car: { fill: "M4.5 17H3a1 1 0 0 1-1-1v-3.6a4 4 0 0 1 .3-1.5L3.6 8a1.6 1.6 0 0 1 1.5-1h7a2.6 2.6 0 0 1 1.85.75L16.2 10l4.3.95A2 2 0 0 1 22 12.9V16a1 1 0 0 1-1 1h-1.5z",
    lines: ["M5 17H3a1 1 0 0 1-1-1v-3.6a4 4 0 0 1 .3-1.5L3.6 8a1.6 1.6 0 0 1 1.5-1h7a2.6 2.6 0 0 1 1.85.75L16.2 10l4.3.95A2 2 0 0 1 22 12.9V16a1 1 0 0 1-1 1h-2", ring(7, 17, 2), ring(17, 17, 2), "M9 17h6", "M2.5 10h13.7M9.5 7v3"] },
  bicycle: { fill: ring(5.5, 15.75, 3.75) + ring(18.5, 15.75, 3.75), lines: [ring(5.5, 15.75, 3.75), ring(18.5, 15.75, 3.75), "M5.5 15.75L9 8.75h6.5l-3.75 7H5.5", "M9 8.75l2.75 7", "M18.5 15.75L15 5.75h2.5", "M8.5 7.25l.5 1.5M7 7h3"] },
  // parts
  screen: { fill: box(5.5, 2.5, 13, 15.5, 2), lines: [box(5.5, 2.5, 13, 15.5, 2), "M9 9.25l3.25-3.25M9 13.5l6-6", "M10 18v1.5a2 2 0 0 0 2 2h5", "M14 18v.5h3"] },
  battery: { fill: box(2.5, 7, 17, 10, 2.5), lines: [box(2.5, 7, 17, 10, 2.5), "M22 10.75v2.5", "M6.25 10.25v3.5M9.5 10.25v3.5M12.75 10.25v3.5"] },
  port: { fill: "M4.5 2.5v16a3 3 0 0 0 3 3h9a3 3 0 0 0 3-3v-16z", lines: ["M4.5 2.5v16a3 3 0 0 0 3 3h9a3 3 0 0 0 3-3v-16", box(8, 15.5, 8, 3, 1.5), "M12.75 3.5L9.75 8h4.5l-3 4.5"] },
  chip: { fill: box(6, 6, 12, 12, 2), lines: [box(6, 6, 12, 12, 2), box(9.75, 9.75, 4.5, 4.5, .8), "M9.5 6V2.5M14.5 6V2.5M9.5 21.5V18M14.5 21.5V18M6 9.5H2.5M6 14.5H2.5M21.5 9.5H18M21.5 14.5H18"] },
  memory: { fill: box(4.5, 2.5, 15, 19, 2), lines: [box(4.5, 2.5, 15, 19, 2), box(8, 6, 8, 5.5, 1), "M8.5 21v-3M12 21v-3M15.5 21v-3"] },
  camera: { fill: "M8.75 4.5h6.5l1.75 3h2.5a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2H7z", lines: ["M8.75 4.5h6.5l1.75 3h2.5a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2H7z", ring(12, 13, 3.5)] },
  speaker: { fill: box(5.5, 2.5, 13, 19, 2.5), lines: [box(5.5, 2.5, 13, 19, 2.5), ring(12, 14.75, 3.5), ring(12, 6.75, 1.25)] },
  keyboard: { fill: box(2, 6, 20, 12, 2), lines: [box(2, 6, 20, 12, 2), `${dot(5.75, 10)}${dot(8.9, 10)}${dot(12, 10)}${dot(15.1, 10)}${dot(18.25, 10)}`, "M8 14.25h8"] },
  mouse: { fill: box(6, 2.5, 12, 19, 6), lines: [box(6, 2.5, 12, 19, 6), "M12 6.25v3.5"] },
  sim: { fill: "M7 2.5h6.5L19 8v11.5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-15a2 2 0 0 1 2-2z", lines: ["M7 2.5h6.5L19 8v11.5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-15a2 2 0 0 1 2-2z", box(8.25, 11, 7.5, 7, 1.25), "M8.25 14.5h7.5M12 11v7"] },
  tyre: { fill: `${ring(12, 12, 9.5)}${ring(12, 12, 5.5)}`, lines: [ring(12, 12, 9.5), ring(12, 12, 5.5), ring(12, 12, 1), "M12 6.5V11M17.2 10.3l-4.2 1.4M15.2 16.45l-2.6-3.6M8.8 16.45l2.6-3.6M6.8 10.3l4.2 1.4"] },
  // accessories and supplies
  cable: { fill: box(3.5, 5, 6, 5, 1.25) + box(14.5, 14, 6, 5, 1.25), lines: ["M5 5V2.5h3V5", box(3.5, 5, 6, 5, 1.25), "M6.5 10v7.5a2.75 2.75 0 0 0 5.5 0v-11a2.75 2.75 0 0 1 5.5 0V14", box(14.5, 14, 6, 5, 1.25), "M16 19v2.5h3V19"] },
  charger: { fill: box(5, 7.5, 14, 11, 3), lines: ["M9 7.5v-5M15 7.5v-5", box(5, 7.5, 14, 11, 3), "M12 18.5v3", "M12.6 10l-2 3h2.8l-2 3"] },
  powerbank: { fill: box(5, 5.5, 14, 16, 3), lines: [box(5, 5.5, 14, 16, 3), "M9.5 5.5V2.5h5v3", "M12.9 8.75l-2.6 3.75h3.4L11.1 16.25", `${dot(9, 18.75)}${dot(12, 18.75)}${dot(15, 18.75)}`] },
  case: { fill: box(5.5, 2.5, 13, 19, 3.5), lines: [box(5.5, 2.5, 13, 19, 3.5), box(8, 5, 5.5, 5.5, 1.75), `${dot(10, 7)}${dot(11.5, 8.5)}`] },
  glass: { fill: box(3.5, 5.5, 11.5, 16, 2), lines: [box(3.5, 5.5, 11.5, 16, 2), "M8.5 2.5h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2", "M6.75 12.5l3.5-3.5M6.75 16.5l5-5"] },
  earbuds: { fill: "M2.75 7a4 4 0 0 1 8 0v12.25a1.75 1.75 0 0 1-3.5 0v-8.3A4 4 0 0 1 2.75 7zM21.25 7a4 4 0 0 0-8 0v12.25a1.75 1.75 0 0 0 3.5 0v-8.3A4 4 0 0 0 21.25 7z",
    lines: ["M2.75 7a4 4 0 0 1 8 0v12.25a1.75 1.75 0 0 1-3.5 0v-8.3A4 4 0 0 1 2.75 7z", "M21.25 7a4 4 0 0 0-8 0v12.25a1.75 1.75 0 0 0 3.5 0v-8.3A4 4 0 0 0 21.25 7z", "M5.5 6.25v1.5M18.5 6.25v1.5"] },
  headphones: { fill: box(3, 13.5, 4.75, 7.5, 2) + box(16.25, 13.5, 4.75, 7.5, 2), lines: ["M3 16v-4a9 9 0 0 1 18 0v4", box(3, 13.5, 4.75, 7.5, 2), box(16.25, 13.5, 4.75, 7.5, 2)] },
  controller: { fill: "M7 5.5h10a4.25 4.25 0 0 1 4.2 3.6l.8 6.3a2.75 2.75 0 0 1-4.9 2L15 15H9l-2.1 2.4a2.75 2.75 0 0 1-4.9-2l.8-6.3A4.25 4.25 0 0 1 7 5.5z", lines: ["M7 5.5h10a4.25 4.25 0 0 1 4.2 3.6l.8 6.3a2.75 2.75 0 0 1-4.9 2L15 15H9l-2.1 2.4a2.75 2.75 0 0 1-4.9-2l.8-6.3A4.25 4.25 0 0 1 7 5.5z", "M8 8.25v4M6 10.25h4", `${dot(15, 11.5)}${dot(17.5, 9)}`] },
  tool: { fill: "M12.9 7.9l4.2-4.2a2.26 2.26 0 0 1 3.2 3.2l-4.2 4.2a1.2 1.2 0 0 1-1.7 0l-1.5-1.5a1.2 1.2 0 0 1 0-1.7z", lines: ["M12.9 7.9l4.2-4.2a2.26 2.26 0 0 1 3.2 3.2l-4.2 4.2a1.2 1.2 0 0 1-1.7 0l-1.5-1.5a1.2 1.2 0 0 1 0-1.7z", "M13.5 10.5l-7.25 7.25", "M6.9 15.6l1.5 1.5L6 20l-3 1 1-3z"] },
  paste: { fill: "M6 5.5h12l-2 12H8z", lines: ["M5 2.5h14v3H5z", "M6 5.5l2 12h8l2-12", "M9.5 17.5v4h5v-4", "M9.75 9.5h4.5"] },
  screws: { fill: `M3 6.25a4 3.75 0 0 1 8 0z${ring(17, 16.5, 4.25)}`, lines: ["M3 6.25a4 3.75 0 0 1 8 0z", "M5.25 6.25v11.5L7 21l1.75-3.25V6.25", "M5.25 11.25l3.5-1.5M5.25 14.5l3.5-1.5M5.25 17.75l3.5-1.5", ring(17, 16.5, 4.25), "M15.25 16.5h3.5M17 14.75v3.5"] },
  // work
  diagnostics: { fill: ring(10.25, 10.25, 7.75), lines: [ring(10.25, 10.25, 7.75), "M15.9 15.9l5.6 5.6", "M5.75 10.75h2l1.5-3.25 2 5.75 1.4-2.5h2.1"] },
  recovery: { fill: `${CYLINDER}M3.5 5.5v13c0 1.45 2.55 2.65 6 2.95a7.25 7.25 0 0 1 9-11.5V5.5c0 1.65-3.35 3-7.5 3s-7.5-1.35-7.5-3z`, lines: [CYLINDER, "M3.5 5.5v13c0 1.45 2.55 2.65 6 2.95M18.5 5.5v3.75", "M3.5 12c0 1.3 2.1 2.4 5 2.8", "M13.25 15.25a4.25 4.25 0 1 1-.4 3.5", "M12.75 12.5v3h3"] },
  water: { fill: "M12 2.5S5.25 9.5 5.25 14.75a6.75 6.75 0 0 0 13.5 0C18.75 9.5 12 2.5 12 2.5z", lines: ["M12 2.5S5.25 9.5 5.25 14.75a6.75 6.75 0 0 0 13.5 0C18.75 9.5 12 2.5 12 2.5z", "M8.5 14.75a3.5 3.5 0 0 0 3.5 3.5"] },
  software: { fill: box(2.5, 3.5, 19, 17, 2), lines: [box(2.5, 3.5, 19, 17, 2), "M2.5 8h19", "M12 10.75v6M9.25 14l2.75 2.75L14.75 14"] },
  labor: solid(WRENCH),
  product: { fill: "M12 12L3.5 7.25v9a2 2 0 0 0 1 1.75L11 21.7a2 2 0 0 0 2 0l6.5-3.7a2 2 0 0 0 1-1.75v-9z", lines: ["M11 2.3L4.5 6a2 2 0 0 0-1 1.75v8.5a2 2 0 0 0 1 1.75L11 21.7a2 2 0 0 0 2 0l6.5-3.7a2 2 0 0 0 1-1.75v-8.5a2 2 0 0 0-1-1.75L13 2.3a2 2 0 0 0-2 0z", "M3.8 6.9L12 11.75l8.2-4.85", "M12 21.9V11.75", "M7.75 4.25l8.25 4.9"] },
  service: { fill: box(4.5, 4, 15, 17.5, 2), lines: [box(4.5, 4, 15, 17.5, 2), "M9 2.5h6v3H9z", "M8.75 13.25l2.25 2.25 4.25-4.5"] },
  cart: { fill: "M5.5 7.5h15l-1.75 7.5H7z", lines: ["M2.5 3.5h2.25L7.25 16h11", "M5.5 7.5h15l-1.75 7.5H7", ring(8.75, 19.5, 1.25), ring(16.75, 19.5, 1.25)] },
} satisfies Record<string, Drawing>;

export type SymbolName = keyof typeof SYMBOLS | keyof typeof TRADE_SYMBOLS;

let trades: Partial<Record<string, Drawing>> = {}, loading: Promise<void> | undefined;
/** The drawing of a symbol; undefined while the trades' drawings aren't loaded. */
export const drawingOf = (name: SymbolName): Drawing | undefined => (SYMBOLS as Partial<Record<string, Drawing>>)[name] || trades[name];
/** Loads the trades' drawings once. Without a connection they are asked for again the next time. */
export const loadTradeSymbols = () => (loading ??= import("./tradeSymbols").then((m) => { trades = m.TRADE_SYMBOLS; }, () => { loading = undefined; }));
