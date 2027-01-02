// Which drawn symbol a product or service gets, from the words in its name, then its category.
//  - a part wins over the device it is for: "iPhone 13 Battery" is a battery
//  - the last part named is the thing itself: "Charging Port Flex Cable" is a cable
//  - what comes after "for" or "with" only counts when nothing before it does: "Case with screen protector"
//  - a word that means different things goes by the trade: a "chain" is a saw's, a bicycle's or a necklace
import type { SymbolName } from "../components/productSymbols";
import { BRANDS, DEVICES, PARTS, TIES, TRADE_OF, WORK, type Trade, type Words } from "./productWords";

const TURNS = new Set(["for", "with", "w", "para", "pour", "fur", "con", "avec", "mit", "com", "de", "du", "von", "plus"]);

const words = (s: string) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC").replace(/ß/g, "ss").replace(/[+(]/g, " plus ").match(/[\p{L}\p{M}\p{N}]+/gu) || [];
type Kind = "part" | "device" | "work";
const LEXICON = new Map<string, { symbol: SymbolName; kind: Kind }>();
const learn = (list: Words, kind: Kind) => list.forEach(([symbol, all]) => all.split(", ").forEach((w) => { const k = words(w).join(" "); if (!LEXICON.has(k)) LEXICON.set(k, { symbol, kind }); }));
learn(PARTS, "part"); learn(DEVICES, "device"); learn(WORK, "work");
const BRAND = new Map(Object.entries(BRANDS).flatMap(([trade, all]) => all!.split(", ").map((b) => [b, trade as Trade] as const)));
const LONGEST = 4;

/** A word as it is listed, also from its plural. */
function singular(said: string, known: (w: string) => boolean): string | undefined {
  if (known(said)) return said;
  if (said.length < 4 || !said.endsWith("s")) return;
  return [said.slice(0, -1), said.slice(0, -2), `${said.slice(0, -3)}y`].find(known);
}

type Hit = { word: string; symbol: SymbolName; kind: Kind; rest: boolean };
/** Everything the text names, in its order; the longest phrase counts, so a "vacuum cleaner" is no cleaner. */
function hits(all: string[]): Hit[] {
  const found: Hit[] = [];
  let rest = false;
  for (let i = 0; i < all.length;) {
    let n = Math.min(LONGEST, all.length - i), word: string | undefined;
    for (; n > 0 && !(word = singular(all.slice(i, i + n).join(" "), (w) => LEXICON.has(w) || w in TIES)); n--);
    if (word) { found.push({ word, rest, ...(LEXICON.get(word) || { symbol: "product" as const, kind: "part" as const }) }); i += n; }
    else { if (i > 0 && TURNS.has(all[i])) rest = true; i++; }
  }
  return found;
}

/** The trade a text speaks of: its device, else its brand. */
function tradeIn(all: string[], found: Hit[]): Trade | undefined {
  for (const h of found) if (h.kind === "device" && !(h.word in TIES) && TRADE_OF[h.symbol]) return TRADE_OF[h.symbol];
  for (let i = 0; i < all.length; i++) { const t = BRAND.get(all.slice(i, i + 2).join(" ")) || BRAND.get(all[i]); if (t) return t; }
}

function named(text: string, service: boolean, shop?: Trade, near?: Trade): SymbolName | undefined {
  let all = words(text), found = hits(all);
  // "Laptop i5 8GB RAM 256GB SSD" is a laptop: memory with a size before it only describes the device
  if (found.some((h) => h.kind === "device")) { all = words(all.join(" ").replace(/\b\d+ ?[gt]b (?:ram|ssd|hdd|nvme|storage|memory)\b/g, " ")); found = hits(all); }
  const trade = tradeIn(all, found) || near || shop;
  for (const h of found) {
    const tie = TIES[h.word], own = trade && tie?.[trade];
    if (own) { h.symbol = own; h.kind = TRADE_OF[own] ? "device" : "part"; } else if (tie && !LEXICON.has(h.word)) h.kind = "work", h.symbol = "product";
  }
  const last = (kind: Kind, rest: boolean) => found.filter((h) => h.kind === kind && h.rest === rest && !(kind === "work" && h.symbol === "product")).pop()?.symbol;
  return last("part", false) || last("device", false) || last("part", true) || (service ? last("work", false) || last("work", true) : undefined) || last("device", true);
}

