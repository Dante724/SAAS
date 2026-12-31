// The Checklists tab of an open job: put a template on the job, answer its checks one per row, and see
// who answered what and when. Also the checklists' line on Details and the numbers under the tab's name.
import { useEffect, useRef, useState, type ReactNode } from "react";
import AuthedImage from "../../components/AuthedImage";
import CatalogPicker from "../../components/CatalogPicker";
import ControlButton, { controlClass } from "../../components/ControlButton";
import DateField from "../../components/DateField";
import { M } from "../../components/Shell";
import TeklySelect from "../../components/TeklySelect";
import { api, ApiError, openAuthedDoc } from "../../api/client";
import { useMe } from "../../context/Me";
import { useMedia } from "../../hooks/useMedia";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { newDraft, useDraft, type Draft } from "../../lib/draft";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { fmtAt, fmtWall, useShopTz } from "../../lib/shopTime";
import { sectionLock } from "../settings/settingsRegistry";
import { SheetLine } from "./jobSheet";

type Check = {
  id: string; label: string; field_kind: string; options?: string[]; required?: boolean;
  value?: any; file_ids?: string[]; /** What each file is ("image/png"), by id. */ file_types?: Record<string, string>; done: boolean; done_at?: string | null; done_by_name?: string | null;
};
type Checklist = { id: string; title?: string | null; items: Check[] };
type SimpleCheck = Pick<Check, "id" | "label" | "required" | "done" | "done_at" | "done_by_name">;
type Template = { id: string; name: string };
/** was: the answer this screen was showing, so one given meanwhile by someone else isn't overwritten. */
type Body = { value: unknown; was: unknown } | { add_file_ids: string[] } | { remove_file_ids: string[] };
/** changed: someone else answered first. The screen now shows theirs. */
type Saved = { state: "saved" | "refused" | "changed"; value?: unknown };
type Save = (body: Body) => Promise<Saved>;

/* ---- Typed answers that aren't saved yet ---- */
type TypedAnswer = { text: string; /** The answer when the typing began. */ was: unknown };
/** Kept by the job, so an answer the server refused is still in its box after a tab change. */
export type CheckDrafts = { typed: Draft<Record<string, TypedAnswer | undefined>>; /** Saves on their way, by check. */ sending: Map<string, Promise<boolean>> };
export const newCheckDrafts = (): CheckDrafts => ({ typed: newDraft<Record<string, TypedAnswer | undefined>>({}), sending: new Map() });
const words = (v: unknown) => String(v ?? "");
/** Someone else changed this answer since the screen read it. */
function answeredMeanwhile(e: unknown): boolean {
  if (!(e instanceof ApiError) || e.status !== 409) return false;
  try { return JSON.parse(e.body || "null")?.detail?.code === "answer_changed"; } catch { return false; }
}

const SIMPLE_LIST = "Checklist";
const TOUCH = "max-sm:h-11";
const TEXT_LINK = "hit44 relative rounded text-label font-medium";
const FILES = "image/*,video/*,application/pdf";
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/* ---- The numbers, for the tab's line and the Details row ---- */
type ListSummary = { done: number; total: number; name: string };
/** The job's checklists in numbers. null while they load. */
export function useChecklists(orderId: string, key: number): ListSummary[] | null {
  const [p, setP] = useState<ListSummary[] | null>(null);
  useEffect(() => { setP(null); }, [orderId]);
  useEffect(() => {
    let live = true;
    Promise.all([
      api.get<any>(`/orders/${orderId}/checklists`),
      api.get<any>(`/orders/${orderId}/checklist`).catch(() => null),   // the older simple list
    ]).then(([r, simple]) => {
      const cls = [...(r?.items || (Array.isArray(r) ? r : []))];
      if (simple?.items?.length) cls.push({ title: SIMPLE_LIST, items: simple.items });
      // The list endpoint sends a summary (items_done / items_total); older shapes carried done/total or the items.
      if (live) setP(cls.map((c: any) => ({ done: c.items_done ?? c.done ?? c.items?.filter((i: any) => i.done).length ?? 0, total: c.items_total ?? c.total ?? c.items?.length ?? 0, name: c.title || c.name || "Checklist" })));
    }).catch(() => { if (live) setP([]); });
    return () => { live = false; };
  }, [orderId, key]);
  return p;
}

