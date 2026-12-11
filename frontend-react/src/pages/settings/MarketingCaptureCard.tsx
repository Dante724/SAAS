// P3-07 — where customers come from, captured with nobody typing it (Settings → Directories).
// Booking links and web forms pass their campaign tags on by themselves; here the shop picks the
// four check-in buttons, names its call tracking numbers and decides whether to show "medium".
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import Switch from "../../components/Switch";
import SaveFooter from "../../components/SaveFooter";
import TeklySelect from "../../components/TeklySelect";
import { SettingRow } from "../../components/SettingRow";
import { useMe } from "../../context/Me";

export type CaptureSettings = {
  show_medium: boolean;
  kiosk_sources: string[] | null;          // null = the first four of the list
  kiosk_buttons: string[];                 // what the check-in shows now
  tracking_numbers: { number: string; source: string; campaign?: string | null }[];
};
type Draft = { show_medium: boolean; own_buttons: boolean; buttons: string[]; numbers: CaptureSettings["tracking_numbers"] };

const field = "glass-input rounded-xl px-3 py-2 text-sm text-ink-primary disabled:opacity-60";
const draftOf = (s: CaptureSettings): Draft => ({
  show_medium: s.show_medium, own_buttons: s.kiosk_sources !== null,
  buttons: [...s.kiosk_buttons, "", "", "", ""].slice(0, 4), numbers: s.tracking_numbers.map((n) => ({ ...n })),
});

export default function MarketingCaptureCard() {
  const { can } = useMe();
  const canEdit = can("can_manage_settings");
  const [s, setS] = useState<Draft | null>(null);
  const [saved, setSaved] = useState<Draft | null>(null);
  const [sources, setSources] = useState<string[]>([]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.get<CaptureSettings>("/marketing/settings").then((r) => { const d = draftOf(r); setS(d); setSaved(d); })
      .catch((e) => setMsg({ ok: false, text: e.message }));
    api.get<{ items: { value: string }[] }>("/directories/by-key/lead_source/items")
      .then((r) => setSources((r.items || []).map((i) => i.value))).catch(() => setSources([]));
  }, []);
  if (!s) return msg ? <p role="alert" className="text-xs text-rose-600">{msg.text}</p> : null;
  const dirty = JSON.stringify(s) !== JSON.stringify(saved);
  const set = (patch: Partial<Draft>) => { setS({ ...s, ...patch }); setMsg(null); };
  const lock = canEdit ? undefined : "Needs the Manage settings right";

  async function save() {
    setBusy(true); setMsg(null);
    try {
      const r = await api.put<CaptureSettings>("/marketing/settings", {
        show_medium: s!.show_medium,
        ...(s!.own_buttons ? { kiosk_sources: s!.buttons.filter(Boolean) } : { reset_kiosk_sources: true }),
        tracking_numbers: s!.numbers.filter((n) => n.number.trim() && n.source.trim()),
      });
      const d = draftOf(r);
      setS(d); setSaved(d);
      setMsg({ ok: true, text: "Saved." });
    } catch (e: any) { setMsg({ ok: false, text: e.message }); }
    finally { setBusy(false); }
  }

  const pick = (value: string, onChange: (v: string) => void, id: string) => (
    <TeklySelect id={id} disabled={!canEdit} className={`${field} w-full`} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option>
      {[...new Set([...sources, value].filter(Boolean))].map((v) => <option key={v} value={v}>{v}</option>)}
    </TeklySelect>
  );

  return (
    <section aria-labelledby="mk-capture" title={lock} className={`bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-5 ${canEdit ? "" : "opacity-70"}`}>
      <h3 id="mk-capture" className="text-sm font-semibold text-ink-primary">Where customers come from</h3>
      <p className="mt-1 text-xs text-ink-tertiary leading-relaxed">
        Recorded for you: booking links and web forms pass on their campaign tags, calls to a tracking number bring its source,
        and walk-ins can tap a button at check-in. {lock ? <span className="font-medium text-ink-secondary">{lock}.</span> : null}
      </p>
      <div className="mt-2 divide-y divide-slate-100">
        <SettingRow label="Show medium" help="Medium (cpc, email…) comes from link tags. Most shops leave it hidden.">
          <Switch label="Show medium" disabled={!canEdit} on={s.show_medium} onChange={(v) => set({ show_medium: v })} />
        </SettingRow>
        <SettingRow label="Check-in buttons" help="“How did you hear about us?” on the check-in screen. Optional for the customer.">
          <div className="w-80 space-y-2">
            <label className="flex items-center gap-2 text-xs text-ink-secondary">
              <input type="checkbox" disabled={!canEdit} checked={s.own_buttons} onChange={(e) => set({ own_buttons: e.target.checked })} />
              Choose my own (otherwise the first four lead sources)
            </label>
            <div className="grid grid-cols-2 gap-2">
              {s.buttons.map((b, i) => (
                <div key={i}>{s.own_buttons
                  ? pick(b, (v) => set({ buttons: s.buttons.map((x, j) => (j === i ? v : x)) }), `mk-btn-${i}`)
                  : <div className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-ink-secondary">{b || "—"}</div>}</div>
              ))}
            </div>
          </div>
        </SettingRow>
        <SettingRow label="Call tracking numbers" help="A call to one of these numbers is recorded with its source.">
          <div className="w-80 space-y-2">
            {s.numbers.map((n, i) => (
              <div key={i} className="flex items-center gap-2">
                <input aria-label="Tracking number" disabled={!canEdit} value={n.number} placeholder="Number"
                  onChange={(e) => set({ numbers: s.numbers.map((x, j) => (j === i ? { ...x, number: e.target.value } : x)) })}
                  className={`${field} w-32`} />
                <div className="flex-1">{pick(n.source, (v) => set({ numbers: s.numbers.map((x, j) => (j === i ? { ...x, source: v } : x)) }), `mk-num-${i}`)}</div>
                <button type="button" disabled={!canEdit} aria-label="Remove number" onClick={() => set({ numbers: s.numbers.filter((_, j) => j !== i) })}
                  className="text-xs text-ink-tertiary hover:text-rose-600 disabled:opacity-50">Remove</button>
              </div>
            ))}
            <button type="button" disabled={!canEdit} onClick={() => set({ numbers: [...s.numbers, { number: "", source: "" }] })}
              className="text-xs font-semibold text-primary disabled:opacity-50">+ Add number</button>
          </div>
        </SettingRow>
      </div>
      {msg && !msg.ok && <div role="alert" className="mt-2 rounded-xl border px-3 py-2 text-xs bg-rose-50 border-rose-200 text-rose-700">{msg.text}</div>}
      {canEdit && <SaveFooter className="!px-0 !pb-0 !pt-2" dirty={dirty} busy={busy} onSave={save}
        onDiscard={() => { setS(saved); setMsg(null); }} msg={msg && msg.ok ? msg : null} saveLabel="Save" />}
    </section>
  );
}
