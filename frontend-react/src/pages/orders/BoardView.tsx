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

const tagCls = "inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-xs font-semibold border";
function ageTag(hours?: number) {
  if (!hours || hours < 24) return null;
  const days = Math.floor(hours / 24);
  const tone = days >= 3 ? "bg-rose-50 text-rose-700 border-rose-200" : days >= 2 ? "bg-amber-50 text-amber-800 border-amber-200" : "bg-slate-100 text-ink-secondary border-slate-200";
  return <span className={`${tagCls} ${tone}`} title={`In this status for ${days} day${days === 1 ? "" : "s"}`}><M n="schedule" c="text-xs" />{days} day{days === 1 ? "" : "s"}</span>;
}

export default function BoardView({ statuses, rows, countFor, norm, tags, onOpen, onStatusChange }: BoardViewProps) {
  const [drag, setDrag] = useState<string | null>(null);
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

  const card = (o: Order) => (
    <div key={o.id} draggable={groupBy === "status"} onDragStart={(e) => { e.dataTransfer?.setData("text/plain", o.id); setDrag(o.id); }} onDragEnd={() => setDrag(null)} {...clickable(() => onOpen(o))}
      className={`bg-white rounded-xl border shadow-clay-sm p-3 hover:border-primary/40 transition-colors ${groupBy === "status" ? "cursor-grab active:cursor-grabbing" : "cursor-pointer"} ${o.parts_blocked ? "border-amber-300" : "border-slate-200/80"} ${drag === o.id ? "opacity-50" : ""}`}>
      <div className="flex items-center justify-between gap-2 mb-1">
        <span className="inline-flex items-center gap-1 font-medium tabular-nums text-primary text-xs">{o.order_number || o.id}{(o.priority || 0) >= 1 && <span role="img" aria-label="Urgent" title="Urgent"><M n="flag" c="text-sm text-rose-600" /></span>}</span>
        <button type="button" data-board-status={o.id} aria-expanded={statusMenu === o.id} aria-label={`Change status of ${o.order_number || "this job"}, now ${statusOf(o)?.name || o.status}`}
          onClick={(e) => { e.stopPropagation(); setStatusMenu(statusMenu === o.id ? null : o.id); }} className="min-w-0 rounded-full hover:ring-2 hover:ring-primary/20">
          {statusPill(o.status, statusOf(o), true)}
        </button>
      </div>
      {showImage && assets && o.device_image_url && <AuthedImage src={o.device_image_url} alt="" className="w-full h-20 object-cover rounded-lg mb-1.5" />}
      <div className="flex items-center gap-2"><Avatar name={o.client?.name} size={22} /><span className="text-xs font-semibold text-ink-primary truncate">{o.client?.name || NO_CUSTOMER}</span></div>
      <div className="text-xs text-ink-secondary truncate">{deviceName(o.device) === "—" ? "" : deviceName(o.device)}</div>
      <div className="mt-1.5 flex items-center gap-1 flex-wrap empty:hidden">
        {tags(o)}{ageTag(o.status_age_hours)}
        {o.parts_blocked && <span className={`${tagCls} bg-amber-50 text-amber-800 border-amber-200`}><M n="inventory_2" c="text-xs" />Needs parts</span>}
      </div>
      {o.scheduled_for && <div className="mt-1 text-xs text-ink-tertiary">Scheduled {fmtDay(o.scheduled_for)}</div>}
      <div className="mt-1.5 flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs text-ink-tertiary min-w-0">{o.assigned_to?.name && <Avatar personId={o.assigned_to.id} name={o.assigned_to.name} size={18} />}<span className="truncate">{techOf(o)}</span></span>
        <span className="tabular-nums font-semibold text-ink-primary text-xs">{money(o.total)}</span>
      </div>
    </div>
  );
  const colCls = "flex-1 min-w-[220px] bg-slate-50/70 rounded-2xl border border-slate-200/70 flex flex-col max-h-[calc(100vh-360px)]";
  const headCls = "px-3 py-2.5 flex items-center justify-between gap-2 border-b border-slate-200/70";
  const optCls = "flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-xs font-medium text-ink-primary";

  return (
    <div>
      <div className="flex items-center gap-2 mb-3">
        <button type="button" data-board-menu aria-expanded={gearOpen} aria-label="Board settings" title="Board settings" onClick={() => setGearOpen(!gearOpen)} className="hit44 w-8 h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 flex items-center justify-center text-ink-secondary"><M n="settings" c="text-base" /></button>
        <span className="text-xs font-semibold text-ink-secondary">Grouped by {groupBy === "tech" ? "technician" : "status"}</span>
        {hiddenTechs.length > 0 && <button type="button" onClick={() => setHiddenTechs([])} className="text-xs font-semibold text-primary hover:underline">Show all technicians</button>}
      </div>
      {gearOpen && (
        <FloatingMenu anchorSel="[data-board-menu]" onClose={() => setGearOpen(false)}>
          <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">Group by</div>
          <label className={optCls}><input type="radio" name="board-group" checked={groupBy === "status"} onChange={() => setGroupBy("status")} className="accent-primary" />Status</label>
          <label className={optCls}><input type="radio" name="board-group" checked={groupBy === "tech"} onChange={() => setGroupBy("tech")} className="accent-primary" />Technician</label>
          {techs.length > 0 && <>
            <div className="border-t border-slate-100 my-1" />
            <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">Show technicians</div>
            {techs.map((name) => (
              <label key={name} className={optCls}>
                <input type="checkbox" checked={!hiddenTechs.includes(name)} onChange={() => setHiddenTechs(hiddenTechs.includes(name) ? hiddenTechs.filter((t) => t !== name) : [...hiddenTechs, name])} />{name}
              </label>
            ))}
          </>}
          {assets && <div className="border-t border-slate-100 my-1" />}
          {assets && <label className={optCls}><input type="checkbox" checked={showImage} onChange={(e) => setShowImage(e.target.checked)} />Show device photos</label>}
        </FloatingMenu>
      )}
      <div className="flex gap-3 overflow-x-auto pb-2">
        {groupBy === "tech" ? techs.filter((t) => !hiddenTechs.includes(t)).map((name) => {
          const cards = shown.filter((o) => techOf(o) === name);
          return (
            <div key={name} className={colCls}>
              <div className={headCls}>
                <span className="flex items-center gap-1.5 min-w-0 text-xs font-semibold text-ink-primary"><Avatar personId={cards[0]?.assigned_to?.id} name={name === NOBODY ? "" : name} size={24} /><span className="truncate">{name}</span></span>
                <span className="text-xs font-semibold text-ink-tertiary tabular-nums">{cards.length}</span>
              </div>
              <div className="p-2 space-y-2 overflow-y-auto">{cards.map(card)}</div>
            </div>
          );
        }) : statuses.map((s) => {
          const key = s.key || norm(s.name);
          const cards = shown.filter((o) => norm(o.status) === key);
          const held = rows.filter((o) => norm(o.status) === key).length;
          const n = countFor(key);
          const over = !!s.wip_limit && n > s.wip_limit;
          return (
            <div key={s.id} onDragOver={(e) => e.preventDefault()} onDrop={() => { if (drag) { onStatusChange(drag, key); setDrag(null); } }} className={colCls}>
              <div className={headCls}>
                {statusPill(key, s, true)}
                <span className={`text-xs font-semibold tabular-nums ${over ? "text-rose-700" : "text-ink-tertiary"}`}>{s.wip_limit ? `${n} of ${s.wip_limit}` : n}</span>
              </div>
              {over && <div className="px-3 py-1 bg-rose-50 border-b border-rose-200 text-xs font-semibold text-rose-700 flex items-center gap-1"><M n="warning" c="text-xs" />Over WIP limit</div>}
              <div className="p-2 space-y-2 overflow-y-auto">
                {cards.length === 0 && <div className="text-xs text-ink-tertiary px-2 py-4 text-center">Drop here</div>}
                {cards.map(card)}
                {held > 0 && held < n && <div className="text-xs text-ink-tertiary px-2 py-1 text-center">Newest {held} of {n}. The table shows them all.</div>}
              </div>
            </div>
          );
        })}
      </div>
      {menuJob && (
        <FloatingMenu key={menuJob.id} anchorSel={`[data-board-status="${menuJob.id}"]`} onClose={() => setStatusMenu(null)} width={208}>
          <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">Change status</div>
          {statuses.map((s) => {
            const key = s.key || norm(s.name), now = key === norm(menuJob.status), t = statusTone(key, s);
            return (
              <button key={s.id} disabled={now} onClick={() => { setStatusMenu(null); onStatusChange(menuJob.id, key); }}
                className={`w-full text-left px-2 py-1.5 rounded-lg text-xs font-medium flex items-center gap-2 outline-none ${now ? "text-ink-tertiary cursor-default" : "hover:bg-slate-50 focus:bg-slate-50 text-ink-primary"}`}>
                <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${t.dotCls}`} style={t.dotStyle} />{s.name}{now && <M n="check" c="text-sm text-primary ml-auto" />}
              </button>
            );
          })}
        </FloatingMenu>
      )}
    </div>
  );
}
