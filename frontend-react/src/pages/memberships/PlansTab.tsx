import { useEffect, useRef, useState, type ReactNode } from "react";
import TeklySelect from "../../components/TeklySelect";
import ControlButton from "../../components/ControlButton";
import FloatingMenu from "../../components/FloatingMenu";
import { LoadFailed, Toolbar } from "../../components/Sheet";
import { confirmDialog } from "../../lib/dialog";
import { fetchAll } from "../../lib/fetchAll";
import { INPUT, LABEL, Segments } from "../orders/jobSheet";
import { M } from "../../components/Shell";
import Drawer from "../../components/Drawer";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import { money } from "../orders/types";
import { type Plan, type PlanItem } from "./shared";
import { loadFailed, showNotice } from "../../lib/notice";
import { NumField } from "../../components/SettingRow";
import { laborText } from "../../lib/labor";
import { Badge } from "../../components/Card";

// Catalog › Plans: what the shop sells as a membership. Each plan is a short list of what's
// included; the editor keeps the everyday fields up front and the season options tucked away.

type Svc = { id: string; name: string; price?: number };
const STARTER_TEMPLATES = [
  { k: "marine", label: "Boat Care", get hint() { return laborText("Spring launch, winterisation, haul-out, 10% off labour"); } },
  { k: "auto", label: "Auto Care", get hint() { return laborText("3 oil changes, 2 tyre rotations, an inspection, 10% off labour"); } },
  { k: "electronics", label: "Device Protect", get hint() { return laborText("A screen repair, 2 battery checks, 15% off labour, a loaner"); } },
];
const SWATCHES = ["#0059ba", "#0f766e", "#7c3aed", "#b45309", "#be123c", "#334155"];

const blankItem = (kind: PlanItem["kind"]): PlanItem => ({ kind, service_id: null, label: "", qty: 1, pct: 10, applies_to: "labour", window_start: null, window_end: null, rollover: false });
const blankPlan = (): Omit<Plan, "id" | "members"> => ({ name: "", description: "", template_key: null, asset_group_ids: [], price_monthly: null,
  price_yearly: null, term: "rolling", season_start: null, season_end: null, presale_days: 60, late_join: "prorated", color: SWATCHES[0], active: true, items: [] });

type Draft = Omit<Plan, "id" | "members"> & { id?: string; members?: number };

export default function PlansTab() {
  const assets = useAssets();
  const { can } = useMe();
  const canEdit = can("can_manage_membership_plans");
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [edit, setEdit] = useState<Draft | null>(null);
  const [menu, setMenu] = useState<string | null>(null);      // the button the template menu hangs from
  const [report, setReport] = useState<Record<string, { money_in: number; value_given: number }>>({});
  const load = () => { setFailed(false); api.get<{ items: Plan[] }>("/memberships/plans").then((r) => setPlans(r.items || [])).catch(() => setFailed(true)); };
  useEffect(() => {
    load();
    // Owners see what each plan brought in against the work it gave away (last 12 months).
    if (can("can_see_profit")) api.get<{ plans: { plan_id: string; money_in: number; value_given: number }[] }>("/memberships/reports/profitability")
      .then((r) => setReport(Object.fromEntries((r.plans || []).map((p) => [p.plan_id, p])))).catch(loadFailed("plan profitability"));
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  async function fromStarter(k: string) {
    setMenu(null);
    try {
      const r = await api.get<{ items: any[] }>(`/memberships/plans/starters?template=${k}`);
      if (r.items?.[0]) setEdit({ ...blankPlan(), ...r.items[0] });
    } catch { showNotice("Couldn't open the template. Try again."); }
  }
  const template = (id: string, word: string) => (
    <ControlButton id={id} onClick={() => setMenu((m) => (m === id ? null : id))} aria-haspopup="menu" aria-expanded={menu === id}>
      {word}<M n={menu === id ? "expand_less" : "expand_more"} c="text-base text-ink-tertiary" />
    </ControlButton>
  );

  return (
    <div className="space-y-4">
      {canEdit && <Toolbar>
        <ControlButton variant="main" aria-label="New plan" onClick={() => setEdit(blankPlan())} icon={<M n="add" c="text-base" />}>Plan</ControlButton>
        {template("plan-starters", "From a template")}
      </Toolbar>}
      <p className="text-sm text-ink-tertiary">Sell included services and member discounts monthly or yearly. {assets ? "Plans go on a customer's boat, vehicle or device." : "A plan covers all of the customer's jobs."}</p>
      {menu && (
        <FloatingMenu anchorSel={`#${menu}`} onClose={() => setMenu(null)} width={320} label="Templates">
          <div className="px-2.5 pb-1.5 pt-1 text-xs text-ink-tertiary">Start from your trade. You can change every price and item before saving.</div>
          {STARTER_TEMPLATES.map((t) => (
            <button key={t.k} type="button" role="menuitem" onClick={() => fromStarter(t.k)} className="block w-full rounded-md px-2.5 py-2 text-left hover:bg-slate-50">
              <span className="block text-sm font-medium text-ink-primary">{t.label}</span>
              <span className="block text-xs text-ink-tertiary">{laborText(t.hint)}</span>
            </button>))}
        </FloatingMenu>
      )}
      {failed ? <LoadFailed what="the plans" onRetry={load} /> : !plans && <p className="text-sm text-ink-tertiary">Loading…</p>}
      {!failed && plans?.length === 0 && (
        <div className="rounded-lg bg-white shadow-control">
          <EmptyState icon={<M n="workspace_premium" c="text-lg" />} title="No plans yet"
            body={canEdit ? "Start from a template for your trade, then adjust the prices." : "Plans the shop sells show here once they're added."}
            action={canEdit && template("plan-starters-first", "Choose a template")} />
        </div>
      )}
      {!failed && <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {plans?.map((p) => <PlanCard key={p.id} p={p} r={report[p.id]} onOpen={canEdit ? () => setEdit(p) : undefined} />)}
      </div>}
      {edit && <PlanEditor plan={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); load(); }} />}
    </div>
  );
}

