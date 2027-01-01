// Round numbers for a chart's side: at most three lines above zero, and a top with room for the labels.
export function niceScale(max: number, lines = 2): { top: number; ticks: number[] } {
  if (!(max > 0)) return { top: 1, ticks: [0] };
  // The step is the largest round number that still gives two lines above zero.
  const raw = max / lines, pow = 10 ** Math.floor(Math.log10(raw)), f = raw / pow;
  const step = (f >= 5 ? 5 : f >= 2.5 ? 2.5 : f >= 2 ? 2 : 1) * pow;
  const ticks: number[] = [0];
  for (let v = step; v <= max + step * 1e-9; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  return { top: Math.max(max * 1.12, ticks[ticks.length - 1] + step * 0.5), ticks: ticks.slice(0, 4) };
}
/** Daily values as a running total. */
export const running = (v: number[]) => { let s = 0; return v.map((x) => (s += x)); };