export function ChecklistLine({ lists, onOpen, canAdd }: { lists: ListSummary[] | null; onOpen: () => void; canAdd: boolean }) {
  const link = (text: string) => <button type="button" onClick={onOpen} className="hit44 rounded text-sm font-medium text-primary hover:underline">{text}</button>;
  if (!lists?.length) return <SheetLine title="Checklists" action={lists && canAdd && link("Add one")} note={lists ? "No checklists on this job." : "Loading checklists…"} />;
  return (
    <SheetLine title="Checklists" action={link("View")}
      note={<span className="flex flex-wrap gap-x-4 gap-y-1">{lists.map((c, i) => <span key={i}>{c.name}, <span className={`tabular-nums ${c.total > 0 && c.done >= c.total ? "text-emerald-700" : ""}`}>{c.done} of {c.total} done</span></span>)}</span>} />
  );
}

/* ---- Answers ---- */
type Choice = readonly [value: string, label: string, chosen: string];
const RESULTS: readonly Choice[] = [
  ["pass", "Pass", "bg-emerald-50 text-emerald-700"], ["caution", "Caution", "bg-amber-50 text-amber-700"],
  ["fail", "Fail", "bg-rose-50 text-rose-700"], ["unknown", "Unknown", "bg-slate-100 text-ink-primary"]];
const YES_NO: readonly Choice[] = [["yes", "Yes", "bg-primary/10 text-primary"], ["no", "No", "bg-primary/10 text-primary"]];
const CHOICES: Record<string, readonly Choice[]> = { check_result: RESULTS, yes_no: YES_NO };
const RESULT_TONE: Record<string, string> = { pass: "text-emerald-700", fail: "text-rose-700", caution: "text-amber-700", unknown: "text-ink-secondary" };
const TYPED = ["text", "textarea", "number"];
// Templates save "dropdown" (pick one) and "multiselect" (pick several); older ones "select".
const PICK_ONE = ["dropdown", "select"];

