import { useState } from "react";
import { hoursText } from "./line";

/** The hours planned for a line: words until pressed, then a small box. */
export default function BookedHours({ hours, name, readOnly, onSave }: { hours: number; name: string; readOnly?: boolean; onSave: (hours: number) => void }) {
  const [editing, setEditing] = useState(false);
  if (readOnly) return hours > 0 ? <span className="whitespace-nowrap tabular-nums text-ink-tertiary">{hoursText(hours)} booked</span> : null;
  if (editing) return (
    <label className="-my-[7px] flex items-center gap-1.5 text-ink-tertiary max-sm:-my-3">
      <input type="number" min={0} step={0.25} defaultValue={hours || ""} placeholder="0" aria-label={`Booked hours for ${name}`} autoFocus
        onBlur={(e) => { const v = Math.max(0, Number(e.target.value || 0)); setEditing(false); if (v !== hours) onSave(v); }}
        onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); e.currentTarget.value = String(hours || ""); e.currentTarget.blur(); } }}
        className="glass-input w-20 tabular-nums text-ink-primary" />
      h booked
    </label>
  );
  return hours > 0 ? (
    <button type="button" onClick={() => setEditing(true)} aria-label={`Booked ${hoursText(hours)} for ${name}, change`}
      className="hit44 whitespace-nowrap rounded tabular-nums text-ink-tertiary hover:text-ink-primary">{hoursText(hours)} booked</button>
  ) : (
    <button type="button" onClick={() => setEditing(true)} aria-label={`Set booked hours for ${name}`}
      className="hit44 whitespace-nowrap rounded text-ink-tertiary hover:text-ink-primary">+ Booked hours</button>
  );
}
