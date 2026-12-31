// The job's Activity panel: who has the last word with the customer, a place to write a team note
// or message them, and everything that happened on the job, newest first. It reads one endpoint
// (GET /orders/{id}/activity) and never changes anything by reading: the unread customer message
// count is cleared by its own call, once the messages have been on screen for a moment.
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { api, openAuthedDoc } from "../../api/client";
import AuthedImage from "../../components/AuthedImage";
import ControlButton from "../../components/ControlButton";
import FloatingMenu from "../../components/FloatingMenu";
import { M } from "../../components/Shell";
import { useMe } from "../../context/Me";
import { newKey } from "../../go/lib/photos";
import { newDraft, useDraft, type Draft } from "../../lib/draft";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { useShopTz } from "../../lib/shopTime";
import {
  GROUPS, GROUP_LABEL, byline, eventBy, eventLine, foldSummary, groupDays, isEvent, messageTarget, standing, standingEntryId, timeOf,
  type Activity, type ActivityEntry, type Attachment, type Group, type Run,
} from "./activity";
import { money } from "./types";

const PAGE = 30;
/** How long the customer's messages must be on screen before they count as read. */
export const READ_AFTER_MS = 1500;
const LONG_TEXT = 320;

type Layout = "rail" | "tab";
type Props = {
  orderId: string;
  /** Change it when the job was saved elsewhere, to load the list again. */
  refreshKey?: string | number;
  /** "rail": the 340px panel beside the job. "tab": full width inside the job, as on a phone. */
  layout?: Layout;
  /** Something was written here or the unread count was cleared: the job may want to reload. */
  onChanged?: () => void;
  /** What is being written, kept by the job so it survives a tab change or a fold. */
  draft?: ActivityDraft;
  /** What to know before starting, pinned above the days whatever is filtered or loaded. */
  know?: { /** Said on the folded strip: "2 to know". */ mark?: string; notes: (touch: boolean) => ReactNode; /** Goes up to unfold the panel. */ reveal: number };
};

const foldKey = (personId?: string) => `tekly:activity-folded:${personId || "me"}`;
const readFolded = (personId?: string) => { try { return localStorage.getItem(foldKey(personId)) === "1"; } catch { return false; } };

