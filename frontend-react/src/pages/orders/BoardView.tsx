import { useState, useEffect } from "react";
import { M } from "../../components/Shell";
import { Order, deviceName, money } from "./types";
import { clickable } from "../../lib/clickable";
import WODrawer from "./WODrawer";

type Status = { id: string; name?: string; key?: string; status_group?: string; color?: string };
type BoardViewProps = {
  statuses: Status[];
  rows: Order[];
  boardCounts: Record<string, number>;
  wipData?: Record<string, { limit?: number | null; over?: boolean }>;
  pill: (status?: string, st?: Status) => React.ReactNode;
  PILL: Record<string, [string, string]>;
  norm: (s?: string) => string;
  onStatusChange: (id: string, key: string) => void;
  onRefetch: () => void;
};

function agingBadge(hours?: number) {
  if (!hours || hours < 24) return null;
  const days = Math.floor(hours / 24);
  const color = days >= 3 ? "bg-red-50 text-red-600 border-red-200" : days >= 2 ? "bg-amber-50 text-amber-600 border-amber-200" : "bg-slate-100 text-ink-secondary border-slate-200";
  return <span className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[10px] font-semibold border ${color}`}><M n="schedule" c="text-[10px]" />{days}d</span>;
}

const GROUP_KEY = "ros_board_group";
const HIDDEN_TECHS_KEY = "ros_board_hidden_techs";
const SHOW_IMAGE_KEY = "ros_board_show_image";

export default function BoardView({ statuses, rows, boardCounts, wipData = {}, pill, PILL, norm, onStatusChange, onRefetch }: BoardViewProps) {
  const [drag, setDrag] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<"status" | "tech">(() => {
    try { const v = localStorage.getItem(GROUP_KEY); if (v === "tech") return "tech"; } catch {}
    return "status";
  });
  const [gearOpen, setGearOpen] = useState(false);
  const [slideOrder, setSlideOrder] = useState<Order | null>(null);
  const [statusMenu, setStatusMenu] = useState<{ orderId: string; rect: DOMRect } | null>(null);
  const [hiddenTechs, setHiddenTechs] = useState<Set<string>>(() => {
    try { const v = localStorage.getItem(HIDDEN_TECHS_KEY); if (v) return new Set(JSON.parse(v)); } catch {}
    return new Set();
  });
  const [showImage, setShowImage] = useState(() => {
    try { return localStorage.getItem(SHOW_IMAGE_KEY) === "true"; } catch { return false; }
  });

  useEffect(() => {
    try { localStorage.setItem(GROUP_KEY, groupBy); } catch {}
  }, [groupBy]);

  useEffect(() => {
    try { localStorage.setItem(HIDDEN_TECHS_KEY, JSON.stringify([...hiddenTechs])); } catch {}
  }, [hiddenTechs]);

  useEffect(() => {
    try { localStorage.setItem(SHOW_IMAGE_KEY, String(showImage)); } catch {}
  }, [showImage]);

  const toggleTech = (key: string) => {
    setHiddenTechs((prev) => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  };

  const allTechKeys = Array.from(new Set(rows.map((o) => o.assigned_to?.name || "Unassigned"))).sort();

  const countFor = (key: string) => Object.entries(boardCounts).reduce((n, [k, v]) => n + (norm(k) === key ? v : 0), 0);

  const StatusDropdown = ({ orderId, currentStatus }: { orderId: string; currentStatus?: string }) => {
    const current = norm(currentStatus);
    return (
      <div className="fixed inset-0 z-50" onClick={() => setStatusMenu(null)}>
        <div className="absolute bg-white border border-slate-200 rounded-xl shadow-drawer py-1 w-44"
          style={statusMenu ? { top: Math.min(statusMenu.rect.bottom + 4, window.innerHeight - 260), left: statusMenu.rect.left } : undefined}
          onClick={(e) => e.stopPropagation()}>
          <div className="text-[11px] font-bold text-ink-tertiary px-3 py-1.5">Change status</div>
          {statuses.map((s) => {
            const key = s.key || norm(s.name);
            const isActive = key === current;
            const [, dot] = PILL[key] || ["bg-slate-100 text-slate-700", "bg-slate-500"];
            return (
              <button key={s.id} disabled={isActive}
                onClick={() => { onStatusChange(orderId, key); setStatusMenu(null); }}
                className={`w-full text-left px-3 py-1.5 text-xs font-medium flex items-center gap-2 ${isActive ? "bg-slate-50 text-ink-tertiary cursor-default" : "hover:bg-slate-50 text-ink-primary"}`}>
                <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${dot}`} />
                {s.name}
                {isActive && <M n="check" c="text-sm text-primary ml-auto" />}
              </button>
            );
          })}
        </div>
      </div>
    );
  };

  const GearMenu = () => (
    <div className="flex items-center gap-2 mb-3">
      <div className="relative">
        <button onClick={() => setGearOpen((o) => !o)} className="w-8 h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 flex items-center justify-center text-ink-secondary" aria-label="Board settings"><M n="settings" c="text-base" /></button>
        {gearOpen && (
          <div className="absolute left-0 top-10 z-30 w-56 bg-white border border-slate-200 rounded-xl shadow-drawer p-2" onMouseLeave={() => setGearOpen(false)}>
            <div className="text-[11px] font-bold text-ink-tertiary px-2 py-1">Group by</div>
            <label className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-xs font-medium text-ink-primary">
              <input type="radio" name="board-group" checked={groupBy === "status"} onChange={() => setGroupBy("status")} className="accent-primary" />Status
            </label>
            <label className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-xs font-medium text-ink-primary">
              <input type="radio" name="board-group" checked={groupBy === "tech"} onChange={() => setGroupBy("tech")} className="accent-primary" />Technician
            </label>
            {allTechKeys.length > 0 && (
              <>
                <div className="border-t border-slate-200/70 my-1.5" />
                <div className="text-[11px] font-bold text-ink-tertiary px-2 py-1">Show technicians</div>
                {allTechKeys.map((name) => (
                  <label key={name} className="flex items-center gap-2 px-2 py-1 rounded-lg hover:bg-slate-50 cursor-pointer text-xs text-ink-primary">
                    <input type="checkbox" checked={!hiddenTechs.has(name)} onChange={() => toggleTech(name)} className="accent-primary rounded w-3.5 h-3.5" />{name}
                  </label>
                ))}
              </>
            )}
            <div className="border-t border-slate-200/70 my-1.5" />
            <label className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer text-xs text-ink-primary">
              <input type="checkbox" checked={showImage} onChange={(e) => setShowImage(e.target.checked)} className="accent-primary rounded w-3.5 h-3.5" />Display device image
            </label>
          </div>
        )}
      </div>
      <span className="text-xs font-semibold text-ink-secondary">Grouped by {groupBy === "tech" ? "technician" : "status"}</span>
    </div>
  );

  if (groupBy === "tech") {
    const techMap = new Map<string, { id: string; name: string; cards: Order[] }>();
    rows.forEach((o) => {
      const tname = o.assigned_to?.name || "Unassigned";
      const key = o.assigned_to?.name ? tname : "__unassigned";
      if (!techMap.has(key)) techMap.set(key, { id: key, name: tname, cards: [] });
      techMap.get(key)!.cards.push(o);
    });
    const unassigned = techMap.get("__unassigned");
    const techs = [...techMap.entries()].filter(([k]) => k !== "__unassigned" && !hiddenTechs.has(techMap.get(k)!.name)).sort((a, b) => a[1].name.localeCompare(b[1].name));
    if (unassigned && !hiddenTechs.has("Unassigned")) techs.push(["__unassigned", unassigned]);

    return (
      <>
        <GearMenu />
        <div className="flex gap-3 overflow-x-auto pb-2">
          {techs.map(([key, { name, cards }]) => (
            <div key={key} className="w-64 flex-shrink-0 bg-slate-50/70 rounded-2xl border border-slate-200/70 flex flex-col max-h-[calc(100vh-320px)]">
              <div className="px-3 py-2.5 flex items-center justify-between border-b border-slate-200/70">
                <span className="flex items-center gap-1.5 text-xs font-bold text-ink-primary">
                  <span className="w-6 h-6 rounded-full bg-primary/10 text-primary text-[11px] font-bold flex items-center justify-center flex-shrink-0">{(name || "?")[0].toUpperCase()}</span>
                  {name}
                </span>
                <span className="text-[11px] font-bold text-ink-tertiary">{cards.length}</span>
              </div>
              <div className="p-2 space-y-2 overflow-y-auto">
                {cards.length === 0 && <div className="text-[11px] text-ink-tertiary px-2 py-4 text-center">No orders</div>}
                {cards.map((o) => (
                  <div key={o.id} {...clickable(() => setSlideOrder(o))}
                    className="bg-white rounded-xl border border-slate-200/80 shadow-clay-sm p-3 cursor-pointer hover:border-primary/40 transition-colors">
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-mono font-bold text-primary text-xs">{o.order_number || o.id}</span>
                      <button onClick={(e) => { e.stopPropagation(); setStatusMenu({ orderId: o.id, rect: (e.currentTarget as HTMLElement).getBoundingClientRect() }); }}
                        className="hover:ring-2 hover:ring-primary/20 rounded-full transition-shadow">
                        {pill(o.status, statuses.find((s) => norm(s.key || s.name) === norm(o.status)))}
                      </button>
                    </div>
                    {showImage && (o.device as any)?.photo_url && <img src={(o.device as any).photo_url} alt="" className="w-full h-20 object-cover rounded-lg mb-1.5" />}
                    <div className="text-xs font-bold text-ink-primary truncate">{o.client?.name || "Walk-in"}</div>
                    <div className="text-[11px] text-ink-secondary truncate">{deviceName(o.device)}</div>
                    <div className="mt-1.5 flex items-center justify-between">
                      <span className="text-[11px] text-ink-tertiary">{o.scheduled_for ? new Date(o.scheduled_for).toLocaleDateString() : ""}</span>
                      <span className="tabular-nums font-bold text-ink-primary text-xs">{money(o.total)}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
        {statusMenu && <StatusDropdown orderId={statusMenu.orderId} currentStatus={rows.find((o) => o.id === statusMenu.orderId)?.status} />}
        {slideOrder && <WODrawer order={slideOrder} onClose={() => setSlideOrder(null)} onChanged={onRefetch} />}
      </>
    );
  }

  // Status grouping (default)
  return (
    <>
      <GearMenu />
      <div className="flex gap-3 overflow-x-auto pb-2">
        {statuses.map((s) => {
          const key = s.key || norm(s.name);
          const cards = rows.filter((o) => norm(o.status) === key && !hiddenTechs.has(o.assigned_to?.name || "Unassigned"));
          const n = countFor(key);
          const [cls, dot] = PILL[key] || ["bg-slate-100 text-slate-700", "bg-slate-500"];
          return (
            <div key={s.id}
              onDragOver={(e) => e.preventDefault()}
              onDrop={() => { if (drag) { onStatusChange(drag, key); setDrag(null); } }}
              className="w-64 flex-shrink-0 bg-slate-50/70 rounded-2xl border border-slate-200/70 flex flex-col max-h-[calc(100vh-320px)]">
              <div className="px-3 py-2.5 flex items-center justify-between border-b border-slate-200/70">
                <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold inline-flex items-center gap-1 ${cls}`}><span className={`w-1.5 h-1.5 rounded-full ${dot}`} />{s.name}</span>
                <span className="flex items-center gap-1.5">
                  {wipData[key]?.limit ? <span className={`text-[10px] font-bold tabular-nums ${wipData[key]?.over ? "text-red-600" : "text-ink-tertiary"}`}>{n}/{wipData[key].limit}</span> : <span className="text-[11px] font-bold text-ink-tertiary">{n}</span>}
                </span>
              </div>
              {wipData[key]?.over && <div className="px-3 py-1 bg-red-50 border-b border-red-200 text-[10px] font-semibold text-red-600 flex items-center gap-1"><M n="warning" c="text-xs" />Over WIP limit</div>}
              <div className="p-2 space-y-2 overflow-y-auto">
                {cards.length === 0 && <div className="text-[11px] text-ink-tertiary px-2 py-4 text-center">Drop here</div>}
                {cards.map((o) => (
                  <div key={o.id} draggable onDragStart={() => setDrag(o.id)} onDragEnd={() => setDrag(null)} {...clickable(() => setSlideOrder(o))}
                    className={`bg-white rounded-xl border shadow-clay-sm p-3 cursor-grab active:cursor-grabbing hover:border-primary/40 transition-colors ${o.parts_blocked ? "border-amber-300 bg-amber-50/30" : "border-slate-200/80"} ${drag === o.id ? "opacity-50" : ""}`}>
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-mono font-bold text-primary text-xs">{o.order_number || o.id}</span>
                      <button onClick={(e) => { e.stopPropagation(); e.preventDefault(); setStatusMenu({ orderId: o.id, rect: (e.currentTarget as HTMLElement).getBoundingClientRect() }); }}
                        className="hover:ring-2 hover:ring-primary/20 rounded-full transition-shadow">
                        {pill(o.status, statuses.find((st) => norm(st.key || st.name) === norm(o.status)))}
                      </button>
                    </div>
                    {showImage && (o.device as any)?.photo_url && <img src={(o.device as any).photo_url} alt="" className="w-full h-20 object-cover rounded-lg mb-1.5" />}
                    <div className="text-xs font-bold text-ink-primary truncate">{o.client?.name || "Walk-in"}</div>
                    <div className="text-[11px] text-ink-secondary truncate">{deviceName(o.device)}</div>
                    <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
                      {agingBadge(o.status_age_hours)}
                      {o.parts_blocked && <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[10px] font-semibold border bg-amber-50 text-amber-700 border-amber-200"><M n="inventory_2" c="text-[10px]" />Parts</span>}
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="text-[11px] text-ink-tertiary">{o.assigned_to?.name || "Unassigned"}</span>
                      <span className="tabular-nums font-bold text-ink-primary text-xs">{money(o.total)}</span>
                    </div>
                  </div>
                ))}
                {cards.length > 0 && cards.length < n && <div className="text-[11px] text-ink-tertiary px-2 py-1 text-center">Newest {cards.length} of {n}. The table shows them all.</div>}
              </div>
            </div>
          );
        })}
      </div>
      {statusMenu && <StatusDropdown orderId={statusMenu.orderId} currentStatus={rows.find((o) => o.id === statusMenu.orderId)?.status} />}
      {slideOrder && <WODrawer order={slideOrder} onClose={() => setSlideOrder(null)} onChanged={onRefetch} />}
    </>
  );
}
