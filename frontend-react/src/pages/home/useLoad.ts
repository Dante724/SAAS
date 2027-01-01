import { useCallback, useEffect, useRef, useState } from "react";

// One block of Home asking the server for its numbers.
//  - `key` names what is asked (tab, period, dates). When it changes, the old answer is dropped
//    and an answer still on its way for the old key is thrown away when it lands: a slow
//    "last 30 days" can never overwrite "this month".
//  - a failure is kept apart from "no data": the block says it didn't load and offers Try again.
//  - when the window is looked at again after a minute, it asks again quietly (no skeleton).
export type Load<T> = { data: T | null; error: boolean; loading: boolean; reload: () => void };
export const REFRESH_AFTER_MS = 60_000;

export function useLoad<T>(key: string | null, fetcher: () => Promise<T>): Load<T> {
  const [state, setState] = useState<{ key: string | null; data: T | null; error: boolean; loading: boolean }>({ key, data: null, error: false, loading: key != null });
  const seq = useRef(0), at = useRef(0), fn = useRef(fetcher), cur = useRef(key);
  fn.current = fetcher; cur.current = key;
  const run = useCallback((quiet: boolean) => {
    const k = cur.current;
    if (k == null) return;
    const mine = ++seq.current;
    if (!quiet) setState((s) => ({ key: k, data: s.key === k ? s.data : null, error: false, loading: true }));
    fn.current().then(
      (data) => { if (mine === seq.current) { at.current = Date.now(); setState({ key: k, data, error: false, loading: false }); } },
      // A quiet refresh that fails keeps what is on screen: the numbers there are still the last true ones.
      () => { if (mine === seq.current) setState((s) => (quiet && s.data != null ? s : { key: k, data: null, error: true, loading: false })); },
    );
  }, []);
  useEffect(() => {
    if (key == null) { seq.current++; setState({ key: null, data: null, error: false, loading: false }); return; }
    run(false);
  }, [key, run]);
  useEffect(() => {
    const again = () => { if (document.visibilityState !== "hidden" && cur.current != null && at.current && Date.now() - at.current > REFRESH_AFTER_MS) run(true); };
    window.addEventListener("focus", again); document.addEventListener("visibilitychange", again);
    return () => { window.removeEventListener("focus", again); document.removeEventListener("visibilitychange", again); };
  }, [run]);
  const fresh = state.key === key;
  return { data: fresh ? state.data : null, error: fresh && state.error, loading: key != null && (!fresh || state.loading), reload: useCallback(() => run(false), [run]) };
}
