import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";

export type CategoryKind = "product" | "service" | "bundle";
export type CategoryNode = { id: string; name: string; count?: number; children?: CategoryNode[] };
export type FlatCategory = { id: string; name: string; depth: number };

/** One kind's category tree, as the server holds it. The newest answer wins. */
export function useTree(entity: CategoryKind, refresh?: unknown) {
  const [tree, setTree] = useState<CategoryNode[] | null>(null);
  const [failed, setFailed] = useState(false);
  const ask = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++ask.current;
    try {
      const r = await api.get<{ tree: CategoryNode[] }>(`/catalog/categories?entity_type=${entity}`);
      if (mine === ask.current) { setTree(r.tree || []); setFailed(false); }
    } catch { if (mine === ask.current) setFailed(true); }
  }, [entity]);
  useEffect(() => { reload(); }, [reload, refresh]);
  return { tree, failed, reload };
}

/** The same as an indented list. `covers(id)` is that category with everything filed below it. */
export function useCategories(entity: CategoryKind, refresh?: unknown) {
  const { tree, failed, reload } = useTree(entity, refresh);
  return useMemo(() => {
    const cats: FlatCategory[] = [];
    const below = new Map<string, Set<string>>();
    const walk = (ns: CategoryNode[], depth: number): string[] => ns.flatMap((n) => {
      cats.push({ id: n.id, name: n.name, depth });
      const ids = [n.id, ...walk(n.children || [], depth + 1)];
      below.set(n.id, new Set(ids));
      return ids;
    });
    walk(tree || [], 0);
    return { cats, failed, reload, covers: (id: string) => below.get(id) ?? new Set([id]),
      name: (id?: string | null) => cats.find((c) => c.id === id)?.name };
  }, [tree, failed, reload]);
}
