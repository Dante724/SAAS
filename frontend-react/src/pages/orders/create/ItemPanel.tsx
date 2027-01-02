import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import ControlButton from "../../../components/ControlButton";
import CustomFields from "../../../components/CustomFields";
import Drawer from "../../../components/Drawer";
import ItemNumberBox, { type ItemMatch } from "../../../components/ItemNumberBox";
import NameSuggestInput from "../../../components/NameSuggestInput";
import ScanButton from "../../../components/ScanButton";
import TeklySelect from "../../../components/TeklySelect";
import TradeFields from "../../../components/TradeFields";
import { M } from "../../../components/Shell";
import { LayoutFields, reqStar, type LayoutItem } from "../../../lib/formLayout";
import { example, fieldName, hasPasscode, tradeFields } from "../../../lib/itemForm";
import { useTerminology } from "../../../lib/useTerminology";
import { inGroup, numberFields, numberProblem, NUMBERS, shopNeeds, type ItemDraft } from "./items";

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";
export const CONDITIONS = ["New", "Good", "Fair", "Poor", "For parts"];

/** The unlock code, masked until asked for. Kept locked on the item once saved. */
export function PasscodeInput({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative">
      <M n="lock" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
      <input id={id} type={show ? "text" : "password"} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)}
        aria-describedby={`${id}-note`} title="Kept locked on the item. Only staff who are allowed can see it." className={`${INPUT} !pl-9 ${value ? "!pr-10" : ""}`} placeholder="So the technician can test it" />
      <span id={`${id}-note`} className="sr-only">Kept locked on the item. Only staff who are allowed can see it.</span>
      {value && <button type="button" onClick={() => setShow((v) => !v)} aria-label={show ? "Hide passcode" : "Show passcode"} title={show ? "Hide" : "Show"}
        className="hit44 absolute right-1 top-1/2 grid h-7 w-7 -translate-y-1/2 place-items-center rounded text-ink-tertiary hover:text-ink-primary"><M n={show ? "visibility_off" : "visibility"} c="text-base" /></button>}
    </div>
  );
}

/** Every field of the shop's item form, over the job. It works on its own copy of the item: the form
 *  behind gets it with Add or Save. Cancel hands back what was typed, unchecked. Nothing is sent from here. */
