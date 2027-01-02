import { useState } from "react";
import Drawer from "../../components/Drawer";
import ControlButton from "../../components/ControlButton";
import Switch from "../../components/Switch";
import TeklySelect from "../../components/TeklySelect";
import { DEFAULT_PLACES, FIGURES, labelOf, put, saveMine, saveStaff, type Bar, type FigureId, type Places } from "./bar";

const PLACE = ["Left", "Middle", "Right"];
const ROW = "flex min-h-[44px] items-center gap-3 border-b border-hairline text-sm max-sm:min-h-[52px]";

// Customize the bar over Stock: your three places, or no bar at all. Whoever may change shop settings also
// chooses, for the whole shop, which figures the staff can have.
export default function StockBarDrawer({ bar, onSaved, onClose }: { bar: Bar; /** resolves once the page shows the new bar */ onSaved: () => Promise<void>; onClose: () => void }) {
  const [show, setShow] = useState(bar.show), [places, setPlaces] = useState<Places>(bar.places), [off, setOff] = useState<FigureId[]>(bar.staff_off || []);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const save = async () => {
    setBusy(true); setErr("");
    let done = "";
    try {
      // Only what changed: a place whose figure the shop switched off keeps it for when it comes back.
      const mine = { ...(show !== bar.show && { show }), ...(!same(places, bar.places) && { places }) };
      if (Object.keys(mine).length) { await saveMine(mine); done = "Your bar is saved, but what staff can see isn't."; }
      const staff = Object.fromEntries(FIGURES.filter((f) => bar.staff_off && off.includes(f.id) !== bar.staff_off.includes(f.id)).map((f) => [f.id, !off.includes(f.id)]));
      if (Object.keys(staff).length) await saveStaff(staff);
    } catch (e: any) { setErr(`${done || "Your changes didn't save."} ${e?.message || "Check your connection and try again."}`); setBusy(false); return; }
    await onSaved(); onClose();
  };
  const sel = "h-[34px] w-full rounded-md bg-white px-2.5 text-sm shadow-control max-sm:h-11";
  return (
    <Drawer title="Customize the bar" sub="The figures above your stock list." label="Customize the bar" onClose={onClose} size="sm"
      footer={<><ControlButton variant="main" busy={busy} onClick={save} className="max-sm:h-11">Save</ControlButton><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton>
        <button type="button" onClick={() => { setShow(true); setPlaces(DEFAULT_PLACES.map((f) => (f && bar.allowed.includes(f) ? f : null))); }} className="hit44 ml-auto text-label font-medium text-primary hover:underline">Back to the default</button></>}>
      {err && <p role="alert" className="mb-3 text-sm text-rose-700">{err}</p>}
      <section className="mb-6">
        <h4 className="pb-1.5 text-label font-medium text-ink-tertiary">Your bar</h4>
        <div className="border-t border-hairline">
        <div className={ROW}>
          <span className="min-w-0 flex-1 text-ink-primary">Show the bar{!show && <span className="block text-xs text-ink-tertiary">Bring it back from the bookmark button above the list.</span>}</span>
          <Switch size="sm" on={show} onChange={setShow} label="Show the bar" />
        </div>
        {show && PLACE.map((name, i) => (
          <label key={name} className={ROW}>
            <span className="w-16 shrink-0 text-ink-primary">{name}</span>
            <span className="min-w-0 flex-1"><TeklySelect aria-label={name} value={places[i] || ""} onChange={(e) => setPlaces(put(places, i, (e.target.value || null) as FigureId | null))} className={sel}>
              {bar.allowed.map((id) => <option key={id} value={id}>{labelOf(id)}</option>)}
              <option value="">Nothing</option>
            </TeklySelect></span>
          </label>
        ))}
        </div>
      </section>
      {bar.staff_off && <section>
        <h4 className="text-label font-medium text-ink-tertiary">What staff can see</h4>
        <p className="pb-2 text-xs text-ink-tertiary">For the whole shop. People who can change shop settings, like you, keep every figure.</p>
        <ul aria-label="What staff can see" className="border-t border-hairline">
          {FIGURES.map((f) => (
            <li key={f.id} className={ROW}>
              <span className="min-w-0 flex-1 text-ink-primary">{f.label}<span className="block text-xs text-ink-tertiary">{f.about}</span></span>
              <Switch size="sm" on={!off.includes(f.id)} onChange={(on) => setOff(on ? off.filter((x) => x !== f.id) : [...off, f.id])} label={`Staff can see ${f.label}`} />
            </li>
          ))}
        </ul>
      </section>}
    </Drawer>
  );
}
