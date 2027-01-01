import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";
import { useWidth } from "./useWidth";
import { niceScale } from "./scale";

// A line over a pale band. The band is the usual range; a day outside it gets an amber dot.
// Read it with the mouse, a finger, or the arrow keys once focused; each day says its value,
// how many jobs it had, and whether it was inside the usual range.
export type BandPoint = { label: string; value: number; jobs: number; unusual?: "slower" | "quicker" };
const PAD = { l: 46, r: 8, t: 14, b: 22 };

export default function BandChart({ points, band, unit, height = 170, summary, name }: {
  points: BandPoint[]; band: { from: number; to: number } | null; unit: (n: number) => string; height?: number; summary: string; name: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>(520);
  const [at, setAt] = useState<number | null>(null);
  const id = useId();
  const { top, ticks } = niceScale(Math.max(0, ...points.map((p) => p.value), band?.to ?? 0));
  const iw = Math.max(40, width - PAD.l - PAD.r), ih = height - PAD.t - PAD.b, n = points.length;
  const x = (i: number) => PAD.l + (n <= 1 ? iw / 2 : i / (n - 1) * iw), y = (v: number) => PAD.t + (1 - v / top) * ih;
  const say = (i: number) => { const p = points[i]; return `${p.label}: ${unit(p.value)}, ${p.jobs} ${p.jobs === 1 ? "job" : "jobs"}${p.unusual ? `, ${p.unusual} than usual` : ""}`; };
  const pick = (e: PointerEvent<HTMLDivElement>) => { const b = e.currentTarget.getBoundingClientRect(); setAt(Math.max(0, Math.min(n - 1, Math.round((e.clientX - b.left - PAD.l) / iw * (n - 1))))); };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const cur = at ?? n - 1, to = e.key === "ArrowLeft" ? cur - 1 : e.key === "ArrowRight" ? cur + 1 : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : e.key === "Escape" ? -1 : null;
    if (to === null) return;
    e.preventDefault(); setAt(to < 0 ? null : Math.max(0, Math.min(n - 1, to)));
  };
  // The first unusual day is pointed at by default, so the picture explains its own title.
  const flagged = points.findIndex((p) => p.unusual), shown = at ?? (flagged >= 0 ? flagged : null);
  return (
    <div ref={ref} className="relative select-none" style={{ height }}>
      <p id={`${id}-sum`} className="sr-only">{summary}</p>
      <div role="slider" tabIndex={0} aria-label={`${name}. Use the arrow keys to read each day.`} aria-describedby={`${id}-sum`} aria-valuemin={0} aria-valuemax={Math.max(0, n - 1)} aria-valuenow={shown ?? Math.max(0, n - 1)} aria-valuetext={n ? say(shown ?? n - 1) : "No days yet"}
        onKeyDown={onKey} onPointerMove={pick} onPointerDown={pick} onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(null); }} onBlur={() => setAt(null)}
        className="absolute inset-0 touch-pan-y rounded-md outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <svg width={width} height={height} aria-hidden className="block overflow-visible">
          {band && <rect x={PAD.l} width={iw} y={y(band.to)} height={Math.max(2, y(band.from) - y(band.to))} className="fill-blue-50" />}
          {ticks.map((t) => <g key={t}><line x1={PAD.l} x2={width - PAD.r} y1={y(t)} y2={y(t)} className={t === 0 ? "stroke-slate-300" : "stroke-slate-100"} strokeWidth={1} /><text x={PAD.l - 8} y={y(t) + 4} textAnchor="end" className="fill-ink-tertiary text-xs">{t === 0 ? "0" : unit(t)}</text></g>)}
          {n > 1 && <path d={points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join(" ")} fill="none" className="stroke-primary" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />}
          {points.map((p, i) => (p.unusual || n === 1 || i === at) ? <circle key={i} cx={x(i)} cy={y(p.value)} r={p.unusual ? 5 : 4} className={`stroke-white ${p.unusual ? "fill-amber-500" : "fill-primary"}`} strokeWidth={2} /> : null)}
          {n > 0 && <text x={PAD.l} y={height - 5} className="fill-ink-tertiary text-xs">{points[0].label}</text>}
          {n > 1 && <text x={width - PAD.r} y={height - 5} textAnchor="end" className="fill-ink-tertiary text-xs">{points[n - 1].label}</text>}
        </svg>
        {band && <span className="pointer-events-none absolute text-xs text-ink-tertiary" style={{ left: PAD.l + 8, top: Math.min(height - PAD.b - 18, y(band.from) + 3) }}>Usual range</span>}
        {shown != null && points[shown] && (
          <span role="status" className={`pointer-events-none absolute z-10 -translate-y-full whitespace-nowrap text-label ${at == null ? "font-medium text-amber-800" : "rounded bg-white px-1.5 text-ink-secondary shadow-menu"}`}
            style={{ top: Math.max(20, y(points[shown].value) - 8), ...(x(shown) > width / 2 ? { right: Math.min(width - x(shown) + 10, Math.max(0, width - say(shown).length * 6.6 - 4)) } : { left: x(shown) + 10 }) }}>{say(shown)}</span>
        )}
      </div>
    </div>
  );
}
