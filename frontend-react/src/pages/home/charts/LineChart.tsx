import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";
import { useWidth } from "./useWidth";
import { niceScale } from "./scale";

// The thin line chart: this period in blue, the period before in grey, an optional dotted
// forecast and a dashed target. Drawn to the real width of its box.
// Reading the values: hover or drag a finger along it, or focus it and use the arrow keys
// (Home and End jump to the ends); the point's values show in a small box and are spoken.
// `summary` is the one sentence a screen reader gets for the whole chart.
export type Line = { id: string; label: string; values: number[]; tone: "now" | "past"; };
export type LineChartProps = {
  lines: Line[];                      // "now" is read up to its last value; "past" may run the whole length
  length: number;                     // how many steps the x axis has (31 for a month)
  xLabel: (i: number) => string;      // the date of step i, for the axis and the value box
  xTicks: number[];                   // which steps get a label under the axis
  format: (n: number) => string;      // a value in full (money, a count)
  short: (n: number) => string;       // a value for the side of the chart
  height?: number;
  forecast?: { index: number; value: number; label: string } | null;
  target?: { value: number; label: string } | null;
  pastLabel?: string;
  todayLabel?: string;
  summary: string;
  name: string;                       // "Sales, running total"
};
const PAD = { l: 52, r: 8, t: 26, b: 24 };

