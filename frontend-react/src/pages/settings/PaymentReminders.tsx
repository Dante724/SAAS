import { useEffect, useMemo, useState } from "react";
import { M } from "../../components/Shell";
import Switch from "../../components/Switch";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import { api } from "../../api/client";
import { money } from "../orders/types";

/* Settings › Notifications › Payment reminders. Automatic email reminders for unpaid invoices,
   anchored to each invoice's due date. They stop the moment an invoice is paid. This card is only
   mounted for a role that can manage payment reminders (hidden app-wide otherwise), and it reads
   and writes the same invoice-reminder rules the engine sends from
   (/notifications/invoice-reminders). Save per section: edits stage locally until Save. */

type Rule = {
  id: string; offset_days: number; channel: string; active: boolean; preset: string | null;
  send_time_of_day: string; min_balance_threshold: number; suppress_on_partial: boolean;
  offset_label: string; has_custom: boolean;
  subject: string; body: string; default_subject: string; default_body: string;
};

// The only variables a reminder can use. Plain, safe, and the same set the server fills in.
const TOKENS: [string, string][] = [
  ["{First Name}", "First name"], ["{Invoice Number}", "Invoice number"], ["{Balance}", "Balance due"],
  ["{Invoice Due Date}", "Due date"], ["{Invoice Link}", "Invoice link"],
];

const TIMES: [string, string][] = [["08:00", "8 am"], ["09:00", "9 am"], ["10:00", "10 am"],
  ["12:00", "midday"], ["14:00", "2 pm"], ["17:00", "5 pm"]];

type Draft = { active: boolean; subject: string; body: string; custom: boolean };

