import { describe, it, expect, vi } from "vitest";
import { act, render, renderHook, screen } from "@testing-library/react";
import LineChart from "./charts/LineChart"; import BandChart from "./charts/BandChart";
import { chartModel } from "./SalesChart"; import { niceScale } from "./charts/scale"; import { useLoad } from "./useLoad"; import { wholeMoney } from "./words"; import { setCurrencySymbol } from "../orders/types";
const lc = (v: number[], n = v.length) => render(<LineChart lines={[{ id: "n", label: "n", tone: "now", values: v }]} length={n} xLabel={String} xTicks={[0]} format={String} short={String} summary="s" name="n" />).container.innerHTML;
describe("CHART", () => {
  it("no NaN in any shape", () => {
    for (const v of [[], [5], [0, 0, 0], [-5, -9], [-1], Array.from({ length: 366 }, (_, i) => i - 100)]) for (const n of [v.length, 31]) expect(lc(v, n)).not.toMatch(/NaN|Infinity/);
    for (const p of [[], [{ label: "a", value: 0, jobs: 1 }], [{ label: "a", value: 2, jobs: 1 }, { label: "b", value: 0, jobs: 1 }]]) expect(render(<BandChart points={p} band={{ from: 1, to: 2 }} unit={String} summary="s" name="n" />).container.innerHTML).not.toMatch(/NaN|Infinity/);
    expect(niceScale(0, 2, -9).ticks.length).toBeGreaterThan(1);
  });
  it("spring clock change: 3rd point is 3 AM", () => {
    const m = chartModel({ period: "today", from: "2026-03-08", to: "2026-03-08", unit: "hour", points: [0, 1, 3, 4].map((hour) => ({ hour, value: 1 })), previous_points: [], forecast: null, target: null } as any, "daily");
    expect(m.label(2)).toMatch(/^3/);
  });
  it("a block whose first answer failed asks again on focus", async () => {
    vi.useFakeTimers(); const f = vi.fn(() => Promise.reject(new Error("x")));
    renderHook(() => useLoad("k", f)); await act(async () => {}); vi.advanceTimersByTime(120000);
    await act(async () => { window.dispatchEvent(new Event("focus")); }); vi.useRealTimers();
    expect(f).toHaveBeenCalledTimes(2);
  });
  it("yen", () => { setCurrencySymbol("¥"); expect(wholeMoney(1234)).toBe("¥1,234"); });
});
