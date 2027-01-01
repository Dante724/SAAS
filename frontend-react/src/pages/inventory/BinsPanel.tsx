import { Fragment, useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { loadFailed } from "../../lib/notice";
import { M } from "../../components/Shell";
import SelectionBar, { SelectionBarOverlay, pickingRowClass } from "../../components/SelectionBar";
import SkeletonRows from "../../components/SkeletonRows";
import ScanButton from "../../components/ScanButton";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { useMe } from "../../context/Me";
import { MoreMenu } from "../invoices/billing";
import LabelPrintDialog from "../../components/LabelPrintDialog";
import MoveStockDialog from "../../components/MoveStockDialog";
import { api } from "../../api/client";
import { barcodeTypeLabel } from "../../lib/barcodes";
import { confirmDialog } from "../../lib/dialog";
import { buttonClass } from "../../components/Button";
import ControlButton, { controlClass } from "../../components/ControlButton";
import EmptyState from "../../components/EmptyState";
import Pager from "../../components/Pager";
import { BODY, HEAD, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { INPUT, LABEL } from "../orders/jobSheet";
import { TEXT_BTN } from "../timesheets/parts";
import { Said } from "./ui";
import Dialog from "../../components/Dialog";
import { Badge } from "../../components/Card";

type Bin = { id: string; name: string; location_id: string; warehouse_id?: string | null; zone?: string | null; shelf?: string | null;
  bin_number?: string | null; barcode?: string | null; barcode_type?: string; is_default?: boolean; qty_on_hand?: number };
type Content = { part_id: string; name: string; sku?: string | null; qty: number; reserved: number };

/* ii144c — bins: add, rename, a default bin per warehouse, labels in any barcode type, scan a bin to
   open it, see what it holds and move stock to another bin. */
export default function BinsPanel({ scanned }: { scanned?: string | null } = {}) {
  const [bins, setBins] = useState<Bin[] | null>(null);
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [labels, setLabels] = useState(false);
  const canManage = useMe().can("can_manage_inventory");
  const rowMenu = useSelectionMenu();
  const [edit, setEdit] = useState<Bin | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [contents, setContents] = useState<Content[] | null>(null);
  const [move, setMove] = useState<{ bin: Bin; item: Content } | null>(null);
  const [q, setQ] = useState("");

  const [failed, setFailed] = useState(false), [inFailed, setInFailed] = useState(false);
  const load = () => { setFailed(false); return api.get<any>("/bins").then((r) => setBins(r.items || [])).catch(() => setFailed(true)); };
  useEffect(() => { load(); api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); }).catch(loadFailed("locations")); }, []);
  const loadContents = (id: string) => { setContents(null); setInFailed(false); api.get<any>(`/bins/${id}/contents`).then((r) => setContents(r.items || [])).catch(() => setInFailed(true)); };
  useEffect(() => { if (scanned) { setQ(""); setOpen(scanned); loadContents(scanned); } }, [scanned]);
  function toggleOpen(id: string) { if (open === id) { setOpen(null); return; } setOpen(id); loadContents(id); }

  const newBin = (): Bin => ({ id: "", name: "", location_id: edit?.location_id || locations[0]?.id || "", zone: "", shelf: "" });
  const openEdit = (b: Bin) => { setErr(null); setEdit(b); };
  /* A bin with no id yet is a new one. "another" keeps the dialog open for the next shelf. */
  async function save(another = false) {
    if (!edit) return;
    const isNew = !edit.id;
    if (isNew && !edit.location_id) { setErr("Pick a location for the bin."); return; }
    setBusy(true); setErr(null);
    const body = { location_id: edit.location_id, name: edit.name.trim() || null, zone: edit.zone || null, shelf: edit.shelf || null };
    try {
      if (isNew) await api.post("/bins", { ...body, is_default: edit.is_default || null });
      else await api.put(`/bins/${edit.id}`, { ...body, bin_number: edit.bin_number || null });
      setEdit(another ? { ...newBin(), zone: edit.zone } : null); load();
    } catch (e: any) { setErr(e.message || "Couldn't save the bin. Try again."); } finally { setBusy(false); }
  }
  async function openScanned(code: string) {
    setErr(null);
    try {
      const r = await api.post<any>("/scan/resolve", { code });
      if (r?.type !== "bin") { setErr(`"${code}" isn't a bin label`); return; }
      setQ(""); setOpen(r.id); loadContents(r.id); document.getElementById(`bin-${r.id}`)?.scrollIntoView({ block: "center" });
    } catch (e: any) { setErr(e?.message || "Couldn't read that code"); }
  }
  async function makeDefault(b: Bin) {
    setErr(null);
    try { await api.put(`/bins/${b.id}`, { location_id: b.location_id, name: b.name, zone: b.zone, shelf: b.shelf, bin_number: b.bin_number, is_default: !b.is_default }); load(); }
    catch (e: any) { setErr(e.message || "Couldn't change the default bin. Try again."); }
  }
  async function del(b: Bin) {
    if (!(await confirmDialog(`Delete bin ${b.name}?`, { danger: true, confirmLabel: "Delete" }))) return;
    try { await api.del(`/bins/${b.id}`); load(); } catch (e: any) { setErr(e.message || "Couldn't delete it. Move its stock to another bin first."); }
  }
  const locName = (id: string) => locations.find((l) => l.id === id)?.name || "—";
  const shown = (bins || []).filter((b) => !q.trim() || `${b.name} ${b.barcode || ""} ${b.zone || ""} ${b.shelf || ""}`.toLowerCase().includes(q.trim().toLowerCase()));
  const allSel = shown.length > 0 && shown.every((b) => sel.has(b.id));
  const [page, setPage] = useState(1), SIZE = 50;
  const at = Math.min(page, Math.max(1, Math.ceil(shown.length / SIZE)));
  return (
    <>
      {err && !edit && <Said err={err} />}
      <Toolbar>
        {canManage && <ControlButton variant="main" className="min-w-[10.5rem] max-sm:h-11 max-sm:min-w-0" aria-label="New bin" onClick={() => openEdit(newBin())} icon={<M n="add" c="text-base" />}>Bin</ControlButton>}
        <div className="ml-auto flex items-center gap-2.5 max-sm:min-w-0 max-sm:flex-1">
          <div className="max-sm:min-w-0 max-sm:flex-1" onKeyDown={(e) => { if (e.key === "Enter" && q.trim() && shown.length === 0) openScanned(q.trim()); }}><SearchBox value={q} onChange={(v) => { setQ(v); setPage(1); }} label="Search bins" placeholder="Search name, code, zone…" /></div>
          <ScanButton title="Scan a bin label" onScan={openScanned} />
        </div>
      </Toolbar>

      <SelectionMenu menu={rowMenu} count={sel.size} onClear={() => setSel(new Set())} items={[{ label: "Print labels", icon: "print", onClick: () => setLabels(true) }]} />
      <TableSheet tight={false} footer={!failed && shown.length > 0 && <Pager sheet total={shown.length} page={at} pageSize={SIZE} onPage={setPage} noun="bins" />}>
        <table className={`${TABLE} fit-phone sm:min-w-[680px]`}>
          <thead><tr className={`${HEAD} ${sel.size ? pickingRowClass : ""}`}>
            <th className="w-12"><input type="checkbox" aria-label="Select all bins" checked={allSel} onChange={() => setSel(allSel ? new Set() : new Set(shown.map((b) => b.id)))} />
              {sel.size > 0 && <SelectionBarOverlay><SelectionBar count={sel.size} onClear={() => setSel(new Set())} label="Selected bins" hint="or right-click a ticked row">
                <button onClick={() => setLabels(true)} className={buttonClass("secondary", "sm")}><M n="print" c="text-sm" />Print labels</button>
              </SelectionBar></SelectionBarOverlay>}</th>
            <th>Bin</th><th className="max-sm:hidden">Label code</th><th className="max-sm:hidden">Location</th>
            <th className="max-sm:hidden">Zone and shelf</th><th className="text-right">In stock</th><th className="w-14"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody className={BODY}>
            {failed ? <RowsFailed cols={7} what="bins" onRetry={load} /> : bins == null && <SkeletonRows cols={7} />}
            {!failed && bins && shown.length === 0 && <tr><td colSpan={7} className="p-0"><EmptyState icon={<M n="warehouse" c="text-lg" />} title={q.trim() ? `No bins match "${q.trim()}"` : "No bins yet"} body={q.trim() ? undefined : "A bin gives a shelf its own label, so stock is easy to find and count."} /></td></tr>}
            {!failed && shown.slice((at - 1) * SIZE, at * SIZE).map((b) => (
              <Fragment key={b.id}>
                <tr id={`bin-${b.id}`} onContextMenu={(e) => { if (sel.has(b.id)) rowMenu.openAt(e); }} className={sel.has(b.id) ? "bg-primary/5" : open === b.id ? "bg-slate-50" : "hover:bg-slate-50"}>
                  <td><input type="checkbox" aria-label={`Select bin ${b.name}`} checked={sel.has(b.id)} onChange={() => { const n = new Set(sel); n.has(b.id) ? n.delete(b.id) : n.add(b.id); setSel(n); }} /></td>
                  <td className="font-medium text-ink-primary">
                    <button onClick={() => toggleOpen(b.id)} className="inline-flex items-center gap-1 hover:text-primary"><M n={open === b.id ? "expand_less" : "expand_more"} c="text-sm text-ink-tertiary" />{b.name}</button>
                    {b.is_default && <Badge tone="success" size="sm" className="ml-2">Default</Badge>}
                  </td>
                  <td className="tabular-nums max-sm:hidden">{b.barcode ? <>{b.barcode}<span className="ml-1.5 text-ink-tertiary">{barcodeTypeLabel(b.barcode_type)}</span></> : "—"}</td>
                  <td className="max-sm:hidden">{locName(b.location_id)}</td>
                  <td className="max-sm:hidden">{[b.zone, b.shelf, b.bin_number].filter(Boolean).join(" / ") || "—"}</td>
                  <td className="text-right tabular-nums font-medium text-ink-primary">{b.qty_on_hand ?? 0}</td>
                  <td className="text-right">
                    {canManage && <MoreMenu className="inline-block" label={`Actions for bin ${b.name}`} items={[
                      { label: "Edit", icon: "edit", onClick: () => openEdit({ ...b }) },
                      { label: b.is_default ? "Remove as default" : "Make default", icon: "check_circle", onClick: () => makeDefault(b) },
                      { label: "Delete", icon: "delete", onClick: () => del(b), danger: true },
                    ]} />}
                  </td>
                </tr>
                {open === b.id && (
                  <tr><td colSpan={7} className="!h-auto bg-slate-50">
                    {inFailed ? <p role="alert" className="py-2 text-rose-700">Couldn't load what is in it. <button type="button" onClick={() => loadContents(b.id)} className={TEXT_BTN}>Try again</button></p>
                      : contents == null ? <p className="text-ink-tertiary py-2">Loading…</p>
                      : contents.length === 0 ? <p className="text-ink-tertiary py-2">This bin is empty.</p>
                      : <ul className="divide-y divide-[rgb(var(--c-hairline))]">
                          {contents.map((c) => (
                            <li key={c.part_id} className="flex items-center gap-3 py-1.5">
                              <span className="min-w-0 flex-1 font-medium text-ink-primary">{c.name}{c.sku && <span className="ml-2 text-xs font-normal text-ink-tertiary">{c.sku}</span>}</span>
                              <span className="tabular-nums">{c.qty}{c.reserved ? <span className="text-ink-tertiary"> ({c.reserved} held)</span> : null}</span>
                              {canManage && <button type="button" onClick={() => setMove({ bin: b, item: c })} disabled={c.qty <= 0} className={`${TEXT_BTN} disabled:opacity-40`}>Move…</button>}
                            </li>))}
                        </ul>}
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </TableSheet>

      {edit && (
        <Dialog title={edit.id ? "Edit bin" : "Bin"} onClose={() => setEdit(null)} size="sm"
          footer={<>
            <button onClick={() => save()} disabled={busy || (!!edit.id && !edit.name.trim())} className={controlClass("main")}>{busy ? "Saving…" : "Save"}</button>
            {!edit.id && <button onClick={() => save(true)} disabled={busy} className={controlClass("plain")}>Save and add another</button>}
            <button onClick={() => setEdit(null)} className={controlClass("plain")}>Cancel</button>
          </>}>
            <div className="form-sheet space-y-4"><Said err={err} />
            {!edit.id && <div><label className={LABEL}>Location</label><TeklySelect value={edit.location_id} onChange={(e) => setEdit({ ...edit, location_id: e.target.value })} aria-label="Location" className={INPUT}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>}
            <div><label className={LABEL}>Name</label><input autoFocus value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} aria-label="Bin name" className={INPUT} />
              <p className="mt-1 text-xs text-ink-tertiary">{edit.id ? "Renaming keeps the label code, so labels already on the shelf still scan." : "Leave it empty to use the label code as the name."}</p></div>
            <div className={`grid gap-3 ${edit.id ? "grid-cols-3" : "grid-cols-2"}`}>
              <div><label className={LABEL}>Zone</label><input value={edit.zone || ""} onChange={(e) => setEdit({ ...edit, zone: e.target.value })} aria-label="Zone" className={INPUT} /></div>
              <div><label className={LABEL}>Shelf</label><input value={edit.shelf || ""} onChange={(e) => setEdit({ ...edit, shelf: e.target.value })} aria-label="Shelf" className={INPUT} /></div>
              {edit.id && <div><label className={LABEL}>Number</label><input value={edit.bin_number || ""} onChange={(e) => setEdit({ ...edit, bin_number: e.target.value })} aria-label="Bin number" className={INPUT} /></div>}
            </div>
            {!edit.id && <label className="flex items-center gap-2 text-sm text-ink-primary"><input type="checkbox" checked={!!edit.is_default} onChange={(e) => setEdit({ ...edit, is_default: e.target.checked })} />Default bin for stock received without one</label>}
            </div>
        </Dialog>
      )}
      {labels && <LabelPrintDialog title="Print bin labels" count={sel.size} noun={["bin", "bins"]} prefer="Bin label" typeChoice="own"
        render={(tid, copies, kind) => api.post<any>("/documents/render-bin-labels", { template_id: tid, bin_ids: [...sel], copies, barcode_type: kind || null })}
        onClose={() => setLabels(false)} />}
      {move && <MoveStockDialog partId={move.item.part_id} partName={move.item.name} locationId={move.bin.location_id} fromBinId={move.bin.id}
        fromLabel={move.bin.name} max={move.item.qty} onClose={() => setMove(null)} onMoved={() => { setMove(null); loadContents(move.bin.id); load(); }} />}
    </>
  );
}
