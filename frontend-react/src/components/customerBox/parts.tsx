import { forwardRef, useId, type ButtonHTMLAttributes, type InputHTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { Loader2, Plus, Search } from "lucide-react";
import type { Hit } from "./server";
import { useAssets } from "../../hooks/useAssets";

// Sizes come from the approved drawings: 34px controls with 6px corners (44px on a phone or in
// Tekly Go), 8px card corners, and one hairline ring in place of a border.
const RING = "shadow-[0_1px_1px_rgba(20,33,63,.06),0_0_0_1px_#d8e0eb] dark:shadow-[0_0_0_1px_rgb(var(--c-line-300))]";
export const cardLook = `rounded-lg bg-white ${RING}`;
/** The list under a box: it floats over what is below. */
export const menuLook = "overflow-hidden rounded-lg bg-white py-1.5 shadow-[0_0_0_1px_#d8e0eb,0_12px_28px_rgba(20,33,63,.14)] dark:shadow-[0_0_0_1px_rgb(var(--c-line-300))]";
const height = (touch?: boolean) => (touch ? "h-11" : "h-[34px] max-sm:h-11");

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { main?: boolean; touch?: boolean; icon?: ReactNode; busy?: boolean };

export const Btn = forwardRef<HTMLButtonElement, BtnProps>(function Btn({ main, touch, icon, busy, disabled, children, className = "", type = "button", ...rest }, ref) {
  const look = main
    ? "bg-primary text-white shadow-[0_1px_1px_rgba(20,33,63,.2)] hover:bg-primary-container active:bg-primary disabled:bg-slate-100 disabled:shadow-none"
    : `bg-white text-ink-primary ${RING} hover:bg-slate-50 active:bg-slate-100`;
  return (
    <button ref={ref} type={type} disabled={disabled || busy} aria-busy={busy || undefined}
      className={`inline-flex ${height(touch)} shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-3 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:text-ink-disabled ${look} ${className}`} {...rest}>
      {busy ? <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> : icon}{children}
    </button>
  );
});

const inputWrap = (touch?: boolean, bad?: boolean) =>
  `flex ${height(touch)} items-center gap-2 rounded-md bg-white px-3 text-sm max-sm:text-base ${touch ? "text-base" : ""} transition-shadow ${bad
    ? "shadow-[0_0_0_1px_rgb(190,18,60)] focus-within:shadow-[0_0_0_1px_rgb(190,18,60),0_0_0_4px_rgba(190,18,60,.14)]"
    : `${RING} focus-within:shadow-[0_0_0_1px_#0059ba,0_0_0_4px_rgba(0,89,186,.14)] dark:focus-within:shadow-[0_0_0_1px_#5b9bff,0_0_0_4px_rgba(91,155,255,.3)]`}`;
// The ring is drawn on the wrapper, so the input's own outline would double it.
const bareInput = "min-w-0 flex-1 bg-transparent text-ink-primary outline-none placeholder:text-ink-placeholder";

type TextProps = Omit<InputHTMLAttributes<HTMLInputElement>, "id"> & { label: string; required?: boolean; error?: string | null; touch?: boolean; below?: ReactNode };

/** A labelled field with its error straight under it, read out as soon as it appears. */
export const TextField = forwardRef<HTMLInputElement, TextProps>(function TextField({ label, required, error, touch, below, ...rest }, ref) {
  const id = useId();
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-1.5 block text-label font-medium text-ink-secondary">
        {label}{required && <span className="text-rose-600" aria-hidden> *</span>}
      </label>
      <div className={inputWrap(touch, !!error)}>
        <input ref={ref} id={id} aria-required={required || undefined} aria-invalid={error ? true : undefined} aria-describedby={error ? `${id}-err` : undefined}
          autoComplete="off" className={bareInput} {...rest} />
      </div>
      {error && <p id={`${id}-err`} role="alert" className="mt-1.5 text-label text-rose-700">{error}</p>}
      {below}
    </div>
  );
});

export const digits = (s: string) => s.replace(/\D/g, "");
export const EMAIL_OK = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export type AddKind = "name" | "phone" | "email";
/** What the typed text is, so a new customer starts with it in the right field. */
export function typedKind(q: string): AddKind {
  const s = q.trim();
  if (s.includes("@")) return "email";
  return /^[\d\s()+.-]{4,}$/.test(s) ? "phone" : "name";
}
const addLabel = (q: string) => (typedKind(q) === "name" ? `Add a customer named ${q.trim()}` : `Add a customer with ${q.trim()}`);

export const pastJobs = (n?: number | null) => (n == null ? "" : n === 0 ? "No past jobs" : n === 1 ? "1 past job" : `${n} past jobs`);

function Marked({ text, q }: { text: string; q: string }) {
  const at = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (at < 0) return <>{text}</>;
  return <>{text.slice(0, at)}<b className="font-semibold text-ink-primary">{text.slice(at, at + q.length)}</b>{text.slice(at + q.length)}</>;
}

export type SearchState = "idle" | "loading" | "done" | "error";

type FinderProps = {
  q: string; onQ: (q: string) => void;
  hits: Hit[]; state: SearchState;
  open: boolean; onOpen: (open: boolean) => void;
  active: number; onActive: (i: number) => void;
  onPick: (h: Hit) => void;
  onAdd?: () => void;          // absent for a role that can't create contacts
  /** Someone half typed in: a row of their own goes on with them. */
  resume?: { name: string; run: () => void };
  busy?: string;            // what is happening to the pick, said in the list
  touch?: boolean;
  /** In a form: the list floats over the fields below, as wide as the row, with each person's devices. */
  floating?: boolean;
};

const deviceNames = (h: Hit) => (h.devices || []).map((d) => d.model || d.brand).filter(Boolean).slice(0, 3).join(", ");

/** The search box and its list. The list sits in the card, under the box, so it can't be clipped. */
export const Finder = forwardRef<HTMLInputElement, FinderProps>(function Finder(
  { q, onQ, hits, state, open, onOpen, active, onActive, onPick, onAdd, resume, busy, touch, floating }, ref) {
  const id = useId();
  const assets = useAssets();
  const typed = q.trim();
  // The add row waits for the first answer: if it showed at once, a match would land under the pointer a moment later.
  const adds = !!onAdd && !!typed && !(state === "loading" && !hits.length);
  const goes = !!resume && adds;
  const count = hits.length + (goes ? 1 : 0) + (adds ? 1 : 0);
  const shown = open && !!typed;
  const choose = (i: number) => { if (busy) return; if (i < hits.length) onPick(hits[i]); else if (goes && i === hits.length) resume!.run(); else onAdd?.(); };

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") { if (shown) { e.stopPropagation(); onOpen(false); } return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!shown) { onOpen(true); return; }
      if (count) onActive((active + (e.key === "ArrowDown" ? 1 : count - 1)) % count);
    } else if (e.key === "Enter" && shown && count) {
      e.preventDefault();
      if (state !== "loading") choose(Math.min(active, count - 1));   // the rows on screen still answer the earlier words
    }
  }

  const status = busy ? busy : state === "loading" && !hits.length ? "Searching…"
    : state === "error" ? "Couldn't search Contacts. Try again." : state === "done" && !hits.length ? `No customer matches "${typed}".` : "";
  const failed = state === "error" && !busy;
  const row = "flex cursor-pointer items-baseline justify-between gap-3 px-3.5 py-2.5";
  const on = "bg-slate-100";

  return (
    <div>
      <div className={inputWrap(touch)}>
        <Search size={16} className="shrink-0 text-ink-tertiary" aria-hidden />
        <input ref={ref} value={q} role="combobox" aria-label="Find a customer" aria-autocomplete="list" aria-expanded={shown && count > 0}
          aria-controls={shown && count ? `${id}-list` : undefined} aria-activedescendant={shown && count ? `${id}-${Math.min(active, count - 1)}` : undefined} aria-busy={busy ? true : undefined}
          autoComplete="off" spellCheck={false} placeholder="Name, phone or email" className={bareInput}
          onChange={(e) => { onQ(e.target.value); onOpen(true); }} onFocus={() => onOpen(true)} onBlur={() => onOpen(false)} onKeyDown={onKeyDown} />
      </div>
      {shown && (
        <div className={`mt-2 ${menuLook} ${floating ? "absolute inset-x-0 top-full z-20" : ""}`}>
          {status && <p role={failed ? "alert" : "status"} className={`px-3.5 py-2.5 text-label ${failed ? "text-rose-700" : "text-ink-tertiary"}`}>{status}</p>}
          {count > 0 && (
            // The pointer keeps the box focused: a press that blurred it would close the list before the click lands.
            <ul id={`${id}-list`} role="listbox" aria-label="Customers" onMouseDown={(e) => e.preventDefault()}>
              {hits.map((h, i) => (
                <li key={h.id} id={`${id}-${i}`} role="option" aria-selected={i === active} onMouseMove={() => i !== active && onActive(i)} onClick={() => choose(i)}
                  className={`${row} ${i === active ? on : ""}`}>
                  {floating ? <>
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium text-ink-primary"><Marked text={h.name} q={typed} /></span>
                      {assets && <span className="mt-0.5 block truncate text-label text-ink-secondary">{deviceNames(h)}</span>}
                    </span>
                    <span className="shrink-0 text-right text-label">
                      <span className="block tabular-nums text-ink-secondary"><Marked text={h.phone || ""} q={typed} /></span>
                      <span className="mt-0.5 block text-ink-tertiary">{pastJobs(h.order_count)}</span>
                    </span>
                  </> : <><span className="min-w-0">
                    <span className="block truncate text-sm font-medium text-ink-primary"><Marked text={h.name} q={typed} /></span>
                    {h.phone && <span className="mt-0.5 block truncate text-label tabular-nums text-ink-secondary">{h.phone}</span>}
                  </span>
                  <span className="shrink-0 text-label text-ink-tertiary">{pastJobs(h.order_count)}</span></>}
                </li>
              ))}
              {[...(goes ? [`Go on adding ${resume!.name}`] : []), ...(adds ? [addLabel(q)] : [])].map((label, n) => { const i = hits.length + n; return (
                <li key={n} id={`${id}-${i}`} role="option" aria-selected={i === active} onMouseMove={() => i !== active && onActive(i)} onClick={() => choose(i)}
                  className={`flex min-h-[44px] cursor-pointer items-center gap-2 px-3.5 py-2 text-sm font-medium text-primary ${!n && (hits.length || status) ? "mt-1.5 border-t border-slate-200" : ""} ${i === active ? on : ""}`}>
                  <Plus size={16} className="shrink-0" aria-hidden /><span className="min-w-0 break-words">{label}</span>
                </li>
              ); })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
});

/** What was typed in a full form that was then closed: it is saved with the rest, unless discarded. */
export function KeptLine({ names, onDiscard, touch, disabled }: { names: string[]; onDiscard: () => void; touch?: boolean; disabled?: boolean }) {
  return (
    <p className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-label text-ink-secondary">
      <span role="status" className="min-w-0 break-words">Also saved: {names.join(", ")}</span>
      <button type="button" disabled={disabled} onClick={onDiscard} className={`hit44 rounded font-medium text-primary hover:underline ${touch ? "min-h-[44px]" : ""}`}>Discard</button>
    </p>
  );
}
