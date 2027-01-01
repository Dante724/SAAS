import { useId, useMemo, useState } from "react";
import { nextStep } from "../lib/nextStatus";
import { tint, hueText } from "../lib/tint";
import { M } from "./Shell";
import FloatingMenu from "./FloatingMenu";
import { useAssets } from "../hooks/useAssets";

// 144ik/il — status UI, split into two pieces so neither is cramped:
//   <StatusStepper>  — full-width lifecycle band that sits on its own row
//   <StatusControl>  — the compact pill + live SLA + smart picker for the header
// One component drives work orders AND estimates; the record_type it's handed
// decides the statuses, colours and hints.

export type FullStatus = {
  id: string; key: string; name: string; color?: string; status_group?: string;
  sort_order?: number; is_default?: boolean; is_terminal?: boolean;
  triggers_invoice?: boolean; triggers_notification?: boolean; triggers_payment?: boolean;
  locks_edits?: boolean; converts_to_order?: boolean; shows_accept?: boolean;
  time_limit_min?: number | null; moves_asset_to?: string | null;
  require_comment?: boolean; require_payment?: boolean; require_checklist?: boolean;
};

const GROUP_ORDER = ["new", "in_progress", "pending", "ready", "closed", "dropped"];
const GROUP_LABEL: Record<string, string> = {
  new: "New", in_progress: "In progress", pending: "Pending",
  ready: "Ready", closed: "Closed", dropped: "Dropped",
};
const DEFAULT_COLOR = "#64748b";
const tintBg = (hex?: string) => `${hex || DEFAULT_COLOR}1f`;
const tintBorder = (hex?: string) => `${hex || DEFAULT_COLOR}59`;

const fmtDur = (min?: number | null) => {
  if (min == null) return "";
  if (min < 60) return `${Math.round(min)}m`;
  const h = Math.floor(min / 60), m = Math.round(min % 60);
  return m ? `${h}h ${m}m` : `${h}h`;
};

function hint(s: FullStatus, isEstimate?: boolean, assets = true): string {
  const parts: string[] = [];
  if (s.converts_to_order) parts.push("converts to work order");
  if (s.triggers_invoice) parts.push("invoices");
  if (s.triggers_payment) parts.push("needs payment");
  if (s.shows_accept) parts.push(isEstimate ? "customer sign-off" : "customer accept");
  if (s.moves_asset_to && assets) parts.push("moves asset");
  if (s.locks_edits) parts.push("locks edits");
  if (!parts.length && s.time_limit_min) parts.push(`SLA ${fmtDur(s.time_limit_min)}`);
  return parts.slice(0, 2).join(" · ");
}

// ── full-width lifecycle band ──────────────────────────────────────────────
export function StatusStepper({ statuses, currentKey }: { statuses: FullStatus[]; currentKey?: string }) {
  const ordered = useMemo(
    () => [...statuses].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)),
    [statuses],
  );
  const cur = ordered.find((s) => s.key === currentKey) || ordered.find((s) => s.is_default) || ordered[0];
  const curGroupIdx = GROUP_ORDER.indexOf(cur?.status_group || "new");
  const groups = GROUP_ORDER.filter((g) => g !== "dropped" && ordered.some((s) => s.status_group === g));
  const groupColor = (g: string) => ordered.find((s) => s.status_group === g)?.color || DEFAULT_COLOR;
  if (groups.length < 2) return null;

  return (
    <div className="flex w-full select-none">
      {groups.map((g, i) => {
        const gi = GROUP_ORDER.indexOf(g);
        const done = gi < curGroupIdx;
        const current = gi === curGroupIdx;
        const col = groupColor(g);
        const first = i === 0, last = i === groups.length - 1;
        return (
          <div key={g} className="flex-1 flex flex-col items-center">
            <div className="relative flex items-center justify-center w-full h-5">
              {!first && <span className="absolute left-0 top-1/2 -translate-y-1/2 h-[2px] rounded"
                style={{ width: "50%", background: gi <= curGroupIdx ? col : "#e2e8f0" }} />}
              {!last && <span className="absolute right-0 top-1/2 -translate-y-1/2 h-[2px] rounded"
                style={{ width: "50%", background: gi < curGroupIdx ? groupColor(GROUP_ORDER[gi + 1] || g) : "#e2e8f0" }} />}
              <span className="relative z-10 rounded-full flex items-center justify-center transition-all"
                style={current
                  ? { width: 18, height: 18, background: tint(col, 15), border: `2px solid ${col}` }
                  : done
                  ? { width: 16, height: 16, background: col, color: "#fff" }
                  : { width: 12, height: 12, background: "var(--surface-2, #fff)", border: "1.5px solid #cbd5e1" }}>
                {done && <M n="check" c="text-xs leading-none" />}
                {current && <span className="rounded-full" style={{ width: 6, height: 6, background: col }} />}
              </span>
            </div>
            <span className="mt-1.5 text-xs leading-none whitespace-nowrap"
              style={{ color: current ? "var(--ink-primary, #0f172a)" : done ? "var(--ink-secondary, #475569)" : "#94a3b8", fontWeight: current ? 500 : 400 }}>
              {GROUP_LABEL[g]}
            </span>
          </div>
        );
      })}
    </div>
  );
}