export type Pictured = { name?: string | null; category?: string | null; kind?: "product" | "service" };
const known = new Map<string, SymbolName>();

export function symbolOf({ name, category, kind }: Pictured, shop?: Trade): SymbolName {
  const service = kind === "service", key = `${shop}|${kind}|${name}|${category}`;
  let s = known.get(key);
  if (!s) {
    if (known.size > 2000) known.clear();
    const group: string[] = words(category || ""), near = group.length ? tradeIn(group, hits(group)) || CALLED.find(([w]) => group.includes(w))?.[1] : undefined;
    s = named(name || "", service, shop, near) || named(category || "", service, shop) || (service ? "service" : "product");
    known.set(key, s);
  }
  return s;
}

/** Trades by what shops call them in a category. */
const CALLED: [string, Trade][] = [["appliance", "appliance"], ["appliances", "appliance"], ["jewelry", "jewelry"], ["jewellery", "jewelry"], ["joyeria", "jewelry"], ["bijoux", "jewelry"], ["schmuck", "jewelry"], ["joias", "jewelry"],
  ["tailoring", "tailor"], ["tailor", "tailor"], ["sewing", "tailor"], ["alterations", "tailor"], ["haberdashery", "tailor"], ["watches", "watch"], ["horology", "watch"], ["marine", "marine"], ["boating", "marine"], ["cycling", "bike"]];
const SHOPS: Record<string, Trade> = { mobile_phone: "phone", computer: "phone", tools: "tools", small_engine: "small_engine", powersports: "powersports", auto: "auto", bike: "bike", marine: "marine", fleet_truck: "fleet",
  appliance: "appliance", tailoring: "tailor", watches: "watch", jeweler: "jewelry" };
/** The shop's trade: its template's, else (a general shop) the one most of its categories speak of. */
export function shopTrade(template?: string, categories: string[] = []): Trade | undefined {
  if (template && SHOPS[template]) return SHOPS[template];
  const count = new Map<Trade, number>();
  for (const c of categories) {
    const w: string[] = words(c), t = CALLED.find(([x]) => w.includes(x))?.[1] || tradeIn(w, hits(w));
    if (t) count.set(t, (count.get(t) || 0) + 1);
  }
  return [...count].sort((a, b) => b[1] - a[1])[0]?.[0];
}

/** The soft colors a group of products can have. Red and amber are kept for warnings. */
export const TINTS = ["blue", "sky", "teal", "green", "moss", "slate"] as const;
export type Tint = (typeof TINTS)[number];
const TINT_OF: Partial<Record<SymbolName, Tint>> = {
  screen: "blue", glass: "sky", battery: "green", powerbank: "green", cable: "teal", charger: "teal", port: "sky", chip: "slate", memory: "slate",
  case: "moss", tool: "slate", screws: "slate", paste: "moss", phone: "blue", tablet: "blue", laptop: "sky", headphones: "teal", earbuds: "teal",
};
/** One group, one color, always the same: by what the group's name says, else by the name's letters. */
export function tintOf({ category, kind }: Pictured): Tint {
  if (kind === "service") return "blue";
  const group = (category || "").trim();
  if (!group) return "slate";
  if (/accessor|accesor|zubeh|acess/i.test(group)) return "moss";
  const s = named(group, false);
  if (s && TINT_OF[s]) return TINT_OF[s]!;
  let n = 0;
  for (const c of group.toLowerCase()) n = (n * 31 + c.codePointAt(0)!) >>> 0;
  return TINTS[n % (TINTS.length - 1)];
}
