import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { loadFailed } from "../../lib/notice";
import { M } from "../../components/Shell";
import SkeletonRows from "../../components/SkeletonRows";
import ScanButton from "../../components/ScanButton";
import { api, openAuthedDoc } from "../../api/client";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { countRows } from "./countSheet";
import { useBinsEnabled } from "../../hooks/useBins";
import ControlButton from "../../components/ControlButton";
import { BODY, HEAD } from "../../components/Sheet";
import { Badge } from "../../components/Card";
import { useMe } from "../../context/Me";
import { INPUT, LABEL } from "../orders/jobSheet";
import { Lines, Said, SheetDrawer, homePlace } from "./ui";

type StLine = { id: string; part_id: string; part_name: string; sku?: string | null; bin_id?: string | null; bin?: string | null;
  system_qty: number | null; counted_qty: number | null; variance: number | null; is_unknown?: boolean; serial_mismatch?: boolean; note?: string | null };
type Sheet = { id: string; status: string; kind: string; blind: boolean; by_bin: boolean; bin_id?: string | null; location_id?: string;
  category_id?: string | null; note?: string | null; items: StLine[]; summary: { total: number; counted: number; uncounted: number } };
type Opt = { id: string; name: string };

/* A stock take: count a location, one category (or one bin); blind, so the counter never sees how many
   there should be; scan, type, or fill in the exported sheet; save a draft and carry on later; post the
   differences, with what nobody counted kept or set to zero. */
