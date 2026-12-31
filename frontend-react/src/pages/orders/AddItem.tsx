// "Add item" on an open job: the same number box, Generate and names as the new job form. An item
// without a number can still go on by name only (a charger, a case).
import { useEffect, useState } from "react";
import ItemNumberBox, { type ItemMatch } from "../../components/ItemNumberBox";
import NameSuggestInput from "../../components/NameSuggestInput";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import { identifierFields } from "../../lib/assetIdentifiers";
import { useTerminology } from "../../lib/useTerminology";

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";

type Typed = { nameOnly: boolean; name: string; group: string; number: string; given: string; item: ItemMatch | null; newOwner: boolean; brand: string; model: string; wrong: string; passcode: string };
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
  const was = kept.typed;
  const [groupPick, setGroup] = useState(was?.group || "");
  const group = groups.includes(groupPick) ? groupPick : groups[0];
  const rule = term.groups.find((g) => g.label === group)?.identifier || term.identifier;
  const box = identifierFields(rule?.allowed, rule?.primary)[0];
  const [nameOnly, setNameOnly] = useState(!!was?.nameOnly);
  const [name, setName] = useState(was?.name || "");
  const [number, setNumber] = useState(was?.number || ""); const [given, setGiven] = useState(was?.given || "");
  const [item, setItem] = useState<ItemMatch | null>(was?.item || null);
  const [newOwner, setNewOwner] = useState(!!was?.newOwner);
  const [brand, setBrand] = useState(was?.brand || ""); const [model, setModel] = useState(was?.model || "");
  const [wrong, setWrong] = useState(was?.wrong || "");
  const [passcode, setPasscode] = useState(was?.passcode || "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(kept.err);
  const clear = () => { setItem(null); setNewOwner(false); setBrand(""); setModel(""); setNumber(""); setGiven(""); };

  async function add(): Promise<boolean> {
    if (busy) return false;
    if (nameOnly ? !name.trim() : !(item || given || number.trim())) { setErr(nameOnly ? "Type what it is" : `Enter the ${box.kind === "serial" ? box.label.toLowerCase() : box.label}, or tap Generate if it has none`); return false; }
    setBusy(true); setErr(kept.err = null);
    const details = nameOnly ? { label: name.trim() }
      : item ? { asset_id: item.id, ...(newOwner ? { asset_new_owner: true } : {}) }
        : { asset_type: group, asset_brand: brand || null, asset_model: model || null, ...(given ? { asset_generate: true, asset_serial: given } : { [`asset_${box.kind}`]: number.trim() }) };
    const bad = await onAdd({ ...details, complaint: wrong.trim() || null, ...(!nameOnly && passcode.trim() ? { device_passcode: passcode.trim() } : {}) });
    setBusy(false);
    kept.err = bad;
    if (bad) setErr(bad); else onClose();
    return !bad;
  }
  const some = !!item || [name, number, given, brand, model, wrong, passcode].some((v) => v.trim());
  useEffect(() => {
    kept.typed = some ? { nameOnly, name, group: groupPick, number, given, item, newOwner, brand, model, wrong, passcode } : null;
    onPending(some ? add : null);
  });

  return (
    <div role="group" aria-label="Add item" className="form-sheet border-b border-hairline px-4 py-4">
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-6">
        {nameOnly ? <div className="col-span-full"><label htmlFor="add-name" className={LABEL}>What it is</label>
          <input id="add-name" autoFocus value={name} maxLength={100} onChange={(e) => setName(e.target.value)} className={INPUT} placeholder="Charger" /></div>
          : <>
            <div className="col-span-full"><ItemNumberBox label={box.label} kind={box.kind} placeholder={box.placeholder} value={number} onChange={setNumber} client={client}
              picked={item} onPick={(m) => { clear(); setItem(m); setBrand(m.brand || ""); setModel(m.model || ""); }} onClear={clear} given={given} onGiven={setGiven} type={group} newOwner={newOwner} onNewOwner={setNewOwner} /></div>
            <div className="col-span-full sm:col-span-2"><label htmlFor="add-group" className={LABEL}>Group</label>
              {item ? <input id="add-group" readOnly value={item.asset_type || group} className={INPUT} />
                : <TeklySelect id="add-group" value={group} onChange={(e) => setGroup(e.target.value)} className={INPUT}>{groups.map((g) => <option key={g}>{g}</option>)}</TeklySelect>}</div>
            <div className="min-w-0 sm:col-span-2"><label htmlFor="add-brand" className={LABEL}>Brand</label>
              {item ? <input id="add-brand" readOnly value={brand} className={INPUT} /> : <NameSuggestInput id="add-brand" field="brand" group={group} template={term.key} value={brand} onChange={setBrand} className={INPUT} placeholder="Samsung" />}</div>
            <div className="min-w-0 sm:col-span-2"><label htmlFor="add-model" className={LABEL}>Model</label>
              {item ? <input id="add-model" readOnly value={model} className={INPUT} /> : <NameSuggestInput id="add-model" field="model" brand={brand} group={group} template={term.key} value={model} onChange={setModel} className={INPUT} placeholder="Galaxy S24 Ultra" />}</div>
          </>}
        <div className={`col-span-full ${nameOnly ? "" : "sm:col-span-4"}`}><label htmlFor="add-wrong" className={LABEL}>What's wrong with it</label>
          <input id="add-wrong" value={wrong} maxLength={4000} onChange={(e) => setWrong(e.target.value)} className={INPUT} placeholder="Screen cracked" /></div>
        {!nameOnly && <div className="col-span-full sm:col-span-2"><label htmlFor="add-passcode" className={LABEL}>Passcode</label>
          <input id="add-passcode" type="password" autoComplete="off" value={passcode} onChange={(e) => setPasscode(e.target.value)} title="Kept locked on the item. Only staff who are allowed can see it." className={INPUT} placeholder="Optional" /></div>}
      </div>
      <button type="button" onClick={() => { setNameOnly((v) => !v); setErr(null); }} className="hit44 mt-3 rounded text-sm font-medium text-primary hover:underline">{nameOnly ? "It has a number" : "Add it by name only"}</button>
      {err && <p role="alert" className="mt-3 flex items-start gap-2 text-sm text-rose-700"><M n="error" c="mt-0.5 text-base" />{err}</p>}
      <div className="mt-4 flex items-center gap-2.5">
        <ControlButton variant="main" className="max-sm:h-11" busy={busy} onClick={() => { void add(); }}>Add item</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={onClose}>Cancel</ControlButton>
      </div>
    </div>
  );
}
