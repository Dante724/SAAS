// Items coming back from a sale: which ones, where they go, and where the money comes from.
import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import Dialog from "../../components/Dialog";
import ControlButton from "../../components/ControlButton";
import { M } from "../../components/Shell";
import { BinSelect } from "../../components/BinPicker";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { api, idempotencyKey } from "../../api/client";
import { approvalNeeded, managerApprovalDialog } from "../../lib/dialog";
import { cash, qtyText, type Account, type SaleDetail } from "./types";

const qtyBtn = "hit44 grid h-[34px] w-9 place-items-center rounded-md text-ink-secondary hover:bg-slate-50 hover:text-ink-primary disabled:opacity-40 disabled:hover:bg-transparent max-sm:h-11 max-sm:w-11";

// B5: items coming back. Products go back on the shelf; the customer gets their share of what was
// paid (discounts and tax included): the cash part from a cashbox, any gift-card part onto the card.
export default function ReturnSheet({ saleId, accounts, onClose, onDone }: { saleId: string; accounts: Account[]; onClose: () => void; onDone: (m: string) => void }) {
  const [sale, setSale] = useState<SaleDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [qty, setQty] = useState<Record<string, number>>({});
  const [units, setUnits] = useState<Record<string, string[]>>({});   // serialized lines: which units come back
  const toggleUnit = (lineId: string, sn: string) => setUnits((m) => {
    const cur = m[lineId] || [];
    const next = cur.includes(sn) ? cur.filter((x) => x !== sn) : [...cur, sn];
    setQty((q) => ({ ...q, [lineId]: next.length }));
    return { ...m, [lineId]: next };
  });
  const bins = useLocationBins(sale?.location_id, useBinsEnabled());
  const [into, setInto] = useState<Record<string, string>>({});   // the bin a line goes back into ("" = where it was sold from)
  const [acct, setAcct] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  // A double tap on Return makes one return; a changed return is a new request.
  const returnKey = useRef({ sig: "", key: idempotencyKey() });
  useEffect(() => {
    api.get<SaleDetail>(`/sales/${saleId}`).then((r) => {
      setSale(r);
      setAcct((accounts.find((a) => a.id === r.account_id) || accounts.find((a) => a.payment_option === "cash") || accounts[0])?.id || "");
    }).catch((e) => setErr(e.message || "Couldn't load the sale"));
  }, [saleId]);   // eslint-disable-line react-hooks/exhaustive-deps

  // The same share the server refunds: the items' part of the lines, scaled to what the sale took. The
  // last items back take what is left of it, so the parts add up to the sale.
  const base = sale ? sale.lines.reduce((s, l) => s + l.total, 0) : 0;
  const share = sale && base ? sale.lines.reduce((s, l) => s + (l.total * (qty[l.id] || 0)) / l.qty, 0) * sale.total / base : 0;
  const last = !!sale && sale.lines.every((l) => l.returnable - (qty[l.id] || 0) <= 1e-9);
  const value = last && sale ? sale.total - (sale.returns || []).reduce((s, r) => s + (r.amount || 0), 0) : share;
  const gift = sale && sale.total ? value * sale.gift_card / sale.total : 0;
  const refund = Math.round((value - gift) * 100) / 100;
  const picked = Object.values(qty).some((n) => n > 0);
  // A split payment (cash + card): the money goes back the way it was paid, each method its share,
  // card back to card. The server works out the shares; there is no account to pick.
  const split = (sale?.payments?.length || 0) > 1;

  async function submit() {
    if (!sale) return;
    setBusy(true); setErr(null);
    const body: Record<string, unknown> = { account_id: split ? null : (acct || null), reason: reason.trim() || null,
      lines: Object.entries(qty).filter(([, n]) => n > 0).map(([line_id, n]) => ({ line_id, qty: n, ...(units[line_id]?.length ? { serials: units[line_id] } : {}), ...(into[line_id] ? { bin_id: into[line_id] } : {}) })) };
    const sig = JSON.stringify(body);
    if (returnKey.current.sig !== sig) returnKey.current = { sig, key: idempotencyKey() };
    try {
      let r: { refunded: number; gift_card: number };
      try { r = await api.postOnce<{ refunded: number; gift_card: number }>(`/sales/${sale.id}/returns`, body, returnKey.current.key); }
      catch (e) {
        // PR C2: cash back for a sale paid another way needs a manager's PIN (the same dialog as
        // the till). Anything else (no right, "open the cash drawer first") is shown as it is.
        const need = approvalNeeded(e);
        if (!need) throw e;
        const id = await managerApprovalDialog({ message: need.message, action: need.action,
          body: { sale_id: sale.id, account_id: body.account_id, lines: (body.lines as { line_id: string; qty: number }[]).map(({ line_id, qty: q }) => ({ line_id, qty: q })) } });
        if (!id) return;
        returnKey.current = { sig, key: idempotencyKey() };
        r = await api.postOnce<{ refunded: number; gift_card: number }>(`/sales/${sale.id}/returns`, { ...body, approval_id: id }, returnKey.current.key);
      }
      onDone(`Items returned from ${sale.sale_number} · refunded ${cash(r.refunded)}${r.gift_card ? `, ${cash(r.gift_card)} back on the gift card` : ""}`);
    } catch (e: any) { setErr(e.message || "Couldn't return the items"); } finally { setBusy(false); }
  }

  const setLine = (id: string, n: number, most: number) => setQty((m) => ({ ...m, [id]: Math.min(most, Math.max(0, n)) }));
  return (
    <Dialog size="form" z={70} title="Return items" onClose={onClose}
      sub={sale ? `Sale ${sale.sale_number}, ${cash(sale.total)}` : err ? undefined : "Loading…"}
      footer={sale ? <>
        <ControlButton variant="main" onClick={submit} busy={busy} disabled={!picked || (refund > 0 && !acct && !split)} className="tabular-nums max-sm:h-11">{busy ? "Returning…" : `Return and refund ${cash(refund)}`}</ControlButton>
        <ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></> : undefined}>
      {!sale && err && <p role="alert" className="text-sm text-rose-600">{err}</p>}
      {sale && (<>
        <ul className="-mx-6 max-h-72 divide-y divide-[rgb(var(--c-hairline))] overflow-y-auto border-y border-hairline max-sm:-mx-4">
          {sale.lines.map((l) => (
            <li key={l.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-6 py-2.5 max-sm:px-4">
              <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium text-ink-primary">{l.description}</div>
                <div className="text-xs tabular-nums text-ink-tertiary">{l.returnable > 0 ? `${qtyText(l.returnable)} of ${qtyText(l.qty)} can come back` : "Already returned"}</div></div>
              {l.serials_out?.length ? (
                <div role="group" aria-label={`Which units of ${l.description} come back`} className="flex min-w-[150px] flex-col items-stretch gap-1">
                  <span className="text-xs text-ink-tertiary">Tick each IMEI coming back</span>
                  {l.serials_out.map((sn) => (
                    <label key={sn} className="hit44 flex min-h-[34px] cursor-pointer items-center gap-2 rounded-md px-2 font-mono text-xs text-ink-primary shadow-control hover:bg-slate-50">
                      <input type="checkbox" checked={(units[l.id] || []).includes(sn)} onChange={() => toggleUnit(l.id, sn)} className="accent-primary" />{sn}
                    </label>
                  ))}
                </div>
              ) : l.returnable > 0 && <div className="flex items-center rounded-md bg-white shadow-control">
                <button type="button" aria-label={`Return one less ${l.description}`} disabled={!qty[l.id]} onClick={() => setLine(l.id, (qty[l.id] || 0) - 1, l.returnable)} className={qtyBtn}><M n="remove" c="text-sm" /></button>
                <input type="number" min={0} max={l.returnable} step="any" inputMode="decimal" aria-label={`How many ${l.description} come back`} value={qty[l.id] || ""} placeholder="0"
                  onChange={(e) => setLine(l.id, Number(e.target.value) || 0, l.returnable)} className="h-[34px] w-10 bg-transparent text-center text-sm font-medium tabular-nums text-ink-primary outline-none focus-visible:ring-2 focus-visible:ring-primary/30" />
                <button type="button" aria-label={`Return one more ${l.description}`} disabled={(qty[l.id] || 0) >= l.returnable} onClick={() => setLine(l.id, (qty[l.id] || 0) + 1, l.returnable)} className={qtyBtn}><M n="add" c="text-sm" /></button>
              </div>}
              {l.kind === "product" && (qty[l.id] || 0) > 0 && bins.length > 0 && (
                <div className="flex basis-full flex-wrap items-center gap-x-2 gap-y-1 text-label">
                  <label htmlFor={`pos-return-bin-${l.id}`} className="shrink-0 text-ink-secondary">Put back in</label>
                  <div className="min-w-0 flex-1"><BinSelect id={`pos-return-bin-${l.id}`} aria-label={`Put ${l.description} back in`} bins={bins} value={into[l.id] || ""}
                    onChange={(v) => setInto((m) => ({ ...m, [l.id]: v }))} auto={l.sold_from?.length ? `${l.sold_from.join(", ")} (sold from here)` : undefined} className="glass-input w-full" /></div>
                  {l.sold_loose && !!l.sold_from?.length && !into[l.id] && <p className="basis-full text-ink-secondary">{`What wasn't sold from a bin goes ${bins.some((b) => b.is_default) ? `in ${bins.find((b) => b.is_default)!.name}` : "back without one"}.`}</p>}
                </div>
              )}
            </li>
          ))}
        </ul>
        <div className="mt-4 space-y-3">
          {split ? (
            <p className="text-label tabular-nums text-ink-secondary">Goes back the way it was paid: {sale.payments!.map((p) => `${p.account_name} ${cash(p.amount)}`).join(", ")}. Each gets its share back.</p>
          ) : accounts.length > 0 ? (
            <div><label htmlFor="pos-return-account" className="mb-1 block text-label text-ink-secondary">Refund from</label>
              <TeklySelect id="pos-return-account" value={acct} onChange={(e) => setAcct(e.target.value)} className="glass-input w-full">
                {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </TeklySelect></div>
          ) : refund > 0 && <p className="text-label text-amber-800">There is no cashbox you can refund from. Ask someone who takes payments.</p>}
          <div><label htmlFor="pos-return-reason" className="mb-1 block text-label text-ink-secondary">Reason (optional)</label>
            <input id="pos-return-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} className="glass-input w-full" /></div>
          {gift > 0.005 && <p className="text-label tabular-nums text-ink-tertiary">{cash(gift)} goes back onto the gift card.</p>}
          {err && <p role="alert" className="text-label text-rose-600">{err}</p>}
        </div>
      </>)}
    </Dialog>
  );
}
