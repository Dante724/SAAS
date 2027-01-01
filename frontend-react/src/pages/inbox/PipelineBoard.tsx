// The inquiries pipeline: one column per stage, filling the screen. A card moves by dragging it, or
// from its menu (keyboard and phone). What the move does is the page's business (onMove).
import { useState } from "react";
import { M } from "../../components/Shell";
import FloatingMenu from "../../components/FloatingMenu";
import { clickable } from "../../lib/clickable";
import { statusPill, type StatusLook } from "../orders/look";
import { callsLabel, channelLabel, deviceLine, fmt, nextStages, sla, SRC_ICON, type Column, type Lead } from "./inquiries";

// Won is the shop's green and lost its grey, as on the work order.
const TONE: Record<string, string> = { new: "new", in_progress: "waiting_parts", won: "ready", lost: "delivered" };
export const stagePill = (key: string, name: string) => statusPill(TONE[key] || "delivered", { name } as StatusLook, true);

type Rights = { edit: boolean; estimate: boolean };

export default function PipelineBoard({ cols, rights, onOpen, onMove }: {
  cols: Column[]; rights: Rights; onOpen: (l: Lead) => void; onMove: (l: Lead, stage: string) => void;
}) {
  const [drag, setDrag] = useState<Lead | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [menuFor, setMenuFor] = useState<Lead | null>(null);
  const targets = drag ? nextStages(drag, rights) : [];
  const nameOf = (key: string) => cols.find((c) => c.key === key)?.label || key;

  const card = (l: Lead) => {
    const moves = nextStages(l, rights).length > 0;
    const due = sla(l), late = due?.label === "Overdue", calls = callsLabel(l);
    const what = [l.lead_type, deviceLine(l)].filter(Boolean).join(", ");
    return (
      <div key={l.id} {...clickable(() => onOpen(l))} draggable={moves}
        onDragStart={(e) => { if (e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", l.id); } setMenuFor(null); setDrag(l); }}
        onDragEnd={() => { setDrag(null); setOver(null); }}
        className={`group rounded-lg bg-white p-3.5 text-left shadow-control transition-colors hover:bg-slate-50 ${moves ? "cursor-grab active:cursor-grabbing" : "cursor-pointer"} ${drag?.id === l.id ? "opacity-40" : ""}`}>
        <div className="flex items-start gap-2">
          <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink-primary">{l.name || "Inquiry"}</span>
          {l.converted_order_number && <span className="text-label font-medium tabular-nums text-primary">{l.converted_order_number}</span>}
          {moves && (
            <button type="button" data-inquiry-move={l.id} aria-haspopup="menu" aria-expanded={menuFor?.id === l.id} aria-label={`Move ${l.name || "inquiry"} to another stage`} title="Move to"
              onClick={(e) => { e.stopPropagation(); setMenuFor(menuFor?.id === l.id ? null : l); }}
              className="hit44 -mr-1.5 -mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="more_horiz" c="text-base" /></button>
          )}
        </div>
        {what && <p className="truncate text-label text-ink-secondary">{what}</p>}
        {l.inquiry && <p className="mt-0.5 line-clamp-2 text-label text-ink-secondary">{l.inquiry}</p>}
        <div className="mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-ink-tertiary">
          <span className="inline-flex items-center gap-1"><M n={SRC_ICON[l.source || "other"] || "help"} c="text-sm" />{channelLabel(l.source)}</span>
          {calls && <span className="font-medium text-rose-700">{calls}</span>}
          <span className={`ml-auto tabular-nums ${late ? "font-medium text-rose-700" : due ? "font-medium text-amber-800" : ""}`} title={l.sla_due_at && due ? `Respond by ${fmt(l.sla_due_at)}` : undefined}>{due ? (late ? "Reply overdue" : due.label) : fmt(l.created_at)}</span>
        </div>
      </div>
    );
  };

  return (
    <div className="flex h-full min-w-full gap-4">
      {cols.map((c) => {
        const can = targets.includes(c.key), on = can && over === c.key;
        return (
          <section key={c.key} aria-label={c.label}
            onDragOver={(e) => { if (!drag) return; e.preventDefault(); if (over !== c.key) setOver(c.key); }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver((k) => (k === c.key ? null : k)); }}
            onDrop={(e) => { e.preventDefault(); const l = drag; setDrag(null); setOver(null); if (l) onMove(l, c.key); }}
            className={`flex w-[82vw] shrink-0 flex-col rounded-lg transition-colors sm:w-auto sm:min-w-[260px] sm:flex-1 sm:basis-0 ${on ? "bg-blue-100 ring-2 ring-primary" : can ? "bg-blue-50" : "bg-slate-100/70"}`}>
            <h2 className="flex h-11 shrink-0 items-center justify-between gap-2 px-3.5">
              {stagePill(c.key, c.label)}
              <span className="text-label font-normal tabular-nums text-ink-tertiary">{c.cards.length}</span>
            </h2>
            <div className="min-h-[88px] flex-1 space-y-2.5 overflow-y-auto px-2.5 pb-2.5 pt-px">
              {c.cards.map(card)}
              {c.cards.length === 0 && <p className="px-1 py-3 text-label text-ink-tertiary">{can ? "Drop here" : "Nothing here"}</p>}
            </div>
          </section>
        );
      })}
      {menuFor && (
        <FloatingMenu key={menuFor.id} anchorSel={`[data-inquiry-move="${menuFor.id}"]`} onClose={() => setMenuFor(null)} width={184} align="end" label="Move to">
          <div className="px-2.5 py-1 text-label text-ink-tertiary">Move to</div>
          {nextStages(menuFor, rights).map((k) => (
            <button key={k} type="button" onClick={() => { const l = menuFor; setMenuFor(null); onMove(l, k); }}
              className="flex h-[34px] w-full items-center rounded-md px-2.5 text-left text-sm font-medium text-ink-primary outline-none hover:bg-slate-50 focus:bg-slate-50 max-sm:h-11">{nameOf(k)}</button>
          ))}
        </FloatingMenu>
      )}
    </div>
  );
}
