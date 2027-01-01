// The work order board: a column per status (or technician), in the inquiry pipeline's look. A job moves by
// dragging its card, or from the card's menu (keyboard and phone).
import { NO_CUSTOMER } from "../../lib/noCustomer";
import { useState, type ReactNode } from "react";
import { M } from "../../components/Shell";
import AuthedImage from "../../components/AuthedImage";
import FloatingMenu from "../../components/FloatingMenu";
import { fmtDay } from "../../lib/serverTime";
import { clickable } from "../../lib/clickable";
import { Order, deviceName, money } from "./types";
import { Avatar, statusPill, statusTone } from "./look";
import { useAssets } from "../../hooks/useAssets";
import { controlClass } from "../../components/ControlButton";

type Status = { id: string; name?: string; key?: string; status_group?: string; color?: string; wip_limit?: number | null };
type BoardViewProps = {
  statuses: Status[];
  rows: Order[];
  /** True number of jobs in a status; the board only carries the newest open ones. */
  countFor: (key: string) => number;
  norm: (s?: string) => string;
  /** Stalled and Part arrived tags. */
  tags: (o: Order) => ReactNode;
  onOpen: (o: Order) => void;
  onStatusChange: (id: string, key: string) => void;
  /** May this person change a job's status? Without it cards only open. */
  canMove?: boolean;
};

const GROUP_KEY = "ros_board_group";
const HIDDEN_TECHS_KEY = "ros_board_hidden_techs";
const SHOW_IMAGE_KEY = "ros_board_show_image";
const NOBODY = "Unassigned";

function useStored<T>(key: string, fallback: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try { const s = localStorage.getItem(key); return s ? JSON.parse(s) : fallback; } catch { return fallback; }
  });
  return [v, (next) => { setV(next); try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* private window */ } }];
}

function ageText(hours?: number) {
  if (!hours || hours < 24) return null;
  const days = Math.floor(hours / 24), text = `${days} day${days === 1 ? "" : "s"}`;
  return <span className={`tabular-nums ${days >= 3 ? "font-medium text-rose-700" : days >= 2 ? "font-medium text-amber-800" : ""}`} title={`In this status for ${text}`}>{text}</span>;
}

