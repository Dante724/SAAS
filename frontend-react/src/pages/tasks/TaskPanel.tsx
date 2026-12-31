import { startJob } from "../../lib/jobClock";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import EmptyState, { ErrorState } from "../../components/EmptyState";
import DateField from "../../components/DateField";
import JobPicker from "../../components/JobPicker";
import { api, ApiError } from "../../api/client";
import { useMe, hasFeature } from "../../context/Me";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { Badge } from "../../components/Card";
import { plainToHtml } from "./plainToHtml";
import { useShopClock, fmtShop, toShopWall, fromShopWall } from "../../lib/shopTime";
import { type Task, type RecurrenceRule, STATUS_LABEL, normStatus, statusLabel, normPriority, isAuto, AUTO_LABEL, AUTO_HINT, recurrenceLabel } from "./taskModel";

const TaskRichEditor = lazy(() => import("./TaskRichEditor"));
/** The description for the editor: a task written without formatting shows its plain words. */
const descHtml = (t?: Task | null) => t?.description_html || plainToHtml(t?.description || "");

// The task panel (a right-hand drawer), shared by My day and the List view. It loads the task by
// id, so `/tasks?task=<id>` can open it straight from a link or a bell notification.

export type Emp = { id: string; name: string; position?: string | null; active?: boolean };
type Feed = { id: string; body?: string; kind?: string; author_id?: string; author_name?: string; created_at?: string; edited_at?: string; is_private?: boolean; visibility?: string };

// Due dates are shop wall-clock times; feed/completion stamps are instants.
// Due and completion times are UTC instants from the server; the panel shows and edits them on
// the shop's clock (a picked time is sent with the shop's offset).
const atShop = (iso: string | null | undefined, tz: string) => fmtShop(iso, tz) || "—";