export default function LineChart({ lines, length, xLabel, xTicks, format, short, height = 260, forecast, target, pastLabel, todayLabel, summary, name }: LineChartProps) {
  const [ref, width] = useWidth<HTMLDivElement>(640);
  const [at, setAt] = useState<number | null>(null);
  const id = useId();
  const now = lines.find((l) => l.tone === "now"), past = lines.find((l) => l.tone === "past");
  const last = Math.max(0, (now?.values.length ?? 1) - 1);
  const max = Math.max(0, ...lines.flatMap((l) => l.values), forecast?.value ?? 0, target?.value ?? 0);
  const min = Math.min(0, ...lines.flatMap((l) => l.values));
  const { top, bottom, ticks } = niceScale(max, 2, min);
  const iw = Math.max(40, width - PAD.l - PAD.r), ih = Math.max(40, height - PAD.t - PAD.b);
  const x = (i: number) => PAD.l + (length <= 1 ? 0 : i / (length - 1) * iw), y = (v: number) => PAD.t + (top - v) / (top - bottom) * ih;
  const path = (v: number[]) => v.map((n, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(n).toFixed(1)}`).join(" ");
  const span = Math.max(now?.values.length ?? 0, 1);
  const pick = (clientX: number, box: DOMRect) => {
    const i = Math.round((clientX - box.left - PAD.l) / iw * (length - 1));
    setAt(Math.max(0, Math.min(span - 1, i)));
  };
  const onMove = (e: PointerEvent<HTMLDivElement>) => pick(e.clientX, e.currentTarget.getBoundingClientRect());
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const cur = at ?? last;
    const to = e.key === "ArrowLeft" ? cur - 1 : e.key === "ArrowRight" ? cur + 1 : e.key === "Home" ? 0 : e.key === "End" ? span - 1 : e.key === "Escape" ? -1 : null;
    if (to === null) return;
    e.preventDefault();
    setAt(to < 0 ? null : Math.max(0, Math.min(span - 1, to)));
  };
  // "Last month" sits under its own line: below the lowest point of the stretch its words cover.
  let pastTop = 0;
  if (past && past.values.length > 1) {
    const n = past.values.length, from = Math.max(0, Math.floor((n - 1) * (1 - 96 / Math.max(96, width - PAD.l - PAD.r))));
    pastTop = Math.min(height - PAD.b - 20, y(Math.min(...past.values.slice(from))) + 4);
  }
  const ticksX = xTicks.filter((v, i, a) => a.indexOf(v) === i);
  // The forecast's words sit above the end of its line; when the target line would run through them, they go above that line.
  let forecastTop = forecast ? Math.max(0, y(forecast.value) - 24) : 0;
  if (forecast && target && y(target.value) > forecastTop - 3 && y(target.value) < forecastTop + 23) forecastTop = Math.max(0, y(target.value) - 23);
  const say = (i: number) => [`${xLabel(i)}: ${now ? format(now.values[i] ?? 0) : ""}`, past && past.values[i] != null ? `${pastLabel || past.label} ${format(past.values[i])}` : ""].filter(Boolean).join(", ");
  const shown = at ?? null, dot = shown ?? last;
  const tipLeft = shown != null && x(shown) > width / 2;
  return (
    <div ref={ref} className="relative select-none" style={{ height }}>
      <p id={`${id}-sum`} className="sr-only">{summary}</p>
      <div role="slider" tabIndex={0} aria-label={`${name}. Use the arrow keys to read each day.`} aria-describedby={`${id}-sum`}
        aria-valuemin={0} aria-valuemax={span - 1} aria-valuenow={dot} aria-valuetext={now?.values.length ? say(dot) : "No values yet"}
        onKeyDown={onKey} onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(null); }} onBlur={() => setAt(null)}
        className="absolute inset-0 touch-pan-y rounded-md outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <svg width={width} height={height} aria-hidden className="block overflow-visible">
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.l} x2={width - PAD.r} y1={y(t)} y2={y(t)} className={t === 0 ? "stroke-slate-300" : "stroke-slate-100"} strokeWidth={1} />
              <text x={PAD.l - 8} y={y(t) + 4} textAnchor="end" className="fill-ink-tertiary text-xs">{t === 0 ? "0" : short(t)}</text>
            </g>
          ))}
          {ticksX.map((i, k) => <text key={i} x={x(i)} y={height - 6} textAnchor={k === 0 ? "start" : k === ticksX.length - 1 ? "end" : "middle"} className="fill-ink-tertiary text-xs">{i === last && todayLabel ? todayLabel : xLabel(i)}</text>)}
          {target && <line x1={PAD.l} x2={width - PAD.r} y1={y(target.value)} y2={y(target.value)} className="stroke-slate-400" strokeWidth={1.5} strokeDasharray="4 4" />}
          {past && past.values.length > 1 && <path d={path(past.values)} fill="none" className="stroke-slate-400" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />}
          {forecast && now && now.values.length > 0 && <line x1={x(last)} y1={y(now.values[last])} x2={x(forecast.index)} y2={y(forecast.value)} className="stroke-primary" strokeWidth={2.5} strokeDasharray="0.1 7" strokeLinecap="round" />}
          {now && now.values.length > 1 && <path d={path(now.values)} fill="none" className="stroke-primary" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" />}
          {shown != null && <line x1={x(shown)} x2={x(shown)} y1={PAD.t} y2={PAD.t + ih} className="stroke-slate-400" strokeWidth={1} />}
          {shown != null && past && past.values[shown] != null && <circle cx={x(shown)} cy={y(past.values[shown])} r={3.5} className="fill-slate-400 stroke-white" strokeWidth={2} />}
          {now && now.values.length > 0 && <circle cx={x(dot)} cy={y(now.values[dot])} r={5} className="fill-primary stroke-white" strokeWidth={2} />}
        </svg>
        {target && <span className="pointer-events-none absolute text-label font-medium text-ink-tertiary" style={{ left: PAD.l + 4, top: y(target.value) - 22 }}>{target.label}</span>}
        {forecast && <span className="pointer-events-none absolute right-2 whitespace-nowrap text-label font-medium text-primary" style={{ top: forecastTop }}>{forecast.label}</span>}
        {past && pastLabel && past.values.length > 1 && <span className="pointer-events-none absolute right-2 whitespace-nowrap text-label font-medium text-ink-tertiary"
          style={{ top: pastTop }}>{pastLabel}</span>}
        {shown != null && now && (
          <div role="status" className="pointer-events-none absolute z-10 whitespace-nowrap rounded-lg bg-white px-2.5 py-2 text-xs shadow-menu"
            style={{ top: PAD.t, ...(tipLeft ? { right: width - x(shown) + 12 } : { left: x(shown) + 12 }) }}>
            <div className="text-ink-tertiary">{xLabel(shown)}</div>
            <div className="flex items-center gap-1.5 text-sm font-semibold tabular-nums text-ink-primary"><span className="h-0.5 w-3.5 rounded bg-primary" />{format(now.values[shown] ?? 0)}</div>
            {past && past.values[shown] != null && <div className="flex items-center gap-1.5 tabular-nums text-ink-secondary"><span className="h-0.5 w-3.5 rounded bg-slate-400" />{format(past.values[shown])}<span className="text-ink-tertiary">{pastLabel || past.label}</span></div>}
          </div>
        )}
      </div>
    </div>
  );
}
