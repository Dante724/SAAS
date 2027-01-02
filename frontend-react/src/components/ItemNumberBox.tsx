import { useEffect, useRef, useState } from "react";
import { M } from "./Shell";
import ControlButton from "./ControlButton";
import AuthedImage from "./AuthedImage";
import ScanButton from "./ScanButton";
import { api } from "../api/client";
import { serverDate } from "../lib/serverTime";
import { useMe } from "../context/Me";

// The number box on a new job. It is also how you pick an item: open it to see the customer's items,
// or type any VIN, HIN, IMEI, serial or name to search the whole shop. A number the shop already has
// means that item, so it is used and never added twice. Generate gives an item without one a number,
// shown at once; every tap takes a new one that nobody else gets.
export type ItemMatch = {
  id: string; brand?: string | null; model?: string | null; asset_type?: string | null; color?: string | null;
  serial?: string | null; imei?: string | null; vin?: string | null; hin?: string | null;
  is_generated_serial?: boolean; has_passcode?: boolean; watch_out?: string | null; image_url?: string | null; owner_type?: string;
  client?: { id: string; name?: string; phone?: string | null } | null; owner_hidden?: boolean; same_client: boolean; exact: boolean; jobs: number;
  warranty_until?: string | null; recent_jobs: { id: string; order_number: string; status?: string; created_at?: string }[];
};
type Found = { items: ItemMatch[]; more: boolean; problem?: string | null };

export const takeItemNumber = (type?: string | null) =>
  api.post<{ serial: string }>("/assets/generate-serial", { asset_type: type || null }).then((r) => r.serial);

export const itemName = (m: ItemMatch) => [m.brand, m.model].filter(Boolean).join(" ") || m.asset_type || "Item";
export const itemNumber = (m: ItemMatch) => m.vin || m.hin || m.imei || m.serial || "";
const ownerName = (m: ItemMatch) => (m.owner_type === "company" ? "Company" : m.client?.name || (m.owner_hidden ? "someone else's customer" : "No customer yet"));
const day = (s?: string) => serverDate(s)?.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) || "";

function Photo({ m, size }: { m: ItemMatch; size: string }) {
  return m.image_url
    ? <AuthedImage src={m.image_url} alt="" className={`${size} shrink-0 rounded-lg border border-slate-200 bg-white object-cover`} />
    : <span className={`${size} grid shrink-0 place-items-center rounded-lg bg-slate-100 text-ink-tertiary`}><M n="devices" c="text-base" /></span>;
}