export default function StocktakeDrawer({ id, onClose, onDone }:
  { id?: string; onClose: () => void; onDone: () => void }) {
  const [stId, setStId] = useState<string | undefined>(id);
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const binsOn = useBinsEnabled();
  const { can, me } = useMe();
  const canCount = can("can_manage_inventory");          // without it a stock take is read only
  const [typed, setTyped] = useState<Record<string, string>>({});   // a count being typed; it is saved on leaving the box
  const [reveal, setReveal] = useState(false);
  const [locations, setLocations] = useState<Opt[]>([]);
  const [bins, setBins] = useState<(Opt & { location_id: string })[]>([]);
  const [cats, setCats] = useState<Opt[]>([]);
  const [form, setForm] = useState({ location_id: "", scope: "all" as "all" | "bin" | "category", bin_id: "", category_id: "",
    kind: "full" as "full" | "partial", by_bin: false, blind: false, note: "" });
  const [scan, setScan] = useState(""); const [scanQty, setScanQty] = useState(1); const [regUnknown, setRegUnknown] = useState(false);
  const [curBin, setCurBin] = useState<Opt | null>(null);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const [flash, setFlash] = useState<{ text: string; tone: "ok" | "warn" } | null>(null);
  const [posting, setPosting] = useState(false); const [uncounted, setUncounted] = useState<"keep" | "zero">("keep");
  const scanRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function load(theId: string, rev = reveal) {
    const r = await api.get<Sheet>(`/stocktake/${theId}/lines${rev ? "?reveal=true" : ""}`);
    setSheet(r);
  }
  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); setForm((f) => ({ ...f, location_id: f.location_id || homePlace(it, me?.location_id) })); }).catch(loadFailed("locations"));
    api.get<any>("/catalog/categories?entity_type=product").then((r) => {
      const flat: Opt[] = [];
      const walk = (nodes: any[], d: number) => (nodes || []).forEach((n) => { flat.push({ id: n.id, name: `${"\u00a0\u00a0".repeat(d)}${n.name}` }); walk(n.children, d + 1); });
      walk(r.tree || [], 0); setCats(flat);
    }).catch(loadFailed("categories"));
    if (id) load(id).catch(() => setErr("Couldn't load this stock take. Close it and try again."));
  }, []); // eslint-disable-line
  useEffect(() => { if (binsOn) api.get<any>("/bins").then((r) => setBins(r.items || [])).catch(loadFailed("bins")); }, [binsOn]);

  async function start() {
    if (!form.location_id) { setErr("Pick a location."); return; }
    if (form.scope === "bin" && !form.bin_id) { setErr("Pick the bin to count."); return; }
    if (form.scope === "category" && !form.category_id) { setErr("Pick the category to count."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.post<any>("/stocktake", { location_id: form.location_id, kind: form.kind, blind: form.blind, note: form.note || null,
        bin_id: form.scope === "bin" ? form.bin_id : null, category_id: form.scope === "category" ? form.category_id : null,
        by_bin: form.scope !== "bin" && form.by_bin });
      setStId(r.id); await load(r.id);
      if (form.scope === "bin") setCurBin(bins.find((b) => b.id === form.bin_id) || null);
    } catch (e: any) { setErr(e.message || "Couldn't start the count. Try again."); }
    finally { setBusy(false); }
  }

  // Scans are counted one after another, however fast they come. A code that failed stays named until it
  // counts or is cleared, so a later scan never hides it.
  const queue = useRef<{ code: string; qty: number }[]>([]), working = useRef(false), binNow = useRef<Opt | null>(null);
  binNow.current = curBin;
  const [missed, setMissed] = useState<{ code: string; why: string }[]>([]);
  async function doScan(scanned?: string) {
    const code = (scanned ?? scan).trim(); if (!code || !stId) return;
    setErr(null); setScan(""); scanRef.current?.focus();
    queue.current.push({ code, qty: scanQty });
    if (working.current) return;
    working.current = true;
    for (let s = queue.current.shift(); s; s = queue.current.shift()) await countOne(stId, s.code, s.qty);
    working.current = false;
    await load(stId).catch(() => { /* silent: the scans are counted; the next load shows them */ });
  }
  async function countOne(theId: string, code: string, qty: number) {
    try {
      const r = await api.post<any>(`/stocktake/${theId}/scan`, { code, qty, register_unknown: regUnknown, bin_id: binNow.current?.id || null });
      setMissed((m) => m.filter((x) => x.code !== code));
      if (r.bin) { setCurBin(binNow.current = r.bin); setFlash({ text: `Counting in bin ${r.bin.name}`, tone: "ok" }); return; }
      setFlash(r.duplicate ? { text: `${r.serial} was already counted, so it isn't added again`, tone: "warn" }
        : { text: `${r.part_name}: ${r.counted_qty} counted${r.is_unknown ? " (a product you didn't have: check it before posting)" : ""}`, tone: "ok" });
    } catch (e: any) { setMissed((m) => [...m.filter((x) => x.code !== code), { code, why: e.message || "Scan it again." }]); }
  }

  // Saved when the box is left, so a half-typed number is never the count. An emptied box is "not counted", not 0.
  async function saveCount(line: StLine) {
    const raw = typed[line.id];
    if (!stId || raw === undefined) return;
    const v = raw.trim() === "" ? null : Math.max(0, Number(raw) || 0);
    const settled = () => setTyped((t) => { if (t[line.id] !== raw) return t; const { [line.id]: _gone, ...rest } = t; return rest; });   // unless typed again meanwhile
    if (v === line.counted_qty) { settled(); return; }
    setErr(null);
    setSheet((s) => s && ({ ...s, items: s.items.map((l) => l.id === line.id ? { ...l, counted_qty: v, variance: v == null || l.system_qty == null ? null : Math.round((v - l.system_qty) * 1000) / 1000 } : l) }));
    try { await api.patch(`/stocktake/${stId}/lines/${line.id}`, { counted_qty: v }); settled(); }
    catch (e: any) { setErr(`${line.part_name} isn't saved yet: ${e.message || "the count didn't go through"}. Your number is still in its box.`); }   // typed stays
    await load(stId).catch(() => { /* silent: the count is saved; the next load shows the rest */ });
  }

  async function importFile(f: File | undefined) {
    if (!f || !stId) return;
    setErr(null);
    const parsed = countRows(await f.text());
    if ("error" in parsed) { setErr(parsed.error); return; }
    setBusy(true);
    try {
      const r = await api.post<any>(`/stocktake/${stId}/import`, { rows: parsed.rows, bin_field: parsed.hasBin && (binsOn || byBin) ? "bin" : null, register_unknown: regUnknown });
      const bad = r.errors || [];
      setFlash({ text: `Imported ${r.applied} row${r.applied === 1 ? "" : "s"}${bad.length ? ` · ${bad.length} not imported` : ""}`, tone: bad.length ? "warn" : "ok" });
      if (bad.length) await alertDialog(bad.slice(0, 12).map((e: any) => `Row ${e.row}: ${e.error}`).join("\n") + (bad.length > 12 ? `\n…and ${bad.length - 12} more` : ""));
      await load(stId);
    } catch (e: any) { setErr(e.message || "Couldn't import the sheet. Try again."); }
    finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  }

  async function post() {
    if (!stId) return;
    setBusy(true); setErr(null);
    try { await api.post(`/stocktake/${stId}/post`, { uncounted }); onDone(); }
    catch (e: any) { setErr(e.message || "Couldn't post the count. Try again."); setBusy(false); }
  }
  async function discard() {
    if (!stId || !(await confirmDialog("Nothing it counted is kept. Your stock doesn't change.", { title: "Discard this draft count?", danger: true, confirmLabel: "Discard", cancelLabel: "Keep it" }))) return;
    try { await api.del(`/stocktake/${stId}`); onDone(); } catch (e: any) { setErr(e.message || "Couldn't discard the draft. Try again."); }
  }
  async function toggleReveal() {
    if (!stId) return;
    const next = !reveal; setReveal(next); await load(stId, next);
  }

  const posted = sheet?.status === "posted";
  const hideBook = !!sheet?.blind && !posted && !reveal;
  const lines = sheet?.items || null;
  const counted = (lines || []).filter((l) => l.counted_qty != null);
  const toAdjust = counted.filter((l) => (l.variance || 0) !== 0).length;
  const notCounted = (lines || []).length - counted.length;
  // A count started bin by bin keeps its bin column until it's finished, even if the setting goes off meanwhile.
  const byBin = !!sheet && (sheet.by_bin || !!sheet.bin_id) && (binsOn || !posted);
  const showBin = byBin || (binsOn && (lines || []).some((l) => l.bin));
  const locBins = bins.filter((b) => b.location_id === form.location_id);
  const cols = (showBin ? 1 : 0) + 4;
  const draft = !!stId && !posted && canCount;
  const pick = <T extends string>(label: string, value: T, set: (v: T) => void, options: { v: T; t: string; sub: string }[]) => (
    <div role="radiogroup" aria-label={label}><span className={LABEL}>{label}</span>
      <div className="grid gap-2.5 sm:auto-cols-fr sm:grid-flow-col">
        {options.map((o) => <button key={o.v} type="button" role="radio" aria-checked={value === o.v} onClick={() => set(o.v)}
          className={`rounded-md px-3 py-2 text-left text-sm shadow-control ${value === o.v ? "bg-blue-50 text-primary" : "bg-white text-ink-primary hover:bg-slate-50"}`}><span className="block font-medium">{o.t}</span><span className="block text-xs text-ink-tertiary">{o.sub}</span></button>)}
      </div></div>
  );

  return (
    <SheetDrawer label="Stock take" onClose={onClose}
      title={<span className="flex flex-wrap items-center gap-2">Stock take
        {sheet && <Badge tone={posted ? "success" : "warning"}>{posted ? "Posted" : "Draft"}</Badge>}
        {sheet?.blind && <Badge>Blind</Badge>}
        {byBin && sheet?.by_bin && <Badge tone="info">Bin by bin</Badge>}
      </span>}
      sub={stId ? locations.find((l) => l.id === sheet?.location_id)?.name : "Count what is on the shelf, then post the differences."}
      footer={<>
        {err && <div className="-mb-2 w-full whitespace-pre-line"><Said err={err} /></div>}
        {!stId && <ControlButton variant="main" onClick={start} busy={busy}>{busy ? "Starting…" : "Start count"}</ControlButton>}
        {draft && !posting && <ControlButton variant="main" onClick={() => setPosting(true)} disabled={busy || !sheet}>Post count…</ControlButton>}
        {draft && posting && <ControlButton variant="main" onClick={post} busy={busy}>{busy ? "Posting…" : "Post and adjust stock"}</ControlButton>}
        <ControlButton onClick={posting ? () => setPosting(false) : draft ? onDone : onClose}>{posting ? "Back" : draft ? "Save draft and close" : stId ? "Close" : "Cancel"}</ControlButton>
        {draft && !posting && <ControlButton onClick={discard} className="!text-rose-700">Discard draft</ControlButton>}
      </>}>
      {!stId ? (<>
        <div className="grid grid-cols-2 gap-x-5 gap-y-4 max-sm:grid-cols-1">
          <div><span className={LABEL}>Location</span>
            <TeklySelect value={form.location_id} onChange={(e) => setForm({ ...form, location_id: e.target.value, bin_id: "" })} aria-label="Location" className={INPUT}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
          <div><span className={LABEL}>Note (optional)</span><input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} placeholder="Back room, month end" aria-label="Note" className={INPUT} /></div>
        </div>
        {pick("What to count", form.scope, (scope) => setForm({ ...form, scope }), [
          { v: "all", t: "Whole location", sub: "Every product here." },
          ...(binsOn ? [{ v: "bin" as const, t: "One bin", sub: "Only what's in that bin." }] : []),
          { v: "category", t: "One category", sub: "For example, only screens." }])}
        {form.scope === "bin" && (
          <div><span className={LABEL}>Bin</span>
            <TeklySelect value={form.bin_id} onChange={(e) => setForm({ ...form, bin_id: e.target.value })} aria-label="Bin to count" className={INPUT}>
              <option value="">Pick a bin…</option>{locBins.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</TeklySelect></div>
        )}
        {form.scope === "category" && (
          <div><span className={LABEL}>Category</span>
            <TeklySelect value={form.category_id} onChange={(e) => setForm({ ...form, category_id: e.target.value })} aria-label="Category to count" className={INPUT}>
              <option value="">Pick a category…</option>{cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</TeklySelect></div>
        )}
        {pick("How", form.kind, (kind) => setForm({ ...form, kind }), [
          { v: "full", t: "Full count", sub: "Lists everything in stock, ready to count." },
          { v: "partial", t: "Partial count", sub: "Starts empty: only what you scan or import." }])}
        <div className="space-y-2.5">
          {binsOn && form.scope !== "bin" && <label className="flex items-start gap-2 text-sm text-ink-secondary"><input type="checkbox" className="mt-0.5" checked={form.by_bin} onChange={(e) => setForm({ ...form, by_bin: e.target.checked })} /><span><span className="font-medium text-ink-primary">Bin by bin.</span> A line for each bin a product is in: scan a bin label, then what's in it.</span></label>}
          <label className="flex items-start gap-2 text-sm text-ink-secondary"><input type="checkbox" className="mt-0.5" checked={form.blind} onChange={(e) => setForm({ ...form, blind: e.target.checked })} /><span><span className="font-medium text-ink-primary">Blind count.</span> The counter doesn't see how many there should be. Every scan adds one.</span></label>
        </div>
      </>) : posting && !posted ? (
        <div className="space-y-4" role="group" aria-label="Post this count">
          <p className="text-sm text-ink-primary">{hideBook ? "Differences stay hidden in a blind count until you post." : toAdjust ? `Stock changes for ${toAdjust} product${toAdjust === 1 ? "" : "s"}.` : "What was counted matches your stock."} {notCounted ? `${notCounted} ${notCounted === 1 ? "line wasn't" : "lines weren't"} counted.` : "Every line was counted."}</p>
          {notCounted > 0 && pick("What wasn't counted", uncounted, setUncounted, [
            { v: "keep", t: "Leave as it is", sub: "Not counted means not checked." },
            { v: "zero", t: "Set to zero", sub: "Not counted means not on the shelf." }])}
        </div>
      ) : (<>
        {draft && (
          <div className="space-y-2.5">
            <div className="flex min-h-[20px] flex-wrap items-center justify-between gap-2">
              <span className="text-label font-medium text-ink-secondary">Scan or type a {binsOn || byBin ? "bin label, " : ""}barcode, SKU, MPN or serial</span>
              {curBin && <span className="inline-flex items-center gap-1 rounded bg-blue-50 px-2 text-label font-medium text-primary"><span>In bin {curBin.name}</span>
                {!sheet?.bin_id && <button type="button" aria-label="Stop counting in this bin" onClick={() => setCurBin(null)} className="hit44 grid place-items-center"><M n="close" c="text-sm" /></button>}</span>}
            </div>
            {/* On a phone the code gets its own line, so Count stays on the screen. */}
            <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
              <input ref={scanRef} autoFocus value={scan} onChange={(e) => setScan(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") doScan(); }} placeholder="Scan…" aria-label="Code to count" className="glass-input min-w-0 flex-1 max-sm:basis-full" />
              {!sheet?.blind && <input type="number" min={1} value={scanQty} onChange={(e) => setScanQty(Math.max(1, +e.target.value || 1))} aria-label="Quantity per scan" className="glass-input w-16 text-right tabular-nums" title="Quantity per scan" />}
              <ScanButton title="Count with the camera" onScan={(c) => doScan(c)} />
              <ControlButton onClick={() => doScan()}>Count</ControlButton>
            </div>
            <label className="flex items-center gap-2 text-sm text-ink-secondary"><input type="checkbox" checked={regUnknown} onChange={(e) => setRegUnknown(e.target.checked)} />Register unknown codes as new products</label>
            {missed.length > 0 && (
              <div role="alert" className="flex items-start gap-3 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">
                <ul className="min-w-0 flex-1 space-y-0.5">{missed.map((x) => <li key={x.code}><span className="font-medium">{x.code} wasn't counted.</span> {x.why}</li>)}</ul>
                <button type="button" onClick={() => setMissed([])} className="hit44 shrink-0 font-medium underline">Clear</button>
              </div>
            )}
            {flash && <p role="status" className={`text-sm font-medium ${flash.tone === "ok" ? "text-emerald-700" : "text-amber-800"}`}>{flash.text}</p>}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <ControlButton onClick={() => stId && openAuthedDoc(`/stocktake/${stId}/export/csv`).catch(() => setErr("Couldn't download the sheet. Try again."))} icon={<M n="download" c="text-base" />}>Export count sheet</ControlButton>
          {draft && <ControlButton onClick={() => fileRef.current?.click()} disabled={busy} icon={<M n="upload" c="text-base" />}>Import counts</ControlButton>}
          <input ref={fileRef} type="file" accept=".csv,text/csv" className="hidden" aria-label="Count sheet file" onChange={(e) => importFile(e.target.files?.[0])} />
          {sheet?.blind && draft && <ControlButton onClick={toggleReveal}>{reveal ? "Hide how many there should be" : "Review differences"}</ControlButton>}
          {posted && <ControlButton onClick={() => stId && openAuthedDoc(`/print/stocktakes/${stId}`).catch(() => setErr("Couldn't open the report. Try again."))} icon={<M n="print" c="text-base" />}>Print the result</ControlButton>}
          <span className="ml-auto text-label text-ink-tertiary tabular-nums">{counted.length} of {lines?.length ?? 0} counted</span>
        </div>
        <Lines>
          <thead><tr className={HEAD}><th>Product</th>{showBin && <th>Bin</th>}<th className="text-right max-sm:hidden">In stock</th><th className="w-24 text-right">Counted</th><th className="text-right max-sm:hidden">Difference</th></tr></thead>
          <tbody className={BODY}>
            {lines == null && !err && <SkeletonRows cols={cols} />}
            {lines?.length === 0 && <tr><td colSpan={cols} className="text-ink-tertiary">Nothing counted yet. Scan something to start.</td></tr>}
            {lines?.map((l) => (
              <tr key={l.id}>
                <td><span className="font-medium text-ink-primary">{l.part_name}</span>{l.is_unknown && <Badge tone="warning" className="ml-2">Just added</Badge>}
                  {l.sku && <span className="block text-xs text-ink-tertiary">{l.sku}</span>}
                  {!hideBook && <span className="block text-xs text-ink-tertiary sm:hidden">{l.system_qty} in stock{l.counted_qty != null && l.variance ? <span className={l.variance < 0 ? "text-rose-600" : "text-emerald-700"}>{`, ${l.variance > 0 ? "+" : ""}${l.variance}`}</span> : null}</span>}
                  {l.serial_mismatch && <span className="block text-xs text-amber-800">{l.note || "This serial is somewhere else in your records"}</span>}</td>
                {showBin && <td>{l.bin || "No bin"}</td>}
                <td className="text-right tabular-nums max-sm:hidden">{hideBook ? "•" : l.system_qty}</td>
                <td className="text-right">
                  {!draft ? <span className="tabular-nums">{l.counted_qty ?? "—"}</span> :
                    <input type="number" min={0} value={typed[l.id] ?? l.counted_qty ?? ""} onChange={(e) => { const v = e.target.value; setTyped((t) => ({ ...t, [l.id]: v })); }} onBlur={() => saveCount(l)} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} aria-label={`Counted ${l.part_name}`} className="glass-input w-20 text-right tabular-nums" />}
                </td>
                <td className={`text-right font-medium tabular-nums max-sm:hidden ${hideBook || (l.variance || 0) === 0 ? "text-ink-tertiary" : (l.variance || 0) < 0 ? "text-rose-600" : "text-emerald-700"}`}>{hideBook || l.counted_qty == null ? "—" : `${(l.variance || 0) > 0 ? "+" : ""}${l.variance || 0}`}</td>
              </tr>
            ))}
          </tbody>
        </Lines>
      </>)}
    </SheetDrawer>
  );
}
