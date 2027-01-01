// A scanner types wherever the cursor is. Left in a number box (cash received, a quantity), a barcode
// became the amount. This tells a scan in such a box from a person typing, puts the box back as it was
// and hands the code over.
import { useRef, type KeyboardEvent } from "react";
import { createWedgeDetector } from "../../lib/scanner";

/** `save` is called as a burst starts and returns how to put back what the typed digits changed meanwhile. */
export function useNumberFieldScan(onScan: (code: string) => void, save: () => () => void) {
  const cb = useRef({ onScan, save }); cb.current = { onScan, save };
  const at = useRef({ last: 0, was: "", back: () => {} });
  const code = useRef("");
  const det = useRef(createWedgeDetector((c) => { code.current = c; }, { minLength: 6 }));
  return (e: KeyboardEvent<HTMLElement>) => {
    const el = e.target as HTMLInputElement;
    if (el.tagName !== "INPUT" || el.type !== "number" || e.ctrlKey || e.metaKey || e.altKey) { det.current.reset(); return; }
    const now = e.timeStamp || performance.now();
    if (now - at.current.last > 50) { at.current.was = el.value; at.current.back = cb.current.save(); }      // a new burst: what there was before it
    at.current.last = now;
    if (!det.current.key(e.key, now)) return;
    e.preventDefault(); e.stopPropagation();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(el, at.current.was);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    at.current.back();
    cb.current.onScan(code.current);
  };
}
