import { useState, useEffect, useCallback, useRef, useMemo } from "react";
import { cachedPref, loadPref, savePref } from "../lib/userPref";

export type ColumnDef<T> = {
  key: string;
  label: React.ReactNode;
  sortField?: string;
  num?: boolean;
  width?: number;
  minWidth?: number;
  resizable?: boolean;
  draggable?: boolean;
  cellClassName?: string;
  render: (row: T) => React.ReactNode;
};

type StoredPrefs = {
  widths?: Record<string, number>;
  order?: string[];
  hidden?: string[];
};

const DEFAULT_WIDTH = 150;
const MIN_WIDTH = 80;
const MAX_WIDTH = 600;
const SAVE_DEBOUNCE = 400;

export function useColumnPrefs<T>(tableId: string, defaultColumns: ColumnDef<T>[]) {
  const prefKey = `listview:${tableId}`;

  const defaultWidths = useMemo(() => {
    const w: Record<string, number> = {};
    for (const c of defaultColumns) w[c.key] = c.width ?? DEFAULT_WIDTH;
    return w;
  }, [defaultColumns]);

  const defaultOrder = useMemo(() => defaultColumns.map((c) => c.key), [defaultColumns]);

  const [widths, setWidths] = useState<Record<string, number>>(() => {
    const cached = cachedPref<StoredPrefs>(prefKey, {});
    return { ...defaultWidths, ...cached.widths };
  });

  const [order, setOrder] = useState<string[]>(() => {
    const cached = cachedPref<StoredPrefs>(prefKey, {});
    if (cached.order?.length) {
      const known = new Set(defaultColumns.map((c) => c.key));
      const saved = cached.order.filter((k) => known.has(k));
      const missing = defaultOrder.filter((k) => !saved.includes(k));
      return [...saved, ...missing];
    }
    return defaultOrder;
  });

  const [hidden, setHidden] = useState<Set<string>>(() => {
    const cached = cachedPref<StoredPrefs>(prefKey, {});
    return new Set(cached.hidden ?? []);
  });

  useEffect(() => {
    loadPref<StoredPrefs>(prefKey, {}).then((server) => {
      if (server.widths) setWidths((prev) => ({ ...defaultWidths, ...server.widths, ...prev }));
      if (server.order?.length) {
        const known = new Set(defaultColumns.map((c) => c.key));
        const saved = server.order.filter((k) => known.has(k));
        const missing = defaultOrder.filter((k) => !saved.includes(k));
        setOrder([...saved, ...missing]);
      }
      if (server.hidden?.length) setHidden(new Set(server.hidden));
    });
  }, [prefKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const saveTimer = useRef<ReturnType<typeof setTimeout>>();
  const latestPrefs = useRef<StoredPrefs>({ widths, order, hidden: [...hidden] });
  latestPrefs.current = { widths, order, hidden: [...hidden] };

  const persist = useCallback(() => {
    clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      savePref(prefKey, latestPrefs.current);
    }, SAVE_DEBOUNCE);
  }, [prefKey]);

  const onResize = useCallback((key: string, newWidth: number) => {
    const col = defaultColumns.find((c) => c.key === key);
    const min = col?.minWidth ?? MIN_WIDTH;
    const clamped = Math.max(min, Math.min(MAX_WIDTH, newWidth));
    setWidths((prev) => ({ ...prev, [key]: clamped }));
    persist();
  }, [defaultColumns, persist]);

  const onReorder = useCallback((fromKey: string, toKey: string) => {
    setOrder((prev) => {
      const next = prev.filter((k) => k !== fromKey);
      const toIdx = next.indexOf(toKey);
      if (toIdx === -1) return prev;
      next.splice(toIdx, 0, fromKey);
      return next;
    });
    persist();
  }, [persist]);

  const toggleColumn = useCallback((key: string) => {
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    persist();
  }, [persist]);

  const resetToDefaults = useCallback(() => {
    setWidths(defaultWidths);
    setOrder(defaultOrder);
    setHidden(new Set());
    savePref(prefKey, { widths: defaultWidths, order: defaultOrder, hidden: [] });
  }, [defaultWidths, defaultOrder, prefKey]);

  const allColumns = useMemo(() => {
    const colMap = new Map(defaultColumns.map((c) => [c.key, c]));
    return order.map((k) => colMap.get(k)).filter(Boolean) as ColumnDef<T>[];
  }, [order, defaultColumns]);

  const columns = useMemo(
    () => allColumns.filter((c) => !hidden.has(c.key)),
    [allColumns, hidden],
  );

  const columnWidths = widths;

  return { columns, allColumns, columnWidths, hidden, onResize, onReorder, toggleColumn, resetToDefaults };
}
