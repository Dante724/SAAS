import { Fragment, useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { loadFailed } from "../../lib/notice";
import { M } from "../../components/Shell";
import SelectionBar, { SelectionBarOverlay, pickingRowClass } from "../../components/SelectionBar";
import SkeletonRows from "../../components/SkeletonRows";
import ScanButton from "../../components/ScanButton";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { useMe } from "../../context/Me";
import { MoreMenu, inputCls } from "../invoices/billing";
import LabelPrintDialog from "../../components/LabelPrintDialog";
import MoveStockDialog from "../../components/MoveStockDialog";
import { api } from "../../api/client";
import { barcodeTypeLabel } from "../../lib/barcodes";
import { confirmDialog } from "../../lib/dialog";
import { buttonClass } from "../../components/Button";
import Dialog from "../../components/Dialog";
import { Badge } from "../../components/Card";
import { TableCount, theadRowClass } from "../../components/Table";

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

  const load = () => api.get<any>("/bins").then((r) => setBins(r.items || [])).catch(() => setBins([]));
  useEffect(() => { load(); api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocations(it); }).catch(loadFailed("locations")); }, []);
  const loadContents = (id: string) => { setContents(null); api.get<any>(`/bins/${id}/contents`).then((r) => setContents(r.items || [])).catch(() => setContents([])); };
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
    } catch (e: any) { setErr(e.message || "Could not save the bin"); } finally { setBusy(false); }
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
    catch (e: any) { setErr(e.message || "Could not change the default bin"); }
  }
  async function del(b: Bin) {
    if (!(await confirmDialog(`Delete bin ${b.name}?`, { danger: true, confirmLabel: "Delete" }))) return;
    try { await api.del(`/bins/${b.id}`); load(); } catch (e: any) { setErr(e.message || "In use — move its stock first"); }
  }
  const locName = (id: string) => locations.find((l) => l.id === id)?.name || "—";
  const shown = (bins || []).filter((b) => !q.trim() || `${b.name} ${b.barcode || ""} ${b.zone || ""} ${b.shelf || ""}`.toLowerCase().includes(q.trim().toLowerCase()));
  const allSel = shown.length > 0 && shown.every((b) => sel.has(b.id));
  const fld = "bg-white border border-slate-200 rounded-lg text-sm px-3 py-2";
  return (
    <div className="space-y-4">
      {err && !edit && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}

      <div className="flex items-center gap-3 flex-wrap">
        {canManage && <button aria-label="New bin" onClick={() => openEdit(newBin())} className={buttonClass("primary", "md")}><M n="add" c="text-sm" />Bin</button>}
        <div className="flex items-center gap-2 w-full sm:w-auto sm:ml-auto">
          <div className="relative flex-1 sm:flex-none sm:w-72"><M n="search" c="absolute left-3 top-1/2 -translate-y-1/2 text-ink-tertiary text-sm pointer-events-none" />
            <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && q.trim() && shown.length === 0) openScanned(q.trim()); }}
              placeholder="Search name, code, zone…" aria-label="Search bins" className={`${inputCls} h-9 py-0 pl-9 text-ink-primary`} /></div>
          <ScanButton title="Scan a bin label" onScan={openScanned} />
        </div>
      </div>

      <SelectionMenu menu={rowMenu} count={sel.size} onClear={() => setSel(new Set())} items={[{ label: "Print labels", icon: "print", onClick: () => setLabels(true) }]} />
      <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
        <div className="overflow-x-auto">
        <table className="w-full min-w-[680px] text-left text-xs">
          <thead><tr className={`${theadRowClass} ${sel.size ? pickingRowClass : ""}`}>
            <th className="py-3 pl-4 w-12"><input type="checkbox" aria-label="Select all bins" checked={allSel} onChange={() => setSel(allSel ? new Set() : new Set(shown.map((b) => b.id)))} />
              {sel.size > 0 && <SelectionBarOverlay><SelectionBar count={sel.size} onClear={() => setSel(new Set())} label="Selected bins" hint="or right-click a ticked row">
                <button onClick={() => setLabels(true)} className={buttonClass("secondary", "sm")}><M n="print" c="text-sm" />Print labels</button>
              </SelectionBar></SelectionBarOverlay>}</th>
            <th className="py-3 px-4">Bin</th><th className="py-3 px-4">Label code</th><th className="py-3 px-4">Location</th>
            <th className="py-3 px-4">Zone / shelf</th><th className="text-right py-3 px-4">In stock</th><th className="py-3 px-4 w-14"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody className="divide-y divide-slate-100">
            {bins == null && <SkeletonRows cols={7} />}
            {bins && shown.length === 0 && <tr><td colSpan={7} className="py-10 px-4 text-center text-ink-tertiary">{q.trim() ? "No bins found." : "No bins yet. A bin gives a shelf its own label, so stock is easy to find and count."}</td></tr>}
            {shown.map((b) => (
              <Fragment key={b.id}>
                <tr id={`bin-${b.id}`} onContextMenu={(e) => { if (sel.has(b.id)) rowMenu.openAt(e); }} className={sel.has(b.id) ? "bg-primary/5" : open === b.id ? "bg-slate-50" : "hover:bg-slate-50/60"}>
                  <td className="py-3 pl-4"><input type="checkbox" aria-label={`Select bin ${b.name}`} checked={sel.has(b.id)} onChange={() => { const n = new Set(sel); n.has(b.id) ? n.delete(b.id) : n.add(b.id); setSel(n); }} /></td>
                  <td className="py-3 px-4 font-semibold text-ink-primary">
                    <button onClick={() => toggleOpen(b.id)} className="inline-flex items-center gap-1 hover:text-primary"><M n={open === b.id ? "expand_less" : "expand_more"} c="text-sm text-ink-tertiary" />{b.name}</button>
                    {b.is_default && <Badge tone="success" size="sm" className="ml-2">Default</Badge>}
                  </td>
                  <td className="py-3 px-4 tabular-nums text-ink-secondary">{b.barcode ? <>{b.barcode}<span className="ml-1.5 text-ink-tertiary">{barcodeTypeLabel(b.barcode_type)}</span></> : "—"}</td>
                  <td className="py-3 px-4 text-ink-secondary">{locName(b.location_id)}</td>
                  <td className="py-3 px-4 text-ink-tertiary">{[b.zone, b.shelf, b.bin_number].filter(Boolean).join(" / ") || "—"}</td>
                  <td className="py-3 px-4 text-right tabular-nums font-semibold text-ink-primary">{b.qty_on_hand ?? 0}</td>
                  <td className="py-1.5 px-4 text-right whitespace-nowrap">
                    {canManage && <MoreMenu className="inline-block" label={`Actions for bin ${b.name}`} items={[
                      { label: "Edit", icon: "edit", onClick: () => openEdit({ ...b }) },
                      { label: b.is_default ? "Remove as default" : "Make default", icon: "check_circle", onClick: () => makeDefault(b) },
                      { label: "Delete", icon: "delete", onClick: () => del(b), danger: true },
                    ]} />}
                  </td>
                </tr>
                {open === b.id && (
                  <tr><td colSpan={7} className="px-6 pb-3 pt-1 bg-blue-50/30">
                    {contents == null ? <p className="text-ink-tertiary py-2">Loading…</p>
                      : contents.length === 0 ? <p className="text-ink-tertiary py-2">This bin is empty.</p>
                      : <table className="w-full text-xs"><tbody className="divide-y divide-slate-100">
                          {contents.map((c) => (
                            <tr key={c.part_id}>
                              <td className="py-1.5 font-semibold text-ink-primary">{c.name}{c.sku && <span className="ml-2 font-mono text-ink-tertiary">{c.sku}</span>}</td>
                              <td className="py-1.5 text-right tabular-nums w-20">{c.qty}{c.reserved ? <span className="text-ink-tertiary"> ({c.reserved} held)</span> : null}</td>
                              <td className="py-1.5 text-right w-24"><button onClick={() => setMove({ bin: b, item: c })} disabled={c.qty <= 0} className="text-primary font-semibold disabled:opacity-40">Move…</button></td>
                            </tr>))}
                        </tbody></table>}
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        </div>
        {bins && shown.length > 0 && <TableCount total={shown.length} noun="bins" />}
      </div>

      {edit && (
        <Dialog title={edit.id ? "Edit bin" : "New bin"} onClose={() => setEdit(null)} size="sm"
          footer={<>
            <button onClick={() => save()} disabled={busy || (!!edit.id && !edit.name.trim())} className={buttonClass("primary", "md")}>{busy ? "Saving…" : "Save"}</button>
            {!edit.id && <button onClick={() => save(true)} disabled={busy} className={buttonClass("secondary", "md")}>Save and add another</button>}
            <button onClick={() => setEdit(null)} className={buttonClass("secondary", "md")}>Cancel</button>
          </>}>
            {err && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
            {!edit.id && <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Location</label><TeklySelect value={edit.location_id} onChange={(e) => setEdit({ ...edit, location_id: e.target.value })} aria-label="Location" className={`${fld} w-full`}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>}
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Name</label><input autoFocus value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} aria-label="Bin name" className={`${fld} w-full`} />
              <p className="mt-1 text-xs text-ink-tertiary">{edit.id ? "Renaming keeps the label code, so labels already on the shelf still scan." : "Leave it empty to use the label code as the name."}</p></div>
            <div className={`grid gap-2 ${edit.id ? "grid-cols-3" : "grid-cols-2"}`}>
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Zone</label><input value={edit.zone || ""} onChange={(e) => setEdit({ ...edit, zone: e.target.value })} aria-label="Zone" className={`${fld} w-full`} /></div>
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Shelf</label><input value={edit.shelf || ""} onChange={(e) => setEdit({ ...edit, shelf: e.target.value })} aria-label="Shelf" className={`${fld} w-full`} /></div>
              {edit.id && <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Number</label><input value={edit.bin_number || ""} onChange={(e) => setEdit({ ...edit, bin_number: e.target.value })} aria-label="Bin number" className={`${fld} w-full`} /></div>}
            </div>
            {!edit.id && <label className="flex items-center gap-2 text-xs text-ink-secondary"><input type="checkbox" checked={!!edit.is_default} onChange={(e) => setEdit({ ...edit, is_default: e.target.checked })} />Default bin for stock received without one</label>}
        </Dialog>
      )}
      {labels && <LabelPrintDialog title="Print bin labels" count={sel.size} noun={["bin", "bins"]} prefer="Bin label" typeChoice="own"
        render={(tid, copies, kind) => api.post<any>("/documents/render-bin-labels", { template_id: tid, bin_ids: [...sel], copies, barcode_type: kind || null })}
        onClose={() => setLabels(false)} />}
      {move && <MoveStockDialog partId={move.item.part_id} partName={move.item.name} locationId={move.bin.location_id} fromBinId={move.bin.id}
        fromLabel={move.bin.name} max={move.item.qty} onClose={() => setMove(null)} onMoved={() => { setMove(null); loadContents(move.bin.id); load(); }} />}
    </div>
  );
}