export default function TaskPanel({ taskId, seed, emps, onClose, onUnavailable, onOpen, onChanged, flash, softDelete }: {
  taskId: string;
  seed?: Task | null;                       // the row that was clicked, shown while the full task loads
  emps: Emp[];
  onClose: () => void;
  onUnavailable: () => void;                // the task is missing or not the viewer's to see

  onOpen: (t: Task) => void;                // open another task (a subtask)
  onChanged: () => void;                    // reload the list behind the panel
  flash: (msg: string, undo?: () => void) => void;
  softDelete: (reply: any) => boolean;      // whether this API can bring a deleted task back
}) {
  const { me, can } = useMe();
  const clockOk = hasFeature(me, "time_clock");   // task timer: Shop plan
  const { tz: shopTz, failed: tzFailed, retry: retryTz } = useShopClock();
  const tz = shopTz || "UTC";
  const [sel, setSel] = useState<Task | null>(seed && seed.id === taskId ? seed : null);

  const [draft, setDraft] = useState({ title: seed?.title || "", description: seed?.description || "", description_html: seed ? descHtml(seed) : "" });
  const [confirmDel, setConfirmDel] = useState(false);
  const [feed, setFeed] = useState<Feed[]>([]);
  const [comment, setComment] = useState("");
  // Keyboard and screen-reader users land in the panel when it opens, and back where they were
  // when it closes.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    box.current?.focus();
    return () => { if (back && document.contains(back)) back.focus(); };
  }, []);

  function show(d: Task) { setSel(d); setDraft({ title: d.title || "", description: d.description || "", description_html: descHtml(d) }); }
  function load(id = taskId, first = false) {
    api.get<Task>(`/tasks/${id}`).then(show).catch((e) => {
      if (!first) return;
      // Missing and not-allowed read the same, and nothing about the task is shown (a deep link
      // never shows list data before the server says yes).
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) onUnavailable();
      else { flash("Couldn't open the task. Check your connection and try again."); onClose(); }
    });
    api.get<{ items: Feed[] }>(`/tasks/${id}/feed`).then((r) => setFeed(r.items || [])).catch(() => setFeed([]));
  }
  useEffect(() => {
    setConfirmDel(false); setComment(""); setFeed([]);
    if (seed && seed.id === taskId) show(seed); else setSel(null);
    load(taskId, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId]);
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      // Keep Tab inside the panel while it is open (it is a modal dialog). Escape is the Drawer's.
      const panel = box.current?.closest<HTMLElement>('[aria-modal="true"]');
      if (e.key !== "Tab" || !panel) return;
      const f = [...panel.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')].filter((el) => !el.closest("[hidden]"));
      if (!f.length) return;
      const firstEl = f[0], lastEl = f[f.length - 1];
      if (e.shiftKey && (document.activeElement === firstEl || document.activeElement === box.current)) { e.preventDefault(); lastEl.focus(); }
      else if (!e.shiftKey && document.activeElement === lastEl) { e.preventDefault(); firstEl.focus(); }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, []);

  async function patch(id: string, body: any, note?: string) {
    try { await api.patch(`/tasks/${id}`, body); if (note) flash(note); onChanged(); load(id); }
    catch { flash("Couldn't save the change. Try again."); }
  }
  function saveText(field: "title" | "description") {
    if (!sel) return;
    const v = field === "title" ? draft.title.trim() : draft.description;
    if (field === "title" && !v) { setDraft((d) => ({ ...d, title: sel.title || "" })); flash("Title required"); return; }
    if (v === ((sel[field] as string | null | undefined) || "")) return;
    patch(sel.id, { [field]: v }, field === "title" ? "Title saved" : "Description saved");
  }
  const saveRichDesc = useCallback((html: string, plain: string) => {
    if (!sel) return;
    patch(sel.id, { description_html: html, description: plain }, "Description saved");
  }, [sel?.id]);
  async function restore(id: string) {
    try { await api.post(`/tasks/${id}/restore`, {}); flash("Task restored"); onChanged(); }
    catch { flash("This task can't be brought back"); }
  }
  async function deleteTask(t: Task) {
    try {
      const r = await api.del<any>(`/tasks/${t.id}`);
      onClose(); onChanged();
      flash("Task deleted", softDelete(r) ? () => restore(t.id) : undefined);
    } catch { flash("Couldn't delete the task. Try again."); }
  }
  const [commentPrivate, setCommentPrivate] = useState(false);
  const loadFeed = (id: string) => { api.get<{ items: Feed[] }>(`/tasks/${id}/feed`).then((r) => setFeed(r.items || [])).catch(() => setFeed([])); };
  async function postComment(id: string) {
    const b = comment.trim(); if (!b) return;
    try { await api.post(`/tasks/${id}/comments`, { body: b, is_private: commentPrivate }); setComment(""); setCommentPrivate(false); loadFeed(id); }
    catch { flash("Couldn't post the comment. Try again."); }
  }
  const [editingComment, setEditingComment] = useState<string | null>(null);
  const [editBody, setEditBody] = useState("");
  async function saveCommentEdit(taskId: string, commentId: string) {
    const b = editBody.trim(); if (!b) return;
    try { await api.patch(`/tasks/${taskId}/comments/${commentId}`, { body: b }); setEditingComment(null); loadFeed(taskId); }
    catch { flash("Couldn't edit the comment. Try again."); }
  }
  async function deleteComment(taskId: string, commentId: string) {
    try { await api.del(`/tasks/${taskId}/comments/${commentId}`); loadFeed(taskId); flash("Comment deleted"); }
    catch { flash("Couldn't delete the comment. Try again."); }
  }
  async function toggleCommentVisibility(taskId: string, commentId: string, isPrivate: boolean) {
    try { await api.patch(`/tasks/${taskId}/comments/${commentId}/visibility`, { visibility: isPrivate ? "private" : "client" }); loadFeed(taskId); }
    catch { flash("Couldn't change visibility. Try again."); }
  }
  async function startTimer(id: string) {
    try { const m = await startJob({ task_id: id }, sel?.title || "this task"); if (m) flash(m); }
    catch (e: any) { flash(e.message?.includes("turned off") ? "Work-order timer is off in Settings" : "Couldn't start the timer. Try again."); }
  }
  // The server's rule (tasks_core.check_may_change): its maker, its people, or someone who assigns work.
  const mayChange = can("can_assign_staff") || (!!me && (sel?.created_by_id === me.id || sel?.assigned_to_id === me.id || !!sel?.assignee_ids?.includes(me.id || "")));
  const selIds = (sel?.assignee_ids && sel.assignee_ids.length ? sel.assignee_ids : (sel?.assigned_to_id ? [sel.assigned_to_id] : []));
  function toggleAssignee(id: string) {
    if (!sel) return;
    const next = selIds.includes(id) ? selIds.filter((x) => x !== id) : [...selIds, id];
    patch(sel.id, { assignee_ids: next }, "Assignees updated");
  }
  const inp = "glass-input h-9 w-full px-3 text-xs font-semibold text-ink-primary rounded-xl";
  const nameOf = (id: string) => emps.find((x) => x.id === id)?.name || sel?.assignee_names?.[selIds.indexOf(id)] || "?";

  return (
    <Drawer label={`Task: ${sel?.title || ""}`} onClose={() => { if (!confirmDel) onClose(); }} size="sm" z={50} flush
      header={!sel || !shopTz ? (
          <header className="px-6 py-4 border-b border-slate-100 flex items-start justify-between gap-2 bg-slate-50/70">
            <span className="sk block h-5 w-48 rounded mt-1" aria-hidden="true" />
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary flex-shrink-0"><M n="close" c="text-base" /></button>
          </header>
      ) : (
          <header className="px-6 py-4 border-b border-slate-100 flex items-start justify-between gap-2 bg-slate-50/70">
            <div className="flex-1 min-w-0">
              <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} onBlur={() => saveText("title")}
                onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") { e.stopPropagation(); setDraft({ ...draft, title: sel.title || "" }); } }}
                aria-label="Task title" className="w-full bg-transparent text-base font-semibold text-ink-primary rounded-md px-1 -mx-1 hover:bg-white focus:bg-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40" />
              <p className="text-xs text-ink-tertiary mt-0.5 flex items-center gap-1.5">{sel.completed_at ? `Completed ${atShop(sel.completed_at, tz)}` : `Due ${atShop(sel.due_at, tz)}`}{isAuto(sel) && <span title={AUTO_HINT}><Badge tone="neutral" size="sm" className="gap-0.5"><M n="bolt" c="text-xs" />{AUTO_LABEL}<span className="sr-only">: {AUTO_HINT}</span></Badge></span>}</p>
            </div>
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary flex-shrink-0"><M n="close" c="text-base" /></button>
          </header>
      )}
      footer={sel && shopTz ? (<>
            {confirmDel ? (<>
              <span className="text-xs font-semibold text-ink-primary">Delete this task?</span>
              <button autoFocus onClick={() => deleteTask(sel)} className={buttonClass("dangerSolid", "md")}>Delete</button>
              <button onClick={() => setConfirmDel(false)} className={buttonClass("secondary", "md")}>Cancel</button>
            </>) : (
              <button onClick={() => setConfirmDel(true)} className={buttonClass("danger", "md")}><M n="delete" c="text-sm" />Delete task</button>
            )}
      </>) : undefined}>
        <div ref={box} tabIndex={-1} className="outline-none">
        {!sel || !shopTz ? (<>
          {tzFailed
            ? <ErrorState title="Couldn't reach your shop's clock" body="Due times can't be shown or changed until it loads." onRetry={retryTz} />
            : <div className="p-6 space-y-3" role="status"><span className="sr-only">Loading…</span><span className="sk block h-8 w-64 rounded" /><span className="sk block h-20 w-full rounded" /><span className="sk block h-8 w-full rounded" /></div>}
        </>) : (
          <div className="p-6 space-y-4 text-xs">
            {/* status buttons */}
            <div className="flex items-center gap-1.5">
              {(["todo", "in_progress", "done"] as const).map((s) => (
                <button key={s} onClick={() => patch(sel.id, { status: s }, `Marked ${STATUS_LABEL[s]}`)} aria-pressed={(sel.completed_at ? "done" : normStatus(sel.status)) === s} className={`hit44 px-3 min-h-8 py-1 rounded-xl text-xs font-semibold ${(sel.completed_at ? "done" : normStatus(sel.status)) === s ? "bg-primary text-white shadow-clay-sm" : "bg-slate-100 text-ink-secondary hover:bg-slate-200"}`}>{STATUS_LABEL[s]}</button>
              ))}
              {clockOk && <button onClick={() => startTimer(sel.id)} className="hit44 ml-auto px-3 min-h-8 py-1 rounded-xl bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-semibold flex items-center gap-1 hover:bg-emerald-100"><M n="play_arrow" c="text-sm" />Start timer</button>}
            </div>
            {(mayChange || sel.description) && <div><div className="font-semibold text-ink-tertiary mb-1">Description</div>
              {!mayChange ? <p className="whitespace-pre-wrap text-sm text-ink-primary">{sel.description}</p> : <Suspense fallback={<div className="glass-input w-full py-2 px-3 text-xs rounded-lg h-20 animate-pulse" />}>
                <TaskRichEditor key={sel.id} html={draft.description_html} onSave={saveRichDesc} />
              </Suspense>}</div>}
            <div className="grid grid-cols-2 gap-3">
              <div><label className="block font-semibold text-ink-tertiary mb-1">Due</label>
                <DateField mode="datetime" value={(toShopWall(sel.due_at, tz) || "").slice(0, 16)} onChange={(v) => patch(sel.id, { due_at: v ? fromShopWall(v, tz) : "" }, v ? "Due date saved" : "Due date cleared")} /></div>
              {/* A critical task (3) shows as Urgent and keeps its 3: only a real change is sent. */}
              <div><label htmlFor="task-prio" className="block font-semibold text-ink-tertiary mb-1">Priority</label>
                <TeklySelect id="task-prio" aria-label="Priority" value={normPriority(sel.priority)} onChange={(e) => { const v = Number(e.target.value); if (v !== normPriority(sel.priority)) patch(sel.id, { priority: v }, "Priority saved"); }} className={inp}>
                  <option value={0}>Normal</option><option value={1}>High</option><option value={2}>Urgent</option>
                </TeklySelect></div>
            </div>
            {/* Recurrence */}
            {!mayChange ? (sel.recurrence_rule && <span className="flex items-center gap-1.5 text-xs text-ink-secondary"><M n="repeat" c="text-sm" />{recurrenceLabel(sel.recurrence_rule)}</span>) :
            <RecurrenceRow rule={sel.recurrence_rule} onChange={(r) => patch(sel.id, { recurrence_rule: r || "" }, r ? "Recurrence set" : "Recurrence removed")} />}
            <div>
              <label className="block font-semibold text-ink-tertiary mb-1">Assigned to</label>
              <div className="flex flex-wrap gap-1.5 mb-2">
                {selIds.length === 0 && <span className="text-ink-tertiary">Unassigned</span>}
                {selIds.map((id) => <span key={id} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-blue-50 text-primary border border-blue-200 text-xs font-semibold">{nameOf(id)}<button aria-label={`Remove ${nameOf(id)}`} onClick={() => toggleAssignee(id)} className="rounded-full hover:text-rose-600"><M n="close" c="text-xs" /></button></span>)}
              </div>
              <div className="max-h-32 overflow-y-auto rounded-lg border border-slate-200 divide-y divide-slate-100">
                {emps.map((e) => (
                  <label key={e.id} className="flex items-center gap-2 px-2.5 py-1.5 cursor-pointer hover:bg-slate-50 text-xs">
                    <input type="checkbox" checked={selIds.includes(e.id)} onChange={() => toggleAssignee(e.id)} className="w-3.5 h-3.5 rounded text-primary border-slate-300" />
                    <span className="text-ink-primary font-medium">{e.name}</span>
                  </label>
                ))}
              </div>
            </div>
            <div><label className="block font-semibold text-ink-tertiary mb-1">Linked work order</label>
              <JobPicker value={sel.order_id ? { id: sel.order_id, order_number: sel.order_number } : null}
                onChange={(j) => patch(sel.id, { order_id: j ? j.id : "" }, j ? "Work order linked" : "Work order unlinked")} />
            </div>
            {sel.client_name && <div className="text-xs text-ink-tertiary"><b className="text-ink-secondary">Customer:</b> {sel.client_name}</div>}

            {/* subtasks */}
            {sel.subtasks && sel.subtasks.length > 0 && (
              <div>
                <div className="font-semibold text-ink-tertiary mb-1">Subtasks <span className="font-normal">({sel.subtasks.filter((s) => s.completed_at).length}/{sel.subtasks.length} done)</span></div>
                <ul className="rounded-lg border border-slate-200 divide-y divide-slate-100">
                  {sel.subtasks.map((s) => (
                    <li key={s.id}><button onClick={() => onOpen(s)} className="w-full flex items-center gap-2 px-2.5 py-1.5 text-left hover:bg-slate-50">
                      <M n={s.completed_at ? "check_circle" : "radio_button_unchecked"} c={`text-sm ${s.completed_at ? "text-emerald-600" : "text-ink-tertiary"}`} />
                      <span className={`flex-1 min-w-0 truncate ${s.completed_at ? "line-through text-ink-tertiary" : "text-ink-primary font-medium"}`}>{s.title}</span>
                      <Badge tone={s.completed_at ? "success" : normStatus(s.status) === "in_progress" ? "warning" : "neutral"} size="sm">{statusLabel(s)}</Badge>
                    </button></li>
                  ))}
                </ul>
              </div>
            )}

            {/* activity + comments */}
            <div className="pt-2 border-t border-slate-100">
              <div className="text-xs font-semibold text-ink-tertiary mb-2">Activity &amp; comments</div>
              <div className="mb-3">
                <div className="flex items-center gap-2">
                  <input value={comment} onChange={(e) => setComment(e.target.value)} onKeyDown={(e) => e.key === "Enter" && postComment(sel.id)} className={inp} aria-label="Comment" placeholder="Add a comment..." />
                  <button onClick={() => postComment(sel.id)} className={buttonClass("primary", "md")}>Post</button>
                </div>
                <label className="flex items-center gap-1.5 mt-1.5 cursor-pointer">
                  <input type="checkbox" checked={commentPrivate} onChange={() => setCommentPrivate(!commentPrivate)} className="w-3 h-3 rounded text-primary border-slate-300" />
                  <span className="inline-flex items-center gap-1 text-xs text-ink-tertiary"><M n="visibility_off" c="text-xs" /> Internal only</span>
                </label>
              </div>
              <div className="space-y-2.5">
                {feed.length === 0 && <EmptyState size="inline" title="No activity yet." />}
                {feed.map((f) => (
                  <div key={f.id} className={`flex gap-2.5 group ${f.is_private ? "bg-amber-50/50 rounded-lg px-1.5 py-1 -mx-1.5" : ""}`}>
                    <div className={`w-6 h-6 rounded-full flex-shrink-0 flex items-center justify-center text-white text-xs font-semibold ${f.kind === "comment" ? "bg-primary" : "bg-slate-400"}`}>{f.kind === "comment" ? (f.author_name || "?").slice(0, 1).toUpperCase() : <M n="bolt" c="text-xs" />}</div>
                    <div className="flex-1 min-w-0">
                      {editingComment === f.id ? (
                        <div className="flex items-center gap-1.5">
                          <input value={editBody} onChange={(e) => setEditBody(e.target.value)} onKeyDown={(e) => e.key === "Enter" && saveCommentEdit(sel.id, f.id)} className={inp} aria-label="Edit comment" autoFocus />
                          <button aria-label="Save comment" onClick={() => saveCommentEdit(sel.id, f.id)} className="text-primary hover:text-primary/80"><M n="check" c="text-sm" /></button>
                          <button aria-label="Cancel" onClick={() => setEditingComment(null)} className="text-ink-tertiary hover:text-ink-secondary"><M n="close" c="text-sm" /></button>
                        </div>
                      ) : (
                        <div className="text-xs text-ink-primary">{f.body}</div>
                      )}
                      <div className="text-xs text-ink-tertiary flex items-center gap-1 flex-wrap">
                        {f.author_name || "System"}{f.kind !== "comment" ? " · system" : ""} · {atShop(f.created_at, tz)}
                        {f.edited_at && <span className="italic">(edited)</span>}
                        {f.is_private && <span className="inline-flex items-center gap-1 text-amber-600 font-medium"><M n="visibility_off" c="text-xs" /> Internal</span>}
                        {f.kind === "comment" && f.author_id === me?.id && editingComment !== f.id && (
                          <span className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 max-lg:opacity-100 flex items-center gap-0.5 ml-1">
                            <button onClick={() => { setEditingComment(f.id); setEditBody(f.body || ""); }} title="Edit" aria-label="Edit comment" className="text-ink-tertiary hover:text-primary"><M n="edit" c="text-xs" /></button>
                            <button onClick={() => deleteComment(sel.id, f.id)} title="Delete" aria-label="Delete comment" className="text-ink-tertiary hover:text-rose-600"><M n="delete" c="text-xs" /></button>
                            <button onClick={() => toggleCommentVisibility(sel.id, f.id, !f.is_private)} title={f.is_private ? "Make visible" : "Make internal"} aria-label={f.is_private ? "Make visible" : "Make internal"} className="text-ink-tertiary hover:text-amber-600"><M n={f.is_private ? "visibility" : "visibility_off"} c="text-xs" /></button>
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
        </div>
    </Drawer>
  );
}

const FREQ_OPTIONS: { value: RecurrenceRule["frequency"]; label: string }[] = [
  { value: "daily", label: "Daily" }, { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" }, { value: "yearly", label: "Yearly" },
];

const UNIT = { daily: "day", weekly: "week", monthly: "month", yearly: "year" } as const;
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

function RecurrenceRow({ rule, onChange }: { rule?: string | null; onChange: (r: string | null) => void }) {
  const [open, setOpen] = useState(false);
  const parsed: RecurrenceRule | null = (() => {
    if (!rule) return null;
    try { return typeof rule === "string" ? JSON.parse(rule) : rule; } catch { return null; }
  })();
  const label = recurrenceLabel(rule);

  if (!open && !parsed) {
    return (
      <button type="button" onClick={() => setOpen(true)}
        className="flex items-center gap-1.5 text-xs text-ink-tertiary hover:text-primary transition-colors py-0.5">
        <M n="repeat" c="text-sm" />Set recurrence
      </button>
    );
  }

  if (!open && parsed) {
    return (
      <div className="flex items-center gap-2 py-0.5">
        <span className="flex items-center gap-1.5 text-xs text-primary font-medium"><M n="repeat" c="text-sm" />{label}</span>
        <button type="button" aria-label="Change how it repeats" onClick={() => setOpen(true)} className="text-xs text-ink-tertiary hover:text-primary"><M n="edit" c="text-xs" /></button>
        <button type="button" aria-label="Stop repeating" onClick={() => onChange(null)} className="text-xs text-ink-tertiary hover:text-rose-600"><M n="close" c="text-xs" /></button>
      </div>
    );
  }

  const r: RecurrenceRule = parsed || { frequency: "weekly", interval: 1 };
  const save = (next: RecurrenceRule) => onChange(JSON.stringify(next));

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/50 p-3 space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-ink-secondary flex items-center gap-1"><M n="repeat" c="text-sm" />Recurrence</span>
        <button type="button" aria-label="Close" onClick={() => setOpen(false)} className="text-ink-tertiary hover:text-ink-primary"><M n="close" c="text-sm" /></button>
      </div>
      <div className="flex items-center gap-2">
        <span className="text-xs text-ink-secondary">Every</span>
        <input type="number" aria-label="Repeat every" min={1} max={99} value={r.interval} onChange={(e) => save({ ...r, interval: Math.min(99, Math.max(1, Number(e.target.value) || 1)) })}
          className="glass-input w-14 text-center text-xs py-1 px-1.5 rounded-md" />
        <TeklySelect aria-label="How often" value={r.frequency} onChange={(e) => save({ ...r, frequency: e.target.value as RecurrenceRule["frequency"], weekdays: e.target.value !== "weekly" ? undefined : r.weekdays })}
          className="glass-input text-xs py-1 px-2 rounded-md w-24">
          {FREQ_OPTIONS.map((o) => <option key={o.value} value={o.value}>{UNIT[o.value]}{r.interval > 1 ? "s" : ""}</option>)}
        </TeklySelect>
      </div>
      {r.frequency === "weekly" && (
        <div className="flex gap-1">
          {["S", "M", "T", "W", "T", "F", "S"].map((d, i) => {
            const on = (r.weekdays || []).includes(i);
            return (
              <button key={i} type="button" aria-pressed={on} aria-label={DAYS[i]} onClick={() => { const next = on ? (r.weekdays || []).filter((x) => x !== i) : [...(r.weekdays || []), i].sort(); save({ ...r, weekdays: next.length ? next : undefined }); }}
                className={`w-7 h-7 rounded-full text-xs font-semibold transition-colors ${on ? "bg-primary text-white" : "bg-white border border-slate-200 text-ink-secondary hover:border-primary/40"}`}>{d}</button>
            );
          })}
        </div>
      )}
      <div className="flex gap-2 pt-0.5">
        <button type="button" onClick={() => { save(r); setOpen(false); }} className={buttonClass("primary", "sm")}>Save</button>
        {parsed && <button type="button" onClick={() => { onChange(null); setOpen(false); }} className={buttonClass("danger", "sm")}>Remove</button>}
      </div>
    </div>
  );
}
