import { forwardRef, useEffect, useId, useImperativeHandle, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { ExternalLink, Plus } from "lucide-react";
import NewClientDrawer from "./NewClientDrawer";
import { Btn, EMAIL_OK, Finder, KeptLine, TextField, cardLook, digits, typedKind, type SearchState } from "./customerBox/parts";
import { confirmDialog } from "../lib/dialog";
import { newPerson, refusalOf, type Block, type ChangeCheck, type ContactsServer, type Customer, type FullDraft, type Hit, type JobLink, type Needs, type NewCustomer, type OpenTarget, type Person } from "./customerBox/server";

export type { Customer } from "./customerBox/server";

// The one place a job's customer is chosen: search, add someone new in place, change, confirm.
// rest    the customer as saved, or the search box when the job has none
// find    choosing someone else; the saved customer stays until the change is confirmed
// add     a new contact, typed in the card; "More details" opens the whole contact form over it
// confirm the chosen person, what changes with them, and who owns the item
// blocked why the customer can't change yet, and where to fix it
type Mode = "rest" | "find" | "add" | "confirm" | "blocked";

type Props = {
  customer: Customer | null;
  canEdit: boolean;          // may change the job's customer
  canCreate: boolean;        // may add a contact
  infoHidden?: boolean;      // this role doesn't see phone, email or money
  server: ContactsServer;
  /** The job being changed. Without one (the create form) a pick is handed straight to onChanged. */
  job?: JobLink;
  onChanged: (c: Customer, how: { added: boolean }) => void | Promise<void>;
  /** Someone else saved the job first: reload it. */
  onStale?: () => void | Promise<void>;
  onOpenContact?: () => void;
  /** Where a blocked change can be fixed. A place this role can't open is left out, and so is its button. */
  onOpen?: Partial<Record<OpenTarget, () => void>>;
  /** What is due on this job, shown beside the email and under the empty search. */
  money?: ReactNode;
  /** True while the box needs the full row (confirm, blocked). */
  onWide?: (wide: boolean) => void;
  touch?: boolean;           // 44px controls everywhere (Teckli Go)
  /** "wide": no card of its own until it takes the full row (a sheet that already draws its sections). "none": never (inside a dialog). */
  frame?: "card" | "wide" | "none" | "form";
  /** The person being typed in, and who already has that number, as it changes. Null when nothing is typed and the fields are closed. */
  onDraft?: (d: Draft | null) => void;
  /** Someone is typed in and not on the job: closing it asks first. With their fields open, Save and close
   *  runs `save`; closed again (`waits`), nobody is added without + Customer. */
  onPending?: (save: (() => Promise<boolean>) | null, waits: boolean) => void;
  /** Where the job keeps it while another tab is open. */
  store?: { current: Kept | null };
  /** "form" only: "work order" or "estimate", for the line under the new customer's fields. */
  savedWith?: string;
  /** Changes when something outside sends the user here: focus moves to the search box or Change. */
  focusSignal?: number;
  className?: string;
};

/** `more`: typed in the full form and not in these fields, by name. `open`: the fields are on screen, so
 *  this is who it is for; closed, it waits for + Customer. */
export type Draft = { name: string; phone: string; email: string; taken: boolean; more: string[]; open: boolean };
/** Someone half typed in. */
export type Kept = { form: NewCustomer; full: FullDraft | null; person: Person; open: boolean };
/** What a form that holds the box can ask of it. */
export type CustomerBoxHandle = {
  /** The person being typed in, checked, with what was typed in the full form. Null when a field needs fixing: the box says which. */
  readDraft: () => (NewCustomer & { full?: FullDraft["form"]; person: Person }) | null;
  /** The server refused the person typed in: the box says why, and offers the one on file or more fields. */
  refused: (e: unknown) => void;
  /** Words left in the search with nobody chosen from it. */
  searchText: () => string;
  focus: () => void;
};

const EMPTY = { name: "", phone: "", email: "" };
const STALE = "Someone else saved this job while you had it open. It has been reloaded with their changes.";

export default forwardRef<CustomerBoxHandle, Props>(function CustomerBox({ customer, canEdit, canCreate, infoHidden, server, job, onChanged, onStale, onOpenContact, onOpen, money, onWide, touch, frame = "card", focusSignal, className = "", onDraft, onPending, store, savedWith = "job" }, handle) {
  const [mode, setMode] = useState<Mode>(() => (store?.current?.open ? "add" : "rest"));
  const [backTo, setBackTo] = useState<Mode>("rest");
  const [busy, setBusy] = useState<"" | "check" | "create" | "attach">("");
  const lock = useRef(false);   // state lags a fast second click; this doesn't
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [found, setFound] = useState<SearchState>("idle");
  const [listOpen, setListOpen] = useState(false);
  const [active, setActive] = useState(0);

  const [form, setForm] = useState<NewCustomer>(() => store?.current?.form || EMPTY);
  const [bad, setBad] = useState<Partial<typeof EMPTY>>({});
  const [owner, setOwner] = useState<{ id?: string; name?: string; hidden?: boolean; refused?: string } | null>(null);
  const [fullForm, setFullForm] = useState(false);
  const [kept, setKept] = useState<FullDraft | null>(() => store?.current?.full || null);      // typed in the full form, which was then closed: saved with the quick fields
  const [needs, setNeeds] = useState<Needs | null>(null);     // what this shop's contact form asks for
  // Who is being added: the small fields, the full form and the job all send them under one key, so a
  // reply that was lost never makes a second contact, whichever of them asks again.
  const [person] = useState(() => ({ current: store?.current?.person || newPerson() }));
  const typed = !!(form.name + form.phone + form.email).trim() || !!kept;
  const [ofDraft, setOfDraft] = useState(false);      // the person to confirm is the one typed in
  const [dropped, setDropped] = useState<string | null>(null);      // said after Discard of someone who is in Contacts
  const here = useRef(true);      // a reply that comes after the job was closed chooses nobody
  useEffect(() => { here.current = true; return () => { here.current = false; }; }, []);

  const [picked, setPicked] = useState<Customer | null>(null);
  const [check, setCheck] = useState<ChangeCheck | null>(null);
  const [moveItems, setMoveItems] = useState(false);
  const [block, setBlock] = useState<Block | null>(null);

  const findRef = useRef<HTMLInputElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const phoneRef = useRef<HTMLInputElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const moreRef = useRef<HTMLButtonElement>(null);
  const headRef = useRef<HTMLHeadingElement>(null);
  const changeRef = useRef<HTMLButtonElement>(null);
  const radios = useId();

  const searching = canEdit && (mode === "find" || (mode === "rest" && !customer));
  const wide = mode === "confirm" || mode === "blocked";
  useEffect(() => { onWide?.(wide); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [wide]);

  const term = searching ? q.trim() : "";
  useEffect(() => {
    if (!term) { setHits([]); setFound("idle"); return; }
    let live = true;
    setFound("loading");
    const t = setTimeout(() => server.search(term)
      .then((r) => { if (live) { setHits(r.filter((h) => h.id !== customer?.id)); setFound("done"); setActive(0); } })
      .catch(() => { if (live) { setHits([]); setFound("error"); } }), 200);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [term, customer?.id]);

  // Whose number this is, asked while it is typed, so the person on file is offered before a second contact is made.
  const phoneDigits = mode === "add" ? digits(form.phone) : "";
  useEffect(() => {
    setOwner(null);
    if (phoneDigits.length < 6) return;
    let live = true;
    const t = setTimeout(() => server.byPhone(form.phone.trim())
      .then((r) => { if (live && r.in_use) setOwner(r.match ? { id: r.match.id, name: r.match.name } : { hidden: true }); })
      .catch(() => { /* silent: the add itself still refuses a number the shop doesn't allow twice */ }), 350);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phoneDigits]);

  useEffect(() => {
    if (mode !== "add" || needs) return;
    let live = true;
    server.needs?.().then((n) => { if (live) setNeeds(n); }).catch(() => { /* silent: the server refuses with the same words */ });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  // Focus follows the step: the box to type in, or the heading of what just appeared.
  const mounted = useRef(false);
  const choseHere = useRef(false);
  useEffect(() => {
    if (!mounted.current) { mounted.current = true; return; }
    const el = mode === "find" ? findRef.current : mode === "add" ? nameRef.current
      : mode === "rest" ? (changeRef.current || findRef.current || headRef.current) : headRef.current;
    el?.focus();
  }, [mode]);

  useEffect(() => {
    if (focusSignal) (findRef.current || changeRef.current || headRef.current)?.focus();
  }, [focusSignal]);

  function go(next: Mode) { setDropped(null); setError(null); setNotice(null); setMode(next); }
  function reset() {
    setQ(""); setForm(EMPTY); setKept(null); setBad({}); setOwner(null); setPicked(null); setCheck(null); setBlock(null); setMoveItems(false);
    person.current = newPerson();
    go("rest");
  }
  function back() {
    if (lock.current) return;
    if (mode === "confirm" || mode === "blocked") { setPicked(null); setCheck(null); setBlock(null); go(backTo); }
    else if (mode === "add") go(customer ? "find" : "rest");     // what was typed waits for the next + Customer
    else { setQ(""); go("rest"); }
  }
  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== "Escape" || mode === "rest" || fullForm) return;
    e.stopPropagation();   // Escape steps back inside the card before it closes the whole job
    back();
  }

  async function startChange() {
    if (lock.current) return;
    if (!job) { go("find"); return; }
    lock.current = true; setBusy("check"); setError(null);
    try {
      const r = await job.check();
      if (r.blocked) { setBlock(r.blocked); setBackTo("rest"); go("blocked"); } else go("find");
    } catch (e) { setError(refusalOf(e).message || "Couldn't check this job. Try again."); }
    finally { lock.current = false; setBusy(""); }
  }

  /** What was typed about someone goes; the box stays where it is. */
  function drop() {
    const who = form.name.trim() || form.phone.trim() || "That customer", { saved } = person.current;
    setForm(EMPTY); setKept(null); setBad({}); setOwner(null); person.current = newPerson();
    setDropped(saved ? `${who} ${saved === "yes" ? "stays in Contacts." : "may be in Contacts already."}` : null);
    (findRef.current || changeRef.current || headRef.current)?.focus();
  }
  /** The words in the search are someone else than the person half typed in. */
  async function addOther() {
    const words = q.trim(), who = form.name.trim() || "the new customer";
    if (typed && !(await confirmDialog(`What you typed about ${who} will be lost.`, { title: "Add someone else?", confirmLabel: "Discard and add", cancelLabel: `Keep ${who}`, danger: true }))) return;
    setForm({ ...EMPTY, [typedKind(words)]: words }); setKept(null); setBad({}); setOwner(null); person.current = newPerson(); setQ("");
    go("add");
  }
  function startAdd() {
    if (!typed) { const words = q.trim(); setForm({ ...EMPTY, [typedKind(words)]: words }); person.current = newPerson(); setOwner(null); }
    setQ(""); setBad({});
    go("add");
  }

  /** Someone is chosen: check the job, then attach at once (a job with no customer) or ask first. */
  async function choose(c: Customer, from: Mode): Promise<boolean> {
    if (lock.current) return false;
    setPicked(c); setOfDraft(from === "add"); setError(null); setNotice(null); setDropped(null);
    if (!job) { choseHere.current = true; await onChanged(c, { added: !customer }); reset(); return true; }
    // A contact made in the add form is saved already: Back must not return to a form that could make it again.
    setBackTo(from === "add" ? (customer ? "find" : "rest") : from);
    lock.current = true; setBusy("check");
    let plan: ChangeCheck;
    try { plan = await job.check(c.id); }
    catch (e) { setCheck(null); setError(refusalOf(e).message || "Couldn't check this job. Try again."); setMode("confirm"); return false; }
    finally { lock.current = false; setBusy(""); }
    if (plan.blocked) { setBlock(plan.blocked); go("blocked"); return false; }
    setCheck(plan); setMoveItems(false);
    if (plan.from) { go("confirm"); return false; }
    return attach(c, false, plan);
  }

  async function attach(c: Customer, move: boolean, plan: ChangeCheck): Promise<boolean> {
    if (!job || lock.current) return false;
    lock.current = true; setBusy("attach"); setError(null); setNotice(null);
    try {
      await job.attach(c.id, move && !!plan.items);
      await onChanged(c, { added: !plan.from });
      reset();
      return true;
    } catch (e) {
      if (job.isStale(e)) {
        // Keep the pick; show the job as it is now, and what the change means for it.
        await onStale?.();
        setNotice(STALE); setMode("confirm");
        try { const again = await job.check(c.id); if (again.blocked) { setBlock(again.blocked); setMode("blocked"); } else setCheck(again); }
        catch { /* silent: the notice is up, and pressing again asks the server anyway */ }
      } else {
        const r = refusalOf(e);
        if (r.status === 409 && r.code) { setBlock({ code: r.code, message: r.message, open: r.open }); setMode("blocked"); }
        else { setError(r.message || "That didn't save. Try again."); setMode("confirm"); }
      }
      return false;
    } finally { lock.current = false; setBusy(""); }
  }

  const asked = needs?.more.filter((n) => !kept?.has.includes(n)) || [];      // still to fill in under More details
  function readNew(): NewCustomer | null {
    const v = { name: form.name.trim(), phone: form.phone.trim(), email: form.email.trim() };
    const errs: Partial<typeof EMPTY> = {};
    if (!v.name) errs.name = "Enter the customer's name.";
    if (!v.phone) errs.phone = "Enter a phone number.";
    else if (digits(v.phone).length < 4) errs.phone = "That number looks too short. Check it.";
    if (!v.email && needs?.email) errs.email = "Enter an email.";
    if (v.email && !EMAIL_OK.test(v.email)) errs.email = "That email doesn't look right. Check it.";
    setBad(errs);
    if (errs.name || errs.phone || errs.email) { (errs.name ? nameRef : errs.phone ? phoneRef : emailRef).current?.focus(); return null; }
    if (asked.length) { setError(`Fill in ${asked.join(", ")} under More details.`); moreRef.current?.focus(); return null; }
    return v;
  }
  function refusedNew(err: unknown) {
    const r = refusalOf(err);
    if (r.status === 409 && r.existingId) setOwner({ id: r.existingId, name: r.existingName, refused: r.message });
    else setError(r.message || "Couldn't add the customer. Try again.");
  }
  /** `closing`: Save and close asked for it, from any tab. */
  async function add(closing = false): Promise<boolean> {
    if (lock.current) return false;
    const v = readNew();
    if (!v) { if (mode !== "add") setMode("add"); return false; }
    let c: Customer;
    lock.current = true; setBusy("create"); setError(null);
    try { c = await server.create(v, person.current, kept?.form); person.current.saved = "yes"; }
    catch (err) { refusedNew(err); if (mode !== "add") setMode("add"); return false; }
    finally { lock.current = false; setBusy(""); }
    return (closing || here.current) && choose(c, "add");
  }

  // The form chose someone another way (from the item, or by saving the job with the person typed here): show them.
  useEffect(() => {
    if (frame === "form" && customer) { if (mode === "add" || !typed) reset(); else { setQ(""); go("rest"); } }     // someone half typed in waits
    if (choseHere.current && customer) { choseHere.current = false; changeRef.current?.focus(); }   // the box they typed in is gone
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer?.id]);

  useImperativeHandle(handle, () => ({
    readDraft: () => { setError(null); const v = readNew(); return v && { ...v, full: kept?.form, person: person.current }; },
    refused: refusedNew,
    searchText: () => term,
    focus: () => (mode === "add" ? (form.name.trim() ? phoneRef : nameRef) : findRef).current?.focus(),
  }));
  const taken = !!owner;
  useEffect(() => {
    onDraft?.(mode === "add" || typed ? { ...form, taken, more: kept?.typed || [], open: mode === "add" } : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, form, taken, kept]);
  useEffect(() => {
    if (store) store.current = typed ? { form, full: kept, person: person.current, open: mode === "add" } : null;
    onPending?.(typed && mode === "add" ? () => add(true) : null, typed && mode !== "add");
  });

  // Inside a host that already titles it "Customer" (a sheet), the empty card doesn't say it again.
  const label = frame === "none" && !customer ? null
    : <p className="text-label text-ink-tertiary">{mode === "find" || (mode === "add" && customer) ? "Change customer" : "Customer"}</p>;
  const title = "text-base font-semibold leading-6 text-ink-primary break-words outline-none";
  const problem = error && <p role="alert" className="mt-3 text-label text-rose-700">{error}</p>;
  const finder = (
    <Finder ref={findRef} q={q} onQ={setQ} hits={hits} state={found} open={listOpen} onOpen={setListOpen} active={active} onActive={setActive}
      onPick={(h) => choose({ id: h.id, name: h.name, phone: h.phone, email: h.email }, mode)} onAdd={canCreate ? addOther : undefined} resume={typed ? { name: form.name.trim() || "the new customer", run: startAdd } : undefined} touch={touch} floating={frame === "form"}
      busy={busy === "check" ? "Checking this job…" : busy === "attach" && picked ? `Adding ${picked.name}…` : undefined} />
  );
  // Someone typed in and closed again is always shown, whatever the box shows: + Customer goes on with them.
  const waiting = typed && mode !== "add" && !((mode === "confirm" || mode === "blocked") && ofDraft) ? (
    <p className="mt-2.5 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-label text-ink-secondary">
      <span className="min-w-0 break-words">Not on this {savedWith} yet: {form.name.trim() || form.phone.trim() || "new customer"}</span>
      <button type="button" disabled={!!busy} onClick={drop} className="hit44 rounded font-medium text-primary hover:underline">Discard</button>
    </p>
  ) : dropped && <p role="status" className="mt-2.5 text-label text-ink-secondary">{dropped}</p>;
  const addButton = canCreate && <Btn touch={touch} icon={<Plus size={16} className="text-ink-tertiary" aria-hidden />} onClick={startAdd}>Customer</Btn>;

  /** The fields of someone new, shared by the card and the form. */
  function newFields() {
    const same = owner?.id ? { id: owner.id, name: owner.name || "This customer", phone: form.phone.trim() } : null;
    const type = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => { setForm({ ...form, [k]: e.target.value }); if (bad[k]) setBad({ ...bad, [k]: undefined }); };
    const whose = owner && (
      <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-2 text-label">
        <span role="status" className={owner.refused ? "text-rose-700" : "text-ink-secondary"}>
          {owner.refused || (owner.hidden ? "This number is already in use." : `${owner.name} already has this number.`)}
        </span>
        {same && <Btn touch={touch} disabled={!!busy} onClick={() => choose(same, "add")}>Use this customer</Btn>}
      </div>
    );
    const left = !!kept?.typed.length && <KeptLine touch={touch} names={kept.typed} disabled={!!busy}
      onDiscard={() => { setKept(null); setError(null); moreRef.current?.focus(); }} />;
    const asks = !error && !!asked.length && <p className="text-label text-ink-secondary">This shop also asks for {asked.join(", ")}. {asked.length > 1 ? "They are" : "It is"} under More details.</p>;
    return { whose, asks, left,
      name: <TextField ref={nameRef} label="Name" required touch={touch} value={form.name} error={bad.name} autoCapitalize="words" onChange={type("name")} />,
      phone: (below: ReactNode) => <TextField ref={phoneRef} label="Phone" required touch={touch} type="tel" inputMode="tel" value={form.phone} error={bad.phone} onChange={type("phone")} below={below} />,
      email: <TextField ref={emailRef} label="Email" required={needs?.email} touch={touch} type="email" inputMode="email" placeholder={needs?.email ? undefined : "Optional"} value={form.email} error={bad.email} onChange={type("email")} />,
    };
  }

  /** In a form: one row to search, three fields to add someone, or the person chosen. The form's own button saves. */
  function formBody() {
    if (mode === "add") {
      const f = newFields();
      return <>
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-3">{f.name}{f.phone(null)}<div className="max-sm:col-span-2">{f.email}</div></div>
        {f.whose}
        {f.asks && <div className="mt-2">{f.asks}</div>}
        {f.left && <div className="mt-2">{f.left}</div>}
        {error && <p role="alert" className="mt-2 text-label text-rose-700">{error}</p>}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-x-3 gap-y-2.5 text-label">
          <span className="text-ink-tertiary">Saved to Contacts with this {savedWith}.</span>
          <span className="flex shrink-0 items-center gap-4">
            <button ref={moreRef} type="button" disabled={!!busy} onClick={() => setFullForm(true)} className="hit44 rounded font-medium text-primary hover:underline">More details</button>
            <button type="button" disabled={!!busy} onClick={back} className="hit44 rounded font-medium text-primary hover:underline">Search instead</button>
          </span>
        </div>
      </>;
    }
    if (customer && mode !== "find") return (
      <div className={`${cardLook} flex items-center justify-between gap-3 px-3.5 py-2`}>
        <div className="min-w-0">
          <p ref={headRef} tabIndex={-1} className="truncate text-md font-semibold leading-5 text-ink-primary outline-none">{customer.name}</p>
          {!infoHidden && <p className="mt-0.5 text-label tabular-nums text-ink-secondary">{customer.phone || "No phone"}</p>}
        </div>
        <span className="flex shrink-0 items-center gap-4 text-label">
          {!infoHidden && money}
          {canEdit && <button ref={changeRef} type="button" onClick={startChange} className="hit44 rounded text-sm font-medium text-primary hover:underline">Change</button>}
        </span>
      </div>
    );
    return <>
      <div className="relative flex gap-2.5"><div className="min-w-0 flex-1">{finder}</div>{addButton}</div>
      {customer && <button type="button" onClick={reset} className="hit44 mt-2.5 rounded text-label font-medium text-primary hover:underline">Keep {customer.name}</button>}
    </>;
  }

  let body: ReactNode;
  if (mode === "blocked" && block) {
    const fix = block.open ? onOpen?.[block.open] : undefined;
    body = <>
      <h3 ref={headRef} tabIndex={-1} className={title}>The customer can't be changed yet</h3>
      <p className="mt-1 text-sm leading-[22px] text-ink-secondary">{block.message}</p>
      <div className="mt-5 flex flex-wrap items-center gap-2.5">
        {fix && <Btn main touch={touch} onClick={() => { reset(); fix(); }}>{block.open === "billing" ? "Open Billing" : "Open Work & parts"}</Btn>}
        <Btn touch={touch} onClick={back}>Back</Btn>
      </div>
    </>;
  } else if (mode === "confirm" && picked) {
    const old = check?.from?.name || customer?.name || "";
    const adding = check ? !check.from : !customer;
    const many = (check?.items?.count || 0) > 1;
    const action = adding ? "Add customer" : "Change customer";
    body = <>
      <h3 ref={headRef} tabIndex={-1} className={title}>{adding ? `Add ${picked.name} to this job?` : `Change customer to ${picked.name}?`}</h3>
      <p className="mt-1 text-sm leading-[22px] text-ink-secondary">{adding ? "This job has no customer yet." : `This job is for ${old} now. Prices stay as they are.`}</p>
      {check?.warnings.map((w) => <p key={w.code + w.message} className="mt-3 text-sm font-medium leading-[22px] text-amber-800">{w.message}</p>)}
      {check?.items && !adding && (
        <div role="radiogroup" aria-labelledby={`${radios}-q`} className="mt-5 border-t border-slate-200 pt-4">
          <p id={`${radios}-q`} className="mb-3 text-label font-medium text-ink-secondary">{many ? `Who owns the ${check.items.count} items on this job?` : `Who owns the ${check.items.label}?`}</p>
          <div className="grid gap-3 sm:grid-cols-2 sm:gap-6">
            {[
              { move: false, t: `${old} still owns ${many ? "them" : "it"}`, d: "Only this job changes." },
              { move: true, t: `${picked.name} owns ${many ? "them" : "it"} now`, d: `${many ? "They move" : "It moves"} to ${picked.name}'s devices.` },
            ].map((o) => (
              <label key={String(o.move)} className="flex min-h-[44px] cursor-pointer items-start gap-2.5">
                <input type="radio" name={radios} checked={moveItems === o.move} onChange={() => setMoveItems(o.move)} className="mt-[3px] shrink-0" />
                <span className="min-w-0"><span className="block text-sm font-medium leading-[22px] text-ink-primary break-words">{o.t}</span>
                  <span className="block text-label text-ink-tertiary break-words">{o.d}</span></span>
              </label>
            ))}
          </div>
        </div>
      )}
      {notice && <p role="status" className="mt-4 text-label text-amber-800">{notice} Press {action} again.</p>}
      {problem}
      <div className="mt-5 flex flex-wrap items-center gap-2.5">
        {check
          ? <Btn main touch={touch} busy={busy === "attach"} onClick={() => attach(picked, moveItems, check)}>{action}</Btn>
          : <Btn main touch={touch} busy={busy === "check"} onClick={() => choose(picked, backTo)}>Try again</Btn>}
        <Btn touch={touch} disabled={!!busy} onClick={back}>Back</Btn>
      </div>
    </>;
  } else if (frame === "form") {
    body = formBody();
  } else if (mode === "add") {
    const f = newFields();
    body = <>
      {label}
      <h4 ref={headRef} tabIndex={-1} className={`mt-1.5 ${title}`}>Add a customer</h4>
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); void add(); }} noValidate className="mt-3 flex flex-col gap-3">
        {f.name}{f.phone(f.whose)}{f.email}{f.asks}{f.left}
        {error && <p role="alert" className="text-label text-rose-700">{error}</p>}
        <button ref={moreRef} type="button" disabled={!!busy} onClick={() => setFullForm(true)} className="hit44 self-start rounded text-sm font-medium text-primary hover:underline">More details</button>
        <div className="mt-1 flex flex-wrap items-center gap-2.5">
          <Btn main type="submit" touch={touch} busy={busy === "create" || busy === "check" || busy === "attach"}>Add customer</Btn>
          <Btn touch={touch} disabled={!!busy} onClick={back}>Back</Btn>
        </div>
        <p className="text-label text-ink-tertiary">{!job ? "Saved to Contacts." : customer ? "Saved to Contacts. You confirm the change next." : "Saved to Contacts and added to this job."}</p>
      </form>
    </>;
  } else if (mode === "find" && customer) {
    body = <>
      {label}
      <h4 className={`mt-1.5 ${title}`}>{customer.name}</h4>
      <p className="mt-0.5 text-label text-ink-tertiary">Stays on the job until you confirm someone else.</p>
      <div className="mt-3">{finder}</div>
      <div className="mt-3 flex flex-wrap items-center gap-2.5">{addButton}<Btn touch={touch} disabled={!!busy} onClick={back}>Back</Btn></div>
    </>;
  } else if (customer) {
    body = <>
      <div className="flex min-h-[20px] items-center justify-between gap-3">
        {label}
        <span className="flex shrink-0 items-center gap-1.5">
          {canEdit && <button ref={changeRef} type="button" onClick={startChange} disabled={busy === "check"} aria-busy={busy === "check" || undefined}
            className="hit44 rounded text-sm font-medium text-primary hover:underline disabled:cursor-wait disabled:no-underline">Change</button>}
          {onOpenContact && <button type="button" onClick={onOpenContact} aria-label={`Open ${customer.name} in Contacts`} title="Open contact"
            className="hit44 grid h-6 w-6 place-items-center rounded text-ink-tertiary hover:text-primary"><ExternalLink size={16} aria-hidden /></button>}
        </span>
      </div>
      <h4 ref={headRef} tabIndex={-1} className={`mt-1.5 ${title}`}>
        {onOpenContact ? <button type="button" onClick={onOpenContact} className="rounded text-left font-semibold hover:text-primary">{customer.name}</button> : customer.name}
      </h4>
      {!infoHidden && (customer.phone
        ? <p className="mt-1 text-sm"><a href={`tel:${customer.phone.replace(/[^\d+]/g, "")}`} className="rounded tabular-nums text-ink-secondary hover:text-primary hover:underline">{customer.phone}</a></p>
        : <p className="mt-1 text-sm text-ink-tertiary">No phone</p>)}
      {!infoHidden && (
        <div className="mt-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-label">
          {customer.email
            ? <a href={`mailto:${customer.email}`} className="min-w-0 truncate rounded text-ink-secondary hover:text-primary hover:underline">{customer.email}</a>
            : <span className="text-ink-tertiary">No email</span>}
          {money}
        </div>
      )}
      {problem}
    </>;
  } else {
    body = <>
      {label}
      <h4 ref={headRef} tabIndex={-1} className={`mt-1.5 ${title}`}>No customer yet</h4>
      {canEdit && <>
        <div className="mt-3">{finder}</div>
        {addButton && <div className="mt-2.5 flex flex-wrap items-center gap-2.5">{addButton}</div>}
      </>}
      {!infoHidden && money && <div className="mt-3 text-label">{money}</div>}
    </>;
  }

  return (
    <section aria-label="Customer" onKeyDown={onKeyDown}
      onBlur={() => { if (mode === "add" && !fullForm && !typed && !lock.current) person.current = newPerson(); }}      // emptied and left: whoever comes next is someone else
      className={`min-w-0 ${frame === "none" || frame === "form" ? "" : wide ? `${cardLook} p-5 max-sm:p-4` : frame === "card" ? `${cardLook} p-4` : ""} ${className}`}>
      {body}
      {waiting}
      {fullForm && (
        <NewClientDrawer prefillName={form.name.trim()} prefillPhone={form.phone.trim()} prefillEmail={form.email.trim()} draft={kept} byPhone={server.byPhone} person={person.current}
          onClose={(typed, rest) => { setFullForm(false); setForm(typed); setKept(rest || null); setBad({}); setError(null); }}
          onUse={(c) => { setFullForm(false); void choose(c, "add"); }}
          onCreated={(n, v, rest) => {
            // If the job can't take them yet, what was typed is still here, and adding again is the same contact.
            setFullForm(false); setForm(v); setKept(rest);
            void choose({ id: n.id, name: n.name || v.name, phone: n.phone, email: n.email }, "add");
          }} />
      )}
    </section>
  );
});
