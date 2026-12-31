import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { api } from "../../api/client";
import { M } from "../../components/Shell";
import { Avatar } from "./look";
import ControlButton from "../../components/ControlButton";
import { SheetLine } from "./jobSheet";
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
    <SheetLine title="Tasks" action={!readOnly && <ControlButton className="max-sm:h-11" icon={<M n="add" c="text-base text-ink-tertiary" />} aria-expanded={adding} onClick={() => setAdding((v) => !v)}>Add task</ControlButton>}
      note={items === null ? "Loading…" : items.length === 0 ? "No tasks on this job yet." : open ? `${open} open` : "All done"}>
      {adding && (
        <div className="mt-3.5 flex flex-wrap items-center gap-2.5">
          <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") add(); }}
            aria-label="Task" placeholder="What needs doing? e.g. Order the screen" className="glass-input min-w-[200px] flex-1" />
          <TeklySelect value={who} onChange={(e) => setWho(e.target.value)} aria-label="Assign to" className="glass-input">
            <option value="">Nobody yet</option>
            {emps.filter((e) => e.in_assignees !== false).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </TeklySelect>
          <div className="flex gap-2.5">
            <ControlButton variant="main" className="max-sm:h-11" onClick={add} disabled={busy || !title.trim()}>{busy ? "Adding…" : "Add"}</ControlButton>
            <ControlButton className="max-sm:h-11" onClick={() => { setAdding(false); setTitle(""); }}>Cancel</ControlButton>
          </div>
        </div>
      )}
      {items && items.length > 0 && (
          <ul className="mt-2.5 divide-y divide-hairline">
            {items.map((t) => (
              <li key={t.id} className="flex items-center gap-3 py-2.5">
                {readOnly
                  ? <M n={t.completed_at ? "check_circle" : "radio_button_unchecked"} c={`text-base ${t.completed_at ? "text-emerald-600" : "text-ink-tertiary"}`} />
                  : <input type="checkbox" checked={!!t.completed_at} onChange={() => toggle(t)} aria-label={`Done: ${t.title}`} className="h-4 w-4 accent-[rgb(var(--c-primary))]" />}
                <span className="flex-1 min-w-0 flex items-center gap-1.5">
                  <span className={`min-w-0 truncate text-sm ${t.completed_at ? "line-through text-ink-tertiary" : "text-ink-primary font-medium"}`}>{t.title}</span>
                  {isAuto(t) && <span title={AUTO_HINT}><Badge tone="neutral" size="sm">{AUTO_LABEL}</Badge></span>}
                  {!t.completed_at && normPriority(t.priority) > 0 && <Badge tone={normPriority(t.priority) === 2 ? "danger" : "warning"} size="sm">{PRIORITY_LABEL[normPriority(t.priority)]}</Badge>}
                </span>
                {t.due_at && tz && !t.completed_at && <span className={`text-label whitespace-nowrap ${t.overdue ? "font-semibold text-rose-600" : "text-ink-tertiary"}`}>{t.overdue ? "Overdue · " : "Due "}{fmtShop(t.due_at, tz)}</span>}
                {t.overdue && !t.completed_at && !(t.due_at && tz) && <span className="text-label font-semibold text-rose-600">Overdue</span>}
                <span className="flex items-center gap-1.5">
                  {t.assigned_to_id && <Avatar name={t.assignee_name || ""} personId={t.assigned_to_id} size={20} />}
                  {readOnly ? <span className="text-label text-ink-secondary max-w-[130px] truncate">{t.assigned_to_id ? (t.assignee_name || emps.find((e) => e.id === t.assigned_to_id)?.name || "Assigned") : "Unassigned"}</span> : (
                  <TeklySelect value={t.assigned_to_id || ""} onChange={(e) => assign(t, e.target.value)} aria-label={`Assignee for ${t.title}`}
                    className="bg-transparent text-label text-ink-secondary max-w-[130px] truncate">
                    <option value="">Unassigned</option>
                    {emps.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                  </TeklySelect>)}
                </span>
              </li>
            ))}
          </ul>
      )}
    </SheetLine>
  );
}