// ── compact pill + SLA + smart picker ──────────────────────────────────────
export default function StatusControl({
  statuses, currentKey, elapsedMin, isEstimate, onChange, closedLock, look = "pill",
}: {
  statuses: FullStatus[]; currentKey?: string; elapsedMin?: number | null;
  isEstimate?: boolean; onChange: (key: string) => void;
  // Set (to the reason) when the job is closed and the role lacks "Edit the closed ticket":
  // statuses that would reopen it are greyed with this reason. Moving on between closed
  // statuses stays allowed, as on the server.
  closedLock?: string;
  /** "tag": 24px high with square-ish corners, beside a large title. */
  look?: "pill" | "tag";
}) {
  const assets = useAssets();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  // The picker is a FloatingMenu (portal + fixed), so the drawer header can't clip it.
  const anchorId = useId();
  const close = () => { setOpen(false); setQ(""); };

  const ordered = useMemo(
    () => [...statuses].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)),
    [statuses],
  );
  const cur = ordered.find((s) => s.key === currentKey) || ordered.find((s) => s.is_default) || ordered[0];
  const nextRec = nextStep(ordered, cur?.key);
  // A final status counts as closed too, as on the server (orders.py _is_closed).
  const lockedOut = (s: FullStatus) => !!closedLock && s.status_group !== "closed" && !s.is_terminal;
  const pillLocked = !!closedLock && !ordered.some((s) => s.key !== cur?.key && !lockedOut(s));

  const overdue = cur?.time_limit_min && elapsedMin != null && elapsedMin > cur.time_limit_min;
  const nearing = cur?.time_limit_min && elapsedMin != null && !overdue && elapsedMin > cur.time_limit_min * 0.75;

  const filtered = q ? ordered.filter((s) => s.name.toLowerCase().includes(q.toLowerCase())) : ordered;
  // The suggested next status sits on top only while not searching; a search lists it
  // in its group like every other match.
  const showNext = !!nextRec && !q;
  const grouped = GROUP_ORDER
    .map((g) => ({ g, items: filtered.filter((s) => s.status_group === g && !(showNext && s.id === nextRec?.id)) }))
    .filter((x) => x.items.length);

  const Row = ({ s, recommended }: { s: FullStatus; recommended?: boolean }) => {
    const h = hint(s, isEstimate, assets);
    const off = lockedOut(s);
    return (
      <button
        type="button" disabled={off} title={off ? closedLock : undefined}
        onClick={() => { onChange(s.key); close(); }}
        className={`w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-left transition-colors ${off ? "opacity-50 cursor-not-allowed" : recommended ? "" : "hover:bg-slate-50"}`}
        style={recommended ? { background: tintBg(s.color), border: `0.5px solid ${tintBorder(s.color)}` } : undefined}
      >
        <span className="flex items-center gap-2 min-w-0">
          <span className="w-2 h-2 rounded-full flex-shrink-0" style={{ background: s.color || DEFAULT_COLOR }} />
          <span className="text-xs font-semibold text-ink-primary truncate">{s.name}</span>
          {recommended && <span className="text-xs font-semibold" style={{ color: hueText(s.color || DEFAULT_COLOR) }}>next</span>}
        </span>
        {h && <span className="text-xs text-ink-tertiary whitespace-nowrap flex-shrink-0">{h}</span>}
      </button>
    );
  };

  return (
    <div className="relative flex items-center gap-2">
      <button
        type="button" data-status-anchor={anchorId} aria-haspopup="menu" aria-expanded={open}
        disabled={pillLocked} title={pillLocked ? closedLock : undefined}
        onClick={() => (open ? close() : setOpen(true))}
        className={`hit44 inline-flex items-center ${look === "tag" ? "h-6 gap-0.5 whitespace-nowrap rounded px-2 text-label font-medium" : "gap-1.5 text-xs font-semibold h-8 pl-2.5 pr-2 rounded-full border shadow-2xs focus:outline-none"} ${pillLocked ? "opacity-60 cursor-not-allowed" : "cursor-pointer"}`}
        style={{ background: tintBg(cur?.color), borderColor: tintBorder(cur?.color), color: hueText(cur?.color || DEFAULT_COLOR) }}
      >
        {look === "pill" && <span className="w-1.5 h-1.5 rounded-full" style={{ background: cur?.color || DEFAULT_COLOR }} />}
        {cur?.name || "—"}
        <M n="expand_more" c={`text-sm -mr-0.5 ${look === "pill" ? "opacity-80" : ""}`} />
      </button>

      {cur?.time_limit_min ? (
        <span className={`inline-flex items-center gap-1 whitespace-nowrap ${look === "tag" ? "text-label font-medium" : "text-xs font-semibold"} ${overdue ? "text-rose-700" : nearing ? "text-amber-700" : "text-ink-tertiary"}`}>
          <M n="timer" c="text-xs" />{fmtDur(elapsedMin)} · SLA {fmtDur(cur.time_limit_min)}
        </span>
      ) : null}

      {open && (
        <FloatingMenu anchorSel={`[data-status-anchor="${anchorId}"]`} onClose={close} width={288}>
          <div className="relative mb-1.5">
            <M n="search" c="absolute left-2 top-1.5 text-sm text-ink-tertiary" />
            <input value={q} aria-label="Filter statuses" onChange={(e) => setQ(e.target.value)} placeholder="Filter statuses"
              className="w-full text-xs pl-7 pr-2 h-9 rounded-xl border border-slate-200 focus:outline-none focus:border-primary/50" />
          </div>
          <div className="max-h-72 overflow-y-auto space-y-0.5">
            {showNext && nextRec && <Row s={nextRec} recommended />}
            {grouped.map(({ g, items }) => (
              <div key={g}>
                <p className="text-xs font-semibold text-ink-tertiary px-2.5 pt-2 pb-0.5">{GROUP_LABEL[g]}</p>
                {items.map((s) => <Row key={s.id} s={s} />)}
              </div>
            ))}
            {!showNext && !grouped.length && <p className="text-xs text-ink-tertiary px-2.5 py-3 text-center">No match</p>}
          </div>
        </FloatingMenu>
      )}
    </div>
  );
}
