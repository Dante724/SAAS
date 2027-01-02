// A progress ring: one share of a whole, with the number in the middle. The number is real text
// and the ring carries a full sentence for screen readers, so nothing depends on the drawing.
// A value past 100% fills the ring and still shows its own number.
export default function Ring({ pct, size = 72, stroke = 7, label, children }: {
  pct: number | null; size?: number; stroke?: number;
  /** What a screen reader hears, e.g. "Done on time: 92%, up from 88%". */ label: string;
  children?: React.ReactNode;
}) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r;
  const share = pct == null ? 0 : Math.max(0, Math.min(100, pct)) / 100;
  return (
    <span role="img" aria-label={label} className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} className="stroke-slate-200" />
        {share > 0 && <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} strokeLinecap="round" strokeDasharray={`${c * share} ${c}`}
          className="stroke-primary transition-[stroke-dasharray] duration-300 motion-reduce:transition-none" />}
      </svg>
      <span aria-hidden className={`absolute font-semibold tabular-nums text-ink-primary ${size >= 64 ? "text-base" : "text-xs"}`}>{children ?? (pct == null ? "–" : `${Math.round(pct)}%`)}</span>
    </span>
  );
}
