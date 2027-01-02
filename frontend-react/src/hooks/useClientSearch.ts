import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";

// Client picker search, shared by every "find a client" box: while the box is open it lists
// the newest clients before you type, then matches name / phone / email from the first letter.
export function useClientSearch<T = any>(q: string, active: boolean, limit = 8): T[] {
  return useClientSearchState<T>(q, active, limit).items;
}

/** The same, and where the search stands: "searching" until the answer for these very words is there
 *  (the items are still the ones before), "failed" when it didn't come, else "done". Only "done" with no
 *  items means that nobody was found. */
export function useClientSearchState<T = any>(q: string, active: boolean, limit = 8): { items: T[]; state: "searching" | "failed" | "done"; retry: () => void } {
  const [items, setItems] = useState<T[]>([]);
  const [answer, setAnswer] = useState<{ to: string; ok: boolean } | null>(null);
  const [tick, setTick] = useState(0);
  const retry = useCallback(() => { setAnswer(null); setTick((n) => n + 1); }, []);
  useEffect(() => {
    if (!active) { setItems([]); setAnswer(null); return; }
    const s = q.trim();
    const url = s ? `/clients?limit=${limit}&search=${encodeURIComponent(s)}` : `/clients?limit=${limit}&sort=recent`;
    let live = true;
    const h = setTimeout(() => api.get<{ items: T[] }>(url).then((r) => { if (live) { setItems(r.items || []); setAnswer({ to: s, ok: true }); } }).catch(() => { if (live) { setItems([]); setAnswer({ to: s, ok: false }); } }), s ? 200 : 0);
    return () => { live = false; clearTimeout(h); };
  }, [q, active, limit, tick]);
  return { items, state: answer?.to !== q.trim() ? "searching" : answer.ok ? "done" : "failed", retry };
}
