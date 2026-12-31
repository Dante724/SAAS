// A "Send …" button with a small menu to pick how it goes: the main click sends the default
// way (whatever the customer can get), the arrow offers Email or Text. The menu is portaled
// so a table or card with overflow-hidden can't clip it.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { M } from "./Shell";

export type SendWay = "auto" | "email" | "sms";

const NAMES: Record<SendWay, string> = { auto: "The usual way", email: "By email", sms: "By text" };

export default function SendMenu({ label, busy, onSend, primary = true, small, sheet, ways = ["email", "sms"] }: {
  label: string; busy?: boolean; onSend: (way?: SendWay) => void; primary?: boolean; small?: boolean; /** The open job's control: 34px, 6px corners, 14px. */ sheet?: boolean; ways?: SendWay[];
}) {
  const [pos, setPos] = useState<{ top?: number; bottom?: number; left: number } | null>(null);
  const caret = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!pos) return;
    // Escape closes just this menu, not the drawer around it.
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setPos(null); caret.current?.focus(); } };
    document.addEventListener("keydown", esc, true);
    return () => document.removeEventListener("keydown", esc, true);
  }, [pos]);
  const pad = sheet ? "hit44 h-[34px] px-3 text-sm max-sm:h-11" : small ? "h-8 px-2.5 text-xs" : "h-9 px-3.5 text-xs";
  const tone = sheet ? (primary ? "bg-primary text-white hover:bg-primary-container border-primary" : "bg-white text-ink-primary hover:bg-slate-50 border-hairline") : primary
    ? "bg-primary text-white hover:brightness-110 border-primary"
    : "bg-white text-ink-secondary hover:bg-slate-50 border-slate-200";
  function toggle() {
    if (pos) { setPos(null); return; }
    const r = caret.current?.getBoundingClientRect();
    const w = 168;
    const left = r ? Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8)) : 8;
    // Opens upward when there's no room below, as in a drawer's footer.
    const up = !!r && window.innerHeight - r.bottom < ways.length * 32 + 16;
    setPos(up ? { bottom: window.innerHeight - r.top + 4, left } : { top: r ? r.bottom + 4 : 8, left });
  }
  return (
    <div className="relative inline-flex">
      <button type="button" disabled={busy} onClick={() => onSend(undefined)}
        className={`${pad} ${sheet ? "rounded-l-md font-medium" : "rounded-l-xl font-semibold"} border flex items-center gap-1.5 whitespace-nowrap disabled:opacity-60 ${tone}`}>
        <M n="send" c={sheet ? "text-base" : "text-xs"} />{busy ? "Sending…" : label}
      </button>
      <button ref={caret} type="button" disabled={busy} aria-label={`${label}: choose email or text`} aria-haspopup="menu" aria-expanded={!!pos}
        onClick={toggle}
        className={`${small ? "px-1" : "px-1.5"} ${sheet ? "rounded-r-md font-medium" : "rounded-r-xl font-semibold"} border border-l-0 disabled:opacity-60 ${tone}`}>
        <M n="expand_more" c="text-sm" />
      </button>
      {pos && createPortal(<>
        <div aria-hidden="true" className="fixed inset-0 z-[70]" onClick={() => setPos(null)} />
        <div role="menu" style={{ top: pos.top, bottom: pos.bottom, left: pos.left, width: 168 }} className="fixed z-[71] bg-white border border-slate-200 rounded-xl shadow-clay-drawer p-1">
          {ways.map((w) => (
            <button key={w} role="menuitem" type="button" onClick={() => { setPos(null); caret.current?.focus(); onSend(w); }}
              className="w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg text-left text-xs text-ink-primary hover:bg-slate-50">
              <M n={w === "sms" ? "sms" : w === "email" ? "mail" : "send"} c="text-sm text-ink-tertiary" />{NAMES[w]}
            </button>
          ))}
        </div>
      </>, document.body)}
    </div>
  );
}