export default function ItemPanel({ start, group: startGroup, groups, layout, client, passcodeMark, check, onSave, onClose }: {
  start: ItemDraft;      // as the short form has it now
  group: string; groups: string[];
  layout: LayoutItem[] | null;                             // the shop's item form
  client: { id: string; name?: string } | null;            // who it is for, when known
  passcodeMark?: ReactNode;
  /** Anything the form itself still wants, such as a number used by another item on it. */
  check?: (d: ItemDraft) => string | null;
  onSave: (d: ItemDraft) => void;
  /** Closed without Add or Save: how it began, and how it was left. */
  onClose: (began: ItemDraft, left: ItemDraft) => void;
}) {
  const term = useTerminology();
  const noun = term.asset.toLowerCase(), id = useId();
  const [d, setD] = useState<ItemDraft>({ ...start, group: startGroup, waiting: false });
  const [began] = useState(start);
  const set = (p: Partial<ItemDraft>) => { setD((was) => ({ ...was, ...p })); setErr(null); };
  const [err, setErr] = useState<string | null>(null);
  const head = useRef<HTMLSpanElement>(null), body = useRef<HTMLDivElement>(null);
  useEffect(() => { head.current?.focus({ preventScroll: true }); }, []);
  // A number asked for on the short form arrives here while this is open, unless one was typed or taken here.
  useEffect(() => {
    if (start.taken === began.taken) return;
    setD((was) => (was.item || NUMBERS.some((k) => was[k] !== began[k]) ? was : { ...was, ...Object.fromEntries(NUMBERS.map((k) => [k, start[k]])) }));
  }, [start.taken]);   // eslint-disable-line react-hooks/exhaustive-deps
  const lone = !!term.form && !term.form.labels.condition;      // without Condition these two have no neighbor
  const [main, ...others] = numberFields(term, d.group);

  const ownGroup = d.group === startGroup ? start.group : d.group;
  const leave = () => onClose(began, { ...d, group: ownGroup });
  function save() {
    const none = numberProblem(d, main), need = none ? { text: none, key: "identifiers" } : shopNeeds(layout, d);
    const bad = need?.text || check?.(d);
    if (bad) {
      setErr(bad);
      const key = need?.key || "identifiers";
      body.current?.querySelector(`[data-part="${key}"], [data-field="${key}"]`)?.querySelector<HTMLElement>("input, select, textarea, button")?.focus();
      return;
    }
    onSave({ ...d, before: null, group: ownGroup, full: start.full + 1 });
  }

  const cell = (key: string, label: string, el: ReactNode, mark: ReactNode = reqStar(layout, key)) =>
    <div data-part={key} className="min-w-0"><label htmlFor={`${id}-${key}`} className={LABEL}>{label}{mark}</label>{el}</div>;
  const numbers = (
    <div className="grid grid-cols-2 gap-x-4 gap-y-3.5">
      <div data-part="identifiers" className="col-span-2">
        <ItemNumberBox offer id={`${id}-number`} label={main.label} kind={main.kind} placeholder={main.placeholder} value={d[main.kind]} onChange={(v) => set({ [main.kind]: v })}
          client={client} picked={d.item} onPick={(m: ItemMatch) => set({ item: m, newOwner: false })} onClear={() => set({ item: null, newOwner: false })}
          given={d.serial.trim() ? "" : d.taken} onGiven={(n) => set({ taken: n })} type={d.group} own={main.own} newOwner={d.newOwner} onNewOwner={(on) => set({ newOwner: on })} />
      </div>
      {!d.item && others.map((f) => (
        <div key={f.kind} className="col-span-2 min-w-0 sm:col-span-1"><label htmlFor={`${id}-${f.kind}`} className={LABEL}>{f.label}</label>
          <div className="flex items-center gap-2.5 max-sm:gap-2">
            <input id={`${id}-${f.kind}`} autoComplete="off" value={d[f.kind]} onChange={(e) => set({ [f.kind]: e.target.value })} className={INPUT} placeholder={f.placeholder} />
            <ScanButton className="!w-[42px] !px-0 !text-ink-primary max-sm:!w-11" title={`Scan ${f.label}`} onScan={(code) => set({ [f.kind]: code })} />
          </div></div>
      ))}
    </div>
  );
  const passcode = hasPasscode(term.form, d.group) || d.passcode ? cell("passcode", `${term.asset === "Asset" ? "Device" : term.asset} passcode`, <PasscodeInput id={`${id}-passcode`} value={d.passcode} onChange={(v) => set({ passcode: v })} />, passcodeMark) : null;
  // The unlock code is not one of the shop's fields: it follows them.
  const placed = layout && [...layout, { ref: "sys:passcode", kind: "system" as const, key: "passcode", label: "", visible: true, required: false }];
  // A job's item always has a number, so its box shows even in a shop whose item form hides it.
  const hidesNumber = !!layout && !layout.some((i) => i.kind === "system" && i.key === "identifiers" && i.visible);

  return createPortal(
    <Drawer label={`${term.asset} details`} onClose={leave} size="form" z={60}
      title={<span ref={head} tabIndex={-1} className="outline-none">{start.full ? `${term.asset} details` : `New ${noun}`}</span>}
      sub={client ? `For ${client.name || "this customer"}` : undefined}
      footer={<>
        {err && <p role="alert" className="flex w-full items-start gap-2 text-sm text-rose-700"><M n="error" c="mt-0.5 text-base" />{err}</p>}
        <ControlButton variant="main" className="max-sm:h-11 max-sm:px-4" onClick={save}>{d.item ? `Use this ${noun}` : start.full ? "Save" : `Add ${noun}`}</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={leave}>Cancel</ControlButton>
      </>}>
      <div ref={body} className="form-sheet space-y-3.5">
        {(d.item || hidesNumber) && numbers}
        {!d.item && <LayoutFields layout={placed} gap="gap-x-4 gap-y-3.5" blocks={{
          ...(hidesNumber ? {} : { identifiers: { el: numbers } }),
          asset_type: { half: true, el: cell("asset_type", "Group", <TeklySelect id={`${id}-asset_type`} value={d.group} onChange={(e) => set(inGroup(d, term, d.group, e.target.value))} className={INPUT}>{groups.map((g) => <option key={g}>{g}</option>)}</TeklySelect>) },
          condition: { half: true, el: cell("condition", "Condition", <TeklySelect id={`${id}-condition`} value={d.condition} onChange={(e) => set({ condition: e.target.value })} className={`${INPUT} ${d.condition ? "" : "is-empty"}`}><option value="">Not set</option>{CONDITIONS.map((c) => <option key={c}>{c}</option>)}</TeklySelect>) },
          brand: { half: true, el: cell("brand", fieldName(term.form, "brand", "Brand"), <NameSuggestInput id={`${id}-brand`} field="brand" group={d.group} template={term.key} value={d.brand} onChange={(v) => set({ brand: v })} className={INPUT} placeholder={example(term.form, "brand", "Samsung")} />) },
          model: { half: !lone, el: cell("model", fieldName(term.form, "model", "Model"), main.own
            ? <input id={`${id}-model`} autoComplete="off" maxLength={100} value={d.model} onChange={(e) => set({ model: e.target.value })} className={INPUT} placeholder={example(term.form, "model", "")} />
            : <NameSuggestInput id={`${id}-model`} field="model" brand={d.brand} group={d.group} template={term.key} value={d.model} onChange={(v) => set({ model: v })} className={INPUT} placeholder={example(term.form, "model", "Galaxy S24 Ultra")} />) },
          color: { half: !lone, el: cell("color", fieldName(term.form, "color", "Color"), <input id={`${id}-color`} autoComplete="off" value={d.color} onChange={(e) => set({ color: e.target.value })} className={INPUT} placeholder={example(term.form, "color", "Titanium Black")} />) },
          ...(passcode ? { passcode: { half: true, el: passcode } } : {}),
        }} custom={(ids) => <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 empty:hidden sm:grid-cols-6"><CustomFields entity="device" only={ids} cells="all" value={d.custom} onChange={(v) => set({ custom: v })} creating
          onAutofill={(v) => { if (began.filled === "{}" && !began.full) setD((was) => (was.filled === "{}" ? { ...was, custom: { ...v, ...was.custom }, filled: JSON.stringify(v) } : was)); }} /></div>} />}
        {!d.item && <TradeFields fields={tradeFields(term.form, d.group, d.custom, layout)} value={d.custom} onChange={(v) => set({ custom: v })} />}
        {d.item && passcode && <div className="grid grid-cols-2 gap-x-4"><div className="col-span-2 sm:col-span-1">{passcode}</div></div>}
      </div>
    </Drawer>, document.body);
}