/** An answer as plain words; empty when there is none. */
function answerText(i: Check): string {
  const v = i.value;
  if (v == null || v === "" || (Array.isArray(v) && !v.length)) return "";
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "object") return v.name || "";   // a picked part or service
  if (CHOICES[i.field_kind]) return CHOICES[i.field_kind].find(([k]) => k === String(v))?.[1] || String(v);
  if (i.field_kind === "date") return fmtWall(String(v)) || String(v);
  if (i.field_kind === "checkbox" || typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

/** Pass / Caution / Fail / Unknown, or Yes / No, as one control. */
function Segments({ item, choices, onPick }: { item: Check; choices: readonly Choice[]; onPick: (v: string) => void }) {
  return (
    <div role="group" aria-label={`${item.label} answer`}
      className="flex h-[34px] shrink-0 divide-x divide-hairline overflow-hidden rounded-md bg-white shadow-control max-sm:h-11 max-sm:w-full">
      {choices.map(([v, label, chosen]) => {
        const on = String(item.value) === v;
        return (
          <button key={v} type="button" aria-pressed={on} onClick={() => onPick(v)}
            className={`px-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary max-sm:flex-1 max-sm:px-1 ${on ? chosen : "text-ink-primary hover:bg-slate-50 active:bg-slate-100"}`}>{label}</button>
        );
      })}
    </div>
  );
}

/** A typed answer. It saves when you leave the box or press Enter; Escape puts back what was there. */
function Typed({ item, draft, onType, onSave, onLeave }: { item: Check; draft?: TypedAnswer; /** null: nothing is typed any more. */ onType: (text: string | null) => void; onSave: () => void; onLeave: () => void }) {
  const box = {
    value: draft?.text ?? words(item.value), "aria-label": item.label, placeholder: item.field_kind === "number" ? "Number" : "Type the answer",
    onChange: (e: { target: { value: string } }) => onType(e.target.value),
    onBlur: () => {
      if (draft && draft.text.trim() !== words(draft.was).trim()) return onSave();
      if (draft) onType(null);
      onLeave();
    },
    onKeyDown: (e: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      if (e.key === "Enter" && item.field_kind !== "textarea") { e.preventDefault(); e.currentTarget.blur(); }
      if (e.key === "Escape" && (item.done || draft)) { e.stopPropagation(); onType(null); onLeave(); }
    },
  };
  if (item.field_kind === "textarea") return <textarea rows={2} {...box} className="glass-input block w-full text-ink-primary" />;
  return <input type={item.field_kind === "number" ? "number" : "text"} step="any" {...box}
    className={`glass-input block w-full text-ink-primary ${item.field_kind === "number" ? "sm:w-[132px]" : "sm:w-[260px]"}`} />;
}

/** Pick several. Every press saves the whole pick. It shows what the job holds, or the latest press while that is on its way. */
function PickSeveral({ item, onSave }: { item: Check; onSave: (v: string[]) => Promise<unknown> }) {
  const [waiting, setWaiting] = useState<string[] | null>(null);
  const latest = useRef(0);
  const picked: string[] = waiting ?? (Array.isArray(item.value) ? item.value : []);
  const press = async (o: string) => {
    const next = picked.includes(o) ? picked.filter((x) => x !== o) : [...picked, o], mine = ++latest.current;
    setWaiting(next);
    await onSave(next);
    if (mine === latest.current) setWaiting(null);
  };
  return (
    <div role="group" aria-label={`${item.label} options`} className="flex flex-wrap gap-2">
      {(item.options || []).map((o) => {
        const on = picked.includes(o);
        return (
          <button key={o} type="button" aria-pressed={on} onClick={() => void press(o)}
            className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-3 py-1 text-left text-sm font-medium shadow-control transition-colors max-sm:min-h-[44px] ${on ? "bg-primary/10 text-primary" : "bg-white text-ink-primary hover:bg-slate-50"}`}>
            {on && <M n="check" c="text-base" />}{o}
          </button>
        );
      })}
    </div>
  );
}

/** Pick a part or service. Near the bottom of the job its list would open behind the footer: bring it into view. */
function PickPart({ item, deviceId, onPick }: { item: Check; deviceId?: string; onPick: (v: { kind: string; ref_id: string }) => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current) return;
    let shown = false;
    const seen = new MutationObserver(() => {
      const list = box.current?.querySelector("[role=listbox]");
      if (list && !shown) list.scrollIntoView?.({ block: "nearest" });
      shown = !!list;
    });
    seen.observe(box.current, { childList: true, subtree: true });
    return () => seen.disconnect();
  }, []);
  return (
    <div ref={box}>
      <CatalogPicker kits={false} deviceId={deviceId} label={item.label} placeholder="Search parts and services…" onPick={(p) => onPick({ kind: p.kind, ref_id: p.ref_id })} />
    </div>
  );
}

/* ---- One check ---- */
function CheckRow({ item, readOnly, deviceId, save, typed, onType, saveTyped }: {
  item: Check; readOnly: boolean; deviceId?: string; save: Save;
  typed: CheckDrafts["typed"]; onType: (text: string | null) => void; saveTyped: () => Promise<boolean>;
}) {
  const tz = useShopTz();   // the shop's clock, as in the Activity beside it
  const phone = useMedia("(max-width: 639px)");
  const [open, setOpen] = useState(false);       // an answered check being changed
  const [showFiles, setShowFiles] = useState(false);
  const [busy, setBusy] = useState<"" | "answer" | "files">("");
  const row = useRef<HTMLLIElement>(null);
  const refocus = useRef(false);
  const kind = item.field_kind, files = item.file_ids || [], text = answerText(item);
  const isFile = kind === "file", draft = useDraft(typed, (d) => d[item.id]);
  const isPhoto = (id: string) => (item.file_types?.[id] ?? "image/").startsWith("image/");
  const fileCount = plural(files.length, files.every(isPhoto) ? "photo" : "file");
  const editing = !readOnly && !isFile && (open || !item.done || !!draft);
  const changing = editing && item.done;
  const long = kind === "textarea" || kind === "multiselect" || (kind === "text" && text.length > 40);

  // The control just used may be gone after an answer: keep the keyboard's place in this row.
  const shape = `${editing}${changing}`, wasShape = useRef(shape);
  useEffect(() => {
    if (wasShape.current === shape) return;
    wasShape.current = shape;
    if (!refocus.current) return;
    refocus.current = false;
    if (document.activeElement && document.activeElement !== document.body) return;
    const at = row.current?.querySelector("[data-answer]");
    (at?.querySelector<HTMLElement>("[aria-pressed=true]") || at?.querySelector<HTMLElement>("input, textarea, select, button"))?.focus();
  }, [shape]);
  const toggle = (on: boolean) => { refocus.current = item.done; setOpen(on); };

  // Saves of one check go one after another, so a quick second one is neither dropped nor overtaken.
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const inTurn = (what: "answer" | "files", work: () => Promise<boolean>): Promise<boolean> => {
    const mine = queue.current.then(async () => { setBusy(what); try { return await work(); } finally { setBusy(""); } });
    queue.current = mine;
    return mine;
  };
  // Each press goes with the answer the screen was showing then, or with this row's own save if one
  // landed in between. Once someone else's answer has come first, presses still waiting are dropped.
  const own = useRef({ saves: 0, value: null as unknown, round: 0 });
  const put = (value: unknown, stay = false) => {
    const was = item.value ?? null, { saves, round } = own.current;
    return inTurn("answer", async () => {
      const mine = own.current;
      if (round !== mine.round) return false;
      refocus.current = !stay;
      const r = await save({ value, was: mine.saves > saves ? mine.value : was });
      if (r.state === "saved") { mine.saves++; mine.value = r.value ?? null; }
      if (r.state === "changed") mine.round++;
      if (r.state === "changed" || (r.state === "saved" && !stay)) setOpen(false);
      return r.state === "saved";
    });
  };
  const putTyped = () => inTurn("answer", async () => {
    refocus.current = true;
    const ok = await saveTyped();
    if (!typed.get()[item.id]) setOpen(false);
    return ok;
  });
  // The answer that is already chosen just closes the row; Clear takes it away.
  const answer = (v: unknown) => { if (item.done && v === item.value) toggle(false); else void put(v); };

  const detach = (id: string) => inTurn("files", async () => (await save({ remove_file_ids: [id] })).state === "saved");
  const attach = (list: File[]) => inTurn("files", async () => {
    try {
      const ids: string[] = [];
      for (const f of list) {
        const data = await fileForUpload(f);
        ids.push((await api.post<{ id: string }>("/media", { data, name: f.name, mime: dataUrlMime(data, f.type) })).id);
      }
      return (await save({ add_file_ids: ids })).state === "saved";
    } catch (e: any) { await alertDialog(e.message || "Upload failed (file may be too large)"); return false; }
  });
  const upload = (name: string, className: string, children: ReactNode) => (
    <label className={`relative cursor-pointer focus-within:ring-2 focus-within:ring-primary ${busy === "files" ? "opacity-60" : ""} ${className}`}>
      {children}
      <input type="file" multiple accept={FILES} aria-label={`${name}, ${item.label}`} className="sr-only"
        onChange={(e) => { const picked = Array.from(e.target.files || []); if (picked.length) void attach(picked); e.currentTarget.value = ""; }} />
    </label>
  );
  const attachLink = upload("Attach", `${TEXT_LINK} inline-flex items-center gap-1.5 text-ink-secondary hover:text-ink-primary`,
    <><M n="attach_file" c="text-base text-ink-tertiary" />{busy === "files" ? "Uploading…" : "Attach"}</>);

  let control: ReactNode = null, wide = false;   // wide: it takes its own line under the name
  if (editing) {
    if (CHOICES[kind]) control = <Segments item={item} choices={CHOICES[kind]} onPick={answer} />;
    else if (TYPED.includes(kind)) { wide = kind === "textarea"; control = <Typed item={item} draft={draft} onType={onType} onSave={() => void putTyped()} onLeave={() => toggle(false)} />; }
    else if (kind === "date") control = <DateField shopStyle className="w-full sm:w-[180px]" value={String(item.value ?? "")} onChange={(d) => { if (d !== (item.value ?? "")) void put(d); }} label={item.label} />;
    else if (PICK_ONE.includes(kind)) control = (
      <TeklySelect aria-label={item.label} value={item.value ?? ""} onChange={(e) => void put(e.target.value)} className={`glass-input block w-full sm:w-[220px] ${item.value ? "text-ink-primary" : "is-empty"}`}>
        <option value="">Choose…</option>{(item.options || []).map((o) => <option key={o} value={o}>{o}</option>)}
      </TeklySelect>);
    else if (kind === "multiselect") { wide = true; control = <PickSeveral item={item} onSave={(v) => { setOpen(true); return put(v, true); }} />; }
    else if (kind === "catalog_pick") { wide = true; control = <PickPart item={item} deviceId={deviceId} onPick={(v) => void put(v)} />; }
  } else if (isFile && !readOnly) {
    control = upload("Photo", controlClass("plain", false, TOUCH), <><M n="add" c="text-base text-ink-tertiary" />{busy === "files" ? "Uploading…" : "Photo"}</>);
  } else {
    const tone = `break-words text-sm font-medium leading-[22px] ${item.done ? (kind === "check_result" && RESULT_TONE[String(item.value)]) || "text-ink-primary" : "font-normal text-ink-tertiary"}`;
    const words = item.done ? text || (isFile ? "Added" : "Done") : "Not answered";
    wide = long && item.done;
    control = readOnly ? <span className={`block whitespace-pre-line ${tone}`}>{words}</span>
      : <button type="button" title="Change" aria-label={`${words}, change ${item.label}`} onClick={() => toggle(true)}
          className={`hit44 block max-w-full whitespace-pre-line rounded decoration-1 underline-offset-4 hover:underline ${wide ? "text-left" : "ml-auto text-right"} ${tone}`}>{words}</button>;
  }
  const stacked = editing || (isFile && !readOnly);   // on a phone a control goes under the name; a result stays beside it

  const who = item.done_by_name && (phone ? item.done_by_name.split(" ")[0] : item.done_by_name);
  const byline = item.done ? [who, fmtAt(item.done_at, tz)].filter(Boolean).join(", ") : isFile && !readOnly ? (item.required ? "At least one photo" : "Optional") : "";
  const quiet = `${TEXT_LINK} text-primary hover:underline`;
  const meta = [
    byline && <span key="by">{byline}</span>,
    files.length > 0 && <button key="files" type="button" aria-expanded={showFiles} aria-label={`${fileCount}, ${item.label}`} onClick={() => setShowFiles((s) => !s)} className={`${quiet} tabular-nums`}>{fileCount}</button>,
    !files.length && !readOnly && !isFile && <span key="attach" className="inline-flex">{attachLink}</span>,
    changing && kind === "multiselect" && <button key="done" type="button" onClick={() => toggle(false)} className={quiet}>Done</button>,
    changing && kind !== "multiselect" && !TYPED.includes(kind) && <button key="cancel" type="button" onClick={() => toggle(false)} className={quiet}>Cancel</button>,
    changing && kind !== "multiselect" && !TYPED.includes(kind) && <button key="clear" type="button" aria-label={`Clear ${item.label}`} onClick={() => void put(null)} className={`${TEXT_LINK} text-rose-700 hover:underline`}>Clear</button>,
  ].filter(Boolean);

  return (
    <li ref={row} aria-busy={!!busy || undefined} onKeyDown={(e) => { if (e.key === "Escape" && changing) { e.stopPropagation(); toggle(false); } }} className="border-b border-hairline py-3.5">
      <div className={`flex gap-x-4 gap-y-2.5 ${stacked ? "max-sm:flex-col" : ""} items-start justify-between`}>
        <div className="min-w-0 flex-1">
          <p className="break-words text-sm font-medium leading-[22px] text-ink-primary">{item.label}{item.required && <Required />}</p>
          {meta.length > 0 && <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-label text-ink-tertiary">{meta}</div>}
        </div>
        {!wide && <div data-answer className={stacked ? "shrink-0 max-sm:w-full" : "max-w-[60%] shrink-0 text-right"}>{control}</div>}
      </div>
      {wide && <div data-answer className="mt-2">{control}</div>}
      {showFiles && files.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          {files.map((id, n) => {
            const name = `${isPhoto(id) ? "photo" : "file"} ${n + 1}, ${item.label}`;
            const show = () => { openAuthedDoc(`/api/media/${id}`).catch((e) => void alertDialog(e.message || "Could not open the file")); };
            return (
              <span key={id} className="relative">
                {isPhoto(id)
                  ? <AuthedImage src={`/api/media/${id}`} alt={`Open ${name}`} onClick={show} className="block h-16 w-16 cursor-pointer rounded-md border border-hairline bg-slate-100 object-cover" />
                  : <button type="button" onClick={show} aria-label={`Open ${name}`} title="Open" className="grid h-16 w-16 place-items-center rounded-md border border-hairline bg-slate-50 text-ink-secondary hover:text-ink-primary"><M n="description" c="text-xl" /></button>}
                {!readOnly && <button type="button" onClick={() => void detach(id)} aria-label={`Remove ${name}`} title="Remove"
                  className="absolute -right-2 -top-2 grid h-6 w-6 place-items-center rounded-full border border-hairline bg-white text-ink-secondary hover:text-rose-700"><M n="close" c="text-sm" /></button>}
              </span>
            );
          })}
          {!readOnly && !isFile && attachLink}
        </div>
      )}
    </li>
  );
}
const Required = () => <span className="text-rose-700"> <span aria-hidden="true">*</span><span className="sr-only">(required)</span></span>;

/** One checklist: its name, how far it is, what still holds up closing, and its checks. */
function List({ title, items, holds, onRemove, children }: { title: string; items: { required?: boolean; done: boolean }[]; holds?: string; onRemove?: () => void; children: ReactNode }) {
  const done = items.filter((i) => i.done).length, left = items.filter((i) => i.required && !i.done).length;
  const pct = items.length ? (done / items.length) * 100 : 0;
  return (
    <section aria-label={title} className="mt-7 first:mt-0">
      <div className="flex items-start justify-between gap-4">
        <h3 className="min-w-0 break-words text-base font-semibold leading-6 text-ink-primary">{title}</h3>
        {onRemove && <button type="button" onClick={onRemove} aria-label={`Remove ${title}`} title="Remove" className="hit44 -mr-1 grid h-6 w-6 shrink-0 place-items-center rounded text-ink-tertiary hover:text-rose-700"><M n="delete" c="text-lg" /></button>}
      </div>
      <p className="mt-0.5 text-label tabular-nums text-ink-tertiary">{done} of {items.length} done.{holds && left > 0 && <span className="font-medium text-amber-800"> {left} required left before this {holds} can close.</span>}</p>
      <div aria-hidden="true" className="mt-3 h-[3px] overflow-hidden rounded-full bg-slate-200"><div className={`h-full ${pct >= 100 ? "bg-emerald-600" : "bg-primary"}`} style={{ width: `${pct}%` }} /></div>
      <ul>{children}</ul>
    </section>
  );
}

/* ---- The tab ---- */
/** lock: why nobody with this role can change the checklists now. holds: "job" or "estimate" while a
 *  required check left undone stops it closing; left out once it is closed. */
export default function ChecklistsTab({ orderId, typeId, deviceId, status, viewOnly = false, lock, holds, drafts: kept, onPending, onChanged }: {
  orderId: string; typeId?: string; deviceId?: string; status?: string; viewOnly?: boolean; lock?: string; holds?: "job" | "estimate";
  /** Typed answers, kept by the job; onPending tells it which still have to be saved before it closes. */
  drafts?: CheckDrafts; onPending?: (key: string, save: (() => Promise<boolean>) | null) => void; onChanged?: () => void;
}) {
  const [ownDrafts] = useState(newCheckDrafts);
  const drafts = kept ?? ownDrafts;
  const { can } = useMe();
  // Hide what the role can't do. Each action matches the right the server enforces. Filling in needs
  // only its own right, not "Edit work orders".
  const readOnly = !!lock || !can("can_edit_checklist");
  const mayApply = !lock && !viewOnly && can("can_create_checklist");
  const mayRemove = !lock && !viewOnly && can("can_delete_checklist");
  const [lists, setLists] = useState<Checklist[] | null>(null);
  const [simple, setSimple] = useState<SimpleCheck[]>([]);
  const [failed, setFailed] = useState(false);
  const [templates, setTemplates] = useState<Template[] | null | "failed">(null);
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);

  // What was read while something was being saved may be from before it: that save reads again when it ends.
  const turn = useRef(0), writes = useRef({ count: 0, open: 0 });
  const writing = async <T,>(work: () => Promise<T>): Promise<T> => {
    const w = writes.current;
    w.count++; w.open++;
    try { return await work(); } finally { w.open--; }
  };
  const setTyped = (iid: string, next: TypedAnswer | undefined, save: (() => Promise<boolean>) | null) => { drafts.typed.set({ [iid]: next }); onPending?.(`check:${iid}`, save); };
  const load = async () => {
    const mine = ++turn.current, before = writes.current.count;
    try {
      const [r, flat] = await Promise.all([api.get<any>(`/orders/${orderId}/checklists`), api.get<any>(`/orders/${orderId}/checklist`)]);
      // The list sends a summary only; each checklist's checks come on their own.
      const full = await Promise.all((r?.items || []).map((h: any) => api.get<any>(`/orders/${orderId}/checklists/${h.id}`).then((d) => ({ ...h, ...d, items: d?.items || [] }))));
      if (mine !== turn.current || writes.current.open || writes.current.count !== before) return;
      const there = new Set(full.flatMap((c: Checklist) => c.items.map((i) => i.id)));
      for (const [iid, t] of Object.entries(drafts.typed.get())) if (t && !there.has(iid)) setTyped(iid, undefined, null);   // its checklist is gone
      setLists(full); setSimple(flat?.items || []); setFailed(false);
    } catch { if (mine === turn.current) setFailed(true); }
  };
  // A new status can bring a checklist with it.
  useEffect(() => { void load(); }, [orderId, status]);

  const loadTemplates = () => {
    let live = true;
    setTemplates(null);
    api.get<{ items?: Template[] }>(`/checklist-templates${typeId ? `?type_id=${typeId}` : ""}`)
      .then((r) => { if (live) setTemplates(r?.items || []); }).catch(() => { if (live) setTemplates("failed"); });
    return () => { live = false; };
  };
  useEffect(() => { if (mayApply) return loadTemplates(); }, [typeId, mayApply]);

  async function apply() {
    if (!pick) return;
    setBusy(true);
    try { await api.post(`/orders/${orderId}/checklists`, { template_id: pick }); setPick(""); await load(); onChanged?.(); }
    catch (e: any) { await alertDialog(e.message || "Could not apply checklist"); }
    finally { setBusy(false); }
  }
  /** Save one check, then quietly read the job's checklists again: someone else may be answering too. */
  const saveCheck = (cid: string, iid: string, typed?: string): Save => async (body) => {
    try {
      const { item } = await writing(() => api.patch<{ item: Check }>(`/orders/${orderId}/checklists/${cid}/items/${iid}`, body));
      setLists((all) => all && all.map((c) => (c.id !== cid ? c : { ...c, items: c.items.map((x) => (x.id === iid ? item : x)) })));
      void load();
      onChanged?.();
      return { state: "saved", value: item.value };
    } catch (e: any) {
      const changed = answeredMeanwhile(e);
      const again = load();
      if (changed) { await again; onChanged?.(); }
      await alertDialog((e.message || "Could not save") + (changed && typed ? `\n\nYou typed: “${typed}”` : ""), changed ? "Already answered" : undefined);
      return { state: changed ? "changed" : "refused" };
    }
  };
  /** Save what is typed for a check. True once nothing typed is left to save. */
  const saveTyped = async (cid: string, iid: string): Promise<boolean> => {
    const running = drafts.sending.get(iid);
    if (running) return (await running) ? saveTyped(cid, iid) : false;
    const typed = drafts.typed.get()[iid];
    if (!typed) return true;
    const work = (async () => {
      const r = await saveCheck(cid, iid, typed.text)({ value: typed.text.trim(), was: typed.was });
      const now = drafts.typed.get()[iid];
      if (r.state === "changed" || (r.state === "saved" && now === typed)) setTyped(iid, undefined, null);
      else if (r.state === "saved" && now) setTyped(iid, { text: now.text, was: r.value ?? null }, () => saveTyped(cid, iid));   // typed on meanwhile
      return r.state === "saved";
    })().finally(() => { drafts.sending.delete(iid); });
    drafts.sending.set(iid, work);
    return work;
  };
  const type = (cid: string, item: Check, text: string | null) => {
    const was = drafts.typed.get()[item.id] ? drafts.typed.get()[item.id]!.was : item.value ?? null;
    if (text === null || text === words(was)) setTyped(item.id, undefined, null);
    else setTyped(item.id, { text, was }, () => saveTyped(cid, item.id));
  };
  const ticking = useRef(new Set<string>());
  async function tick(i: SimpleCheck) {
    if (ticking.current.has(i.id)) return;
    ticking.current.add(i.id);
    try {
      const { item } = await writing(() => api.patch<{ item: SimpleCheck }>(`/orders/${orderId}/checklist/${i.id}`, { done: !i.done }));
      setSimple((all) => all.map((x) => (x.id === i.id ? item : x)));
      onChanged?.();
    } catch (e: any) { await alertDialog(e.message || "Could not save"); }
    finally { ticking.current.delete(i.id); void load(); }
  }
  async function remove(cid: string) {
    if (!(await confirmDialog("Remove this checklist from the job? Its answers are lost.", { title: "Remove checklist?", danger: true, confirmLabel: "Remove checklist" }))) return;
    try { await api.del(`/orders/${orderId}/checklists/${cid}`); await load(); onChanged?.(); }
    catch (e: any) { await alertDialog(e.message || "Could not remove the checklist"); }
  }

  const none = lists?.length === 0 && !simple.length;
  const settings = !sectionLock("checklists", can) && (
    <a href="/settings?section=checklists" target="_blank" rel="noopener" className="whitespace-nowrap font-medium text-primary hover:underline">Settings › Checklists</a>);
  const noTemplates = Array.isArray(templates) && !templates.length;

  return (
    <div>
      {lock && (can("can_edit_checklist") || can("can_create_checklist") || can("can_delete_checklist")) && <p className="text-label text-ink-secondary">{lock}</p>}
      {mayApply && !noTemplates && (templates === "failed" ? (
        <div role="alert">
          <p className="text-sm leading-[22px] text-ink-secondary">The checklist templates didn't load.</p>
          <ControlButton className={`mt-3 ${TOUCH}`} onClick={loadTemplates}>Try again</ControlButton>
        </div>
      ) : (
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void apply(); }}>
          <div className="min-w-0 flex-1">
            <TeklySelect value={pick} onChange={(e) => setPick(e.target.value)} disabled={!templates} aria-label="Checklist template" className={`glass-input block w-full ${pick ? "text-ink-primary" : "is-empty"}`}>
              <option value="">Choose a template</option>
              {(templates || []).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </TeklySelect>
          </div>
          <ControlButton type="submit" className={TOUCH} disabled={!pick} busy={busy}>Apply</ControlButton>
        </form>
      ))}
      {mayApply && noTemplates && !none && <p className="text-label text-ink-tertiary">There are no checklist templates for this kind of job.{settings && <> Make one in {settings}.</>}</p>}

      {failed && !lists && (
        <div role="alert" className="mt-7">
          <p className="text-sm leading-[22px] text-ink-secondary">This job's checklists didn't load.</p>
          <ControlButton className={`mt-3 ${TOUCH}`} onClick={() => void load()}>Try again</ControlButton>
        </div>
      )}
      {!lists && !failed && <div role="status" aria-label="Loading checklists" className="mt-7 flex flex-col gap-3"><span className="sk block h-4 w-24" /><span className="sk block h-3.5 w-2/3" /></div>}
      {none && (
        <div className={mayApply && !noTemplates ? "mt-7 border-t border-hairline pt-6" : lock ? "mt-6" : ""}>
          <h3 className="text-base font-semibold leading-6 text-ink-primary">No checklists on this job yet</h3>
          {mayApply && templates && templates !== "failed" && (
            <p className="mt-1 text-sm leading-[22px] text-ink-secondary">
              {templates.length ? "Choose a template above." : "There are no checklist templates for this kind of job."}
              {settings && (templates.length ? <> In {settings} you can also set one to add itself when a job reaches a status.</> : <> Make one in {settings}.</>)}
            </p>
          )}
        </div>
      )}

      {lists?.map((c) => (
        <List key={c.id} title={c.title || "Checklist"} items={c.items} holds={holds} onRemove={mayRemove ? () => void remove(c.id) : undefined}>
          {c.items.map((i) => <CheckRow key={i.id} item={i} readOnly={readOnly} deviceId={deviceId} save={saveCheck(c.id, i.id)}
            typed={drafts.typed} onType={(text) => type(c.id, i, text)} saveTyped={() => saveTyped(c.id, i.id)} />)}
        </List>
      ))}
      {/* The older simple list, still filled by the phone apps: its required checks hold up closing too. */}
      {lists && simple.length > 0 && (
        <List title={SIMPLE_LIST} items={simple} holds={holds}>
          {simple.map((i) => <SimpleRow key={i.id} item={i} readOnly={readOnly} onTick={() => void tick(i)} />)}
        </List>
      )}
    </div>
  );
}

function SimpleRow({ item: i, readOnly, onTick }: { item: SimpleCheck; readOnly: boolean; onTick: () => void }) {
  const tz = useShopTz();
  const by = i.done ? [i.done_by_name, fmtAt(i.done_at, tz)].filter(Boolean).join(", ") : "";
  const name = <span className="min-w-0 break-words text-sm font-medium leading-[22px] text-ink-primary">{i.label}{i.required && <Required />}</span>;
  return (
    <li className="border-b border-hairline py-3.5">
      {readOnly ? (
        <div className="flex items-start justify-between gap-4">{name}<span className={`shrink-0 text-sm leading-[22px] ${i.done ? "font-medium text-ink-primary" : "text-ink-tertiary"}`}>{i.done ? "Done" : "Not done"}</span></div>
      ) : (
        <label className="hit44 flex cursor-pointer items-start gap-2.5"><input type="checkbox" checked={i.done} onChange={onTick} className="mt-[3px] h-4 w-4 shrink-0 accent-primary" />{name}</label>
      )}
      {by && <p className={`mt-0.5 text-label text-ink-tertiary ${readOnly ? "" : "pl-[26px]"}`}>{by}</p>}
    </li>
  );
}
