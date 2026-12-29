import { useEffect, useRef, useState } from "react";
import { M } from "./Shell";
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
  is_generated_serial?: boolean; watch_out?: string | null; image_url?: string | null; owner_type?: string;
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

export default function ItemNumberBox({ label, kind, placeholder, value, onChange, client, picked, onPick, onClear, given, onGiven, type, newOwner, onNewOwner }: {
  label: string; kind: string; placeholder?: string; value: string; onChange: (v: string) => void;
  client: { id: string; name?: string } | null;
  picked: ItemMatch | null; onPick: (m: ItemMatch) => void; onClear: () => void;
  given: string; onGiven: (n: string) => void; type?: string;     // the number Tekly gave, or ""
  newOwner: boolean; onNewOwner: (on: boolean) => void;
}) {
  const { can } = useMe();
  const [open, setOpen] = useState(false);
  const [reply, setReply] = useState<{ key: string; found: Found | null } | null>(null);   // found: null = the search failed
  const [active, setActive] = useState(-1);
  const seq = useRef(0);
  const settle = useRef(false);     // the person is done with this text: use the one item that has this number
  const focus = useRef<"input" | "change" | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const change = useRef<HTMLButtonElement>(null);
  const clientId = client?.id || "";
  const text = given ? "" : value.trim();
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

  useEffect(() => {
    const n = ++seq.current;      // whatever was asked before no longer matters
    if (picked || given || (!open && !text) || answered) return;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ q: text, kind });
      if (clientId) p.set("client_id", clientId);
      api.get<Found>(`/assets/lookup?${p}`).then((r) => {
        if (n !== seq.current) return;
        const got = r.items || [], hits = got.filter((m) => m.exact);
        setReply({ key, found: { ...r, items: got } }); setActive(-1);
        if (settle.current && hits.length === 1) { settle.current = false; setOpen(false); latest.current(hits[0]); }
      }).catch(() => { if (n === seq.current) setReply({ key, found: null }); });
    }, text ? 250 : 0);
    return () => clearTimeout(t);
  }, [key, open, picked, given]);   // eslint-disable-line react-hooks/exhaustive-deps

  const stopTaking = () => { take.current++; setTaking(false); setFailed(false); };     // a late number never replaces what was typed or picked
  const generate = async () => {
    setOpen(false); settle.current = false;
    if (taking) return;
    const n = ++take.current;
    setTaking(true); setFailed(false);
    try {
      const number = await takeItemNumber(type);
      if (n === take.current) { onChange(""); onGiven(number); }
    } catch { if (n === take.current) setFailed(true); }
    if (n === take.current) setTaking(false);
  };
  const typed = (v: string) => { stopTaking(); onGiven(""); onChange(v); };
  const pick = (m: ItemMatch) => { stopTaking(); setOpen(false); focus.current = "change"; onPick(m); };
  // Leaving the box with a number that is on file uses that item, now or when the answer arrives.
  const close = () => { setOpen(false); settle.current = !!text; if (exact.length === 1) { settle.current = false; onPick(exact[0]); } };
  const closeRef = useRef(close); closeRef.current = close;
  useEffect(() => {
    if (!open) return;
    // A click elsewhere closes the list and still does what was clicked.
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) closeRef.current(); };
    document.addEventListener("click", away, true);
    return () => document.removeEventListener("click", away, true);
  }, [open]);
  useEffect(() => {
    if (focus.current === "change" && picked) change.current?.focus();
    if (focus.current === "input" && !picked) input.current?.focus();
    focus.current = null;
  }, [picked]);
  useEffect(() => { if (active >= 0) document.getElementById(`item-option-${active}`)?.scrollIntoView?.({ block: "nearest" }); }, [active]);

  const status = !answered ? "Looking…" : !found ? "Couldn't search. You can still type the number."
    : text ? (exact.length > 1 ? `${exact.length} items have this number. Choose one.` : exact.length ? "Already on file" : items.length ? "Matching items" : "Not on file yet. It will be saved as a new item.")
      : items.length ? (client ? `${client.name || "Customer"}'s items` : "Recent items") : client ? "No items yet. Type a number or tap Generate." : "Type a number or tap Generate.";

  if (picked) {
    const other = !!client && (picked.owner_type === "company" || !!picked.owner_hidden || (!!picked.client && picked.client.id !== client.id));
    return (
      <div className="space-y-2">
        <span className="block text-xs font-medium text-ink-secondary">{label}</span>
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
          <div className="flex items-start gap-3">
            <Photo m={picked} size="h-12 w-12" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-semibold text-ink-primary">{itemName(picked)}</div>
              <div className="truncate font-mono text-xs text-ink-secondary">{itemNumber(picked) || "Gets a number when you save"}</div>
              <div className="truncate text-xs text-ink-tertiary">Owner: {ownerName(picked)}</div>
            </div>
            <button type="button" ref={change} onClick={() => { focus.current = "input"; onClear(); }} className="h-8 shrink-0 rounded-lg px-2.5 text-xs font-semibold text-primary hover:bg-white">Change</button>
          </div>
          {picked.recent_jobs.length > 0 && (
            <div className="mt-2.5 border-t border-slate-200/80 pt-2 text-xs text-ink-secondary">
              <div className="mb-1 font-medium text-ink-tertiary">{picked.jobs} past job{picked.jobs === 1 ? "" : "s"}</div>
              {picked.recent_jobs.map((j) => (
                <div key={j.id} className="flex gap-2"><span className="font-semibold text-ink-primary">{j.order_number}</span><span>{day(j.created_at)}</span><span className="capitalize text-ink-tertiary">{(j.status || "").replace(/_/g, " ")}</span></div>
              ))}
            </div>
          )}
        </div>
        {picked.warranty_until && <p className="flex items-start gap-1.5 text-xs font-medium text-emerald-700"><M n="verified_user" c="text-sm" />Under warranty until {day(picked.warranty_until)}. This may be a warranty job.</p>}
        {picked.watch_out && <p className="flex items-start gap-1.5 text-xs font-medium text-rose-700"><M n="warning" c="text-sm" />{picked.watch_out}</p>}
        {other && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            This item belongs to {ownerName(picked)}.
            {can("can_manage_inventory") ? (
              <label className="mt-1.5 flex cursor-pointer items-center gap-2 font-semibold">
                <input type="checkbox" checked={newOwner} onChange={(e) => onNewOwner(e.target.checked)} className="accent-primary" />
                {client?.name || "This customer"} is the new owner
              </label>
            ) : " The owner stays the same."}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-1.5">
      <label htmlFor="item-number" className="block text-xs font-medium text-ink-secondary">{label}<span className="text-rose-500"> *</span></label>
      <div ref={root} className="relative flex flex-wrap items-center gap-1.5 sm:flex-nowrap">
        <div className="relative min-w-0 flex-1">
          <input id="item-number" ref={input} value={given || value} role="combobox" aria-expanded={open} aria-controls="item-number-list" aria-autocomplete="list"
            aria-activedescendant={open && active >= 0 ? `item-option-${active}` : undefined} autoComplete="off"
            onChange={(e) => { settle.current = false; typed(e.target.value); setActive(-1); setOpen(true); }} onFocus={() => setOpen(!given)} onClick={() => setOpen(!given)}
            onKeyDown={(e) => {
              if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); }
              else if (e.key === "Tab" && open) setTimeout(() => closeRef.current(), 0);
              else if (e.key === "ArrowDown") { e.preventDefault(); setOpen(!given); setActive((i) => Math.min(i + 1, items.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(i - 1, -1)); }
              else if (e.key === "Enter") { e.preventDefault(); if (open && active >= 0 && items[active]) pick(items[active]); else close(); }
            }}
            className="glass-input block h-9 w-full rounded-xl pl-3 pr-9 text-sm font-medium text-ink-primary" placeholder={placeholder || "Type or search"} />
          <M n="expand_more" c="pointer-events-none absolute right-3 top-3 text-sm text-ink-tertiary" />
        </div>
        <ScanButton title={`Scan ${label}`} onScan={(code) => { settle.current = true; typed(code); setOpen(false); }} />
        <button type="button" onClick={generate} aria-busy={taking} title="No number on the item? Tekly gives it one"
          className="h-9 w-full shrink-0 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-ink-primary hover:bg-slate-50 sm:w-auto">Generate</button>
        {open && (
          <div className="absolute left-0 right-0 top-9 z-10 mt-1 max-h-72 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-clay-drawer">
            <div role="status" className="px-2.5 pb-1 pt-1 text-xs text-ink-tertiary">{status}</div>
            <div id="item-number-list" role="listbox" aria-label="Items">
              {items.map((m, i) => (
                <button type="button" key={m.id} id={`item-option-${i}`} tabIndex={-1} role="option" aria-selected={i === active} onClick={() => pick(m)}
                  className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-blue-50/60 ${i === active ? "bg-blue-50/60" : ""}`}>
                  <Photo m={m} size="h-9 w-9" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-semibold text-ink-primary">{itemName(m)}</span>
                    <span className="block truncate font-mono text-xs text-ink-tertiary">{itemNumber(m)}</span>
                  </span>
                  {(!clientId || m.client?.id !== clientId) && <span className="max-w-[40%] shrink-0 truncate text-xs text-ink-tertiary">{ownerName(m)}</span>}
                </button>
              ))}
            </div>
            {found?.more && <div className="px-2.5 py-1.5 text-xs text-ink-tertiary">Type to find more</div>}
          </div>
        )}
      </div>
      {failed ? <p role="alert" className="text-xs font-medium text-rose-700">Couldn't get a number. Tap Generate to try again.</p>
        : given && <p role="status" className="text-xs text-ink-tertiary"><span className="sr-only">{given}. </span>Tekly's number for this item. Tap Generate for a different one.</p>}
      {!open && text && found && (exact.length > 1
        ? <p role="status" className="text-xs font-medium text-amber-800">{status}</p>
        : !exact.length && <p role="status" className="text-xs text-ink-tertiary">New item. Number: <span className="font-mono text-ink-secondary">{text.toUpperCase()}</span></p>)}
      {!open && text && found?.problem && !exact.length && (
        <p className="flex items-start gap-1.5 text-xs text-amber-800"><M n="warning" c="text-sm" />{found.problem} You can still save it.</p>
      )}
    </div>
  );
}