function PlanCard({ p, r, onOpen }: { p: Plan; r?: { money_in: number; value_given: number }; onOpen?: () => void }) {
  const yearly = !!p.price_yearly;
  const Box = onOpen ? "button" : "div";
  return (
    <Box {...(onOpen ? { type: "button" as const, onClick: onOpen } : {})} className={`flex flex-col rounded-lg bg-white p-5 text-left shadow-control ${onOpen ? "transition-shadow hover:shadow-clay-card" : ""}`}>
      <span className="flex w-full items-center gap-2">
        <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: p.color }} />
        <span className="min-w-0 truncate text-base font-semibold text-ink-primary">{p.name}</span>
        {!p.active && <Badge size="sm" className="ml-auto shrink-0">Not on sale</Badge>}
      </span>
      <span className="mt-3 flex w-full items-baseline gap-1.5">
        <span className="text-[22px] font-semibold leading-8 tracking-tight tabular-nums text-ink-primary">{money(yearly ? p.price_yearly! : p.price_monthly || 0)}</span>
        <span className="text-sm text-ink-tertiary">{yearly ? "a year" : "a month"}</span>
        {yearly && p.price_monthly ? <span className="ml-auto text-label text-ink-tertiary">or {money(p.price_monthly)} a month</span> : null}
      </span>
      <ul className="mt-4 w-full flex-1 space-y-2 border-t border-hairline pt-4">{p.items.map((i) => (
        <li key={i.id} className="flex gap-2 text-sm text-ink-secondary"><M n="check" c="mt-0.5 text-base text-ink-tertiary" />{i.text}</li>))}</ul>
      <span className="mt-4 block w-full border-t border-hairline pt-3 text-label text-ink-tertiary">
        <span className="flex justify-between gap-3"><span>{p.members} {p.members === 1 ? "member" : "members"}</span>
          {p.value_yearly ? <span>Worth {money(p.value_yearly)} a year</span> : null}</span>
        {p.term === "season" && <span className="mt-1 block">Season {p.season_start} to {p.season_end}</span>}
        {r && (r.money_in > 0 || r.value_given > 0) && (
          <span className="mt-1 flex items-center justify-between gap-3">
            <span>Last 12 months: {money(r.money_in)} in, {money(r.value_given)} of work given</span>
            <Badge tone={r.money_in >= r.value_given ? "success" : "warning"} size="sm" className="shrink-0">{r.money_in >= r.value_given ? "Paying off" : "Giving more"}</Badge>
          </span>
        )}
      </span>
    </Box>
  );
}

const Section = ({ title, note, children }: { title: string; note?: string; children: ReactNode }) => (
  <section aria-label={title} className="mt-7 border-t border-hairline pt-6">
    <h3 className="text-base font-semibold text-ink-primary">{title}</h3>
    {note && <p className="mt-0.5 text-label text-ink-tertiary">{note}</p>}
    <div className="mt-4">{children}</div>
  </section>
);

