import { useState } from "react";
import TeklySelect from "./TeklySelect";
import { M } from "./Shell";
import Drawer from "./Drawer";
import EmptyState from "./EmptyState";
import ControlButton from "./ControlButton";
import { LoadFailed } from "./Sheet";
import { api } from "../api/client";
import { confirmDialog, promptDialog } from "../lib/dialog";
import { useTree, type CategoryKind, type CategoryNode } from "../hooks/useCategories";

// Add, rename, move and delete one kind's categories.
const TITLE: Record<CategoryKind, string> = { product: "Product categories", service: "Service categories", bundle: "Job kit categories" };
const ICON = "hit44 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary disabled:opacity-50";

export default function CategoryManager({ entity, onClose, onChanged }: { entity: CategoryKind; onClose: () => void; onChanged?: () => void }) {
  const { tree, failed, reload } = useTree(entity);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [under, setUnder] = useState("");
  const [busy, setBusy] = useState(false);

  const flat: { n: CategoryNode; depth: number; parent: string; below: Set<string> }[] = [];
  const walk = (ns: CategoryNode[], depth: number, parent: string): string[] => ns.flatMap((n) => {
    const row = { n, depth, parent, below: new Set<string>() };
    flat.push(row);
    const ids = [n.id, ...walk(n.children || [], depth + 1, n.id)];
    row.below = new Set(ids);
    return ids;
  });
  walk(tree || [], 0, "");

  /** One change at a time; the list is read again after it, and a refusal is shown at the top. */
  async function change(call: () => Promise<unknown>, otherwise: string) {
    if (busy) return false;
    setBusy(true); setErr(null);
    try { await call(); await reload(); onChanged?.(); return true; }
    catch (e: any) { setErr(e?.message || otherwise); return false; }
    finally { setBusy(false); }
  }
  async function add() {
    if (!name.trim()) return;
    if (await change(() => api.post("/catalog/categories", { entity_type: entity, name: name.trim(), parent_id: under || null }), "Couldn't add the category.")) setName("");
  }
  async function rename(n: CategoryNode) {
    const to = (await promptDialog("Name", { title: "Rename category", defaultValue: n.name, confirmLabel: "Save" }))?.trim();
    if (to && to !== n.name) change(() => api.patch(`/catalog/categories/${n.id}`, { name: to }), "Couldn't rename the category.");
  }
  async function del(n: CategoryNode) {
    if (await confirmDialog(`Delete "${n.name}"?`, { title: "Delete category", danger: true, confirmLabel: "Delete" }))
      change(() => api.del(`/catalog/categories/${n.id}`), "Couldn't delete the category. Move what's in it first.");
  }

  return (
    <Drawer z={60} size="md" flush label={TITLE[entity]} title={TITLE[entity]} onClose={onClose}
      footer={
        <form className="form-sheet w-full" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <label htmlFor="cat-name" className="mb-1.5 block text-label font-medium text-ink-secondary">Add a category</label>
          <div className="flex flex-wrap items-center gap-2.5">
            <input id="cat-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" maxLength={100} className="glass-input min-w-0 flex-1" />
            <TeklySelect aria-label="Under" value={under} onChange={(e) => setUnder(e.target.value)} className="glass-input w-40">
              <option value="">Top level</option>
              {flat.map((x) => <option key={x.n.id} value={x.n.id}>{"  ".repeat(x.depth)}{x.n.name}</option>)}
            </TeklySelect>
            <ControlButton type="submit" variant="main" disabled={!name.trim() || busy}>Add</ControlButton>
          </div>
        </form>
      }>
      <div className="form-sheet px-5 py-3">
        {err && <p role="alert" className="mb-2 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">{err}</p>}
        {failed && <LoadFailed what="the categories" onRetry={reload} className="py-3" />}
        {!tree && !failed && <p className="py-3 text-sm text-ink-tertiary">Loading…</p>}
        {tree && !flat.length && <EmptyState size="section" title="No categories yet" body="Add one below to sort and filter the list." />}
        <ul className="divide-y divide-[rgb(var(--c-hairline))]">
          {flat.map(({ n, depth, parent, below }) => (
            <li key={n.id} className="flex items-center gap-2 py-2">
              <span style={{ paddingLeft: depth * 18 }} className="min-w-0 flex-1 truncate text-sm font-medium text-ink-primary">{n.name}
                {!!n.count && <span className="ml-2 font-normal tabular-nums text-ink-tertiary">{n.count}</span>}</span>
              <TeklySelect aria-label={`Move ${n.name} under`} value={parent} disabled={busy} className="glass-input w-36 max-sm:w-28"
                onChange={(e) => change(() => api.patch(`/catalog/categories/${n.id}`, { parent_id: e.target.value || null }), "Couldn't move the category.")}>
                <option value="">Top level</option>
                {flat.filter((x) => !below.has(x.n.id)).map((x) => <option key={x.n.id} value={x.n.id}>{"  ".repeat(x.depth)}{x.n.name}</option>)}
              </TeklySelect>
              <button type="button" aria-label={`Rename ${n.name}`} title="Rename" disabled={busy} onClick={() => rename(n)} className={ICON}><M n="edit" c="text-base" /></button>
              <button type="button" aria-label={`Delete ${n.name}`} title="Delete" disabled={busy} onClick={() => del(n)} className={`${ICON} hover:!text-rose-600`}><M n="delete" c="text-base" /></button>
            </li>
          ))}
        </ul>
      </div>
    </Drawer>
  );
}
