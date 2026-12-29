import { lazy, Suspense, useEffect, useRef, useState } from "react";
import Button from "../../components/Button";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { loadFailed } from "../../lib/notice";
import type { ProseMirrorDoc, TaskTemplate } from "../tasks/taskModel";
import { RichTextView } from "../../components/RichText";

const RichTextEditor = lazy(() => import("../../components/RichText"));

/* Settings › Tasks: your own task templates. A template is a reusable title and description that
   anyone can drop onto a task from the task panel. Personal this round — these are yours alone. */
export default function TaskTemplatesCard() {
  const [items, setItems] = useState<TaskTemplate[] | null>(null);
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [title, setTitle] = useState("");
  const [doc, setDoc] = useState<ProseMirrorDoc | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirmDel, setConfirmDel] = useState<string | null>(null);
  const seed = useRef<ProseMirrorDoc | null>(null);   // the doc the editor opened with

  const load = () => api.get<{ items: TaskTemplate[] }>("/task-templates").then((r) => setItems(r.items || [])).catch(loadFailed("your templates"));
  useEffect(() => { load(); }, []);

  function open(t: TaskTemplate | null) {
    setErr(null);
    setEditing(t ? t.id : "new");
    setTitle(t?.title || "");
    seed.current = t?.description_doc || null;
    setDoc(t?.description_doc || null);
  }
  function close() { setEditing(null); setTitle(""); setDoc(null); setErr(null); }

  async function save() {
    const name = title.trim();
    if (!name) { setErr("A template needs a name."); return; }
    setBusy(true); setErr(null);
    const body = { title: name, description_doc: doc };
    try {
      if (editing === "new") await api.post("/task-templates", body);
      else await api.patch(`/task-templates/${editing}`, body);
      close(); load();
    } catch (e: any) { setErr(e?.message || "Your template wasn't saved. Try again."); }
    finally { setBusy(false); }
  }
  async function remove(id: string) {
    try { await api.del(`/task-templates/${id}`); setConfirmDel(null); load(); }
    catch { setErr("Couldn't remove the template. Try again."); }
  }

  const input = "glass-input h-9 w-full px-3 text-sm text-ink-primary rounded-xl";
  return (
    <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card">
      <div className="px-5 pt-4 pb-3 flex items-start gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-ink-primary">Your task templates</h3>
          <p className="text-xs text-ink-tertiary">Reusable task boilerplate. Drop one onto a task from the task panel; applying it replaces the title and description.</p>
        </div>
        {editing === null && <Button variant="primary" className="ml-auto flex-shrink-0" onClick={() => open(null)}><M n="add" c="text-sm" />New template</Button>}
      </div>
      <div className="px-5 pb-5">
        {editing !== null && (
          <div className="rounded-xl border border-slate-200 p-4 mb-4 space-y-3">
            <div>
              <label htmlFor="tpl-title" className="block text-xs font-semibold text-ink-tertiary mb-1">Name</label>
              <input id="tpl-title" value={title} maxLength={256} onChange={(e) => setTitle(e.target.value)} className={input} placeholder="e.g. New device intake" autoFocus />
            </div>
            <div>
              <label className="block text-xs font-semibold text-ink-tertiary mb-1">Description</label>
              <Suspense fallback={<div className="sk block h-24 w-full rounded-lg" />}>
                <RichTextEditor value={seed.current} onChange={setDoc} placeholder="What should this task say…" />
              </Suspense>
            </div>
            {err && <p role="status" className="text-xs text-rose-600">{err}</p>}
            <div className="flex items-center gap-2">
              <Button variant="primary" onClick={save} disabled={busy}>{busy ? "Saving…" : "Save template"}</Button>
              <Button variant="secondary" onClick={close} disabled={busy}>Cancel</Button>
            </div>
          </div>
        )}

        {items === null ? (
          <div className="sk block h-10 w-full rounded-lg" />
        ) : items.length === 0 && editing === null ? (
          <p className="text-sm text-ink-tertiary">No templates yet. Make one to reuse a task's title and description.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {items.map((t) => (
              <li key={t.id} className="py-2.5 flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-semibold text-ink-primary flex items-center gap-1.5"><M n="description" c="text-sm text-ink-tertiary" />{t.title}</div>
                  {t.description_doc && <div className="mt-0.5 text-xs text-ink-secondary line-clamp-2"><RichTextView doc={t.description_doc} /></div>}
                </div>
                {confirmDel === t.id ? (
                  <span className="flex items-center gap-2 flex-shrink-0">
                    <button onClick={() => remove(t.id)} className="text-xs font-semibold text-rose-600 hover:underline">Remove</button>
                    <button onClick={() => setConfirmDel(null)} className="text-xs font-semibold text-ink-tertiary hover:underline">Keep</button>
                  </span>
                ) : (
                  <span className="flex items-center gap-3 flex-shrink-0">
                    <button onClick={() => open(t)} className="text-xs font-semibold text-primary hover:underline">Edit</button>
                    <button onClick={() => setConfirmDel(t.id)} className="text-xs font-semibold text-ink-tertiary hover:text-rose-600">Delete</button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
