import { useEffect, useRef, useState } from "react";
import { M } from "./Shell";
import { api } from "../api/client";
import { useMe } from "../context/Me";
import { useCategories, type CategoryKind } from "../hooks/useCategories";

// Choose a category, or add one without leaving the form. Shared by products, services and job kits.
export default function CategoryPicker({ entity, value, onChange, placeholder = "Uncategorized", id, disabled }:
  { entity: CategoryKind; value?: string | null; onChange: (id: string | null) => void; placeholder?: string; id?: string; disabled?: boolean }) {
  const { cats, failed, reload } = useCategories(entity);
  const { can } = useMe();
  const canAdd = can("can_manage_inventory") || (entity === "service" && can("can_edit_labors"));
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    // Escape closes the list, not the panel it is in.
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); button.current?.focus(); } };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  const selected = cats.find((c) => c.id === value);
  const term = q.trim().toLowerCase();
  const shown = term ? cats.filter((c) => c.name.toLowerCase().includes(term)) : cats;
  const exact = cats.some((c) => c.name.toLowerCase() === term);
  const pick = (v: string | null) => { onChange(v); setQ(""); setErr(null); setOpen(false); button.current?.focus(); };

  async function create() {
    const name = q.trim();
    if (!name || busy || !canAdd) return;
    setBusy(true); setErr(null);
    try { const r = await api.post<{ id: string }>("/catalog/categories", { entity_type: entity, name, parent_id: null }); await reload(); pick(r.id); }
    catch (e: any) { setErr(e?.message || "Couldn't add the category. Try again."); }
    finally { setBusy(false); }
  }
  const row = "block w-full truncate rounded-md px-2.5 py-2 text-left text-sm hover:bg-slate-50 max-sm:min-h-11";

  return (
    <div ref={ref} className="relative">
      <button ref={button} id={id} type="button" disabled={disabled} aria-haspopup="listbox" aria-expanded={open} onClick={() => { setOpen((o) => !o); if (failed) reload(); }}
        className="glass-input flex h-9 w-full items-center justify-between gap-2 rounded-xl px-3 text-left text-sm">
        <span className={`truncate ${selected ? "text-ink-primary" : "text-ink-tertiary"}`}>{selected ? selected.name : placeholder}</span>
        <M n="expand_more" c="text-base text-ink-tertiary flex-shrink-0" />
      </button>
      {open && (
        <div className="absolute z-50 mt-1 max-h-72 w-full overflow-y-auto rounded-lg bg-white shadow-clay-drawer ring-1 ring-[rgb(var(--c-hairline))]">
          <div className="sticky top-0 border-b border-hairline bg-white p-2">
            <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={canAdd ? "Search or add…" : "Search…"} aria-label="Search categories"
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (shown.length === 1) pick(shown[0].id); else if (term && !exact) create(); } }}
              className="glass-input h-9 w-full rounded-xl px-2.5 text-sm" />
          </div>
          <div className="p-1.5" role="listbox" aria-label="Categories">
            {failed && <p role="alert" className="px-2.5 py-2 text-sm text-rose-600">Couldn't load the categories. <button type="button" onClick={reload} className="font-medium text-primary hover:underline">Try again</button></p>}
            {!term && <button type="button" role="option" aria-selected={!value} onClick={() => pick(null)} className={`${row} ${!value ? "font-medium text-primary" : "text-ink-tertiary"}`}>Uncategorized</button>}
            {shown.map((c) => (
              <button type="button" role="option" aria-selected={c.id === value} key={c.id} onClick={() => pick(c.id)} style={{ paddingLeft: 10 + c.depth * 16 }}
                className={`${row} ${c.id === value ? "font-medium text-primary" : "text-ink-primary"}`}>{c.name}</button>
            ))}
            {term && !exact && canAdd && (
              <button type="button" onClick={create} disabled={busy} className={`${row} flex items-center gap-1.5 font-medium text-primary`}><M n="add" c="text-base" />Add “{q.trim()}”</button>
            )}
            {term && !shown.length && !canAdd && <p className="px-2.5 py-2 text-sm text-ink-tertiary">No category by that name.</p>}
            {err && <p role="alert" className="px-2.5 py-2 text-sm text-rose-600">{err}</p>}
          </div>
        </div>
      )}
    </div>
  );
}
