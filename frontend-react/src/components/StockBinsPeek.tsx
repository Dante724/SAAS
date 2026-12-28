import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { heldAt, placeName, type HeldBin } from "../lib/stockBins";

const WIDTH = 232;

/** The In stock figure of a list row: what each bin holds shows on hover, on keyboard focus, and on a tap. */
export default function StockBinsPeek({ name, bins, locName, locationId, children }: {
  name?: string; bins: HeldBin[]; locName: (locationId?: string) => string | undefined; locationId?: string; children: ReactNode;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const touch = useRef(false);
  const id = useId();
  const [at, setAt] = useState<{ left: number; top?: number; bottom?: number } | null>(null);
  const show = () => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const left = Math.max(8, Math.min(r.right - WIDTH, window.innerWidth - WIDTH - 8));
    setAt(window.innerHeight - r.bottom > 220 ? { left, top: r.bottom + 6 } : { left, bottom: window.innerHeight - r.top + 6 });
  };
  const hide = () => setAt(null);
  useEffect(() => {
    if (!at) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") hide(); };
    const onDown = (e: Event) => { if (!ref.current?.contains(e.target as Node)) hide(); };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    window.addEventListener("scroll", hide, true);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("pointerdown", onDown); window.removeEventListener("scroll", hide, true); };
  }, [at]);
  const places = [...new Set(bins.map((b) => b.location_id))].filter((l) => !locationId || l === locationId);
  return (
    <>
      <button ref={ref} type="button" aria-describedby={at ? id : undefined} className="-my-2 block w-full rounded-lg py-2 text-right underline decoration-slate-300 decoration-dotted underline-offset-4 max-sm:min-h-11"
        onPointerDown={(e) => { touch.current = e.pointerType === "touch"; }}
        onPointerEnter={(e) => { if (e.pointerType !== "touch") show(); }} onPointerLeave={(e) => { if (e.pointerType !== "touch") hide(); }}
        onFocus={() => { if (!touch.current) show(); }} onBlur={hide}
        onClick={(e) => { if (touch.current) { e.stopPropagation(); if (at) hide(); else show(); } }}>
        {children}
      </button>
      {at && createPortal(
        <div id={id} role="tooltip" style={{ position: "fixed", width: WIDTH, zIndex: 70, ...at }}
          className="pointer-events-none rounded-xl border border-slate-200 bg-white p-3 text-left text-xs shadow-xl space-y-2">
          <span className="sr-only">{name} by bin</span>
          {places.map((loc) => (
            <div key={loc || ""}>
              {places.length > 1 && <p className="mb-1 font-semibold text-ink-primary">{locName(loc) || "Other location"}</p>}
              {heldAt(bins, loc).map((h) => (
                <p key={h.bin_id || ""} className="flex justify-between gap-3 py-0.5 text-ink-secondary">
                  <span className="truncate">{placeName(h)}</span><span className="font-semibold tabular-nums text-ink-primary">{h.available}</span>
                </p>
              ))}
            </div>
          ))}
        </div>, document.body)}
    </>
  );
}
