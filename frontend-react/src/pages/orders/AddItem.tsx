// "Add item" on an open job: the same number box, Generate, names and full form as the new job form.
// An item without a number can still go on by name only (a charger, a case).
import { useEffect, useRef, useState } from "react";
import ItemNumberBox, { type ItemMatch } from "../../components/ItemNumberBox";
import NameSuggestInput from "../../components/NameSuggestInput";
import ControlButton from "../../components/ControlButton";
import { KeptLine } from "../../components/customerBox/parts";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import { reqStar, useFormLayout } from "../../lib/formLayout";
import { example, fieldName, hasPasscode } from "../../lib/itemForm";
import { useTerminology } from "../../lib/useTerminology";
import ItemPanel from "./create/ItemPanel";
import { alsoSaved, blankItem, closed, discarded, extras, inGroup, isBlank, itemBody, itemDefaults, numberFields, numberProblem, shopNeeds, useNumberMoves, withDefaults, type ItemDraft } from "./create/items";

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";

type Typed = { nameOnly: boolean; name: string; item: ItemDraft };
/** Kept by the job while it is open: what is half filled in, and the key a retry is sent with. */
export type AddDraft = { typed: Typed | null; err: string | null; body: string; key: string };

export default function AddItem({ client, kept, onPending, onAdd, onClose }: {
  client: { id: string; name?: string } | null;
  kept: AddDraft;
  onPending: (save: (() => Promise<boolean>) | null) => void;      // half filled in: closing the job asks first
  onAdd: (body: Record<string, unknown>) => Promise<string | null>;      // what went wrong, or null
  onClose: () => void;
}) {
  const term = useTerminology();
  const groups = term.groups.length ? term.groups.map((g) => g.label) : ["Device", "Vehicle", "Equipment"];
  const layout = useFormLayout("device");
  const [d, setD] = useState<ItemDraft>(kept.typed?.item || blankItem);
  const set = (p: Partial<ItemDraft>) => setD((was) => (was.full === d.full ? { ...was, ...p } : was));     // a number asked for before the full form was saved comes too late
  const group = groups.includes(d.group) ? d.group : groups[0];
  const box = numberFields(term, group)[0];
  useNumberMoves(d, box.kind, set);
  const { item } = d;
  const coded = hasPasscode(term.form, item?.asset_type || group) || !!d.passcode;
  const [nameOnly, setNameOnly] = useState(!!kept.typed?.nameOnly);
  const [name, setName] = useState(kept.typed?.name || "");
  const more = useRef<HTMLButtonElement>(null);
  const [full, setFull] = useState(false);      // the whole item form is open
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(kept.err);
  const defaults = useRef<Record<string, any>>({});      // what the shop's rules fill in on a new item
  useEffect(() => {
    let live = true;
    itemDefaults().then((v) => { if (live) { defaults.current = v; setD((was) => withDefaults(was, v)); } }).catch(() => { /* silent: a filled-in value is only a suggestion */ });
    return () => { live = false; };
  }, []);
  const clear = () => { setFull(false); setD((was) => ({ ...withDefaults(blankItem(), defaults.current), id: was.id, full: was.full, group: was.group, wrong: was.wrong, passcode: was.passcode })); };
  const pick = (m: ItemMatch, p?: ItemDraft) => { clear(); set({ item: m, brand: m.brand || "", model: m.model || "", ...(p ? { newOwner: p.newOwner, passcode: p.passcode, full: p.full } : {}) }); };
  const extra = extras(d, box.kind, layout), also = item ? [] : alsoSaved(d, numberFields(term, group), layout, term.form);

  function problem(): string | null {
    if (nameOnly) return name.trim() ? null : "Type what it is";
    const need = shopNeeds(layout, d);
    return numberProblem(d, box) || (need && (need.key === "brand" || need.key === "model" ? need.text : `${need.text} under More details`));
  }
  async function add(): Promise<boolean> {
    if (busy) return false;
    const wrong = problem(); if (wrong) { setErr(wrong); return false; }
    setBusy(true); setErr(kept.err = null);
    const { device_id: _on, ...fresh } = itemBody(d, group, true, layout, box.own);
    const details = nameOnly ? { label: name.trim() }
      : item ? { asset_id: item.id, ...(d.newOwner ? { asset_new_owner: true } : {}), ...(d.passcode.trim() ? { device_passcode: d.passcode.trim() } : {}) } : fresh;
    const bad = await onAdd({ ...details, complaint: d.wrong.trim() || null });
    setBusy(false);
    kept.err = bad;
    if (bad) setErr(bad); else onClose();
    return !bad;
  }
  const some = !isBlank(d, box.own) || !!name.trim();
  useEffect(() => {
    kept.typed = some ? { nameOnly, name, item: { ...d, waiting: false } } : null;
    onPending(some ? add : null);
  });

  return (
    <div role="group" aria-label="Add item" className="form-sheet border-b border-hairline px-4 py-4">
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-6">
        {nameOnly ? <div className="col-span-full"><label htmlFor="add-name" className={LABEL}>What it is</label>
          <input id="add-name" autoFocus value={name} maxLength={100} onChange={(e) => setName(e.target.value)} className={INPUT} placeholder="Charger" /></div>
          : <>
            <div className="col-span-full"><ItemNumberBox offer={full} label={box.label} kind={box.kind} placeholder={box.placeholder} value={d[box.kind]} onChange={(v) => set({ [box.kind]: v })} client={client}
              picked={item} onPick={(m) => pick(m)} onClear={clear} given={d.serial.trim() ? "" : d.taken} onGiven={(n) => set({ taken: n })} type={group} own={box.own} newOwner={d.newOwner} onNewOwner={(on) => set({ newOwner: on })}
              more={{ label: `Open the full ${term.asset.toLowerCase()} form`, open: () => setFull(true) }} /></div>
            <div className={`col-span-full ${box.own ? "sm:col-span-3" : "sm:col-span-2"}`}><label htmlFor="add-group" className={LABEL}>Group</label>
              {item ? <input id="add-group" readOnly value={item.asset_type || group} className={INPUT} />
                : <TeklySelect id="add-group" value={group} onChange={(e) => set(inGroup(d, term, group, e.target.value))} className={INPUT}>{groups.map((g) => <option key={g}>{g}</option>)}</TeklySelect>}</div>
            <div className={`min-w-0 ${box.own ? "col-span-full sm:col-span-3" : "sm:col-span-2"}`}><label htmlFor="add-brand" className={LABEL}>{fieldName(term.form, "brand", "Brand")}{!item && reqStar(layout, "brand")}</label>
              {item ? <input id="add-brand" readOnly value={d.brand} className={INPUT} /> : <NameSuggestInput id="add-brand" field="brand" group={group} template={term.key} value={d.brand} onChange={(v) => set({ brand: v })} className={INPUT} placeholder={example(term.form, "brand", "Samsung")} />}</div>
            <div className={`min-w-0 ${box.own ? "col-span-full" : "sm:col-span-2"}`}><label htmlFor="add-model" className={LABEL}>{fieldName(term.form, "model", "Model")}{!item && reqStar(layout, "model")}</label>
              {item ? <input id="add-model" readOnly value={d.model} className={INPUT} />
                : box.own ? <input id="add-model" autoComplete="off" maxLength={100} value={d.model} onChange={(e) => set({ model: e.target.value })} className={INPUT} placeholder={example(term.form, "model", "")} /> : <NameSuggestInput id="add-model" field="model" brand={d.brand} group={group} template={term.key} value={d.model} onChange={(v) => set({ model: v })} className={INPUT} placeholder={example(term.form, "model", "Galaxy S24 Ultra")} />}</div>
          </>}
        <div className={`col-span-full ${nameOnly || !coded ? "" : "sm:col-span-4"}`}><label htmlFor="add-wrong" className={LABEL}>What's wrong with it</label>
          <input id="add-wrong" value={d.wrong} maxLength={4000} onChange={(e) => set({ wrong: e.target.value })} className={INPUT} placeholder={example(term.form, "problem", "Screen cracked")} /></div>
        {!nameOnly && coded && <div className="col-span-full sm:col-span-2"><label htmlFor="add-passcode" className={LABEL}>Passcode</label>
          <input id="add-passcode" type="password" autoComplete="off" value={d.passcode} onChange={(e) => set({ passcode: e.target.value })} title="Kept locked on the item. Only staff who are allowed can see it." className={INPUT} placeholder="Optional" /></div>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        {!nameOnly && !item && <button ref={more} type="button" onClick={() => setFull(true)} className="hit44 rounded text-sm font-medium text-primary hover:underline">More details</button>}
        {!nameOnly && !item && extra && !also.length && <span className="-ml-2 min-w-0 truncate text-label text-ink-tertiary">{extra}</span>}
        {!nameOnly && !!also.length && <KeptLine names={also} onDiscard={() => { set(discarded(d, numberFields(term, group))); more.current?.focus(); }} />}
        <button type="button" onClick={() => { setNameOnly((v) => !v); setErr(null); }} className="hit44 rounded text-sm font-medium text-primary hover:underline">{nameOnly ? (box.own ? `Describe the ${term.asset.toLowerCase()}` : "It has a number") : "Add it by name only"}</button>
      </div>
      {err && <p role="alert" className="mt-3 flex items-start gap-2 text-sm text-rose-700"><M n="error" c="mt-0.5 text-base" />{err}</p>}
      <div className="mt-4 flex items-center gap-2.5">
        <ControlButton variant="main" className="max-sm:h-11" busy={busy} onClick={() => { void add(); }}>Add item</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={onClose}>Cancel</ControlButton>
      </div>
      {full && !item && <ItemPanel start={d} group={group} groups={groups} layout={layout} client={client} onClose={(began, left) => { setFull(false); setErr(null); setD((now) => closed(now, began, left)); }}
        onSave={(next) => { setFull(false); setErr(null); if (next.item) pick(next.item, next); else setD(next); }} />}
    </div>
  );
}
