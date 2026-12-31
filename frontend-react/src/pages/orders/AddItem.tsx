// "Add item" on an open job: the same number box, Generate and names as the new job form. An item
// without a number can still go on by name only (a charger, a case).
import { useState } from "react";
import ItemNumberBox, { type ItemMatch } from "../../components/ItemNumberBox";
import NameSuggestInput from "../../components/NameSuggestInput";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import { identifierFields } from "../../lib/assetIdentifiers";
import { useTerminology } from "../../lib/useTerminology";

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";

export default function AddItem({ client, onAdd, onClose }: {
  client: { id: string; name?: string } | null;
  onAdd: (body: Record<string, unknown>) => Promise<string | null>;      // what went wrong, or null
  onClose: () => void;
}) {
  const term = useTerminology();
  const groups = term.groups.length ? term.groups.map((g) => g.label) : ["Device", "Vehicle", "Equipment"];
  const [groupPick, setGroup] = useState("");
  const group = groups.includes(groupPick) ? groupPick : groups[0];
  const rule = term.groups.find((g) => g.label === group)?.identifier || term.identifier;
  const box = identifierFields(rule?.allowed, rule?.primary)[0];
  const [nameOnly, setNameOnly] = useState(false);
  const [name, setName] = useState("");
  const [number, setNumber] = useState(""); const [given, setGiven] = useState("");
  const [item, setItem] = useState<ItemMatch | null>(null);
  const [newOwner, setNewOwner] = useState(false);
  const [brand, setBrand] = useState(""); const [model, setModel] = useState("");
  const [wrong, setWrong] = useState("");
  const [passcode, setPasscode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const clear = () => { setItem(null); setNewOwner(false); setBrand(""); setModel(""); setNumber(""); setGiven(""); };

  async function add() {
    if (busy) return;
    if (nameOnly ? !name.trim() : !(item || given || number.trim())) { setErr(nameOnly ? "Type what it is" : `Enter the ${box.kind === "serial" ? box.label.toLowerCase() : box.label}, or tap Generate if it has none`); return; }
    setBusy(true); setErr(null);
    const details = nameOnly ? { label: name.trim() }
      : item ? { asset_id: item.id, ...(newOwner ? { asset_new_owner: true } : {}) }
        : { asset_type: group, asset_brand: brand || null, asset_model: model || null, ...(given ? { asset_generate: true, asset_serial: given } : { [`asset_${box.kind}`]: number.trim() }) };
    const bad = await onAdd({ ...details, complaint: wrong.trim() || null, ...(!nameOnly && passcode.trim() ? { device_passcode: passcode.trim() } : {}) });
    setBusy(false);
    if (bad) setErr(bad); else onClose();
  }

  return (
    <div role="group" aria-label="Add item" className="form-sheet border-b border-hairline px-4 py-4">
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-6">
        {nameOnly ? <div className="col-span-full"><label htmlFor="add-name" className={LABEL}>What it is</label>
          <input id="add-name" autoFocus value={name} maxLength={200} onChange={(e) => setName(e.target.value)} className={INPUT} placeholder="Charger" /></div>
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
        <ControlButton variant="main" className="max-sm:h-11" busy={busy} onClick={add}>Add item</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={onClose}>Cancel</ControlButton>
      </div>
    </div>
  );
}
