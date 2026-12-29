import { startJob } from "../../lib/jobClock";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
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
import { useShopClock, fmtShop, toShopWall, fromShopWall } from "../../lib/shopTime";
import { RichTextView } from "../../components/RichText";
import { type Task, type ChecklistItem, type FeedItem, type TaskTemplate, type ProseMirrorDoc,
  type Recurrence, recurrenceLabel, STATUS_LABEL, normStatus, statusLabel, normPriority, isAuto, AUTO_LABEL, AUTO_HINT } from "./taskModel";

// TipTap is heavy, so the editor is split into its own chunk and only loaded when you actually
// open the description editor.
const RichTextEditor = lazy(() => import("../../components/RichText"));

// The task panel (a right-hand drawer), shared by My day and the List view. It loads the task by
// id, so `/tasks?task=<id>` can open it straight from a link or a bell notification.

export type Emp = { id: string; name: string; position?: string | null; active?: boolean };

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
  // The three Tasks-upgrade abilities are OPT-IN: a role without them never sees the control
  // (hidden, not greyed). effective_permissions sends every code as a bool, so `can` is strict here.
  const mayRepeat = can("can_edit_task_recurrence");
  const mayDeleteOthers = can("can_delete_others_comments");
  const mayMakeVisible = can("can_make_task_comment_customer_visible");
  const { tz: shopTz, failed: tzFailed, retry: retryTz } = useShopClock();
  const tz = shopTz || "UTC";
  const [sel, setSel] = useState<Task | null>(seed && seed.id === taskId ? seed : null);

  const [draft, setDraft] = useState({ title: seed?.title || "" });
  const [editingDesc, setEditingDesc] = useState(false);
  const [docDraft, setDocDraft] = useState<ProseMirrorDoc | null>(null);
  const [confirmDel, setConfirmDel] = useState(false);
  const [feed, setFeed] = useState<FeedItem[]>([]);
  const [comment, setComment] = useState("");
  const [commentVisible, setCommentVisible] = useState(false);   // the new comment's "Customer can see this" toggle
  const [checklist, setChecklist] = useState<ChecklistItem[]>([]);
  const [newItem, setNewItem] = useState("");
  const [templates, setTemplates] = useState<TaskTemplate[]>([]);
  const [showTemplates, setShowTemplates] = useState(false);
  const [recurOpen, setRecurOpen] = useState(false);
  const [editingFeed, setEditingFeed] = useState<string | null>(null);
  const [feedDraft, setFeedDraft] = useState("");
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  // Keyboard and screen-reader users land in the panel when it opens, and back where they were
  // when it closes.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    box.current?.focus();
    return () => { if (back && document.contains(back)) back.focus(); };
  }, []);

  function show(d: Task) { setSel(d); setDraft({ title: d.title || "" }); }
  function loadFeed(id: string) {
    api.get<{ items: FeedItem[] }>(`/tasks/${id}/feed`).then((r) => setFeed(r.items || [])).catch(() => setFeed([]));
  }
  function loadChecklist(id: string) {
    api.get<{ items: ChecklistItem[] }>(`/tasks/${id}/checklist`).then((r) => setChecklist(r.items || [])).catch(() => setChecklist([]));
  }
  function load(id = taskId, first = false) {
    api.get<Task>(`/tasks/${id}`).then(show).catch((e) => {
      if (!first) return;
      // Missing and not-allowed read the same, and nothing about the task is shown (a deep link
      // never shows list data before the server says yes).
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) onUnavailable();
      else { flash("Couldn't open the task. Check your connection and try again."); onClose(); }
    });
    loadFeed(id);
    loadChecklist(id);
  }
  useEffect(() => {
    setConfirmDel(false); setComment(""); setCommentVisible(false); setFeed([]); setChecklist([]);
    setEditingDesc(false); setDocDraft(null); setNewItem(""); setRecurOpen(false); setEditingFeed(null);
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
  function saveTitle() {
    if (!sel) return;
    const v = draft.title.trim();
    if (!v) { setDraft({ title: sel.title || "" }); flash("Title required"); return; }
    if (v === (sel.title || "")) return;
    patch(sel.id, { title: v }, "Title saved");
  }
  function saveDoc() {
    if (!sel) return;
    setEditingDesc(false);
    if (docDraft === null) return;
    if (JSON.stringify(docDraft) === JSON.stringify(sel.description_doc || null)) return;
    patch(sel.id, { description_doc: docDraft }, "Description saved");
  }
  async function restore(id: string) {
    try { await api.post(`/tasks/${id}/restore`, {}); flash("Task restored"); onChanged(); }
    catch { flash("This task can't be brought back"); }
  }
  async function deleteTask(t: Task, scope?: "this" | "this_and_following") {
    try {
      const q = scope ? `?recurrence_scope=${scope}` : "";
      const r = await api.del<any>(`/tasks/${t.id}${q}`);
      onClose(); onChanged();
      // The undo brings this task back; for a "this occurrence" delete the successor already exists.
      flash("Task deleted", softDelete(r) ? () => restore(t.id) : undefined);
    } catch { flash("Couldn't delete the task. Try again."); }
  }
  async function postComment(id: string) {
    const b = comment.trim(); if (!b) return;
    try {
      await api.post(`/tasks/${id}/comments`, { body: b, visibility: commentVisible ? "client" : "private" });
      setComment(""); setCommentVisible(false); loadFeed(id);
    } catch { flash("Couldn't post the comment. Try again."); }
  }
  async function saveFeedEdit(id: string) {
    const b = feedDraft.trim(); if (!sel) return;
    if (!b) { setEditingFeed(null); return; }
    try { await api.patch(`/tasks/${sel.id}/feed/${id}`, { body: b }); setEditingFeed(null); loadFeed(sel.id); flash("Comment updated"); }
    catch { flash("Couldn't save the comment. Try again."); }
  }
  async function deleteComment(id: string) {
    if (!sel) return;
    try { await api.del(`/tasks/${sel.id}/feed/${id}`); loadFeed(sel.id); flash("Comment removed"); }
    catch { flash("Couldn't remove the comment. Try again."); }
  }
  async function setCommentVisibility(f: FeedItem, toClient: boolean) {
    if (!sel) return;
    // Confirm the first time a note becomes customer-visible — it stops being internal.
    if (toClient && !window.confirm("Make this note visible to the customer? They'll see it on their page.")) return;
    try { await api.patch(`/tasks/${sel.id}/feed/${f.id}`, { visibility: toClient ? "client" : "private" }); loadFeed(sel.id); }
    catch { flash("Couldn't change who can see this. Try again."); }
  }
  // ── checklist ──────────────────────────────────────────────────────────────
  async function addItem(id: string) {
    const t = newItem.trim(); if (!t) return;
    try { await api.post(`/tasks/${id}/checklist`, { text: t }); setNewItem(""); loadChecklist(id); onChanged(); }
    catch { flash("Couldn't add the step. Try again."); }
  }
  async function toggleItem(it: ChecklistItem) {
    if (!sel) return;
    try { await api.patch(`/tasks/${sel.id}/checklist/${it.id}`, { done: !it.done }); loadChecklist(sel.id); onChanged(); }
    catch { flash("Couldn't update the step. Try again."); }
  }
  async function removeItem(it: ChecklistItem) {
    if (!sel) return;
    try { await api.del(`/tasks/${sel.id}/checklist/${it.id}`); loadChecklist(sel.id); onChanged(); }
    catch { flash("Couldn't remove the step. Try again."); }
  }
  // ── recurrence ─────────────────────────────────────────────────────────────
  async function saveRecurrence(rule: Recurrence | null, scope: "this" | "this_and_following") {
    if (!sel) return;
    try { await patch(sel.id, { recurrence: rule, recurrence_scope: scope }, rule ? "Repeat saved" : "Repeat turned off"); setRecurOpen(false); }
    catch { /* patch already flashes */ }
  }
  // ── templates ──────────────────────────────────────────────────────────────
  function openTemplates() {
    setShowTemplates(true);
    api.get<{ items: TaskTemplate[] }>("/task-templates").then((r) => setTemplates(r.items || [])).catch(() => setTemplates([]));
  }
  async function applyTemplate(tplId: string) {
    if (!sel) return;
    try { await api.post(`/tasks/${sel.id}/apply-template`, { template_id: tplId }); setShowTemplates(false); flash("Template applied"); onChanged(); load(sel.id); }
    catch { flash("Couldn't apply the template. Try again."); }
  }
  // ── location ───────────────────────────────────────────────────────────────
  useEffect(() => {
    api.get<{ items: { id: string; name: string }[] }>("/staff/locations").then((r) => setLocations(r.items || [])).catch(() => setLocations([]));
  }, []);
  async function startTimer(id: string) {
    try { const m = await startJob({ task_id: id }, sel?.title || "this task"); if (m) flash(m); }
    catch (e: any) { flash(e.message?.includes("turned off") ? "Work-order timer is off in Settings" : "Couldn't start the timer. Try again."); }
  }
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
              <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} onBlur={saveTitle}
                onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") { e.stopPropagation(); setDraft({ title: sel.title || "" }); } }}
                aria-label="Task title" className="w-full bg-transparent text-base font-semibold text-ink-primary rounded-md px-1 -mx-1 hover:bg-white focus:bg-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40" />
              <p className="text-xs text-ink-tertiary mt-0.5 flex items-center gap-1.5">{sel.completed_at ? `Completed ${atShop(sel.completed_at, tz)}` : `Due ${atShop(sel.due_at, tz)}`}{sel.recurrence && <span title={recurrenceLabel(sel.recurrence)}><Badge tone="info" size="sm" className="gap-0.5"><M n="repeat" c="text-xs" />Repeats</Badge></span>}{isAuto(sel) && <span title={AUTO_HINT}><Badge tone="neutral" size="sm" className="gap-0.5"><M n="bolt" c="text-xs" />{AUTO_LABEL}<span className="sr-only">: {AUTO_HINT}</span></Badge></span>}</p>
            </div>
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary flex-shrink-0"><M n="close" c="text-base" /></button>
          </header>
      )}
      footer={sel && shopTz ? (<>
            {confirmDel ? (
              sel.recurrence ? (<>
                {/* A repeating task: delete just this one (the series carries on) or end the series. */}
                <span className="text-xs font-semibold text-ink-primary">Delete repeating task?</span>
                <button autoFocus onClick={() => deleteTask(sel, "this")} className={buttonClass("dangerSolid", "md")}>This task</button>
                <button onClick={() => deleteTask(sel, "this_and_following")} className={buttonClass("danger", "md")}>This &amp; following</button>
                <button onClick={() => setConfirmDel(false)} className={buttonClass("secondary", "md")}>Cancel</button>
              </>) : (<>
                <span className="text-xs font-semibold text-ink-primary">Delete this task?</span>
                <button autoFocus onClick={() => deleteTask(sel)} className={buttonClass("dangerSolid", "md")}>Delete</button>
                <button onClick={() => setConfirmDel(false)} className={buttonClass("secondary", "md")}>Cancel</button>
              </>)
            ) : (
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
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="block font-semibold text-ink-tertiary">Description</label>
                <div className="flex items-center gap-2">
                  <button onClick={openTemplates} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="description" c="text-sm" />Use a template</button>
                  {!editingDesc && <button onClick={() => { setDocDraft(sel.description_doc || null); setEditingDesc(true); }} className="text-xs font-semibold text-primary hover:underline">Edit</button>}
                </div>
              </div>
              {editingDesc ? (
                <div>
                  <Suspense fallback={<div className="sk block h-24 w-full rounded-lg" />}>
                    <RichTextEditor value={sel.description_doc || null} onChange={setDocDraft} onBlur={saveDoc} placeholder="Add details…" />
                  </Suspense>
                  <div className="flex gap-2 mt-2">
                    <button onMouseDown={(e) => e.preventDefault()} onClick={saveDoc} className={buttonClass("primary", "sm")}>Save</button>
                    <button onMouseDown={(e) => e.preventDefault()} onClick={() => { setEditingDesc(false); setDocDraft(null); }} className={buttonClass("secondary", "sm")}>Cancel</button>
                  </div>
                </div>
              ) : (sel.description_doc ? (
                <button onClick={() => { setDocDraft(sel.description_doc || null); setEditingDesc(true); }} className="block w-full text-left rounded-lg hover:bg-slate-50 px-2 -mx-2 py-1">
                  <RichTextView doc={sel.description_doc} />
                </button>
              ) : sel.description ? (
                <button onClick={() => { setDocDraft(null); setEditingDesc(true); }} className="block w-full text-left text-ink-primary whitespace-pre-wrap rounded-lg hover:bg-slate-50 px-2 -mx-2 py-1 leading-relaxed">{sel.description}</button>
              ) : (
                <button onClick={() => { setDocDraft(null); setEditingDesc(true); }} className="text-ink-tertiary hover:text-ink-secondary">Add details…</button>
              ))}
            </div>
            {showTemplates && (
              <div className="rounded-lg border border-slate-200 p-2 bg-slate-50/60">
                <div className="flex items-center justify-between mb-1.5"><span className="font-semibold text-ink-secondary">Your templates</span><button aria-label="Close templates" onClick={() => setShowTemplates(false)} className="text-ink-tertiary hover:text-ink-secondary"><M n="close" c="text-sm" /></button></div>
                {templates.length === 0
                  ? <p className="text-ink-tertiary">No templates yet. Make one in Settings › Tasks.</p>
                  : <ul className="space-y-1">{templates.map((t) => (
                      <li key={t.id}><button onClick={() => applyTemplate(t.id)} className="w-full text-left px-2 py-1 rounded-md hover:bg-white text-ink-primary font-medium flex items-center gap-1.5"><M n="description" c="text-sm text-ink-tertiary" />{t.title}</button></li>
                    ))}</ul>}
                <p className="text-ink-tertiary mt-1.5 text-[11px]">Applying a template replaces the title and description.</p>
              </div>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div><label className="block font-semibold text-ink-tertiary mb-1">Due</label>
                <DateField mode="datetime" value={(toShopWall(sel.due_at, tz) || "").slice(0, 16)} onChange={(v) => patch(sel.id, { due_at: v ? fromShopWall(v, tz) : "" }, v ? "Due date saved" : "Due date cleared")} /></div>
              {/* A critical task (3) shows as Urgent and keeps its 3: only a real change is sent. */}
              <div><label htmlFor="task-prio" className="block font-semibold text-ink-tertiary mb-1">Priority</label>
                <TeklySelect id="task-prio" aria-label="Priority" value={normPriority(sel.priority)} onChange={(e) => { const v = Number(e.target.value); if (v !== normPriority(sel.priority)) patch(sel.id, { priority: v }, "Priority saved"); }} className={inp}>
                  <option value={0}>Normal</option><option value={1}>High</option><option value={2}>Urgent</option>
                </TeklySelect></div>
            </div>

            {/* Repeat — only a role granted can_edit_task_recurrence sees this control at all. */}
            {mayRepeat && (
              <div>
                <label className="block font-semibold text-ink-tertiary mb-1">Repeat</label>
                {recurOpen ? (
                  <RepeatEditor current={sel.recurrence || null} hasDue={!!sel.due_at}
                    onCancel={() => setRecurOpen(false)} onSave={saveRecurrence} />
                ) : (
                  <button onClick={() => setRecurOpen(true)} disabled={!sel.due_at && !sel.recurrence}
                    title={!sel.due_at && !sel.recurrence ? "Set a due date first — a repeat needs a day to repeat from." : undefined}
                    className="w-full flex items-center justify-between glass-input h-9 px-3 rounded-xl text-xs font-semibold text-ink-primary disabled:opacity-50">
                    <span className="flex items-center gap-1.5"><M n="repeat" c="text-sm text-ink-tertiary" />{recurrenceLabel(sel.recurrence)}</span>
                    <M n="edit" c="text-sm text-ink-tertiary" />
                  </button>
                )}
              </div>
            )}

            {/* Checklist */}
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="block font-semibold text-ink-tertiary">Checklist{checklist.length > 0 && <span className="ml-1 font-normal text-ink-tertiary">({checklist.filter((i) => i.done).length} of {checklist.length} done)</span>}</label>
                {sel.require_checklist_done != null && <span className="text-[11px] text-ink-tertiary">{sel.require_checklist_done ? "Finish before Done" : "Not required to finish"}</span>}
              </div>
              {checklist.length > 0 && (
                <ul className="rounded-lg border border-slate-200 divide-y divide-slate-100 mb-2">
                  {checklist.map((it) => (
                    <li key={it.id} className="flex items-center gap-2 px-2.5 py-1.5 group">
                      <input type="checkbox" checked={it.done} onChange={() => toggleItem(it)} aria-label={it.text} className="w-3.5 h-3.5 rounded text-primary border-slate-300" />
                      <span className={`flex-1 min-w-0 ${it.done ? "line-through text-ink-tertiary" : "text-ink-primary"}`}>{it.text}</span>
                      <button aria-label={`Remove ${it.text}`} onClick={() => removeItem(it)} className="text-ink-tertiary hover:text-rose-600 opacity-0 group-hover:opacity-100 focus:opacity-100"><M n="close" c="text-sm" /></button>
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex items-center gap-2">
                <input value={newItem} onChange={(e) => setNewItem(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addItem(sel.id)} className={inp} aria-label="New checklist step" placeholder="Add a step…" />
                <button onClick={() => addItem(sel.id)} className={buttonClass("secondary", "md")} disabled={!newItem.trim()}>Add</button>
              </div>
            </div>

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
            {/* Location — a located task is only visible to roles that include that location. */}
            {locations.length > 1 && (
              <div><label htmlFor="task-loc" className="block font-semibold text-ink-tertiary mb-1">Location</label>
                <TeklySelect id="task-loc" aria-label="Location" value={sel.location_id || ""}
                  onChange={(e) => { const v = e.target.value; if (v !== (sel.location_id || "")) patch(sel.id, { location_id: v }, v ? "Location saved" : "Location cleared"); }} className={inp}>
                  <option value="">Whole shop</option>
                  {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                </TeklySelect>
                <p className="text-[11px] text-ink-tertiary mt-1">Only people whose role includes this location will see the task.</p>
              </div>
            )}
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
                  <input value={comment} onChange={(e) => setComment(e.target.value)} onKeyDown={(e) => e.key === "Enter" && postComment(sel.id)} className={inp} aria-label="Comment" placeholder="Add a comment…" />
                  <button onClick={() => postComment(sel.id)} className={buttonClass("primary", "md")}>Post</button>
                </div>
                {/* Notes are internal by default; only a granted role can choose to let the customer see one. */}
                {mayMakeVisible && (
                  <label className="flex items-center gap-1.5 mt-1.5 text-ink-secondary cursor-pointer">
                    <input type="checkbox" checked={commentVisible} onChange={(e) => setCommentVisible(e.target.checked)} className="w-3.5 h-3.5 rounded text-primary border-slate-300" />
                    {commentVisible ? "Customer can see this" : "Internal note"}
                  </label>
                )}
              </div>
              <div className="space-y-2.5">
                {feed.length === 0 && <EmptyState size="inline" title="No activity yet." />}
                {feed.map((f) => {
                  const mine = f.author_id && me?.id === f.author_id;
                  const canEdit = f.kind === "comment" && !f.deleted && mine;
                  const canDelete = f.kind === "comment" && !f.deleted && (mine || mayDeleteOthers);
                  return (
                  <div key={f.id} className="flex gap-2.5 group">
                    <div className={`w-6 h-6 rounded-full flex-shrink-0 flex items-center justify-center text-white text-xs font-semibold ${f.kind === "comment" ? "bg-primary" : "bg-slate-400"}`}>{f.kind === "comment" ? (f.author_name || "?").slice(0, 1).toUpperCase() : <M n="bolt" c="text-xs" />}</div>
                    <div className="flex-1 min-w-0">
                      {editingFeed === f.id ? (
                        <div className="flex items-center gap-2">
                          <input autoFocus value={feedDraft} onChange={(e) => setFeedDraft(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") saveFeedEdit(f.id); if (e.key === "Escape") setEditingFeed(null); }} className={inp} aria-label="Edit comment" />
                          <button onClick={() => saveFeedEdit(f.id)} className={buttonClass("primary", "sm")}>Save</button>
                          <button onClick={() => setEditingFeed(null)} className={buttonClass("secondary", "sm")}>Cancel</button>
                        </div>
                      ) : f.deleted ? (
                        <div className="text-xs text-ink-tertiary italic flex items-center gap-1"><M n="block" c="text-xs" />Comment removed</div>
                      ) : (
                        <div className="text-xs text-ink-primary break-words">{f.body}</div>
                      )}
                      <div className="text-xs text-ink-tertiary flex items-center gap-1.5 flex-wrap mt-0.5">
                        <span>{f.author_name || "System"}{f.kind !== "comment" ? " · system" : ""} · {atShop(f.created_at, tz)}{f.edited && !f.deleted ? " · edited" : ""}</span>
                        {f.kind === "comment" && !f.deleted && f.customer_visible && <Badge tone="info" size="sm" className="gap-0.5"><M n="visibility" c="text-xs" />Customer can see this</Badge>}
                        {editingFeed !== f.id && (canEdit || canDelete || (f.kind === "comment" && !f.deleted && mayMakeVisible)) && (
                          <span className="flex items-center gap-1.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100">
                            {canEdit && <button onClick={() => { setEditingFeed(f.id); setFeedDraft(f.body || ""); }} className="text-primary hover:underline font-semibold">Edit</button>}
                            {f.kind === "comment" && !f.deleted && mayMakeVisible && <button onClick={() => setCommentVisibility(f, !f.customer_visible)} className="text-primary hover:underline font-semibold">{f.customer_visible ? "Make internal" : "Let customer see"}</button>}
                            {canDelete && <button onClick={() => deleteComment(f.id)} className="text-rose-600 hover:underline font-semibold">Remove</button>}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                );})}
              </div>
            </div>
          </div>
        )}
        </div>
    </Drawer>
  );
}

// The small "how often does this repeat" editor. Frequency + interval, and (when changing an
// existing series) whether the change is for this occurrence only or this and the ones after it.
function RepeatEditor({ current, hasDue, onCancel, onSave }: {
  current: Recurrence | null;
  hasDue: boolean;
  onCancel: () => void;
  onSave: (rule: Recurrence | null, scope: "this" | "this_and_following") => void;
}) {
  const [on, setOn] = useState(!!current);
  const [freq, setFreq] = useState<Recurrence["freq"]>(current?.freq || "weekly");
  const [interval, setInterval] = useState(current?.interval || 1);
  const sel = "glass-input h-9 px-3 text-xs font-semibold text-ink-primary rounded-xl";
  const unit = freq === "daily" ? "day" : freq === "monthly" ? "month" : "week";
  return (
    <div className="rounded-xl border border-slate-200 p-3 space-y-2.5 bg-slate-50/60">
      <label className="flex items-center gap-2 font-semibold text-ink-primary cursor-pointer">
        <input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} className="w-3.5 h-3.5 rounded text-primary border-slate-300" />
        Repeat this task
      </label>
      {on && (
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-ink-secondary">Every</span>
          <input type="number" min={1} max={366} value={interval} aria-label="Interval"
            onChange={(e) => setInterval(Math.max(1, Math.min(366, Number(e.target.value) || 1)))}
            className="glass-input h-9 w-16 px-2 text-xs font-semibold text-ink-primary rounded-xl" />
          <TeklySelect aria-label="Frequency" value={freq} onChange={(e) => setFreq(e.target.value as Recurrence["freq"])} className={sel}>
            <option value="daily">{interval === 1 ? "day" : "days"}</option>
            <option value="weekly">{interval === 1 ? "week" : "weeks"}</option>
            <option value="monthly">{interval === 1 ? "month" : "months"}</option>
          </TeklySelect>
        </div>
      )}
      {on && !hasDue && <p className="text-[11px] text-amber-700">Set a due date first — the next one lands a {unit} after it.</p>}
      <div className="flex items-center gap-2 pt-1">
        {current ? (<>
          {/* changing an existing series */}
          <button disabled={on && !hasDue} onClick={() => onSave(on ? { freq, interval } : null, "this_and_following")} className={buttonClass("primary", "sm")}>Save for this &amp; following</button>
          <button onClick={onCancel} className={buttonClass("secondary", "sm")}>Cancel</button>
        </>) : (<>
          <button disabled={on && !hasDue} onClick={() => onSave(on ? { freq, interval } : null, "this_and_following")} className={buttonClass("primary", "sm")}>Save</button>
          <button onClick={onCancel} className={buttonClass("secondary", "sm")}>Cancel</button>
        </>)}
      </div>
    </div>
  );
}
