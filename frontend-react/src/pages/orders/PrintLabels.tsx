// "Print labels" on a job with several items: one 50 x 30 mm label for each, as a barcode or a QR code.
// The server draws every label; the pictures here are those labels at their real size, and printing
// sends the same ones.
import { useEffect, useState } from "react";
import Dialog from "../../components/Dialog";
import ControlButton from "../../components/ControlButton";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { jobLabels, labelsPage, type ItemLabel, type JobLabels } from "../../lib/itemSticker";
import { printHtmlInFrame } from "../../lib/safeHtml";

type Kind = "bar" | "qr";
const KINDS: [Kind, string][] = [["bar", "Barcode"], ["qr", "QR code"]];
const MOST = 20;      // copies of each

export default function PrintLabels({ orderId, canNumber, onClose, onNumbered }: {
  orderId: string; canNumber: boolean; onClose: () => void; onNumbered: () => void;
}) {
  const [data, setData] = useState<JobLabels | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [kind, setKind] = useState<Kind>("bar");
  const [copies, setCopies] = useState("1");
  const [off, setOff] = useState<Set<string>>(new Set());
  const [numbering, setNumbering] = useState<string | null>(null);
  const load = () => jobLabels(orderId).then((r) => { setData(r); setFailed(null); }).catch((e: any) => setFailed(e?.message || "Couldn't load the labels"));
  useEffect(() => { void load(); }, [orderId]);   // eslint-disable-line react-hooks/exhaustive-deps

  const each = Math.min(MOST, Math.max(1, Math.floor(Number(copies)) || 1));
  const picked = (data?.items || []).filter((i) => i[kind] && !off.has(i.id));
  const total = picked.length * each;
  const toggle = (id: string) => setOff((s) => { const n = new Set(s); if (!n.delete(id)) n.add(id); return n; });
  async function giveNumber(it: ItemLabel) {
    if (numbering) return;
    setNumbering(it.id);
    try { await api.post(`/orders/${orderId}/items/${it.id}/number`, {}); await load(); onNumbered(); }
    catch (e: any) { setFailed(e?.message || "Couldn't get a number. Try again."); }
    finally { setNumbering(null); }
  }
  function print() {
    printHtmlInFrame(labelsPage(data!.css, picked.flatMap((i) => Array(each).fill(i[kind]!))));
    onClose();
  }

  const body = (it: ItemLabel) => {
    const html = it[kind];
    if (html) return <iframe title={`Label for ${it.name}, ${it.number}`} sandbox="" tabIndex={-1} srcDoc={labelsPage(data!.css, [html])} width={189} height={113} className="pointer-events-none block border-0 bg-white" />;
    if (it.number) return <p className="text-label text-ink-secondary"><span className="font-medium text-ink-primary [overflow-wrap:anywhere]">{it.number}</span> is too long for a barcode this size. Use a QR code for it.</p>;
    return (
      <div className="flex flex-col items-center gap-2.5 text-center text-label text-ink-secondary"><p>This item has no number yet, so there is nothing to scan.</p>
        {canNumber && <ControlButton className="max-sm:h-11" busy={numbering === it.id} onClick={() => giveNumber(it)}>Generate</ControlButton>}</div>
    );
  };

  return (
    <Dialog title="Print labels" size="sheet" onClose={onClose} footer={<>
      <ControlButton variant="main" className="max-sm:h-11" disabled={!total} icon={<M n="print" c="text-base" />} onClick={print}>Print {total} label{total === 1 ? "" : "s"}</ControlButton>
      <ControlButton className="ml-auto max-sm:h-11" onClick={onClose}>Cancel</ControlButton>
    </>}>
      <div className="flex flex-wrap items-center gap-x-7 gap-y-3.5">
        <div className="flex items-center gap-2.5">
          <span id="label-code" className="text-label font-medium text-ink-secondary">Code</span>
          <div role="radiogroup" aria-labelledby="label-code" className="inline-flex overflow-hidden rounded-md shadow-control">
            {KINDS.map(([k, name]) => (
              <label key={k} className={`flex h-[34px] cursor-pointer items-center px-4 text-sm font-medium max-sm:h-11 ${kind === k ? "bg-primary/10 text-primary" : "text-ink-secondary hover:bg-slate-50"}`}>
                <input type="radio" name="label-code" className="peer sr-only" checked={kind === k} onChange={() => setKind(k)} /><span className="peer-focus-visible:underline">{name}</span></label>
            ))}
          </div>
        </div>
        <label className="flex items-center gap-2.5 text-label font-medium text-ink-secondary">Copies of each
          <span className="w-14"><input type="number" inputMode="numeric" min={1} max={MOST} value={copies} onChange={(e) => setCopies(e.target.value)} onBlur={() => setCopies(String(each))} className="glass-input block w-full text-ink-primary" /></span></label>
      </div>
      {failed && <p role="alert" className="text-sm text-rose-700">{failed}</p>}
      {!data && !failed && <p role="status" className="py-8 text-center text-sm text-ink-tertiary">Loading the labels…</p>}
      {data && <ul className="grid gap-3 pb-1 sm:grid-cols-2 md:grid-cols-3">
        {data.items.map((it, i) => (
          <li key={it.id} className="min-w-0 rounded-lg p-3 shadow-control">
            <label className={`flex min-h-[22px] items-center gap-2.5 text-sm font-medium max-sm:min-h-[44px] ${it[kind] ? "cursor-pointer text-ink-primary" : "text-ink-tertiary"}`}>
              <input type="checkbox" disabled={!it[kind]} checked={!!it[kind] && !off.has(it.id)} onChange={() => toggle(it.id)} className="h-[18px] w-[18px] shrink-0" />
              <span className="min-w-0 truncate" title={it.name}>{i + 1}. {it.name}</span></label>
            <div className="mt-2.5 grid min-h-[125px] place-items-center border-t border-hairline pt-3">{body(it)}</div>
          </li>
        ))}
      </ul>}
    </Dialog>
  );
}