function usePhone(): boolean {
  const query = "(max-width: 767px)";
  const [phone, setPhone] = useState(() => typeof window !== "undefined" && !!window.matchMedia?.(query).matches);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return;
    const on = () => setPhone(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return phone;
}

const TEXT_BUTTON = "hit44 rounded text-label font-medium text-ink-secondary hover:text-ink-primary";

function Row({ at, children }: { at: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[54px_minmax(0,1fr)] gap-x-3.5">
      <div className="whitespace-nowrap text-right text-xs leading-5 tabular-nums text-ink-tertiary">{at}</div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/** A long note or message shows its first lines, and opens in place. */
function Body({ text }: { text: string }) {
  const long = text.length > LONG_TEXT || text.split("\n").length > 6;
  const [open, setOpen] = useState(false);
  return (
    <>
      <p className={`mt-0.5 whitespace-pre-line break-words text-md text-ink-primary ${long && !open ? "line-clamp-6" : ""}`}>{text}</p>
      {long && <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={`mt-1 ${TEXT_BUTTON}`}>{open ? "Show less" : "Show all"}</button>}
    </>
  );
}

function Files({ list, by }: { list: Attachment[]; by: string | null }) {
  const [failed, setFailed] = useState(false);
  const open = (a: Attachment) => { setFailed(false); openAuthedDoc(a.url.replace(/^\/api/, "")).catch(() => setFailed(true)); };
  const photos = list.filter((a) => a.image);
  const docs = list.filter((a) => !a.image);
  return (
    <>
      {photos.length > 0 && (
        <ul className="mt-2.5 grid grid-cols-3 gap-2">
          {photos.map((a, i) => (
            <li key={a.url}>
              <button type="button" onClick={() => open(a)} aria-label={`Open ${a.name || `photo ${i + 1}`}${by ? ` from ${by}` : ""}`}
                className="block aspect-square w-full overflow-hidden rounded bg-slate-100">
                <AuthedImage src={a.url} alt="" className="h-full w-full object-cover" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {docs.map((a) => (
        <button key={a.url} type="button" onClick={() => open(a)} className="hit44 mt-2 flex max-w-full items-center gap-1.5 text-left text-label font-medium text-primary hover:underline">
          <M n="description" c="shrink-0 text-base" /><span className="truncate">{a.name || "File"}</span>
        </button>
      ))}
      {failed && <p role="alert" className="mt-1 text-label text-rose-700">That file didn't open. Try again.</p>}
    </>
  );
}

function Written({ e, tz }: { e: ActivityEntry; tz: string | null }) {
  const b = byline(e);
  const undelivered = e.delivery && e.delivery.status !== "sent";
  return (
    <Row at={timeOf(e.at, tz)}>
      <div className="text-label text-ink-tertiary"><span className={`font-medium ${b.strong ? "text-ink-primary" : "text-ink-secondary"}`}>{b.lead}</span>{b.rest}</div>
      {e.text && <Body text={e.text} />}
      {!!e.attachments?.length && <Files list={e.attachments} by={e.who} />}
      {undelivered && (
        <div className="mt-1 text-label text-ink-tertiary">
          <span className="font-medium text-rose-700">Not delivered</span>{e.delivery!.reason ? `. ${e.delivery!.reason}` : ""}
        </div>
      )}
    </Row>
  );
}

function Change({ e, tz }: { e: ActivityEntry; tz: string | null }) {
  const by = eventBy(e);
  return (
    <Row at={timeOf(e.at, tz)}>
      <div className="break-words text-label text-ink-secondary">
        {e.kind === "status" && e.status?.from_name
          ? <>{e.status.from_name} to <span className="font-medium text-ink-primary">{e.status.to_name || e.status.to}</span></>
          : eventLine(e, money)}
        {by && <span className="text-ink-tertiary"> {by}</span>}
      </div>
      {e.kind === "status" && e.text && <p className="mt-0.5 whitespace-pre-line break-words text-label text-ink-primary">{e.text}</p>}
    </Row>
  );
}

function Fold({ run, tz, touch }: { run: Extract<Run, { type: "fold" }>; tz: string | null; touch: boolean }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const oldest = run.entries[run.entries.length - 1];
  const toggle = (
    <button type="button" aria-expanded={open} aria-controls={open ? listId : undefined} onClick={() => setOpen(!open)}
      aria-label={open ? "Hide these changes" : `Show all ${run.entries.length} changes`}
      className={`hit44 -mr-0.5 grid shrink-0 place-items-center rounded text-ink-tertiary hover:text-ink-primary ${touch ? "h-11 w-11 -my-3" : "h-5 w-5"}`}>
      <M n={open ? "expand_less" : "expand_more"} c="text-base" />
    </button>
  );
  if (!open) {
    return (
      <Row at={timeOf(oldest.at, tz)}>
        <div className="flex items-start justify-between gap-2 text-label text-ink-secondary"><span className="min-w-0 break-words">{foldSummary(run.entries, money)}</span>{toggle}</div>
      </Row>
    );
  }
  return (
    <ol id={listId} className="flex flex-col gap-1.5">
      {run.entries.map((e, i) => (
        <li key={e.id} className={i === 0 ? "grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2" : undefined}>
          <Change e={e} tz={tz} />{i === 0 && toggle}
        </li>
      ))}
    </ol>
  );
}

function Loading() {
  return (
    <div role="status" aria-label="Loading activity" className="flex flex-col gap-5 pt-6">
      {[72, 88, 56].map((w) => (
        <div key={w} className="grid grid-cols-[54px_minmax(0,1fr)] gap-x-3.5" aria-hidden>
          <span className="sk ml-auto block h-3 w-10" />
          <span className="flex flex-col gap-2"><span className="sk block h-3 w-1/2" /><span className="sk block h-3.5" style={{ width: `${w}%` }} /></span>
        </div>
      ))}
    </div>
  );
}

type Mode = "note" | "message" | null;
type Person = { id?: string; name: string; first: string };
type Writing = {
  /** Set when the box opens and fixed until it closes: a message never turns into a note, or back. */
  mode: Mode; text: string; files: File[];
  /** Who a message is being written to. It stays theirs if the job gets another customer. */ to: Person | null;
  /** Text or email, once staff chose one. Otherwise the shop's own order decides. */ channel: string | null;
  busy: boolean; problem: string; result: string;
  /** Goes up each time something was written, so the list loads again. */ saved: number;
  /** One key per thing written: trying again after a lost connection never saves or sends it twice. */ keys: Map<unknown, string>;
};
export type ActivityDraft = Draft<Writing>;
export const newActivityDraft = (): ActivityDraft =>
  newDraft<Writing>({ mode: null, text: "", files: [], to: null, channel: null, busy: false, problem: "", result: "", saved: 0, keys: new Map() });
/** What would be lost if the job closed now. */
export const unsavedActivity = (draft: ActivityDraft): "message" | "note" | null => {
  const { mode, text, files } = draft.get();
  if (mode === "message") return text.trim() ? "message" : null;
  return mode && (text.trim() || files.length) ? "note" : null;
};

function Composer({ orderId, data, touch, aside, draft, onSaved }: { orderId: string; data: Activity; touch: boolean; aside?: ReactNode; draft: ActivityDraft; onSaved: () => void }) {
  const { mode, text, files, to, channel, busy, problem, result, keys } = useDraft(draft);
  const area = useRef<HTMLTextAreaElement>(null);
  const opened = useRef(false);
  const noteBtn = useRef<HTMLButtonElement>(null);
  const messageBtn = useRef<HTMLButtonElement>(null);
  const labelId = useId();
  const person = data.customer && data.can.message ? data.customer : null;
  const target = person ? messageTarget(person) : null;
  // Staff can pick the other way to reach the customer; only ways this customer has are offered.
  const chosen = person?.channels?.find((c) => c.channel === channel);
  const messaging = mode === "message";
  const sendable = messaging && !!person && person.id === to?.id;      // still the customer it was written for
  const message = sendable ? messageTarget(chosen ? { ...person, ...chosen } : person) : null;
  const other = message && person!.channels?.find((c) => c.channel !== (chosen?.channel ?? person!.channel));

  // The box takes the focus when it was just opened, not when a tab brings it back.
  useEffect(() => { if (mode && opened.current) { opened.current = false; area.current?.focus(); } }, [mode]);
  const keyFor = (what: unknown) => {
    if (!keys.has(what)) keys.set(what, newKey());
    return keys.get(what)!;
  };

  const nowFor = (): Person | null => (person ? { id: person.id, name: person.name, first: person.first_name || person.name } : null);
  const start = (m: Mode) => { opened.current = true; draft.set({ mode: m, to: m === "message" ? nowFor() : null, channel: null, problem: "", result: "" }); };
  const close = () => {
    const back = draft.get().mode === "message" ? messageBtn : noteBtn;
    keys.clear();
    draft.set({ mode: null, text: "", files: [], to: null, channel: null, problem: "" });
    requestAnimationFrame(() => back.current?.focus());
  };
  const written = () => { draft.set({ saved: draft.get().saved + 1 }); onSaved(); };

  async function save() {
    const body = text.trim();
    if (busy || (messaging && !message) || (!body && (messaging || !files.length))) return;
    draft.set({ busy: true, problem: "" });
    let noteSaved = false;
    try {
      if (message) {
        const by = chosen?.channel ?? "auto";
        const r = await api.postOnce<{ delivery?: { status?: string; message?: string } }>(`/orders/${orderId}/thread`, { body, channel: by, client_id: to?.id }, keyFor(`message:${to?.id}:${by}:${body}`));
        draft.set({ result: r?.delivery?.status && r.delivery.status !== "sent" ? r.delivery.message || "Saved on the job, but not sent to the customer."
          : data.can.see_messages ? "" : `Sent to ${to?.first || "the customer"}.` });
      } else {
        if (body) {
          await api.postOnce(`/feed/order/${orderId}`, { item_type: "comment", body, visibility: "private" }, keyFor(`note:${body}`));
          noteSaved = true; draft.set({ text: "" });
        }
        for (const f of files) {
          const media = await fileForUpload(f);
          await api.postOnce(`/feed/order/${orderId}`, { item_type: f.type.startsWith("image/") ? "photo" : "file", media_data: media,
            media_name: f.name, media_mime: dataUrlMime(media, f.type) || undefined, visibility: "private" }, keyFor(f));
          draft.set({ files: draft.get().files.filter((p) => p !== f) });
        }
      }
      close(); written();
    } catch (err: any) {
      const why = err?.message || (message ? "The message wasn't sent. Try again." : noteSaved ? "Try again." : "The note wasn't saved. Try again.");
      draft.set({ problem: noteSaved ? `Your note is saved, but not every file. ${why}` : why });
      // Part of a note may have been saved before the failure. A refused message (409) may mean the
      // job has another customer now: load who it is for.
      if (!messaging || err?.status === 409) written();
    } finally { draft.set({ busy: false }); }
  }

  if (!mode) {
    return (
      <div>
        <div className="flex flex-wrap items-center gap-2.5">
          {target && <ControlButton ref={messageBtn} touch={touch} onClick={() => start("message")}>{target.button}</ControlButton>}
          {data.can.note && <ControlButton ref={noteBtn} touch={touch} onClick={() => start("note")}>Add note</ControlButton>}
          {aside && <span className="ml-auto">{aside}</span>}
        </div>
        {result && <p role="status" className={`mt-3 text-label ${result.startsWith("Sent") ? "text-ink-secondary" : "text-amber-800"}`}>{result}</p>}
      </div>
    );
  }
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(); }} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); if (!text.trim() && !files.length) close(); } }}>
      <div className={`overflow-hidden rounded-lg bg-white ${message ? "-m-px border-2 border-primary" : "shadow-control focus-within:ring-2 focus-within:ring-primary"}`}>
        {message ? (
          <div className="bg-primary px-3.5 py-2.5 text-white">
            <div id={labelId} className="text-md font-semibold">{data.customer!.name} will see this</div>
            <div className="flex items-end justify-between gap-3 text-label">
              <span id={`${labelId}-to`} className="min-w-0 break-words">{message.where}</span>
              {other && (
                <button type="button" disabled={busy} onClick={() => draft.set({ channel: other.channel, problem: "" })}
                  className="hit44 shrink-0 rounded font-medium underline underline-offset-2 focus-visible:outline-white">
                  {other.channel === "email" ? "Email instead" : "Text instead"}
                </button>
              )}
            </div>
          </div>
        ) : messaging ? (
          <div id={labelId} className="border-b border-amber-200 bg-amber-50 px-3.5 py-2.5 text-amber-900">
            <div className="text-md font-semibold">Written for {to?.name || "another customer"}</div>
            <div role="status" className="text-label">
              {person ? `This job is for ${person.name} now. Nothing is sent until you choose.`
                : data.customer ? `This job is for ${data.customer.name}, and you can't message them.` : "This job has no customer now, so it can't be sent."}
            </div>
          </div>
        ) : <div id={labelId} className="px-3.5 pt-3 text-label font-medium text-ink-secondary">Only your team sees this</div>}
        <textarea ref={area} value={text} onChange={(e) => draft.set({ text: e.target.value })} aria-labelledby={message ? `${labelId} ${labelId}-to` : labelId} maxLength={messaging ? 2000 : 4000}
          className={`block h-[100px] w-full resize-none border-0 bg-transparent px-3.5 text-md text-ink-primary outline-none focus:ring-0 ${messaging ? "py-3" : "pt-1.5"}`} />
      </div>
      {!messaging && files.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 text-label text-ink-secondary">
              <span className="truncate">{f.name}</span>
              <button type="button" onClick={() => draft.set({ files: files.filter((_, j) => j !== i) })} aria-label={`Remove ${f.name}`} className={`shrink-0 ${TEXT_BUTTON}`}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2.5">
        {(message || !messaging) && <ControlButton type="submit" variant="main" touch={touch} busy={busy} disabled={!text.trim() && (messaging || !files.length)}>{message ? message.send : "Add note"}</ControlButton>}
        {messaging && !message && person && (
          <ControlButton touch={touch} disabled={busy} onClick={() => { draft.set({ to: nowFor(), channel: null, problem: "" }); area.current?.focus(); }}>Write to {person.first_name || person.name} instead</ControlButton>
        )}
        <ControlButton touch={touch} onClick={close} disabled={busy}>Cancel</ControlButton>
        {!messaging && (
          <label className={`hit44 ml-auto inline-flex cursor-pointer items-center gap-1.5 rounded text-label font-medium text-ink-secondary hover:text-ink-primary focus-within:ring-2 focus-within:ring-primary ${touch ? "min-h-11" : ""}`}>
            <input type="file" multiple className="sr-only" aria-label="Attach photo or file"
              onChange={(e) => { draft.set({ files: [...files, ...Array.from(e.target.files || [])] }); e.currentTarget.value = ""; }} />
            <M n="attach_file" c="text-base text-ink-tertiary" />Photo or file
          </label>
        )}
      </div>
      {problem && (message || !messaging) && <p role="alert" className="mt-3 text-label text-rose-700">{problem}</p>}
      {message && message.replyHint && <p className="mt-3 text-label text-ink-tertiary">{message.replyHint}</p>}
    </form>
  );
}

/** Each job gets its own panel: an answer still on its way for one job can't show under another. */
export default function ActivityPanel(props: Props) {
  return <JobActivity key={props.orderId} {...props} />;
}

function JobActivity({ orderId, refreshKey, layout, onChanged, draft: kept, know }: Props) {
  const [own] = useState(newActivityDraft);
  const draft = kept ?? own;
  const saved = useDraft(draft, (d) => d.saved);
  const { me } = useMe();
  const tz = useShopTz();
  const phone = usePhone();
  const tab = (layout ?? (phone ? "tab" : "rail")) === "tab";
  const [data, setData] = useState<Activity | null>(null);
  const [failed, setFailed] = useState(false);
  const [moreBusy, setMoreBusy] = useState(false);
  const [moreFailed, setMoreFailed] = useState(false);
  const [filter, setFilter] = useState<Group | null>(null);
  const [menu, setMenu] = useState(false);
  const [folded, setFolded] = useState(() => readFolded(me?.id));
  const [standOpen, setStandOpen] = useState(false);
  const asked = useRef(0);
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const anchor = useId().replace(/[^a-zA-Z0-9]/g, "");

  useEffect(() => { setFolded(readFolded(me?.id)); }, [me?.id]);
  const fold = (on: boolean) => { setFolded(on); try { localStorage.setItem(foldKey(me?.id), on ? "1" : "0"); } catch { /* the choice lasts for this visit */ } };

  // Asked for from the job's menu while folded: it unfolds for now, and the person's own choice stays.
  const reveal = know?.reveal ?? 0;
  const revealed = useRef(reveal);
  useEffect(() => { if (reveal !== revealed.current) { revealed.current = reveal; setFolded(false); } }, [reveal]);

  const path = useCallback((cursor?: string | null) => {
    const q = new URLSearchParams({ limit: String(PAGE) });
    if (filter) q.set("only", filter);
    if (cursor) q.set("cursor", cursor);
    return `/orders/${orderId}/activity?${q}`;
  }, [orderId, filter]);

  const load = useCallback(() => {
    const mine = ++asked.current;
    setFailed(false); setMoreFailed(false);
    api.get<Activity>(path())
      .then((r) => { if (mine === asked.current) setData(r); })
      .catch(() => { if (mine === asked.current) setFailed(true); });
  }, [path]);

  useEffect(() => () => { asked.current += 1; }, []);      // closed: late answers are dropped
  useEffect(() => { load(); }, [load, refreshKey, saved]);

  async function older() {
    if (!data?.next_cursor || moreBusy) return;
    const mine = asked.current;
    setMoreBusy(true); setMoreFailed(false);
    try {
      const r = await api.get<Activity>(path(data.next_cursor));
      if (mine !== asked.current) return;
      const have = new Set(data.items.map((e) => e.id));
      setData({ ...r, items: [...data.items, ...r.items.filter((e) => !have.has(e.id))] });
    } catch { if (mine === asked.current) setMoreFailed(true); }
    finally { setMoreBusy(false); }
  }

  // Unread customer messages count as read once the open panel has shown them for a moment.
  // A message that arrives later, or that a filter hides, stays unread.
  const unread = data?.can.mark_read && (!filter || filter === "messages") ? data.unread : 0;
  const seenTo = data?.items.find((e) => e.kind === "message_in")?.at;
  const showing = !folded || tab;
  useEffect(() => {
    if (!unread || !showing || !seenTo) return;
    const t = setTimeout(() => {
      if (document.visibilityState === "hidden") return;
      api.post<{ cleared: number }>(`/orders/${orderId}/activity/read`, { up_to: seenTo })
        .then((r) => { setData((d) => (d ? { ...d, unread: Math.max(0, d.unread - (r?.cleared ?? d.unread)) } : d)); changed.current?.(); })
        .catch(() => { /* the count stays, and the next look tries again */ });
    }, READ_AFTER_MS);
    return () => clearTimeout(t);
  }, [unread, showing, seenTo, orderId]);

  const first = data?.customer?.first_name || null;
  const stand = data?.waiting ? standing(data.waiting, first, tz) : null;
  const ours = !!stand?.ours;      // a customer is waiting for an answer
  const pinned = data && !filter ? standingEntryId(data) : null;
  const days = useMemo(() => (data ? groupDays(data.items.filter((e) => e.id !== pinned), tz) : []), [data, pinned, tz]);
  const offered = data ? GROUPS.filter((g) => data.counts[g] > 0) : [];

  if (folded && !tab) {
    return (
      <aside aria-label="Activity" className={`side-panel flex w-12 shrink-0 flex-col border-l border-hairline ${ours ? "side-panel-turn" : ""}`}>
        <button type="button" onClick={() => fold(false)} aria-expanded={false} aria-label={`Open activity${stand ? `. ${stand.head} ${stand.since}` : ""}${know?.mark ? `. ${know.mark} about this job` : ""}`}
          className={`flex min-h-0 flex-1 flex-col items-center pt-[27px] text-ink-tertiary hover:text-ink-primary ${ours ? "" : "hover:bg-slate-100"}`}>
          <M n="chevron_left" c="text-xl" />
          <span className="mt-6 flex items-center gap-3 whitespace-nowrap text-label [writing-mode:vertical-rl]">
            <span className="text-sm font-semibold text-ink-primary">Activity</span>
            {stand && <span className={ours ? "font-medium text-primary" : "text-ink-secondary"}>{stand.head} {stand.since}</span>}
            {know?.mark && <span className="font-medium text-amber-800">{know.mark}</span>}
          </span>
        </button>
      </aside>
    );
  }

  // Their words, waiting for us, are the large line; our own last message and anything long is set smaller.
  const longQuote = !!stand && (!stand.ours || stand.quote.length >= 60);
  const filterButton = offered.length > 1 && (
      <button type="button" data-activity-filter={anchor} aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}
        aria-label={`Show: ${filter ? GROUP_LABEL[filter] : "All"}`}
        className="hit44 inline-flex items-center gap-1 rounded text-label font-medium text-ink-secondary hover:text-ink-primary">
        {filter ? GROUP_LABEL[filter] : "All"}<M n="expand_more" c="text-base text-ink-tertiary" />
      </button>
    );
  const filterMenu = menu && (
    <FloatingMenu anchorSel={`[data-activity-filter="${anchor}"]`} onClose={() => setMenu(false)} width={184}>
      {([null, ...offered] as (Group | null)[]).map((g) => (
        <button key={g || "all"} type="button" role="menuitemradio" aria-checked={filter === g}
          onClick={() => { setFilter(g); setMenu(false); }}
          className={`flex h-[34px] w-full items-center justify-between gap-3 rounded-md px-2.5 text-left text-sm hover:bg-slate-50 ${filter === g ? "font-medium text-ink-primary" : "text-ink-secondary"}`}>
          <span>{g ? GROUP_LABEL[g] : "All"}</span>
          {g ? <span className="text-xs tabular-nums text-ink-tertiary">{data!.counts[g]}</span> : filter === null && <M n="check" c="text-sm text-ink-tertiary" />}
        </button>
      ))}
    </FloatingMenu>
  );
  const top = (data && (data.can.see_messages || !data.customer)) && (
    <div className={`${ours ? "" : "border-b border-hairline"} ${tab ? "pb-4" : `pb-4 pt-[21px] ${ours ? "min-h-[142.5px]" : "min-h-[143.5px]"}`}`}>
      {!data.customer
        ? <p className="text-sm leading-[22px] text-ink-secondary">No customer yet, so there's nobody to text. Add one to send updates and the estimate.</p>
        : !stand
          ? <p className="text-sm leading-[22px] text-ink-secondary">
              {data.can.message ? `No messages yet. ${messageTarget(data.customer).button}, or leave a note for whoever takes this job next.` : "No messages yet. Leave a note for whoever takes this job next."}
            </p>
          : (
            <>
              <div className="flex items-baseline justify-between gap-3 text-label">
                <span className={`font-semibold ${stand.ours ? "text-primary" : "text-ink-secondary"}`}>{stand.head}</span>
                <span className="shrink-0 text-xs tabular-nums text-ink-tertiary">{stand.since}</span>
              </div>
              <p className={`break-words font-medium text-ink-primary ${longQuote ? `mt-0.5 text-md leading-[21px] ${standOpen ? "whitespace-pre-line" : "line-clamp-2"}` : "mt-1 text-xl leading-[26px] tracking-tight"}`}>
                “{stand.quote}”
              </p>
              {stand.quote.length > 90 && <button type="button" aria-expanded={standOpen} onClick={() => setStandOpen(!standOpen)} className={`mt-1 ${TEXT_BUTTON}`}>{standOpen ? "Show less" : "Show all"}</button>}
              <p className={`${tab ? "mt-2" : longQuote ? "mt-1.5" : "mt-[18px]"} text-label ${data.waiting?.delivered === false ? "text-rose-700" : "text-ink-tertiary"}`}>{stand.foot}</p>
            </>
          )}
    </div>
  );
  const writes = !!data && (data.can.note || !!(data.customer && data.can.message));
  const pinnedNotes = know?.notes(tab);
  const body = (
    <>
      {!writes && (data || failed) && pinnedNotes && <div className="pt-6 empty:hidden">{pinnedNotes}</div>}
      {failed && !data && (
        <div role="alert" className="pt-6">
          <p className="text-sm leading-[22px] text-ink-secondary">The activity for this job didn't load.</p>
          <ControlButton className="mt-3" touch={tab} onClick={load}>Try again</ControlButton>
        </div>
      )}
      {!data && !failed && <Loading />}
      {data && (
        <>
          {writes && (
            <div className="py-6"><Composer orderId={orderId} data={data} touch={tab} aside={tab ? filterButton : undefined} draft={draft} onSaved={() => changed.current?.()} /></div>
          )}
          {writes && pinnedNotes}
          {failed && (
            <div role="alert" className="mb-5 flex items-center justify-between gap-3 text-label text-ink-secondary">
              <span>The newest activity didn't load.</span><button type="button" onClick={load} className={TEXT_BUTTON}>Try again</button>
            </div>
          )}
          {days.length === 0 && !pinned && <p className="text-sm leading-[22px] text-ink-secondary">Nothing has happened on this job yet.</p>}
          {days.map((day, i) => (
            <section key={day.key} aria-label={`${day.title}, ${day.date}`}>
              <h4 className={`flex items-baseline justify-between border-b border-hairline pb-2.5 text-sm leading-5 ${i ? "mt-7" : ""}`}>
                <span className="font-semibold text-ink-primary">{day.title}</span><span className="text-label font-normal text-ink-tertiary">{day.date}</span>
              </h4>
              <ol className="flex flex-col gap-5 pt-5">
                {day.runs.map((run) => (
                  <li key={run.type === "fold" ? `fold-${run.id}` : run.entry.id}>
                    {run.type === "fold" ? <Fold run={run} tz={tz} touch={tab} />
                      : isEvent(run.entry) ? <Change e={run.entry} tz={tz} />
                        : <Written e={run.entry} tz={tz} />}
                  </li>
                ))}
              </ol>
            </section>
          ))}
          {data.next_cursor && (
            <div className="pt-6">
              <ControlButton touch={tab} busy={moreBusy} onClick={older}>{moreBusy ? "Loading older activity" : "Show older activity"}</ControlButton>
              {moreFailed && <p role="alert" className="mt-2 text-label text-rose-700">Older activity didn't load. Try again.</p>}
            </div>
          )}
        </>
      )}
    </>
  );

  if (tab) {
    return (
      <section aria-label="Activity" className="pb-6 pt-5">
        {/* Reaches the screen's edges: the tab around it is padded 28px, 16px on a phone. */}
        <div className={ours ? "side-panel-turn -mx-7 -mt-5 border-b border-hairline px-7 pt-5 max-sm:-mx-4 max-sm:px-4" : undefined}>{top}</div>
        {body}
        {filterMenu}
      </section>
    );
  }

  return (
    <aside aria-label="Activity" className="side-panel flex w-[340px] shrink-0 flex-col overflow-y-auto border-l border-hairline">
      <div className={`shrink-0 px-6 pt-[23px] ${ours ? "side-panel-turn border-b border-hairline" : ""}`}>
        <div className="flex h-8 shrink-0 items-center justify-between">
          <h3 className="text-base font-semibold text-ink-primary">Activity</h3>
          <span className="flex items-center gap-3">
            {filterButton}
            <button type="button" onClick={() => fold(true)} aria-expanded aria-label="Fold activity away"
              className="hit44 grid h-6 w-6 place-items-center rounded text-ink-tertiary hover:text-ink-primary">
              <M n="chevron_right" c="text-xl" />
            </button>
          </span>
        </div>
        {filterMenu}
        {top}
      </div>
      <div className="px-6 pb-6">{body}</div>
    </aside>
  );
}
