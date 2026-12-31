import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

// The app's one tab control, in three looks:
//   underline: page sections (Finance › Overview / Profit & loss …)
//   underline with `sub`: a job's own tabs, each with a second line saying what is in it
//   segmented: view switches (Table / Board, Agenda / Scheduler)
//   chips:     filters with counts (All 5 · New 1 · Done 2)
// The selected tab changes colour only, never weight or size, and tabs never shrink below their
// label (a long row scrolls sideways with no visible scrollbar), so switching never moves anything.
// An underline row that doesn't fit fades out at the edge with more tabs past it, so a cut-off
// tab reads as "scroll for more", not as clipped.
export type TabItem<T extends string> = { id: T; label: ReactNode; sub?: string; /** An amber word after the second line, and what a screen reader hears after it. */ mark?: { text: string; say: string }; /** What the second line asks for: it turns amber, and a screen reader hears this. */ warn?: string; count?: number | null; icon?: ReactNode; disabled?: boolean; title?: string };

export default function Tabs<T extends string>({ tabs, value, onChange, look = "underline", label, className = "", itemClassName = "" }: {
  tabs: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  look?: "underline" | "segmented" | "chips";
  label: string;          // accessible name of the group, e.g. "Finance sections"
  className?: string;
  itemClassName?: string; // added to every tab (e.g. a 32px segment inside a 36px toolbar)
}) {
  const two = look === "underline" && tabs.some((t) => t.sub);
  const row = two ? `grid ${tabs.some((t) => t.mark) && tabs.length > 4 ? "grid-cols-[repeat(4,minmax(0,1fr))_auto]" : tabs.length > 4 ? "grid-cols-5" : "grid-cols-4"} gap-x-6 border-b border-hairline max-sm:flex max-sm:gap-x-4 max-sm:overflow-x-auto no-scrollbar`
    : look === "underline" ? "flex gap-6 overflow-x-auto no-scrollbar border-b border-slate-200"
    : look === "segmented" ? "inline-flex rounded-xl bg-slate-100 p-1 gap-0.5 max-w-full overflow-x-auto no-scrollbar"
    : "flex flex-wrap items-center gap-2";
  const isTabs = look === "underline";
  const ref = useRef<HTMLDivElement>(null);
  const [fade, setFade] = useState<Fade>("none");
  const measure = useCallback(() => { const el = ref.current; if (el && isTabs) setFade(fadeOf(el)); }, [isTabs]);
  const words = tabs.map((t) => `${t.sub}${t.mark?.text}`).join();
  useEffect(() => {
    measure();
    const el = ref.current;
    if (!el || !isTabs || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure); ro.observe(el);
    return () => ro.disconnect();
  }, [measure, isTabs, tabs.length, words]);
  // The open tab is never left half out of sight, also when its second line grows once it is open.
  useEffect(() => {
    const el = ref.current, on = isTabs && el?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!el || !on) return;
    const right = on.offsetLeft + on.offsetWidth;
    if (on.offsetLeft < el.scrollLeft) el.scrollLeft = on.offsetLeft;
    else if (right > el.scrollLeft + el.clientWidth) el.scrollLeft = right - el.clientWidth;
  }, [isTabs, value, words]);
  // Arrow keys (and Home, End) move along a row of tabs and open the one they land on.
  const onKeyDown = (e: KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: 0, End: 0 }[e.key];
    const els = [...(ref.current?.querySelectorAll<HTMLElement>('[role="tab"]:not(:disabled)') || [])];
    const at = els.indexOf(e.target as HTMLElement);
    if (step === undefined || at < 0) return;
    e.preventDefault();
    const to = els[e.key === "Home" ? 0 : e.key === "End" ? els.length - 1 : (at + step + els.length) % els.length];
    to.focus(); to.click();
  };
  const mask = FADE_MASK[fade];
  // `relative`: words for screen readers in a tab scrolled out of sight stay inside this row, instead of widening the page.
  return (
    <div ref={ref} role={isTabs ? "tablist" : "group"} aria-label={label} className={`relative ${row} ${className}`}
      onKeyDown={isTabs ? onKeyDown : undefined} onScroll={isTabs ? measure : undefined} data-fade={isTabs ? fade : undefined}
      style={mask ? { maskImage: mask, WebkitMaskImage: mask } : undefined}>
      {tabs.map((t) => {
        const on = t.id === value;
        if (two) return (
          <button key={t.id} type="button" role="tab" id={`tab-${t.id}`} aria-selected={on} disabled={t.disabled} title={t.title} onClick={() => onChange(t.id)}
            className={`shrink-0 whitespace-nowrap pb-3 text-left transition-shadow ${on ? "shadow-[inset_0_-2px_0_rgb(var(--c-primary-text))]" : ""} ${itemClassName}`}>
            <span className={`block text-sm leading-5 font-medium ${on ? "text-primary" : "text-ink-primary"}`}>{t.label}</span>
            <span className={`block text-label ${t.warn ? "text-amber-800" : "text-ink-tertiary"}`}>{t.sub || (t.mark ? null : "\u00a0")}{t.mark && <span className="font-medium text-amber-800">{t.sub && <span className="font-normal text-ink-tertiary">, </span>}{t.mark.text}{" "}<span className="sr-only">{t.mark.say}</span></span>}{t.warn && <span className="sr-only">, {t.warn}</span>}</span>
          </button>
        );
        const cls = look === "underline"
          ? `-mb-px py-3 border-b-2 text-sm ${on ? "text-primary border-primary" : "text-ink-secondary border-transparent hover:text-ink-primary"}`
          : look === "segmented"
          ? `h-7 px-3 rounded-lg text-xs ${on ? "bg-white text-ink-primary shadow-2xs" : "text-ink-secondary hover:text-ink-primary"}`
          : `h-8 px-3 rounded-lg ring-1 ring-inset text-xs ${on ? "bg-primary/10 text-primary ring-primary/20" : "bg-white text-ink-secondary ring-slate-200 hover:text-ink-primary hover:bg-slate-50"}`;
        return (
          <button key={t.id} type="button" disabled={t.disabled} title={t.title} onClick={() => onChange(t.id)}
            {...(isTabs ? { role: "tab", "aria-selected": on } : { "aria-pressed": on })}
            className={`hit44 shrink-0 inline-flex items-center gap-1.5 whitespace-nowrap font-semibold transition-colors disabled:opacity-70 disabled:cursor-not-allowed ${cls} ${itemClassName}`}>
            {t.icon}{t.label}
            {t.count != null && <span className={`tabular-nums font-medium ${on ? "text-primary" : "text-ink-tertiary"}`}>{t.count}</span>}
          </button>
        );
      })}
    </div>
  );
}

type Fade = "none" | "start" | "end" | "both";
function fadeOf(el: HTMLElement): Fade {
  const over = el.scrollWidth - el.clientWidth;
  if (over <= 1) return "none";
  const atStart = el.scrollLeft <= 1, atEnd = el.scrollLeft >= over - 1;
  return atStart ? "end" : atEnd ? "start" : "both";
}
const FADE_MASK: Record<Fade, string | null> = {
  none: null,
  end: "linear-gradient(to right, #000 calc(100% - 48px), transparent)",
  start: "linear-gradient(to left, #000 calc(100% - 48px), transparent)",
  both: "linear-gradient(to right, transparent, #000 48px, #000 calc(100% - 48px), transparent)",
};