export default function ItemNumberBox({ label, kind, placeholder, value, onChange, client, picked, onPick, onClear, given, onGiven, onWaiting, type, newOwner, onNewOwner, offer = false, id = "item-number", more, own = false }: {
  /** Items here carry no number: one is given on saving, and the box only finds what is on file. */
  own?: boolean;
  label: string; kind: string; placeholder?: string; value: string; onChange: (v: string) => void;
  client: { id: string; name?: string } | null;
  picked: ItemMatch | null; onPick: (m: ItemMatch) => void; onClear: () => void;
  given: string; onGiven: (n: string) => void; type?: string;     // the number Teckli gave, or ""
  onWaiting?: (on: boolean) => void;     // Generate was tapped and the number is on its way
  newOwner: boolean; onNewOwner: (on: boolean) => void;
  /** An item with this number is offered, never put in by itself: a form is open that its details would replace. */
  offer?: boolean;
  id?: string;
  more?: { label: string; open: () => void };     // "+": the whole item form
}) {
  const { can } = useMe();
  const [open, setOpen] = useState(false);
  const [reply, setReply] = useState<{ key: string; found: Found | null } | null>(null);   // found: null = the search failed
  const [active, setActive] = useState(-1);
  const seq = useRef(0);
  const settle = useRef(false);     // the person is done with this text: use the one item that has this number
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const clientId = client?.id || "";
  const text = given || picked ? "" : value.trim();     // with an item picked, opening the box lists the others
  // An item chosen from another panel, which is gone now: the keyboard lands on it, not on the page.
  const clear = useRef<HTMLButtonElement>(null), had = useRef(picked?.id);
  useEffect(() => {
    if (picked && picked.id !== had.current && document.activeElement === document.body) clear.current?.focus({ preventScroll: true });
    had.current = picked?.id;
  }, [picked]);
  const [taking, setTaking] = useState(false);
  const [failed, setFailed] = useState(false);
  const take = useRef(0);
  // An answer only counts for the exact text, customer and box it was asked for.
  const key = JSON.stringify([text, clientId, kind]);
  const answered = reply?.key === key;
  const found = answered ? reply.found : null;
  const items = found?.items || [];
  const exact = items.filter((m) => m.exact);
  const latest = useRef(onPick); latest.current = onPick;
  const offers = useRef(offer); offers.current = offer;

  useEffect(() => {
    const n = ++seq.current;      // whatever was asked before no longer matters
    if (given || (!open && !text) || answered) return;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ q: text, kind });
      if (clientId) p.set("client_id", clientId);
      api.get<Found>(`/assets/lookup?${p}`).then((r) => {
        if (n !== seq.current) return;
        const got = r.items || [], hits = got.filter((m) => m.exact);
        setReply({ key, found: { ...r, items: got } }); setActive(-1);
        if (settle.current && hits.length === 1) { settle.current = false; setOpen(false); if (!offers.current) latest.current(hits[0]); }
      }).catch(() => { if (n === seq.current) setReply({ key, found: null }); });
    }, text ? 250 : 0);
    return () => clearTimeout(t);
  }, [key, open, picked, given]);   // eslint-disable-line react-hooks/exhaustive-deps

  const stopTaking = () => { take.current++; if (taking) onWaiting?.(false); setTaking(false); setFailed(false); };     // a late number never replaces what was typed or picked
  const generate = async () => {
    setOpen(false); settle.current = false;
    if (taking) return;
    const n = ++take.current;
    setTaking(true); setFailed(false); onWaiting?.(true);
    try {
      const number = await takeItemNumber(type);
      if (n === take.current) { if (picked) onClear(); onChange(""); onGiven(number); }
    } catch { if (n === take.current) setFailed(true); }
    if (n === take.current) { setTaking(false); onWaiting?.(false); }
  };
  // Typing over the number of an item on file lets go of that item.
  const typed = (v: string) => { stopTaking(); if (picked) onClear(); onGiven(""); onChange(v); };
  const pick = (m: ItemMatch) => { stopTaking(); setOpen(false); onPick(m); };
  // Leaving the box with a number that is on file uses that item, now or when the answer arrives.
  const close = () => { setOpen(false); settle.current = !!text; if (exact.length === 1) { settle.current = false; if (!offer) onPick(exact[0]); } };
  const closeRef = useRef(close); closeRef.current = close;
  useEffect(() => {
    if (!open) return;
    // A click elsewhere closes the list and still does what was clicked.
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) closeRef.current(); };
    document.addEventListener("click", away, true);
    return () => document.removeEventListener("click", away, true);
  }, [open]);
  useEffect(() => { if (active >= 0) document.getElementById(`${id}-option-${active}`)?.scrollIntoView?.({ block: "nearest" }); }, [active]);

  const status = !answered ? "Looking…" : !found ? "Couldn't search. You can still type the number."
    : text ? (exact.length > 1 ? `${exact.length} items have this number. Choose one.` : exact.length ? "Already on file" : items.length ? "Matching items" : "Not on file yet. It will be saved as a new item.")
      : items.length ? (client ? `${client.name || "Customer"}'s items` : "Recent items") : own ? (client ? "No items yet." : "Nothing on file yet.") : client ? "No items yet. Type a number or tap Generate." : "Type a number or tap Generate.";

  const other = !!picked && !!client && (picked.owner_type === "company" || !!picked.owner_hidden || (!!picked.client && picked.client.id !== client.id));
  const note = "mt-2 flex items-start gap-1.5 text-label";

  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-label font-medium text-ink-secondary">{label}{!own && <span className="text-rose-600" aria-hidden> *</span>}</label>
      <div ref={root} className="relative flex items-center gap-2.5 max-sm:gap-2">
        <div className="relative min-w-0 flex-1">
          <input id={id} ref={input} value={picked ? itemNumber(picked) : given || value} role="combobox" aria-required={!own} aria-expanded={open} aria-controls={`${id}-list`} aria-autocomplete="list"
            aria-activedescendant={open && active >= 0 ? `${id}-option-${active}` : undefined} autoComplete="off"
            onChange={(e) => { settle.current = false; typed(e.target.value); setActive(-1); setOpen(true); }} onFocus={() => setOpen(!given)} onClick={() => setOpen(!given)}
            onKeyDown={(e) => {
              if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); }
              else if (e.key === "Tab" && open) setTimeout(() => closeRef.current(), 0);
              else if (e.key === "ArrowDown") { e.preventDefault(); setOpen(!given); setActive((i) => Math.min(i + 1, items.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(i - 1, -1)); }
              else if (e.key === "Enter") { e.preventDefault(); if (open && active >= 0 && items[active]) pick(items[active]); else close(); }
            }}
            className="glass-input block w-full !pr-9 text-ink-primary" placeholder={picked ? "Gets a number when you save" : placeholder || "Type or search"} />
          <M n="expand_more" c="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
        </div>
        <ScanButton className="!w-[42px] !px-0 !text-ink-primary max-sm:!w-11" title={`Scan ${label}`} onScan={(code) => { settle.current = true; typed(code); setOpen(false); }} />
        {more && !picked && <ControlButton onClick={more.open} aria-label={more.label} title={more.label} icon={<M n="add" c="text-base" />} className="!w-[34px] !px-0 max-sm:h-11 max-sm:!w-11" />}
        {!own && <ControlButton onClick={generate} aria-busy={taking} title="No number on the item? Teckli gives it one" className="max-sm:h-11">Generate</ControlButton>}
        {open && (
          <div className="absolute inset-x-0 top-full z-20 mt-2 max-h-72 overflow-y-auto rounded-lg bg-white py-1.5 shadow-menu ring-1 ring-slate-200">
            <div role="status" className="px-3.5 pb-1 pt-1 text-label text-ink-tertiary">{status}</div>
            <div id={`${id}-list`} role="listbox" aria-label="Items">
              {items.map((m, i) => (
                <button type="button" key={m.id} id={`${id}-option-${i}`} tabIndex={-1} role="option" aria-selected={i === active} onClick={() => pick(m)}
                  className={`flex w-full items-center gap-2.5 px-3.5 py-2 text-left hover:bg-slate-100 ${i === active ? "bg-slate-100" : ""}`}>
                  <Photo m={m} size="h-9 w-9" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-ink-primary">{itemName(m)}</span>
                    <span className="block truncate text-label text-ink-tertiary">{itemNumber(m)}</span>
                  </span>
                  {(!clientId || m.client?.id !== clientId) && <span className="max-w-[40%] shrink-0 truncate text-label text-ink-tertiary">{ownerName(m)}</span>}
                </button>
              ))}
            </div>
            {found?.more && <div className="px-3.5 py-1.5 text-label text-ink-tertiary">Type to find more</div>}
          </div>
        )}
      </div>
      {picked && (
        <div className="mt-2 flex items-baseline justify-between gap-3 text-label text-ink-secondary">
          <span className="min-w-0">{itemName(picked)} is on file{picked.jobs ? `, ${picked.jobs} past job${picked.jobs === 1 ? "" : "s"}` : ""}.{!client || other ? ` Owner: ${ownerName(picked)}.` : ""}</span>
          <button ref={clear} type="button" onClick={() => { onClear(); input.current?.focus(); }} className="hit44 shrink-0 rounded font-medium text-primary hover:underline">Clear</button>
        </div>
      )}
      {picked?.warranty_until && (!client || other) && <p className={`${note} text-ink-secondary`}><M n="verified_user" c="text-base" />Under warranty until {day(picked.warranty_until)}. This may be a warranty job.</p>}
      {picked?.watch_out && <p className={`${note} text-amber-800`}><M n="warning" c="text-base" /><span><span className="font-medium">Watch out:</span> {picked.watch_out}</span></p>}
      {other && picked && (can("can_manage_inventory") ? (
        <label className="mt-2 flex min-h-[34px] cursor-pointer items-center gap-2 text-sm text-ink-primary max-sm:min-h-[44px]">
          <input type="checkbox" checked={newOwner} onChange={(e) => onNewOwner(e.target.checked)} />{client?.name || "This customer"} is the new owner
        </label>
      ) : <p className={`${note} text-ink-secondary`}>The owner stays the same.</p>)}
      {own && !picked && !text && <p className="mt-2 text-label text-ink-tertiary">Leave it blank and it gets the next number when you save.</p>}
      {failed ? <p role="alert" className="mt-2 text-label text-rose-700">Couldn't get a number. Tap Generate to try again.</p>
        : given && <p role="status" className="mt-2 text-label text-ink-tertiary"><span className="sr-only">{given}. </span>Teckli's number for this item. Tap Generate for a different one.</p>}
      {!open && text && found && (exact.length > 1
        ? <p role="status" className="mt-2 text-label text-amber-800">{status}</p>
        : !exact.length && <p role="status" className="mt-2 text-label text-ink-tertiary">New item. Number: {text.toUpperCase()}</p>)}
      {!open && text && exact.length === 1 && (
        <div className="mt-2 flex items-baseline justify-between gap-3 text-label text-ink-secondary">
          <span role="status" className="min-w-0">{itemName(exact[0])} is on file with this number. Owner: {ownerName(exact[0])}.</span>
          <button type="button" onClick={() => pick(exact[0])} className="hit44 shrink-0 rounded font-medium text-primary hover:underline">Use it</button>
        </div>
      )}
      {!open && text && found?.problem && !exact.length && (
        <p className={`${note} text-amber-800`}><M n="warning" c="text-base" />{found.problem} You can still save it.</p>
      )}
    </div>
  );
}
