import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import DirectorySelect from "./DirectorySelect";
import TeklySelect from "./TeklySelect";
import Drawer from "./Drawer";
import ControlButton from "./ControlButton";
import CustomFields from "./CustomFields";
import AddressFields, { hasParts } from "./AddressFields";
import { M } from "./Shell";
import { confirmDialog } from "../lib/dialog";
import { addContact, contactsServer, newPerson, refusalOf, type Customer, type FullDraft, type NewCustomer, type Person, type PhoneOwner } from "./customerBox/server";
import { digits, EMAIL_OK } from "./customerBox/parts";
import { useCurrencies } from "../hooks/useCurrencies";
import { useFormLayout, LayoutFields, reqStar, missingRequired, has } from "../lib/formLayout";

export type NewClient = { id: string; name?: string; phone?: string | null; email?: string | null };

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";
const GAP = "gap-x-4 gap-y-3.5";

// The whole contact form in a panel: from Contacts, from a sale, and over a job behind the three quick
// fields. Name, phone and email come first; the rest keeps the shop's order (Settings, Forms, Customize).
/* noun: "customer" when adding the person a job or sale is for; "contact" from the Contacts list. */
export default function NewClientDrawer({ prefillName, prefillPhone, prefillEmail, draft, onClose, onCreated, onUse, person, asks, byPhone = contactsServer.byPhone, noun = "customer" }: {
  prefillName?: string; prefillPhone?: string; prefillEmail?: string;
  /** What was typed here before it was last closed. The first three come from the prefill, which may be newer. */
  draft?: FullDraft | null;
  /** Closed without adding: what was typed goes back to who opened it, the first three and the rest (null: nothing). */
  onClose: (typed: NewCustomer, rest: FullDraft | null) => void;
  onCreated: (c: NewClient, typed: NewCustomer, rest: FullDraft | null) => void;
  /** The number belongs to someone on file, and this place can take them instead. */
  onUse?: (c: Customer) => void;
  /** Who is being added, shared with the other form that can send them. */
  person?: Person;
  /** Nothing behind it keeps what was typed, so closing asks first. */
  asks?: boolean;
  byPhone?: (phone: string) => Promise<PhoneOwner>;
  noun?: "customer" | "contact";
}) {
  const [f, setF] = useState<any>({ client_type: "person", loyalty_tier: "standard", ...draft?.form, name: prefillName || "", phone: prefillPhone || "", email: prefillEmail || "" });
  const auto = useRef(draft?.auto || null);      // what the shop's rules filled in, so it isn't taken for typing
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);      // state lags a fast second press; this doesn't
  const own = useRef<Person | null>(null);
  const shown = useRef(true);      // a reply that comes after it is gone chooses nobody
  useEffect(() => { shown.current = true; return () => { shown.current = false; }; }, []);
  const body = useRef<HTMLDivElement>(null);
  const [err, setErr] = useState<string | null>(null);
  const [bad, setBad] = useState<{ name?: string; phone?: string; email?: string }>({});
  const [owner, setOwner] = useState<{ id?: string; name?: string; refused?: string } | null>(null);
  const boxes = { name: useRef<HTMLInputElement>(null), phone: useRef<HTMLInputElement>(null), email: useRef<HTMLInputElement>(null) };
  const id = useId();
  const set = (k: string, v: any) => { setF((s: any) => ({ ...s, [k]: v })); setErr(null); };
  const { opts: curOpts, multi: multiCurrency } = useCurrencies();
  const layout = useFormLayout("client");
  const star = (k: string) => reqStar(layout, k);
  const typed = (): NewCustomer => ({ name: f.name.trim(), phone: f.phone.trim(), email: f.email.trim() });

  /** The fields behind the first three, by the names the shop gives them. */
  function rest(): FullDraft | null {
    const named = (k: string, label: string) => layout?.find((i) => i.kind === "system" && i.key === k)?.label || label;
    const cd = f.custom_data || {}, was = auto.current || {}, flat = (v: any) => (has(v) && v !== false ? JSON.stringify(v) : "");
    let cleared = false;      // a value the shop's rules filled in, emptied by hand
    const rows: [string, boolean, boolean][] = [      // name, typed, filled in
      ["Company", f.client_type === "company", false], ["Billing currency", has(f.currency_code), false],
      [named("loyalty_tier", "Loyalty tier"), f.loyalty_tier !== "standard", true], [named("address", "Address"), hasParts(f), hasParts(f)],
      ...([["source", "Lead source"], ["discount_card", "Discount card"], ["notes", "Notes"]].map(([k, l]) => [named(k, l), has(f[k]), has(f[k])]) as [string, boolean, boolean][]),
      ...[...new Set([...Object.keys(cd), ...Object.keys(was)])].map((k): [string, boolean, boolean] => {
        const now = flat(cd[k]), changed = now !== flat(was[k]);
        if (changed && !now) cleared = true;
        return [layout?.find((i) => i.kind === "custom" && i.key === k)?.label || "Other details", changed && !!now, has(cd[k])];
      }),
    ];
    const typed = [...new Set(rows.filter((r) => r[1]).map((r) => r[0]))];
    return typed.length || cleared ? { form: f, auto: auto.current, typed, has: rows.filter((r) => r[2]).map((r) => r[0]) } : null;
  }
  const asking = useRef(false);
  async function leave() {
    if (lock.current || asking.current) return;       // being saved: the reply is on its way
    const v = typed(), more = rest();
    if (asks && (more || v.name !== (prefillName || "").trim() || v.phone !== (prefillPhone || "").trim() || v.email !== (prefillEmail || "").trim())) {
      asking.current = true;
      const go = await confirmDialog("What you typed will be lost.", { title: `Leave without adding the ${noun}?`, confirmLabel: "Discard", cancelLabel: "Keep editing", danger: true });
      asking.current = false;
      if (!go) return;
    }
    onClose(v, more);
  }

  // Whose number this is, asked while it is typed, so the person on file is offered before a second contact is made.
  const number = digits(f.phone);
  useEffect(() => {
    setOwner(null);
    if (number.length < 6) return;
    let live = true;
    const t = setTimeout(() => byPhone(f.phone.trim())
      .then((r) => { if (live && r.in_use) setOwner(r.match ? { id: r.match.id, name: r.match.name } : {}); })
      .catch(() => { /* silent: the add itself still refuses a number the shop doesn't allow twice */ }), 350);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [number]);

  async function save() {
    if (lock.current) return;
    const v = typed(), wrong: typeof bad = {};
    if (!v.name) wrong.name = f.client_type === "company" ? "Enter the company's name." : `Enter the ${noun}'s name.`;
    if (v.phone && digits(v.phone).length < 4) wrong.phone = "That number looks too short. Check it.";
    if (v.email && !EMAIL_OK.test(v.email)) wrong.email = "That email doesn't look right. Check it.";
    setBad(wrong);
    const first = (["name", "phone", "email"] as const).find((k) => wrong[k]);
    if (first) { boxes[first].current?.focus(); return; }
    const filled = { phone: has(f.phone), email: has(f.email), address: has(f.address) || hasParts(f), source: has(f.source), discount_card: has(f.discount_card), notes: has(f.notes) };
    const m = missingRequired(layout, filled, f.custom_data);
    if (m) {
      setErr(m);
      const gone = (layout || []).filter((i) => missingRequired([i], filled, f.custom_data)).map((i) => (i.kind === "system" ? i.key : i.ref));
      const at = ["phone", "email"].find((k) => gone.includes(k)) || gone[0];       // those two are at the top, whatever the shop's order
      body.current?.querySelector(`[data-part="${at}"], [data-field="${at}"]`)?.querySelector<HTMLElement>("input, select, textarea, button")?.focus();
      return;
    }
    lock.current = true; setBusy(true); setErr(null);
    try {
      const c = await addContact(v, f, person || (own.current ||= newPerson()));
      if (shown.current) onCreated(c, v, rest());
    } catch (e) {
      const r = refusalOf(e);
      if (r.status === 409 && r.existingId) { setOwner({ id: r.existingId, name: r.existingName, refused: r.message }); boxes.phone.current?.focus(); }
      else setErr(r.message || `Couldn't add the ${noun}. Try again.`);
    } finally { lock.current = false; setBusy(false); }
  }

  const shows = (k: "phone" | "email") => !layout || !!f[k] || layout.some((i) => i.kind === "system" && i.key === k && i.visible);
  const enter = (e: KeyboardEvent) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); void save(); } };
  const basic = (k: "name" | "phone" | "email", label: string, mark: ReactNode, rest: Record<string, unknown>) => (
    <div data-part={k} className={`min-w-0 ${k === "email" ? "max-sm:col-span-2" : ""}`}>
      <label htmlFor={`${id}-${k}`} className={LABEL}>{label}{mark}</label>
      <input ref={boxes[k]} id={`${id}-${k}`} value={f[k]} autoComplete="off" aria-invalid={bad[k] ? true : undefined} aria-describedby={bad[k] ? `${id}-${k}-err` : undefined}
        onChange={(e) => { set(k, e.target.value); if (bad[k]) setBad({ ...bad, [k]: undefined }); }} onKeyDown={enter} className={INPUT} {...rest} />
      {bad[k] && <p id={`${id}-${k}-err`} role="alert" className="mt-1.5 text-label text-rose-700">{bad[k]}</p>}
    </div>
  );
  const cell = (k: string, label: string, el: ReactNode, forId?: string) => <div data-part={k} className="min-w-0"><label htmlFor={forId || `${id}-${k}`} className={LABEL}>{label}{star(k)}</label>{el}</div>;

  // In the page itself, not inside the panel that opened it: a moving or scrolling parent can't clip it.
  return createPortal(
    <Drawer title={`New ${noun}`} label={`New ${noun}`} onClose={leave} size="form" z={60}
      footer={<>
        {err && <p role="alert" className="flex w-full items-start gap-2 text-sm text-rose-700"><M n="error" c="mt-0.5 text-base" />{err}</p>}
        <ControlButton variant="main" className="max-sm:h-11 max-sm:px-4" busy={busy} onClick={save}>{busy ? "Adding…" : `Add ${noun}`}</ControlButton>
        <ControlButton className="max-sm:h-11" disabled={busy} onClick={leave}>Cancel</ControlButton>
      </>}>
      <div ref={body} className="form-sheet" onBlur={() => { const v = typed(); if (!lock.current && !v.name && !v.phone && !v.email && !rest()) { if (person) Object.assign(person, newPerson()); own.current = null; } }}>
        <div className={`grid grid-cols-2 ${GAP} sm:grid-cols-3`}>
          {basic("name", f.client_type === "company" ? "Company name" : "Name", <span className="text-rose-600" aria-hidden> *</span>, { autoFocus: true, autoCapitalize: "words", "aria-required": true })}
          {shows("phone") && basic("phone", "Phone", star("phone"), { type: "tel", inputMode: "tel" })}
          {shows("email") && basic("email", "Email", star("email"), { type: "email", inputMode: "email" })}
        </div>
        {owner && (
          <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-2 text-label">
            <span role="status" className={owner.refused ? "text-rose-700" : "text-ink-secondary"}>{owner.refused || (owner.id ? `${owner.name} already has this number.` : "This number is already in use.")}</span>
            {owner.id && onUse && <ControlButton className="max-sm:h-11" disabled={busy} onClick={() => onUse({ id: owner.id!, name: owner.name || "This customer", phone: f.phone.trim() })}>Use this customer</ControlButton>}
          </div>
        )}
        <fieldset className="mb-5 mt-3.5 flex items-center gap-5 border-b border-hairline pb-5">
          <legend className="sr-only">Person or company</legend>
          {[["person", "Person"], ["company", "Company"]].map(([k, l]) => (
            <label key={k} className="flex min-h-[34px] cursor-pointer items-center gap-2 text-sm text-ink-primary max-sm:min-h-[44px]">
              <input type="radio" name={`${id}-type`} checked={f.client_type === k} onChange={() => set("client_type", k)} />{l}</label>
          ))}
        </fieldset>
        <LayoutFields layout={layout} gap={GAP} blocks={{
          address: { el: <div data-part="address"><AddressFields value={f} onChange={(a) => { setF((s: any) => ({ ...s, ...a })); setErr(null); }} idPrefix={`${id}-addr`} required={!!star("address")} sheet /></div> },
          source: { half: true, el: cell("source", "Lead source", <DirectorySelect id={`${id}-source`} dirKey="lead_source" value={f.source || ""} onChange={(v) => set("source", v)} placeholder="None chosen" className={`${INPUT} ${f.source ? "" : "is-empty"}`} />) },
          loyalty_tier: { half: true, el: cell("loyalty_tier", "Loyalty tier",
            <TeklySelect id={`${id}-loyalty_tier`} value={f.loyalty_tier} onChange={(e) => set("loyalty_tier", e.target.value)} className={INPUT}><option value="standard">Standard</option><option value="silver">Silver</option><option value="gold">Gold</option><option value="vip">VIP</option></TeklySelect>) },
          discount_card: { half: true, el: cell("discount_card", "Discount card / Member ID", <input id={`${id}-discount_card`} autoComplete="off" value={f.discount_card || ""} onChange={(e) => set("discount_card", e.target.value)} className={`${INPUT} tabular-nums`} />) },
          notes: { el: cell("notes", "Notes", <textarea id={`${id}-notes`} rows={2} value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} className={INPUT} placeholder="Only your team sees this" />) },
        }} custom={(ids) => <div className={`grid grid-cols-2 ${GAP} empty:hidden sm:grid-cols-6`}><CustomFields entity="client" only={ids} cells="all" value={f.custom_data || {}} onChange={(cd) => set("custom_data", cd)} creating
          onAutofill={(v) => {
            if (auto.current) return;      // filled in before: what was cleared since stays cleared
            const own = draft?.form.custom_data || {};
            auto.current = Object.fromEntries(Object.entries(v).filter(([k]) => !(k in own)));
            setF((s: any) => ({ ...s, custom_data: { ...v, ...s.custom_data } }));
          }} /></div>} />
        {multiCurrency && (
          <div className={`mt-3.5 grid grid-cols-2 ${GAP}`}><div className="col-span-2 sm:col-span-1">{cell("currency", "Billing currency",
            <TeklySelect id={`${id}-currency`} value={f.currency_code || ""} onChange={(e) => set("currency_code", e.target.value)} className={INPUT}>
              <option value="">Base currency</option>{curOpts.map(([c, l]) => <option key={c} value={c}>{l}</option>)}
            </TeklySelect>)}</div></div>
        )}
      </div>
    </Drawer>, document.body);
}
