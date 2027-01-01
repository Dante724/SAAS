import { useMemo } from "react";
import { money } from "../orders/types";
import LineChart from "./charts/LineChart";
import { running } from "./charts/scale";
import { BlockFailed, Card, NumLink, Sk } from "./parts";
import { links } from "./links";
import { aheadWords, periodWords, shortMoney, shortNumber } from "./words";
import type { Load } from "./useLoad";
import type { Measure, Period, Series } from "./types";

export const MEASURE_LABEL: Record<Measure, string> = { sales: "Sales", profit: "Profit", jobs_finished: "Jobs finished" };
export type ChartMode = "running" | "daily";

/** A shop day "2027-01-21" (or an hour of today) as words. It is already the shop's day: no time zone shifting. */
export function dayLabel(iso: string, offset: number, hourly = false): string {
  if (hourly) return new Date(Date.UTC(2000, 0, 1, offset)).toLocaleTimeString([], { hour: "numeric", timeZone: "UTC" });
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, (m || 1) - 1, (d || 1) + offset)).toLocaleDateString([], { month: "short", day: "numeric", timeZone: "UTC" });
}
export const dayCount = (from: string, to: string) => Math.max(1, Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86400000) + 1);

/** What the chart draws, worked out from the server's daily values. */
export function chartModel(s: Pick<Series, "period" | "from" | "to" | "points" | "previous_points" | "forecast" | "target">, mode: ChartMode) {
  const hourly = s.period === "today";
  const now = s.points.map((p) => p.value), before = s.previous_points.map((p) => p.value);
  const length = Math.max(hourly ? 24 : dayCount(s.from, s.to), now.length, before.length, 2);
  const last = Math.max(0, now.length - 1);
  const ticks = [...new Set([0, Math.round((length - 1) / 3), Math.round((length - 1) * 2 / 3), length - 1, last])].filter((i) => i === last || Math.abs(i - last) > Math.max(2, length / 8)).sort((a, b) => a - b);
  return {
    hourly, length, last, ticks,
    now: mode === "running" ? running(now) : now,
    before: mode === "running" ? running(before) : before,
    forecast: mode === "running" && s.forecast ? { index: length - 1, value: s.forecast.total } : null,
    target: mode === "running" && s.target != null && s.target > 0 ? s.target : null,
  };
}

// The main chart: a running total against the period before, where the month is heading, and the target.
export default function SalesChart({ measures, measure, onMeasure, mode, onMode, load, period, height, maySetTarget, onSetTarget }: {
  measures: Measure[]; measure: Measure; onMeasure: (m: Measure) => void; mode: ChartMode; onMode: (m: ChartMode) => void;
  load: Load<Series>; period: Period; height: number; maySetTarget: boolean; onSetTarget: () => void;
}) {
  const s = load.data, count = measure === "jobs_finished";
  const fmt = count ? (n: number) => String(Math.round(n)) : (n: number) => money(Math.round(n));
  const short = count ? shortNumber : shortMoney;
  const w = periodWords(period);
  const m = useMemo(() => (s ? chartModel(s, mode) : null), [s, mode]);
  const ahead = s ? aheadWords(s.total, s.previous_to_date, period, fmt) : null;
  const to = s ? (count ? links.finished(s) : links.report("total_profit", s)) : null;
  const pastLabel = period === "month" ? "Last month" : period === "today" ? "Yesterday" : "Before";
  const quiet = s && period === "month"
    ? s.forecast_reason === "not_enough_history" ? "The forecast and last month's line appear after your first full month."
      : s.forecast_reason === "too_early" ? "It is too early in the month to say where it is heading." : null
    : null;
  const askTarget = !!s && maySetTarget && measure === "sales" && period === "month" && s.target == null;
  return (
    <Card label="Trend" className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-5 pt-3.5">
        <div role="group" aria-label="What the chart shows" className="flex gap-5">
          {measures.map((k) => (
            <button key={k} type="button" aria-pressed={k === measure} onClick={() => onMeasure(k)}
              className={`hit44 whitespace-nowrap pb-0.5 text-sm font-medium ${k === measure ? "text-primary shadow-[inset_0_-2px_0_rgb(var(--c-primary-text))]" : "text-ink-tertiary hover:text-ink-primary"}`}>{MEASURE_LABEL[k]}</button>
          ))}
        </div>
        <div role="group" aria-label="Running total or each day" className="ml-auto inline-flex h-7 items-center gap-0.5 rounded-md p-0.5 shadow-control max-sm:h-11">
          {(["running", "daily"] as const).map((k) => (
            <button key={k} type="button" aria-pressed={mode === k} onClick={() => onMode(k)}
              className={`hit44 h-full whitespace-nowrap rounded px-2 text-xs font-medium ${mode === k ? "bg-blue-50 text-primary" : "text-ink-secondary hover:text-ink-primary"}`}>{k === "running" ? "Running total" : period === "today" ? "Each hour" : "Each day"}</button>
          ))}
        </div>
      </div>
      {load.error ? <BlockFailed what="The chart" onRetry={load.reload} className="flex-1" />
        : !s || !m ? (
          <div className="px-5 pb-3 pt-3" aria-busy="true"><span className="sr-only">Loading the chart</span><Sk className="h-[34px] w-44" /><div className="pt-3"><Sk className="w-full" /><div style={{ height: height - 2 }} /></div></div>
        ) : (
          <>
            <div className="flex flex-wrap items-baseline gap-x-3 px-5 pt-3">
              <NumLink to={to} className="text-display font-semibold tabular-nums text-ink-primary" label={`${MEASURE_LABEL[measure]} ${w.now}: ${fmt(s.total)}. Open the report`}>{fmt(s.total)}</NumLink>
              {ahead && <span className={`text-sm ${ahead.good ? "font-medium text-emerald-700" : "text-ink-secondary"}`}>{ahead.text}</span>}
            </div>
            {(quiet || askTarget) && (
              <p className="px-5 pt-0.5 text-label text-ink-tertiary">{quiet}{quiet && askTarget ? " " : ""}
                {askTarget && <button type="button" onClick={onSetTarget} className="hit44 font-medium text-primary hover:underline">Set a target</button>}</p>
            )}
            <div className="px-3 pb-3 pt-1">
              {m.now.length === 0 && m.before.length === 0 ? <p className="flex items-center justify-center text-sm text-ink-tertiary" style={{ height }}>Nothing to draw yet {w.now}.</p> : (
                <LineChart height={height} length={m.length} xTicks={m.ticks} todayLabel={period === "today" ? "Now" : `Today, ${dayLabel(s.from, m.last)}`}
                  xLabel={(i) => dayLabel(s.from, i, m.hourly)} format={fmt} short={short} name={`${MEASURE_LABEL[measure]}, ${mode === "running" ? "running total" : "each day"}`}
                  lines={[{ id: "now", label: w.now, values: m.now, tone: "now" }, ...(m.before.length ? [{ id: "before", label: w.before, values: m.before, tone: "past" as const }] : [])]}
                  pastLabel={pastLabel}
                  forecast={m.forecast ? { ...m.forecast, label: `On track for ${short(m.forecast.value)}` } : null}
                  target={m.target ? { value: m.target, label: `Target ${short(m.target)}` } : null}
                  summary={`${MEASURE_LABEL[measure]} ${w.now}: ${fmt(s.total)}.${ahead ? ` ${ahead.text}.` : ""}${m.forecast ? ` On track for ${fmt(m.forecast.value)}.` : ""}${m.target ? ` The target is ${fmt(m.target)}.` : ""}`} />
              )}
            </div>
          </>
        )}
    </Card>
  );
}