function PlanEditor({ plan, onClose, onSaved }: { plan: Draft; onClose: () => void; onSaved: () => void }) {
  const [p, setP] = useState(plan);
  const [svcs, setSvcs] = useState<Svc[]>([]);
  const [more, setMore] = useState(plan.term === "season" || plan.items.some((i) => i.window_start || i.rollover));
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { fetchAll<Svc>("/catalog/services").then(setSvcs).catch(loadFailed("services")); }, []);
  const set = (patch: Partial<typeof p>) => setP((x) => ({ ...x, ...patch }));
  const setItem = (i: number, patch: Partial<PlanItem>) => set({ items: p.items.map((it, j) => (j === i ? { ...it, ...patch } : it)) });
  const sent = (x: Draft) => JSON.stringify({ ...x, price_monthly: x.price_monthly || null, price_yearly: x.price_yearly || null });
  const changed = sent(p) !== sent(plan);
  const close = async () => {
    if (!changed || await confirmDialog("What you changed here isn't saved yet.", { title: "Leave without saving?", confirmLabel: "Leave", cancelLabel: "Keep editing" })) onClose();
  };

  async function save() {
    if (sending.current) return;
    sending.current = true; setErr(null);
    try {
      const n = plan.members || 0;
      const same = (x: Draft) => JSON.stringify([x.price_monthly || null, x.price_yearly || null, x.items, x.term, x.season_start, x.season_end]);
      if (p.id && n > 0 && same(p) !== same(plan) && !(await confirmDialog(
        `${n} ${n === 1 ? "customer is" : "customers are"} on this plan now. What's included changes for them straight away, and a new price applies from their next renewal.`,
        { title: "Change it for current members too?", confirmLabel: "Save for everyone", cancelLabel: "Keep editing" }))) return;
      setBusy(true);
      const body = { ...p, price_monthly: p.price_monthly || null, price_yearly: p.price_yearly || null,
        items: p.items.map(({ id, text, service_name, ...rest }) => rest) };   // eslint-disable-line @typescript-eslint/no-unused-vars
      if (p.id) await api.put(`/memberships/plans/${p.id}`, body); else await api.post("/memberships/plans", body);
      onSaved();
    } catch (e: any) { setErr(e?.message || "Couldn't save the plan. Try again."); }
    finally { sending.current = false; setBusy(false); }
  }
  const title = p.id ? "Edit plan" : "New plan";
  const check = "flex items-center gap-2 text-sm text-ink-primary max-sm:min-h-11";

  return (
    <Drawer size="form" label={title} title={title} sub={p.id ? `${plan.members || 0} ${plan.members === 1 ? "member" : "members"}` : undefined} onClose={close}
      footer={<>
        {err && <p role="alert" className="w-full text-sm text-rose-600">{err}</p>}
        <ControlButton variant="main" onClick={save} busy={busy} disabled={!p.name.trim()}>{busy ? "Saving…" : "Save plan"}</ControlButton>
        <ControlButton onClick={close}>Cancel</ControlButton>
      </>}>
      <div className="form-sheet">
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2"><label htmlFor="plan-name" className={LABEL}>Plan name</label>
            <input id="plan-name" value={p.name} onChange={(e) => set({ name: e.target.value })} placeholder="Boat Care" maxLength={120} className={INPUT} /></div>
          <div><label htmlFor="plan-month" className={LABEL}>Monthly price</label>
            <NumField id="plan-month" value={p.price_monthly} onChange={(v) => set({ price_monthly: v })} unit="a month" width="w-full" /></div>
          <div><label htmlFor="plan-year" className={LABEL}>Yearly price</label>
            <NumField id="plan-year" value={p.price_yearly} onChange={(v) => set({ price_yearly: v })} unit="a year" width="w-full" /></div>
        </div>
        <p className="mt-2 text-label text-ink-tertiary">{p.price_monthly && p.price_yearly && p.price_monthly * 12 > p.price_yearly
          ? <span className="text-emerald-700">Paying yearly saves members {money(p.price_monthly * 12 - p.price_yearly)}.</span>
          : "Leave a price empty if you don't sell it that way."}</p>
        <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-3">
          <label className={check}><input type="checkbox" checked={p.active} onChange={(e) => set({ active: e.target.checked })} />On sale</label>
          <span role="group" aria-label="Colour" className="flex items-center gap-2.5">{SWATCHES.map((c) => (
            <button key={c} type="button" aria-label={`Colour ${c}`} aria-pressed={p.color === c} onClick={() => set({ color: c })} className={`hit44 h-5 w-5 rounded-full ${p.color === c ? "ring-2 ring-slate-400 ring-offset-2" : ""}`} style={{ background: c }} />))}</span>
        </div>

        <Section title="What's included" note="Counts are for each plan year. Work orders use them up automatically.">
          <div className="divide-y divide-[rgb(var(--c-hairline))]">
            {p.items.map((it, i) => (
              <div key={i} className="py-3 first:pt-0">
                <div className="flex items-center gap-2.5">
                  {it.kind === "service" ? (<>
                    <TeklySelect aria-label="Included service" value={it.service_id || ""} onChange={(e) => setItem(i, { service_id: e.target.value, label: svcs.find((s) => s.id === e.target.value)?.name || "" })} className="glass-input min-w-0 flex-1">
                      <option value="">Choose a service…</option>
                      {it.service_id && !svcs.some((s) => s.id === it.service_id) && <option value={it.service_id}>{it.service_name || it.label || "Service"}</option>}
                      {svcs.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                    </TeklySelect>
                    <NumField label="Times per year" value={it.qty} onChange={(v) => setItem(i, { qty: Math.round(v) })} unit="times" />
                  </>) : it.kind === "discount" ? (<>
                    <NumField label="Discount percent" value={it.pct} max={100} onChange={(v) => setItem(i, { pct: v })} unit="% off" />
                    <TeklySelect aria-label="Discount applies to" value={it.applies_to} onChange={(e) => setItem(i, { applies_to: e.target.value as PlanItem["applies_to"] })} className="glass-input min-w-0 flex-1">
                      <option value="labour">{laborText("Labour")}</option><option value="parts">Parts</option><option value="both">{laborText("Labour and parts")}</option>
                    </TeklySelect>
                  </>) : (
                    <input aria-label="Perk" value={it.label} onChange={(e) => setItem(i, { label: e.target.value })} placeholder="Priority slot when the yard is busy" className="glass-input min-w-0 flex-1" />
                  )}
                  <button type="button" aria-label="Remove" title="Remove" onClick={() => set({ items: p.items.filter((_, j) => j !== i) })} className="hit44 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="close" c="text-base" /></button>
                </div>
                {it.kind === "service" && more && (
                  <div className="mt-3 flex flex-wrap items-end gap-x-4 gap-y-3">
                    <div><label htmlFor={`win-start-${i}`} className={LABEL}>Book from (month-day)</label>
                      <input id={`win-start-${i}`} placeholder="10-01" value={it.window_start || ""} onChange={(e) => setItem(i, { window_start: e.target.value || null })} className="glass-input w-28" /></div>
                    <div><label htmlFor={`win-end-${i}`} className={LABEL}>Book until (month-day)</label>
                      <input id={`win-end-${i}`} placeholder="11-30" value={it.window_end || ""} onChange={(e) => setItem(i, { window_end: e.target.value || null })} className="glass-input w-28" /></div>
                    <label className={`${check} h-[34px]`}><input type="checkbox" checked={it.rollover} onChange={(e) => setItem(i, { rollover: e.target.checked })} />Unused carries over</label>
                  </div>
                )}
              </div>
            ))}
            {!p.items.length && <p className="pb-3 text-sm text-ink-tertiary">Nothing yet. Add a service, a discount or a perk.</p>}
          </div>
          <div className="mt-2 flex flex-wrap gap-2.5">
            <ControlButton onClick={() => set({ items: [...p.items, blankItem("service")] })}>+ Service</ControlButton>
            <ControlButton onClick={() => set({ items: [...p.items, blankItem("discount")] })}>+ Member discount</ControlButton>
            <ControlButton onClick={() => set({ items: [...p.items, { ...blankItem("perk"), qty: 0 }] })}>+ Perk</ControlButton>
          </div>
        </Section>

        {!more ? (
          <div className="mt-7 border-t border-hairline pt-5"><button type="button" onClick={() => setMore(true)} className="hit44 text-sm font-medium text-primary hover:underline">+ Season dates and booking windows</button></div>
        ) : (
          <Section title="Plan year">
            <Segments label="Plan year" value={p.term} onChange={(v) => set({ term: v as Plan["term"] })}
              options={[{ v: "rolling", t: "12 months from joining" }, { v: "season", t: "A fixed season" }]} />
            {p.term === "season" && (
              <div className="mt-4 grid grid-cols-2 gap-4">
                <div><label htmlFor="plan-from" className={LABEL}>Season start (month-day)</label>
                  <input id="plan-from" placeholder="04-01" value={p.season_start || ""} onChange={(e) => set({ season_start: e.target.value })} className={INPUT} /></div>
                <div><label htmlFor="plan-to" className={LABEL}>Season end (month-day)</label>
                  <input id="plan-to" placeholder="03-31" value={p.season_end || ""} onChange={(e) => set({ season_end: e.target.value })} className={INPUT} /></div>
                <div><label htmlFor="plan-presale" className={LABEL}>On sale before it starts</label>
                  <NumField id="plan-presale" value={p.presale_days} onChange={(v) => set({ presale_days: Math.round(v) })} unit="days" width="w-full" /></div>
                <div><label htmlFor="plan-late" className={LABEL}>Late joiners pay</label>
                  <TeklySelect id="plan-late" value={p.late_join} onChange={(e) => set({ late_join: e.target.value as Plan["late_join"] })} className={INPUT}>
                    <option value="prorated">For the months left</option><option value="full">The full price</option>
                  </TeklySelect></div>
              </div>
            )}
          </Section>
        )}
      </div>
    </Drawer>
  );
}
