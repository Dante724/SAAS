// A donut: how a whole splits into a few named parts. The parts are listed beside it as plain
// text by the card that uses it (name, share, amount), which is what a keyboard, a finger or a
// screen reader reads; the drawing itself is decoration for them.
export type Slice = { id: string; value: number; tone: "main" | "mid" | "light" | "warn" | "past" };
const TONE: Record<Slice["tone"], string> = { main: "stroke-primary", mid: "stroke-blue-400", light: "stroke-blue-200", warn: "stroke-amber-500", past: "stroke-slate-300" };
export const SLICE_DOT: Record<Slice["tone"], string> = { main: "bg-primary", mid: "bg-blue-400", light: "bg-blue-200", warn: "bg-amber-500", past: "bg-slate-300" };

export default function Donut({ slices, size = 168, stroke = 24, big, small }: { slices: Slice[]; size?: number; stroke?: number; big: string; small: string }) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r, total = slices.reduce((s, x) => s + Math.max(0, x.value), 0);
  const gap = slices.filter((s) => s.value > 0).length > 1 ? 3 : 0;   // a sliver of surface between parts
  let at = 0;
  return (
    <span aria-hidden className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90">
        {total <= 0 && <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} className="stroke-slate-200" />}
        {total > 0 && slices.map((s) => {
          const len = Math.max(0, s.value) / total * c, start = at;
          at += len;
          return len > 0 ? <circle key={s.id} cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} strokeDasharray={`${Math.max(0.5, len - gap)} ${c}`} strokeDashoffset={-start} className={TONE[s.tone]} /> : null;
        })}
      </svg>
      <span className="absolute text-center"><span className="block text-2xl font-semibold leading-7 tabular-nums text-ink-primary">{big}</span><span className="block text-label text-ink-tertiary">{small}</span></span>
    </span>
  );
}
