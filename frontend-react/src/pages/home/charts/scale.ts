// Round numbers for a chart's side: at most three lines above zero, and a top with room for the labels.
// A line that dips under zero (profit early in a month, before the sales catch up with rent and
// wages) gets lines below zero on the same step, so nothing is drawn outside the chart.
export function niceScale(max: number, lines = 2, min = 0): { top: number; bottom: number; ticks: number[] } {
  const low = Math.min(0, min);
  if (!(max > 0) && !(low < 0)) return { top: 1, bottom: 0, ticks: [0] };
  // The step is the largest round number that still gives two lines over the taller side.
  const raw = Math.max(max, -low) / lines, pow = 10 ** Math.floor(Math.log10(raw)), f = raw / pow;
  let step = (f >= 5 ? 5 : f >= 2.5 ? 2.5 : f >= 2 ? 2 : 1) * pow;
  let up: number[] = [], down: number[] = [];
  for (let tries = 0; tries < 3; tries++) {
    up = []; down = [];
    for (let v = step; v <= max + step * 1e-9; v += step) up.push(Math.round(v * 1e6) / 1e6);
    for (let v = -step; v >= low - step * 1e-9; v -= step) down.push(Math.round(v * 1e6) / 1e6);
    if (low === 0 || up.length + down.length <= 3) break;
    step *= 2;   // both sides of zero: fewer, wider lines
  }
  const ticks = [...down.slice(0, 3).reverse(), 0, ...up.slice(0, 3)];
  return { top: max > 0 ? Math.max(max * 1.12, (up[up.length - 1] ?? 0) + step * 0.5) : step * 0.5, bottom: low < 0 ? Math.min(low * 1.08, (down[down.length - 1] ?? 0) - step * 0.25) : 0, ticks };
}
/** Daily values as a running total. */
export const running = (v: number[]) => { let s = 0; return v.map((x) => (s += x)); };
