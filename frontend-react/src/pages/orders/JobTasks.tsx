import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { api } from "../../api/client";
import { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { Avatar } from "./look";
import { buttonClass } from "../../components/Button";
import { Badge } from "../../components/Card";
import { isAuto, normPriority, PRIORITY_LABEL, AUTO_LABEL, AUTO_HINT } from "../tasks/taskModel";
import { useShopTz, fmtShop } from "../../lib/shopTime";

// J4 — the job's tasks, on the job: add one, assign it, tick it off.
type Task = { id: string; title: string; status?: string; priority?: number | string | null; source?: string | null; created_by?: string | null; assigned_to_id?: string | null; assignee_name?: string | null; due_at?: string | null; completed_at?: string | null; overdue?: boolean };
type Emp = { id: string; name: string; in_assignees?: boolean };

// readOnly (a role without Edit work orders): the job's tasks as a plain list, no add / tick / assign.
export default function JobTasks({ orderId, emps, onFlash, readOnly = false }: { orderId: string; emps: Emp[]; onFlash: (m: string, tone?: "warn") => void; readOnly?: boolean }) {
  const [items, setItems] = useState<Task[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [who, setWho] = useState("");
  const [busy, setBusy] = useState(false);
  const tz = useShopTz();   // due times are UTC instants: show them on the shop's clock
  const load = () => api.get<{ items: Task[] }>(`/tasks?order_id=${orderId}`).then((r) => setItems(r.items || [])).catch(() => setItems([]));
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [orderId]);

  async function add() {
    const t = title.trim(); if (!t) return;
    setBusy(true);
    try {
      await api.post("/tasks", { title: t, order_id: orderId, assigned_to_id: who || null, assignee_ids: who ? [who] : [] });
      setTitle(""); setWho(""); setAdding(false); onFlash("Task added"); load();
    } catch (e: any) { onFlash(e.message || "Couldn't add the task", "warn"); }
    finally { setBusy(false); }
  }
  async function toggle(t: Task) {
    const done = !t.completed_at;
    setItems((xs) => (xs || []).map((x) => (x.id === t.id ? { ...x, completed_at: done ? new Date().toISOString() : null, status: done ? "done" : "todo" } : x)));
    try { await api.patch(`/tasks/${t.id}`, { status: done ? "done" : "todo" }); load(); }
    catch (e: any) { onFlash(e.message || "Couldn't update the task", "warn"); load(); }
  }
  async function assign(t: Task, id: string) {
    // clearing goes through the assignee list: an empty list leaves the task unassigned
    try { await api.patch(`/tasks/${t.id}`, id ? { assigned_to_id: id } : { assignee_ids: [] }); load(); }
    catch (e: any) { onFlash(e.message || "Couldn't assign the task", "warn"); }
  }

  const open = (items || []).filter((t) => !t.completed_at).length;
  return (
    <div className="bg-white rounded-2xl border border-slate-200/90 p-5 shadow-clay-sm space-y-3">
      <div className="flex items-center gap-2">
        {!readOnly && <button type="button" onClick={() => setAdding((v) => !v)}
          className="hit44 px-3 min-h-8 py-1 rounded-xl text-xs font-semibold text-white bg-primary hover:opacity-90 flex items-center gap-1.5"><M n="add" c="text-xs" />Add task</button>}
        <h4 className={`text-sm font-semibold text-ink-primary ${readOnly ? "" : "ml-1"}`}>Tasks</h4>
        {items && items.length > 0 && <span className="text-xs text-ink-tertiary">{open ? `${open} open` : "All done"}</span>}
      </div>
      {adding && (
        <div className="flex flex-wrap items-center gap-2">
          <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") add(); }}
            aria-label="Task" placeholder="What needs doing? e.g. Order the screen" className="glass-input h-9 flex-1 min-w-[200px] px-3 text-xs rounded-xl" />
          <TeklySelect value={who} onChange={(e) => setWho(e.target.value)} aria-label="Assign to" className="glass-input h-9 px-2 text-xs rounded-xl">
            <option value="">Nobody yet</option>
            {emps.filter((e) => e.in_assignees !== false).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </TeklySelect>
          <button type="button" onClick={add} disabled={busy || !title.trim()} className={buttonClass("primary", "md")}>{busy ? "Adding…" : "Add"}</button>
          <button type="button" onClick={() => { setAdding(false); setTitle(""); }} className="px-3 py-2 rounded-xl text-xs font-semibold text-ink-secondary hover:bg-slate-50">Cancel</button>
        </div>
      )}
      {items === null ? <p className="text-xs text-ink-tertiary">Loading…</p>
        : items.length === 0 ? (!adding && <EmptyState size="inline" title="No tasks on this job yet." />)
        : (
          <ul className="divide-y divide-slate-100">
            {items.map((t) => (
              <li key={t.id} className="flex items-center gap-3 py-2">
                {readOnly
                  ? <M n={t.completed_at ? "check_circle" : "radio_button_unchecked"} c={`text-base ${t.completed_at ? "text-emerald-600" : "text-ink-tertiary"}`} />
                  : <input type="checkbox" checked={!!t.completed_at} onChange={() => toggle(t)} aria-label={`Done: ${t.title}`} className="h-4 w-4 accent-[rgb(var(--c-primary))]" />}
                <span className="flex-1 min-w-0 flex items-center gap-1.5">
                  <span className={`min-w-0 truncate text-xs ${t.completed_at ? "line-through text-ink-tertiary" : "text-ink-primary font-medium"}`}>{t.title}</span>
                  {isAuto(t) && <span title={AUTO_HINT}><Badge tone="neutral" size="sm">{AUTO_LABEL}</Badge></span>}
                  {!t.completed_at && normPriority(t.priority) > 0 && <Badge tone={normPriority(t.priority) === 2 ? "danger" : "warning"} size="sm">{PRIORITY_LABEL[normPriority(t.priority)]}</Badge>}
                </span>
                {t.due_at && tz && !t.completed_at && <span className={`text-xs whitespace-nowrap ${t.overdue ? "font-semibold text-rose-600" : "text-ink-tertiary"}`}>{t.overdue ? "Overdue · " : "Due "}{fmtShop(t.due_at, tz)}</span>}
                {t.overdue && !t.completed_at && !(t.due_at && tz) && <span className="text-xs font-semibold text-rose-600">Overdue</span>}
                <span className="flex items-center gap-1.5">
                  {t.assigned_to_id && <Avatar name={t.assignee_name || ""} personId={t.assigned_to_id} size={20} />}
                  {readOnly ? <span className="text-xs text-ink-secondary max-w-[130px] truncate">{t.assigned_to_id ? (t.assignee_name || emps.find((e) => e.id === t.assigned_to_id)?.name || "Assigned") : "Unassigned"}</span> : (
                  <TeklySelect value={t.assigned_to_id || ""} onChange={(e) => assign(t, e.target.value)} aria-label={`Assignee for ${t.title}`}
                    className="bg-transparent text-xs text-ink-secondary max-w-[130px] truncate">
                    <option value="">Unassigned</option>
                    {emps.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                  </TeklySelect>)}
                </span>
              </li>
            ))}
          </ul>
        )}
    </div>
  );
}