export default function BoardView({ statuses, rows, countFor, norm, tags, onOpen, onStatusChange, canMove = true }: BoardViewProps) {
  const [drag, setDrag] = useState<Order | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useStored<"status" | "tech">(GROUP_KEY, "status");
  const [hiddenTechs, setHiddenTechs] = useStored<string[]>(HIDDEN_TECHS_KEY, []);
  const [showImage, setShowImage] = useStored(SHOW_IMAGE_KEY, false);
  const [gearOpen, setGearOpen] = useState(false);
  const assets = useAssets();
  const [statusMenu, setStatusMenu] = useState<string | null>(null);   // the job whose status menu is open

  const techOf = (o: Order) => o.assigned_to?.name || NOBODY;
  const shown = rows.filter((o) => !hiddenTechs.includes(techOf(o)));
  // Unassigned goes last, everyone else by name.
  const techs = [...new Set([...rows.map(techOf), ...hiddenTechs])].sort((a, b) => a === NOBODY ? 1 : b === NOBODY ? -1 : a.localeCompare(b));
  const statusOf = (o: Order) => statuses.find((s) => norm(s.key || s.name) === norm(o.status));
  const menuJob = rows.find((o) => o.id === statusMenu);

  const byStatus = groupBy === "status", draggable = byStatus && canMove;

  const card = (o: Order) => {
    const device = deviceName(o.device) === "—" ? "" : deviceName(o.device);
    const menu = { "data-board-status": o.id, "aria-haspopup": "menu" as const, "aria-expanded": statusMenu === o.id, "aria-label": `Change status of ${o.order_number || "this job"}, now ${statusOf(o)?.name || o.status}`,
      onClick: (e: React.MouseEvent) => { e.stopPropagation(); setStatusMenu(statusMenu === o.id ? null : o.id); } };
    return (
      <div key={o.id} {...clickable(() => onOpen(o))} draggable={draggable}
        onDragStart={(e) => { if (e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", o.id); } setStatusMenu(null); setDrag(o); }}
        onDragEnd={() => { setDrag(null); setOver(null); }}
        className={`rounded-lg bg-white p-3.5 text-left shadow-control transition-colors hover:bg-slate-50 ${draggable ? "cursor-grab active:cursor-grabbing" : "cursor-pointer"} ${drag?.id === o.id ? "opacity-40" : ""}`}>
        <div className="flex items-start gap-2">
          <span className={`min-w-0 flex-1 truncate text-sm font-medium ${o.client?.name ? "text-ink-primary" : "text-ink-secondary"}`}>{o.client?.name || NO_CUSTOMER}</span>
          {(o.priority || 0) >= 1 && <span role="img" aria-label="Urgent" title="Urgent" className="grid h-5 shrink-0 place-items-center"><M n="flag" c="text-sm text-rose-600" /></span>}
          {/* The column already says the status; by technician the card has to. */}
          {!byStatus && !canMove && statusPill(o.status, statusOf(o), true)}
          {!byStatus && canMove && <button type="button" {...menu} className="hit44 flex min-w-0 shrink-0 rounded-full hover:ring-2 hover:ring-primary/20">{statusPill(o.status, statusOf(o), true)}</button>}
          {byStatus && canMove && <button type="button" {...menu} title="Move to" className="hit44 -mr-1.5 -mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="more_horiz" c="text-base" /></button>}
        </div>
        <p className="truncate text-label text-ink-secondary"><span className="font-medium tabular-nums text-primary">{o.order_number || o.id}</span>{device && <span className="ml-2">{device}</span>}</p>
        {showImage && assets && o.device_image_url && <AuthedImage src={o.device_image_url} alt="" className="mt-2 h-20 w-full rounded-md object-cover" />}
        <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-ink-tertiary empty:hidden">
          {tags(o)}{ageText(o.status_age_hours)}
          {o.parts_blocked && <span className="font-medium text-amber-800">Needs parts</span>}
          {o.scheduled_for && <span>Scheduled {fmtDay(o.scheduled_for)}</span>}
        </div>
        <div className="mt-2.5 flex items-center justify-between gap-2 text-xs text-ink-tertiary">
          {byStatus && <span className="flex min-w-0 items-center gap-1.5">{o.assigned_to?.name && <Avatar personId={o.assigned_to.id} name={o.assigned_to.name} size={18} />}<span className="truncate">{techOf(o)}</span></span>}
          <span className="ml-auto text-label font-medium tabular-nums text-ink-primary">{money(o.total)}</span>
        </div>
      </div>
    );
  };
  // The pipeline's column: a soft track as tall as the screen allows, its cards scrolling inside.
  const colCls = "flex h-[max(420px,calc(100vh-340px))] w-[82vw] shrink-0 flex-col rounded-lg transition-colors sm:w-auto sm:min-w-[260px] sm:flex-1 sm:basis-0";
  const headCls = "flex h-11 shrink-0 items-center justify-between gap-2 px-3.5";
  const listCls = "min-h-0 flex-1 space-y-2.5 overflow-y-auto px-2.5 pb-2.5 pt-px";
  const optCls = "flex min-h-[34px] cursor-pointer items-center gap-2 rounded-md px-2.5 text-sm font-medium text-ink-primary hover:bg-slate-50 max-sm:min-h-[44px]";
  const menuHead = "px-2.5 py-1 text-label text-ink-tertiary";

  return (
    <div>
      <div className="mb-3.5 flex items-center gap-2.5">
        <button type="button" data-board-menu aria-expanded={gearOpen} aria-label="Board settings" title="Board settings" onClick={() => setGearOpen(!gearOpen)} className={controlClass("plain", gearOpen, "w-[34px] !px-0 max-sm:h-11 max-sm:w-11")}><M n="settings" c="text-base" /></button>
        <span className="text-label text-ink-secondary">Grouped by {groupBy === "tech" ? "technician" : "status"}</span>
        {hiddenTechs.length > 0 && <button type="button" onClick={() => setHiddenTechs([])} className="hit44 text-label font-medium text-primary hover:underline">Show all technicians</button>}
      </div>
      {gearOpen && (
        <FloatingMenu anchorSel="[data-board-menu]" onClose={() => setGearOpen(false)}>
          <div className={menuHead}>Group by</div>
          <label className={optCls}><input type="radio" name="board-group" checked={groupBy === "status"} onChange={() => setGroupBy("status")} className="accent-primary" />Status</label>
          <label className={optCls}><input type="radio" name="board-group" checked={groupBy === "tech"} onChange={() => setGroupBy("tech")} className="accent-primary" />Technician</label>
          {techs.length > 0 && <>
            <div className="my-1 border-t border-hairline" />
            <div className={menuHead}>Show technicians</div>
            {techs.map((name) => (
              <label key={name} className={optCls}>
                <input type="checkbox" checked={!hiddenTechs.includes(name)} onChange={() => setHiddenTechs(hiddenTechs.includes(name) ? hiddenTechs.filter((t) => t !== name) : [...hiddenTechs, name])} />{name}
              </label>
            ))}
          </>}
          {assets && <div className="my-1 border-t border-hairline" />}
          {assets && <label className={optCls}><input type="checkbox" checked={showImage} onChange={(e) => setShowImage(e.target.checked)} />Show device photos</label>}
        </FloatingMenu>
      )}
      <div className="flex gap-4 overflow-x-auto pb-2">
        {groupBy === "tech" ? techs.filter((t) => !hiddenTechs.includes(t)).map((name) => {
          const cards = shown.filter((o) => techOf(o) === name);
          return (
            <section key={name} aria-label={name} className={`${colCls} bg-slate-100/70`}>
              <div className={headCls}>
                <span className="flex items-center gap-1.5 min-w-0 text-sm font-medium text-ink-primary"><Avatar personId={cards[0]?.assigned_to?.id} name={name === NOBODY ? "" : name} size={24} /><span className="truncate">{name}</span></span>
                <span className="text-label tabular-nums text-ink-tertiary">{cards.length}</span>
              </div>
              <div className={listCls}>{cards.map(card)}</div>
            </section>
          );
        }) : statuses.map((s) => {
          const key = s.key || norm(s.name);
          const cards = shown.filter((o) => norm(o.status) === key);
          const held = rows.filter((o) => norm(o.status) === key).length;
          const n = countFor(key);
          const full = !!s.wip_limit && n > s.wip_limit;
          const can = !!drag && norm(drag.status) !== key, on = can && over === key;
          return (
            <section key={s.id} aria-label={s.name || key}
              onDragOver={(e) => { if (!drag) return; e.preventDefault(); if (over !== key) setOver(key); }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver((k) => (k === key ? null : k)); }}
              onDrop={(e) => { e.preventDefault(); const o = drag; setDrag(null); setOver(null); if (o && can) onStatusChange(o.id, key); }}
              className={`${colCls} ${on ? "bg-blue-100 ring-2 ring-inset ring-primary" : can ? "bg-blue-50" : "bg-slate-100/70"}`}>
              <div className={headCls}>
                {statusPill(key, s, true)}
                <span className={`text-label tabular-nums ${full ? "font-medium text-rose-700" : "text-ink-tertiary"}`}>{s.wip_limit ? `${n} of ${s.wip_limit}` : n}</span>
              </div>
              {full && <p className="px-3.5 pb-2 text-xs font-medium text-rose-700">Over WIP limit</p>}
              <div className={listCls}>
                {/* Finished jobs are counted but not carried by the board. */}
                {cards.length === 0 && <p className="px-1 py-3 text-label text-ink-tertiary">{can ? "Drop here" : held === 0 && n > 0 ? `The table shows ${n === 1 ? "this job" : `these ${n} jobs`}.` : "Nothing here"}</p>}
                {cards.map(card)}
                {held > 0 && held < n && <p className="px-1 py-1 text-xs text-ink-tertiary">Newest {held} of {n}. The table shows them all.</p>}
              </div>
            </section>
          );
        })}
      </div>
      {menuJob && (
        <FloatingMenu key={menuJob.id} anchorSel={`[data-board-status="${menuJob.id}"]`} onClose={() => setStatusMenu(null)} width={208} align="end" label="Change status">
          <div className={menuHead}>Change status</div>
          {statuses.map((s) => {
            const key = s.key || norm(s.name), now = key === norm(menuJob.status), t = statusTone(key, s);
            return (
              <button key={s.id} disabled={now} onClick={() => { setStatusMenu(null); onStatusChange(menuJob.id, key); }}
                className={`flex h-[34px] w-full items-center gap-2 rounded-md px-2.5 text-left text-sm font-medium outline-none max-sm:h-11 ${now ? "text-ink-tertiary cursor-default" : "hover:bg-slate-50 focus:bg-slate-50 text-ink-primary"}`}>
                <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${t.dotCls}`} style={t.dotStyle} />{s.name}{now && <M n="check" c="text-sm text-primary ml-auto" />}
              </button>
            );
          })}
        </FloatingMenu>
      )}
    </div>
  );
}
