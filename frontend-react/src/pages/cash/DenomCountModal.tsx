// 144bd — guided denomination count for opening / closing the drawer. Replaces the single-number
// prompt so an untrained cashier counts bill-by-bill and the total can't be fat-fingered. Sends a
// {denom: count} map to the backend, which stores it and derives the total.
import { useMemo, useState } from "react";
import Dialog from "../../components/Dialog";
import { money } from "../orders/types";
import ControlButton from "../../components/ControlButton";
import { LABEL } from "../orders/jobSheet";

const DENOMS: Record<string, number[]> = {
  INR: [2000, 500, 200, 100, 50, 20, 10, 5, 2, 1],
  USD: [100, 50, 20, 10, 5, 2, 1, 0.5, 0.25, 0.1, 0.05, 0.01],
  CAD: [100, 50, 20, 10, 5, 2, 1, 0.25, 0.1, 0.05],
  AUD: [100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05],
  NZD: [100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1],
  EUR: [500, 200, 100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01],
  GBP: [50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01],
  AED: [1000, 500, 200, 100, 50, 20, 10, 5, 1, 0.5, 0.25],
};
const DEFAULT_SET = [100, 50, 20, 10, 5, 1];

function fmtDenom(d: number): string {
  // key the backend expects, e.g. "2000" or "0.25"
  return Number.isInteger(d) ? String(d) : String(d);
}

export default function DenomCountModal({
  title, currencyCode, sym, confirmLabel, busy, onConfirm, onCancel,
}: {
  title: string; currencyCode?: string; sym?: string; confirmLabel?: string; busy?: boolean;
  onConfirm: (denoms: Record<string, number>, total: number) => void; onCancel: () => void;
}) {
  const set = DENOMS[(currencyCode || "").toUpperCase()] || DEFAULT_SET;
  const [counts, setCounts] = useState<Record<string, string>>({});

  // Coins this list doesn't have, or a bag of change counted as one sum.
  const [loose, setLoose] = useState("");
  const extra = Math.max(0, Number(loose) || 0);
  const total = useMemo(() => Math.round((set.reduce((s, d) => s + d * Math.max(0, parseInt(counts[fmtDenom(d)] || "0", 10) || 0), 0) + extra) * 100) / 100, [counts, set, extra]);

  function confirm() {
    const denoms: Record<string, number> = {};
    for (const d of set) {
      const n = parseInt(counts[fmtDenom(d)] || "0", 10) || 0;
      if (n > 0) denoms[fmtDenom(d)] = n;
    }
    onConfirm(extra ? {} : denoms, total);   // with a loose sum only the total is exact
  }

  return (
    <Dialog size="form" title={title} onClose={onCancel}
      footer={<>
        <ControlButton variant="main" onClick={confirm} busy={busy}>{confirmLabel || "Confirm"}</ControlButton>
        <ControlButton onClick={onCancel}>Cancel</ControlButton>
      </>}>
        <p className="mb-3 text-sm text-ink-secondary">Enter how many of each note / coin are in the drawer.</p>
        <div className="space-y-1.5 max-h-72 overflow-y-auto pr-1">
          {set.map((d) => {
            const key = fmtDenom(d);
            const n = parseInt(counts[key] || "0", 10) || 0;
            return (
              <div key={key} className="flex items-center gap-2">
                <span className="w-20 text-right text-sm tabular-nums text-ink-secondary">{money(d, sym)}</span>
                <span className="text-sm text-ink-tertiary">×</span>
                <input type="number" min={0} inputMode="numeric" value={counts[key] || ""}
                  onChange={(e) => setCounts({ ...counts, [key]: e.target.value })}
                  placeholder="0" aria-label={`How many ${money(d, sym)}`} className="glass-input w-20 text-center tabular-nums" />
                <span className="ml-auto text-sm font-medium tabular-nums text-ink-primary">{n ? money(d * n, sym) : <span className="text-ink-placeholder">—</span>}</span>
              </div>
            );
          })}
        </div>
        <label className="mt-3 block"><span className={LABEL}>Anything else, as one sum</span>
          <input type="number" min={0} step="0.01" inputMode="decimal" value={loose} onChange={(e) => setLoose(e.target.value)} placeholder="0.00" className="glass-input w-full tabular-nums" /></label>
        <div className="mt-4 flex items-center justify-between border-t border-hairline pt-3">
          <span className="text-sm text-ink-secondary">Counted total</span>
          <span className="text-lg font-semibold tabular-nums text-ink-primary">{money(total, sym)}</span>
        </div>
    </Dialog>
  );
}
