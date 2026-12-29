import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import Drawer from "../../components/Drawer";
import { api } from "../../api/client";
import { buttonClass } from "../../components/Button";

export type Account = { id: string; name?: string; icon?: string; payment_option?: string; is_company?: boolean; is_virtual?: boolean; fee_pct?: number; fee_fixed?: number; currency_code?: string; balance?: number; allowed_actions?: string[] };
type Props = { edit?: Account | null; onClose: () => void; onSaved: () => void };

// The cashbox's Access tab, in the server's order (routers/cash.ACCOUNT_ACTIONS).
export const ACCOUNT_ACTIONS = ["balance", "transactions", "income", "transfer_in", "expense", "transfer_out"] as const;
type Action = (typeof ACCOUNT_ACTIONS)[number];

const ICONS = ["account_balance", "payments", "credit_card", "savings", "account_balance_wallet", "currency_exchange"];

export default function NewAccountDrawer({ edit, onClose, onSaved }: Props) {
  const [tab, setTab] = useState<"general" | "access">("general");
  const [icon, setIcon] = useState(edit?.icon || "account_balance");
  const [name, setName] = useState(edit?.name || "");
  // Currency options = base currency + the org's additional currencies (real Currency table).
  const [curOpts, setCurOpts] = useState<[string, string][]>(edit?.currency_code ? [[edit.currency_code, edit.currency_code]] : []);
  const [currency, setCurrency] = useState(edit?.currency_code || "");
  useEffect(() => {
    api.get<{ base: { code: string; symbol: string }; items: { code: string; symbol: string }[] }>("/finance/currencies")
      .then((r) => {
        const opts: [string, string][] = [[r.base.code, `${r.base.code} — ${r.base.symbol} (base)`],
          ...(r.items || []).map((c) => [c.code, `${c.code} — ${c.symbol}`] as [string, string])];
        setCurOpts(opts);
        if (!edit && !currency) setCurrency(r.base.code);
      })
      .catch(() => { if (!edit && !currency) setCurrency("USD"); });
  }, []);
  const [type, setType] = useState<"company" | "location">(edit?.is_company ? "company" : "location");
  const [virtual, setVirtual] = useState(!!edit?.is_virtual);
  const [pay, setPay] = useState(edit?.payment_option || "cash");
  const [fees, setFees] = useState(!!(edit?.fee_pct || edit?.fee_fixed));
  const [feePct, setFeePct] = useState(String(edit?.fee_pct ?? 0));
  const [feeFixed, setFeeFixed] = useState(String(edit?.fee_fixed ?? 0));
  const [acts, setActs] = useState<Set<string>>(new Set(edit?.allowed_actions ?? ACCOUNT_ACTIONS));
  const tick = (a: Action) => (on: boolean) => setActs((s) => { const n = new Set(s); if (on) n.add(a); else n.delete(a); return n; });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function save() {
    if (!name.trim()) { setErr("Title is required"); setTab("general"); return; }
    setBusy(true); setErr(null);
    const body = { name: name.trim(), icon, payment_option: pay, is_company: type === "company", is_virtual: virtual,
      fee_pct: fees ? parseFloat(feePct) || 0 : 0, fee_fixed: fees ? parseFloat(feeFixed) || 0 : 0, currency_code: currency,
      allowed_actions: ACCOUNT_ACTIONS.filter((a) => acts.has(a)) };
    try {
      if (edit) await api.put(`/cash/accounts/${edit.id}`, body); else await api.post("/cash/accounts", body);
      onSaved();
    } catch (e: any) { setErr(e.message || "Failed"); } finally { setBusy(false); }
  }

  const Seg = ({ opts, value, onChange }: { opts: [string, string][]; value: string; onChange: (v: string) => void }) => (
    <div className="inline-flex items-center bg-slate-100 p-0.5 rounded-lg border border-slate-200/60">
      {opts.map(([v, label]) => <button key={v} type="button" onClick={() => onChange(v)} className={`hit44 px-3.5 py-1.5 rounded-md text-xs font-semibold ${value === v ? "bg-white text-ink-primary shadow-xs" : "text-ink-tertiary hover:text-ink-primary"}`}>{label}</button>)}
    </div>
  );
  const Check = ({ v, set, label }: { v: boolean; set: (b: boolean) => void; label: string }) => (
    <label className="flex items-center gap-2 cursor-pointer text-xs font-medium text-ink-primary"><input type="checkbox" checked={v} onChange={(e) => set(e.target.checked)} className="w-4 h-4 rounded text-primary border-slate-300" />{label}</label>
  );

  return (
    <Drawer z={60} title={edit ? "Configure cashbox" : "New cashbox"} label={edit ? "Configure cashbox" : "New cashbox"} onClose={onClose}
      tabs={<Tabs look="underline" label="Account sections" value={tab} onChange={setTab}
        tabs={[{ id: "general", label: "General" }, { id: "access", label: "Access" }]} />}
      footer={<>
        <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : edit ? "Save changes" : "Create"}</button>
        <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
        <div className="space-y-5 text-xs">
          {tab === "general" ? (<>
            <div className="flex items-center gap-1.5 flex-wrap">
              {ICONS.map((ic) => <button key={ic} type="button" aria-label={`Select icon ${ic}`} onClick={() => setIcon(ic)} className={`hit44 w-8 h-8 rounded-lg border flex items-center justify-center ${icon === ic ? "border-primary bg-blue-50 text-primary" : "border-slate-200 text-ink-tertiary hover:bg-slate-50"}`}><M n={ic} c="text-base" /></button>)}
            </div>
            <div><label className="block font-semibold text-ink-secondary mb-1">Title <span className="text-rose-500">*</span></label><input autoFocus value={name} onChange={(e) => setName(e.target.value)} className="glass-input h-9 w-full px-3 rounded-xl text-sm font-semibold text-ink-primary" placeholder="e.g. Main Register" /></div>
            <div><label className="block font-semibold text-ink-secondary mb-1">Currency <span className="text-rose-500">*</span></label>
              <TeklySelect value={currency} onChange={(e) => setCurrency(e.target.value)} disabled={!!edit} className="glass-input h-9 w-full px-3 rounded-xl text-sm font-semibold text-ink-primary appearance-none disabled:opacity-60">{curOpts.map(([c, l]) => <option key={c} value={c}>{l}</option>)}</TeklySelect>
              {edit && <p className="text-xs text-ink-tertiary mt-1">Currency is locked after creation.</p>}</div>
            <div><label className="block font-semibold text-ink-secondary mb-1.5">Type</label><Seg opts={[["company", "Company account"], ["location", "Location account"]]} value={type} onChange={(v) => setType(v as any)} /></div>
            <Check v={virtual} set={setVirtual} label="Virtual account" />
            <div><label className="block font-semibold text-ink-secondary mb-1.5">Payment option</label><Seg opts={[["cash", "Cash"], ["cashless", "Cashless"], ["card", "Credit card"]]} value={pay} onChange={setPay} /></div>
            <div className="space-y-2">
              <Check v={fees} set={setFees} label="Include transaction fees" />
              {fees && (
                <div className="grid grid-cols-2 gap-3 pl-6">
                  <div><label className="block font-semibold text-ink-secondary mb-1">Percentage fee (%)</label><input type="number" value={feePct} onChange={(e) => setFeePct(e.target.value)} className="glass-input h-9 w-full px-3 rounded-xl text-xs font-mono font-semibold" /></div>
                  <div><label className="block font-semibold text-ink-secondary mb-1">Flat fee ({currency})</label><input type="number" value={feeFixed} onChange={(e) => setFeeFixed(e.target.value)} className="glass-input h-9 w-full px-3 rounded-xl text-xs font-mono font-semibold" /></div>
                </div>
              )}
            </div>
          </>) : (
            <div className="space-y-4">
              <h4 className="text-sm font-semibold text-ink-primary">Allowed cashbox actions</h4>
              <p className="text-xs text-ink-secondary">Unticked money actions are refused for everyone. Unticked viewing is hidden from staff who can't set up cashboxes.</p>
              <div className="space-y-2.5"><Check v={acts.has("balance")} set={tick("balance")} label="View the cashbox balance" /><Check v={acts.has("transactions")} set={tick("transactions")} label="View cashbox transactions" /></div>
              <div className="grid grid-cols-2 gap-6 pt-2">
                <div className="space-y-2.5"><div className="text-xs font-semibold text-ink-tertiary">Incoming operations</div><Check v={acts.has("income")} set={tick("income")} label="Income" /><Check v={acts.has("transfer_in")} set={tick("transfer_in")} label="Transfer in" /></div>
                <div className="space-y-2.5"><div className="text-xs font-semibold text-ink-tertiary">Outgoing operations</div><Check v={acts.has("expense")} set={tick("expense")} label="Expense" /><Check v={acts.has("transfer_out")} set={tick("transfer_out")} label="Transfer out" /></div>
              </div>
            </div>
          )}
          {err && <div className="text-status-overdue-ink font-semibold">{err}</div>}
        </div>
    </Drawer>
  );
}