export default function PaymentReminders({ flash }: { flash: (m: string) => void }) {
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [hasB2b, setHasB2b] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [addingB2b, setAddingB2b] = useState(false);
  const [openRow, setOpenRow] = useState<string | null>(null);

  // Staged edits. Per-rule copy/active, plus three settings applied to every rule together.
  const [draft, setDraft] = useState<Record<string, Draft>>({});
  const [sendTime, setSendTime] = useState("09:00");
  const [minBalance, setMinBalance] = useState("0");
  const [holdPartial, setHoldPartial] = useState(true);

  function seed(items: Rule[], b2b: boolean) {
    setRules(items); setHasB2b(b2b);
    setDraft(Object.fromEntries(items.map((r) => [r.id,
      { active: r.active, subject: r.subject, body: r.body, custom: r.has_custom }])));
    const base = items.find((r) => r.preset !== "b2b_net30") || items[0];
    if (base) { setSendTime(base.send_time_of_day); setMinBalance(String(base.min_balance_threshold || 0)); setHoldPartial(base.suppress_on_partial); }
  }

  useEffect(() => {
    api.get<{ items: Rule[]; has_b2b_preset: boolean }>("/notifications/invoice-reminders")
      .then((r) => seed(r.items, r.has_b2b_preset))
      .catch((e) => setErr(e?.message || "Could not load payment reminders"));
  }, []);

  const starters = useMemo(() => (rules || []).filter((r) => r.preset !== "b2b_net30"), [rules]);
  const b2b = useMemo(() => (rules || []).filter((r) => r.preset === "b2b_net30"), [rules]);

  const dirty = useMemo(() => {
    if (!rules) return false;
    const settingsChanged = rules.some((r) =>
      r.send_time_of_day !== sendTime || String(r.min_balance_threshold || 0) !== minBalance || r.suppress_on_partial !== holdPartial);
    const rowsChanged = rules.some((r) => {
      const d = draft[r.id]; if (!d) return false;
      return d.active !== r.active || d.custom !== r.has_custom ||
        (d.custom && (d.subject !== r.subject || d.body !== r.body));
    });
    return settingsChanged || rowsChanged;
  }, [rules, draft, sendTime, minBalance, holdPartial]);

  function setD(id: string, patch: Partial<Draft>) { setDraft((m) => ({ ...m, [id]: { ...m[id], ...patch } })); }

  function insert(id: string, token: string) {
    const d = draft[id]; setD(id, { body: d.body ? `${d.body} ${token}` : token });
  }

  async function save() {
    if (!rules) return;
    setSaving(true); setErr(null);
    const bal = Math.max(0, Number(minBalance) || 0);
    try {
      for (const r of rules) {
        const d = draft[r.id];
        const body: any = {};
        if (d.active !== r.active) body.active = d.active;
        if (r.send_time_of_day !== sendTime) body.send_time_of_day = sendTime;
        if (String(r.min_balance_threshold || 0) !== minBalance) body.min_balance_threshold = bal;
        if (r.suppress_on_partial !== holdPartial) body.suppress_on_partial = holdPartial;
        if (!d.custom && r.has_custom) body.reset_copy = true;
        else if (d.custom && (d.subject !== r.subject || d.body !== r.body)) {
          if (!d.body.trim()) { setErr("A reminder needs a message. Add wording or switch it back to the standard one."); setSaving(false); return; }
          body.subject = d.subject; body.body = d.body;
        }
        if (Object.keys(body).length) await api.patch(`/notifications/invoice-reminders/${r.id}`, body);
      }
      const r = await api.get<{ items: Rule[]; has_b2b_preset: boolean }>("/notifications/invoice-reminders");
      seed(r.items, r.has_b2b_preset);
      flash("Payment reminders saved");
    } catch (e: any) { setErr(e?.message || "Could not save the reminders"); }
    finally { setSaving(false); }
  }

  async function addB2b() {
    setAddingB2b(true); setErr(null);
    try {
      const r = await api.post<{ items: Rule[]; has_b2b_preset: boolean }>("/notifications/invoice-reminders/b2b-preset");
      seed(r.items, r.has_b2b_preset);
      flash("Net-30 set added. It is off until you switch each reminder on.");
    } catch (e: any) { setErr(e?.message || "Could not add the net-30 set"); }
    finally { setAddingB2b(false); }
  }

  if (err && !rules) return <div className="rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm px-4 py-3">{err}</div>;
  if (!rules) return <div className="text-xs text-ink-tertiary px-1">Loading…</div>;

  const renderRow = (r: Rule) => {
    const d = draft[r.id]; const open = openRow === r.id;
    const subject = d.custom ? d.subject : r.default_subject;
    return (
      <div key={r.id} className={`px-4 py-3.5 ${d.active ? "" : "opacity-70"}`}>
        <div className="flex items-start gap-3">
          <span className="mt-0.5 inline-flex flex-shrink-0"><M n={r.offset_days === 0 ? "event" : "schedule"} c="text-base text-ink-tertiary" /></span>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-ink-primary">{r.offset_label}</span>
              {d.custom && <span className="text-xs text-ink-tertiary">· your wording</span>}
            </div>
            <div className="text-xs text-ink-tertiary truncate italic mt-0.5">“{subject}”</div>
            <button type="button" onClick={() => setOpenRow(open ? null : r.id)}
              className="mt-1 text-xs font-semibold text-primary hover:underline">{open ? "Hide wording" : "Edit wording"}</button>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            <span className="text-xs text-ink-secondary">{d.active ? "On" : "Off"}</span>
            <Switch size="sm" label={`${r.offset_label} reminder`} on={d.active} onChange={(v) => setD(r.id, { active: v })} />
          </div>
        </div>
        {open && (
          <div className="mt-3 ml-7 space-y-2.5 border-l-2 border-slate-100 pl-4">
            <label className="block">
              <span className="block text-xs font-medium text-ink-secondary mb-1">Subject</span>
              <input value={d.custom ? d.subject : r.default_subject} disabled={!d.custom}
                onChange={(e) => setD(r.id, { subject: e.target.value })}
                className="glass-input h-9 w-full rounded-xl px-3 text-sm disabled:bg-slate-50 disabled:text-ink-tertiary" />
            </label>
            <label className="block">
              <span className="block text-xs font-medium text-ink-secondary mb-1">Message</span>
              <textarea value={d.custom ? d.body : r.default_body} disabled={!d.custom} rows={5}
                onChange={(e) => setD(r.id, { body: e.target.value })}
                className="glass-input w-full rounded-xl px-3 py-2 text-sm leading-relaxed resize-y disabled:bg-slate-50 disabled:text-ink-tertiary" />
            </label>
            {d.custom ? (
              <>
                <div className="flex flex-wrap gap-1.5">
                  {TOKENS.map(([t, l]) => (
                    <button key={t} type="button" onClick={() => insert(r.id, t)}
                      className="hit44 inline-flex items-center gap-1 px-2.5 min-h-8 py-1 rounded-xl border border-slate-200 text-xs text-ink-secondary hover:border-primary/40 hover:text-primary"><M n="add" c="text-xs" />{l}</button>
                  ))}
                </div>
                <button type="button" onClick={() => setD(r.id, { custom: false })} className="text-xs font-semibold text-ink-secondary hover:text-ink-primary">Use the standard wording</button>
              </>
            ) : (
              <button type="button" onClick={() => setD(r.id, { custom: true, subject: r.subject || r.default_subject, body: r.body || r.default_body })}
                className="text-xs font-semibold text-primary hover:underline">Write your own wording</button>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-ink-primary">Payment reminders</h2>
        <p className="text-xs text-ink-tertiary">Automatic emails that nudge a customer about an unpaid invoice. Each one links to the invoice to view and pay, and they stop as soon as it is paid.</p>
      </div>

      <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
        <div className="px-4 pt-4 pb-1.5 flex items-baseline gap-2.5">
          <span className="text-sm font-semibold text-ink-primary">After the invoice is due</span>
          <span className="text-xs text-ink-tertiary">Counted from each invoice's due date</span>
        </div>
        <div className="divide-y divide-slate-100">{starters.map(renderRow)}</div>
      </section>

      {hasB2b && (
        <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
          <div className="px-4 pt-4 pb-1.5 flex items-baseline gap-2.5">
            <span className="text-sm font-semibold text-ink-primary">Net-30 accounts</span>
            <span className="text-xs text-ink-tertiary">For monthly business customers. Off until you switch each one on</span>
          </div>
          <div className="divide-y divide-slate-100">{b2b.map(renderRow)}</div>
        </section>
      )}

      <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 space-y-3.5">
        <div className="text-sm font-semibold text-ink-primary">How they send</div>
        <div className="flex flex-wrap items-center gap-2 text-sm text-ink-primary">
          <span>Send around</span>
          <TeklySelect value={sendTime} onChange={(e) => setSendTime(e.target.value)} aria-label="Time of day to send" className="glass-input h-9 rounded-xl px-3 text-sm">
            {TIMES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </TeklySelect>
          <span className="text-ink-tertiary text-xs">in the shop's time</span>
        </div>
        <label className="flex flex-wrap items-center gap-2 text-sm text-ink-primary">
          <span>Skip invoices under</span>
          <span className="relative inline-flex items-center">
            <input value={minBalance} inputMode="decimal" onChange={(e) => setMinBalance(e.target.value.replace(/[^0-9.]/g, ""))}
              aria-label="Smallest balance to remind about" className="glass-input h-9 w-24 rounded-xl pl-3 pr-3 text-sm tabular-nums" />
          </span>
          <span className="text-ink-tertiary text-xs">{Number(minBalance) > 0 ? `No reminder when less than ${money(Number(minBalance))} is owed` : "Remind about any balance"}</span>
        </label>
        <div className="flex items-center gap-2.5 text-sm text-ink-primary">
          <Switch size="sm" label="Hold reminders on partly paid invoices" on={holdPartial} onChange={setHoldPartial} />
          <span>Hold reminders once an invoice is partly paid</span>
        </div>
      </section>

      {!hasB2b && (
        <button type="button" onClick={addB2b} disabled={addingB2b}
          className="w-full flex items-center gap-2.5 rounded-2xl border border-dashed border-slate-300 px-4 py-3 text-sm text-ink-secondary hover:border-primary/40 hover:text-primary disabled:opacity-60">
          <M n="add" c="text-base" /><span className="font-medium">{addingB2b ? "Adding…" : "Add a net-30 set for monthly business accounts"}</span>
          <span className="ml-auto text-xs text-ink-tertiary">Reminders at 30, 37 and 45 days, added switched off</span>
        </button>
      )}

      {err && <div className="rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}

      <div className="flex items-center gap-2 pt-1">
        <button onClick={save} disabled={!dirty || saving} className={buttonClass("primary", "md")}>{saving ? "Saving…" : "Save"}</button>
        {dirty && !saving && <button onClick={() => seed(rules, hasB2b)} className={buttonClass("secondary", "md")}>Cancel</button>}
      </div>
    </div>
  );
}
