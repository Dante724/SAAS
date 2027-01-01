// Catalog's three lists: services, products and job kits. One row of controls (buttons left, what
// narrows the list right), then a white sheet. What a role can't do isn't shown (owner rule).
import { useEffect, useState, type ReactNode } from "react";
import { M } from "../../components/Shell";
import TeklySelect from "../../components/TeklySelect";
import ControlButton from "../../components/ControlButton";
import SkeletonRows from "../../components/SkeletonRows";
import { TableEmpty } from "../../components/EmptyState";
import { Badge } from "../../components/Card";
import Pager from "../../components/Pager";
import CategoryManager from "../../components/CategoryManager";
import ImportDrawer from "../../components/ImportDrawer";
import { RowMenu } from "../../components/RowMenu";
import { BODY, HEAD, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { useMe } from "../../context/Me";
import { useCategories, type FlatCategory } from "../../hooks/useCategories";
import { api } from "../../api/client";
import { clickableRow } from "../../lib/clickable";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { fetchAll } from "../../lib/fetchAll";
import { showDone, showNotice } from "../../lib/notice";
import { Bundle, Product, Service, money } from "../inventory/types";

const PAGE = 50;
const DASH = <span className="text-ink-tertiary">—</span>;
/** The line under a name: on a phone it says what the hidden columns would. */
const UNDER = "mt-0.5 block text-xs font-normal text-ink-tertiary";

function useList<T>(get: () => Promise<T[]>, refresh?: number) {
  const [items, setItems] = useState<T[] | null>(null);
  const [err, setErr] = useState(false);
  const load = () => { setErr(false); get().then(setItems).catch(() => setErr(true)); };
  useEffect(load, [refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  return { items, err, load };
}

function usePage<T>(rows: T[], key: string) {
  const [at, setAt] = useState({ key, page: 1 });
  const page = at.key === key ? Math.min(at.page, Math.max(1, Math.ceil(rows.length / PAGE))) : 1;
  return { shown: rows.slice((page - 1) * PAGE, page * PAGE), page, setPage: (n: number) => setAt({ key, page: n }) };
}

function CategoryFilter({ cats, value, onChange }: { cats: FlatCategory[]; value: string; onChange: (v: string) => void }) {
  if (!cats.length) return null;
  return (
    <TeklySelect aria-label="Category" value={value} onChange={(e) => onChange(e.target.value)} className="glass-input w-48 max-sm:w-full">
      <option value="">All categories</option>
      {cats.map((c) => <option key={c.id} value={c.id}>{`${"  ".repeat(c.depth)}${c.name}`}</option>)}
    </TeklySelect>
  );
}

// One width for every tab's add button, so the buttons beside it never shift.
const Plus = ({ name, word, onClick }: { name: string; word: string; onClick: () => void }) => (
  <ControlButton variant="main" className="min-w-[7rem]" aria-label={name} onClick={onClick} icon={<M n="add" c="text-base" />}>{word}</ControlButton>
);

const th = (word: ReactNode, cls = "") => <th className={cls}>{word}</th>;
const ACTIONS = <th className="w-12"><span className="sr-only">Actions</span></th>;

/** Ask, delete, and say so; a refusal (still used in a job kit) is shown in full. */
async function remove(path: string, name: string, done: () => void) {
  if (!(await confirmDialog(`Delete "${name}"? Work orders and invoices that already have it keep it.`, { title: "Delete this?", danger: true, confirmLabel: "Delete" }))) return;
  try { await api.del(path); showDone("Deleted"); done(); }
  catch (e: any) { await alertDialog(e?.message || "Couldn't delete it. Try again.", "Not deleted"); }
}

/* ── Services ─────────────────────────────────────────────────── */
export function Services({ onOpen, refresh }: { onOpen: (s?: Service) => void; refresh?: number }) {
  const { can } = useMe();
  const canEdit = can("can_edit_labors"), canDelete = can("can_delete_labors");
  const canCats = canEdit || can("can_manage_inventory");
  const seePrice = can("can_view_item_prices") || can("can_create_sales");
  const { items, err, load } = useList(() => fetchAll<Service>("/catalog/services"), refresh);
  const cats = useCategories("service", refresh);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [managing, setManaging] = useState(false);
  const [importing, setImporting] = useState(false);
  const inCat = cat ? cats.covers(cat) : null;
  const rows = (items ?? []).filter((s) => (!q.trim() || (s.name || "").toLowerCase().includes(q.trim().toLowerCase())) && (!inCat || inCat.has(s.category_id || "")));
  const { shown, page, setPage } = usePage(rows, `${q}|${cat}`);
  const catOf = (s: Service) => s.category_name || s.category;
  const cols = 4 + (seePrice ? 1 : 0);
  const add = <Plus name="New service" word="Service" onClick={() => onOpen()} />;
  return (
    <div className="space-y-4">
      {managing && <CategoryManager entity="service" onClose={() => setManaging(false)} onChanged={() => { load(); cats.reload(); }} />}
      {importing && <ImportDrawer kind="services" onClose={() => setImporting(false)} onDone={() => { load(); cats.reload(); }} />}
      <Toolbar right={<>
        <CategoryFilter cats={cats.cats} value={cat} onChange={setCat} />
        <SearchBox value={q} onChange={setQ} label="Search services" placeholder="Search services…" />
      </>}>
        {canEdit && add}
        {canEdit && <ControlButton onClick={() => setImporting(true)} icon={<M n="upload" c="text-base" />}>Import</ControlButton>}
        {canCats && <ControlButton onClick={() => setManaging(true)} icon={<M n="inventory" c="text-base" />}>Categories</ControlButton>}
      </Toolbar>
      <TableSheet footer={!err && rows.length > 0 && <Pager total={rows.length} page={page} pageSize={PAGE} onPage={setPage} noun="services" sheet />}>
        <table className={`${TABLE} fit-phone sm:min-w-[620px]`}>
          <thead><tr className={HEAD}>
            {th("Service")}{th("Category", "max-sm:hidden")}{th("Duration", "text-right max-sm:hidden")}{seePrice && th("Price", "text-right")}{ACTIONS}
          </tr></thead>
          <tbody className={BODY}>
            {err ? <RowsFailed cols={cols} what="services" onRetry={load} /> : !items && <SkeletonRows cols={cols} />}
            {!err && items && !rows.length && (items.length
              ? <TableEmpty cols={cols} icon={<M n="search_off" c="text-lg" />} title="No services match" body="Try another name, or clear the category." />
              : <TableEmpty cols={cols} icon={<M n="handyman" c="text-lg" />} title="No services yet"
                  body={canEdit ? "Services are the work you charge for. Add one to put it on jobs, sales and online booking." : "Services are the work the shop charges for. They show here once they're added."}
                  action={canEdit && add} />)}
            {!err && shown.map((s) => (
              <tr key={s.id} className="cursor-pointer hover:bg-slate-50" {...clickableRow(() => onOpen(s))}>
                <td>
                  <span className="font-medium text-ink-primary">{s.name}</span>
                  {s.bookable === false && <span title="Customers can't pick this service when they book online" className={UNDER}>Not bookable online</span>}
                  <span className={`${UNDER} sm:hidden`}>{[catOf(s), s.duration_min ? `${s.duration_min} min` : ""].filter(Boolean).join(" · ")}</span>
                </td>
                <td className="max-sm:hidden">{catOf(s) || DASH}</td>
                <td className="text-right tabular-nums max-sm:hidden">{s.duration_min ? `${s.duration_min} min` : DASH}</td>
                {seePrice && <td className="text-right font-medium tabular-nums text-ink-primary">{s.price == null ? DASH : money(s.price)}</td>}
                <td className="text-right">{(canEdit || canDelete) && <RowMenu label={`More actions for ${s.name}`} items={[
                  ...(canEdit ? [
                    { label: "Edit", icon: "edit", onClick: () => onOpen(s) },
                    ...(seePrice ? [{ label: "Duplicate", icon: "content_copy", onClick: () => onOpen({ ...s, id: undefined as unknown as string, name: `${s.name || ""} (copy)`, barcode: null }) }] : []),
                  ] : []),
                  ...(canDelete ? [{ label: "Delete", icon: "delete", danger: true, onClick: () => remove(`/catalog/services/${s.id}`, s.name || "this service", load) }] : []),
                ]} />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableSheet>
    </div>
  );
}

/* ── Products ─────────────────────────────────────────────────── */
/** A copy starts with its own stock and its own numbers: nothing that belongs to the first one alone. */
function copyOf(p: Product): Product {
  const { id: _id, sku: _s, code: _c, barcode: _b, extra_barcodes: _x, mpn: _m, avg_cost: _a, unit_cost: _u, stock_value: _v,
    qty_available: _q, qty_reserved: _r, low_stock: _l, bins: _bins, parent_id: _p, variant_attrs: _va, variant_count: _vc, ...rest } = p;
  return { ...rest, name: `${p.name || ""} (copy)` } as Product;
}

export function Products({ onOpen, refresh }: { onOpen: (p?: Product) => void; refresh?: number }) {
  const { can } = useMe();
  // Each button asks for the right its save needs: a product's own two, and "Manage inventory" for the categories.
  const canAdd = can("can_create_products"), canEdit = can("can_edit_products"), canCats = can("can_manage_inventory");
  const seeCost = can("can_view_purchase_price"), seePrice = can("can_view_item_prices") || can("can_create_sales");
  const { items, err, load } = useList(() => api.get<{ items: Product[] }>("/catalog/products").then((r) => r.items || []), refresh);
  const cats = useCategories("product", refresh);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [managing, setManaging] = useState(false);
  const [importing, setImporting] = useState(false);
  const inCat = cat ? cats.covers(cat) : null;
  const ql = q.trim().toLowerCase();
  const rows = (items ?? []).filter((p) =>
    (!ql || [p.name, p.sku, p.code, p.mpn, p.barcode, ...(p.extra_barcodes || [])].some((v) => (v || "").toLowerCase().includes(ql))) &&
    (!inCat || inCat.has(p.category_id || "")));
  const { shown, page, setPage } = usePage(rows, `${q}|${cat}`);
  const cols = 6 + (seeCost ? 1 : 0) + (seePrice ? 1 : 0);
  const add = <Plus name="New product" word="Product" onClick={() => onOpen()} />;
  // The list holds a small picture and no weight or warranty, so a copy is made from the whole product.
  const duplicate = (p: Product) => api.get<{ product: Product }>(`/catalog/products/${p.id}`)
    .then((r) => onOpen(copyOf(r.product))).catch(() => showNotice(`Couldn't open ${p.name || "the product"} to copy it. Try again.`));
  return (
    <div className="space-y-4">
      {managing && <CategoryManager entity="product" onClose={() => setManaging(false)} onChanged={cats.reload} />}
      {importing && <ImportDrawer kind="products" onClose={() => setImporting(false)} onDone={() => { load(); cats.reload(); }} />}
      <Toolbar right={<>
        <CategoryFilter cats={cats.cats} value={cat} onChange={setCat} />
        <SearchBox value={q} onChange={setQ} label="Search products" placeholder="Search products, SKU, MPN…" />
      </>}>
        {canAdd && add}
        {(canAdd || canEdit || canCats) && <ControlButton onClick={() => setImporting(true)} icon={<M n="upload" c="text-base" />}>Import</ControlButton>}
        {canCats && <ControlButton onClick={() => setManaging(true)} icon={<M n="inventory" c="text-base" />}>Categories</ControlButton>}
      </Toolbar>
      <TableSheet footer={!err && rows.length > 0 && <Pager total={rows.length} page={page} pageSize={PAGE} onPage={setPage} noun="products" sheet />}>
        <table className={`${TABLE} fit-phone sm:min-w-[640px] xl:min-w-[820px]`}>
          <thead><tr className={HEAD}>
            {th("Product")}{th("Category", "max-sm:hidden")}{th("SKU", "max-sm:hidden")}{th("MPN", "max-xl:hidden")}{seeCost && th("Cost", "text-right max-sm:hidden")}{seePrice && th("Sell price", "text-right")}{th("In stock", "text-right max-sm:hidden")}{ACTIONS}
          </tr></thead>
          <tbody className={BODY}>
            {err ? <RowsFailed cols={cols} what="products" onRetry={load} /> : !items && <SkeletonRows cols={cols} />}
            {!err && items && !rows.length && (items.length
              ? <TableEmpty cols={cols} icon={<M n="search_off" c="text-lg" />} title="No products match" body="Search by name, SKU, MPN or barcode, or clear the category." />
              : <TableEmpty cols={cols} icon={<M n="inventory_2" c="text-lg" />} title="No products yet"
                  body={canAdd ? "Products are the parts and items you sell. Add one to use it on jobs and at the till." : "Products are the parts and items the shop sells. They show here once they're added."}
                  action={canAdd && add} />)}
            {!err && shown.map((p) => {
              const out = (p.qty_available ?? 0) <= 0, untracked = p.track_inventory === false;
              const stock = untracked ? "Not tracked" : String(p.qty_available ?? 0);
              return (
                <tr key={p.id} className="cursor-pointer hover:bg-slate-50" {...clickableRow(() => onOpen(p))}>
                  <td>
                    <span className="font-medium text-ink-primary">{p.name}</span>
                    <span className={`${UNDER} sm:hidden`}>{[p.sku || p.code, untracked ? "stock not tracked" : `${stock} in stock`].filter(Boolean).join(" · ")}</span>
                  </td>
                  <td className="max-sm:hidden">{cats.name(p.category_id) || DASH}</td>
                  <td className="tabular-nums max-sm:hidden">{p.sku || p.code || DASH}</td>
                  <td className="tabular-nums max-xl:hidden">{p.mpn || DASH}</td>
                  {seeCost && <td className="text-right tabular-nums max-sm:hidden">{p.cost_price == null ? DASH : money(p.cost_price)}</td>}
                  {seePrice && <td className="text-right font-medium tabular-nums text-ink-primary">{p.sell_price == null ? DASH : money(p.sell_price)}</td>}
                  <td className={`text-right tabular-nums max-sm:hidden ${untracked || out ? "text-ink-tertiary" : p.low_stock ? "font-medium text-amber-700" : "text-ink-primary"}`}>{stock}</td>
                  <td className="text-right">{(canEdit || (canAdd && seePrice)) && <RowMenu label={`More actions for ${p.name}`} items={[
                    ...(canEdit ? [{ label: "Edit", icon: "edit", onClick: () => onOpen(p) }] : []),
                    ...(canAdd && seePrice ? [{ label: "Duplicate", icon: "content_copy", onClick: () => duplicate(p) }] : []),
                  ]} />}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableSheet>
    </div>
  );
}

/* ── Job kits ─────────────────────────────────────────────────── */
export function Bundles({ onOpen, refresh }: { onOpen: (b?: Bundle) => void; refresh?: number }) {
  const { can } = useMe();
  // Kits save with "Manage job kits" and "Manage company settings"; their categories with "Manage inventory".
  const canEdit = can("can_manage_bundles") && can("can_manage_settings"), canCats = can("can_manage_inventory");
  const seePrice = can("can_view_item_prices");
  const { items, err, load } = useList(() => api.get<{ items: Bundle[] }>("/bundles").then((r) => r.items || []), refresh);
  const cats = useCategories("bundle", refresh);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [managing, setManaging] = useState(false);
  const inCat = cat ? cats.covers(cat) : null;
  const ql = q.trim().toLowerCase();
  const rows = (items ?? []).filter((b) => (!ql || (b.name || "").toLowerCase().includes(ql) || (b.components || []).some((c) => (c.name || "").toLowerCase().includes(ql)))
    && (!inCat || inCat.has(b.category_id || "")));
  const { shown, page, setPage } = usePage(rows, `${q}|${cat}`);
  const cols = 3 + (seePrice ? 3 : 0);
  return (
    <div className="space-y-4">
      {managing && <CategoryManager entity="bundle" onClose={() => setManaging(false)} onChanged={() => { load(); cats.reload(); }} />}
      {/* The same buttons in the same places as the other lists: Import is greyed (kits can't be imported) so Categories doesn't move. */}
      <Toolbar right={<>
        <CategoryFilter cats={cats.cats} value={cat} onChange={setCat} />
        <SearchBox value={q} onChange={setQ} label="Search job kits" placeholder="Search kits and what's in them…" />
      </>}>
        {canEdit && <Plus name="New job kit" word="Job kit" onClick={() => onOpen()} />}
        {canEdit && <ControlButton disabled title="Job kits can't be imported" icon={<M n="upload" c="text-base" />}>Import</ControlButton>}
        {canCats && <ControlButton onClick={() => setManaging(true)} icon={<M n="inventory" c="text-base" />}>Categories</ControlButton>}
      </Toolbar>
      <TableSheet tight={false} footer={!err && rows.length > 0 && <Pager total={rows.length} page={page} pageSize={PAGE} onPage={setPage} noun="job kits" sheet />}>
        <table className={`${TABLE} fit-phone sm:min-w-[680px]`}>
          <thead><tr className={HEAD}>
            {th("Job kit")}{th("Category", "max-sm:hidden")}{seePrice && <>{th("Bought separately", "text-right max-sm:hidden")}{th("Kit price", "text-right")}{th("Customer saves", "text-right max-sm:hidden")}</>}{ACTIONS}
          </tr></thead>
          <tbody className={BODY}>
            {err ? <RowsFailed cols={cols} what="job kits" onRetry={load} /> : !items && <SkeletonRows cols={cols} />}
            {!err && items && !rows.length && (items.length
              ? <TableEmpty cols={cols} icon={<M n="search_off" c="text-lg" />} title="No job kits match" body="Try another name or item, or clear the category." />
              : <TableEmpty cols={cols} icon={<M n="inventory_2" c="text-lg" />} title="No job kits yet" body={"A job kit sells a set of parts and services together at one price, like \"Screen replacement\"."}
                  action={canEdit && <ControlButton variant="main" onClick={() => onOpen()} icon={<M n="add" c="text-base" />}>Create your first job kit</ControlButton>} />)}
            {!err && shown.map((b) => {
              const parts = b.components || [], fixed = b.price_mode === "fixed";
              const saves = fixed ? Math.round(((b.sum_price ?? 0) - (b.price ?? 0)) * 100) / 100 : 0;
              const price = b.effective_price ?? (fixed ? b.price : b.sum_price);
              return (
                <tr key={b.id} className="cursor-pointer hover:bg-slate-50" {...clickableRow(() => onOpen(b))}>
                  <td>
                    <span className="flex items-center gap-2 font-medium text-ink-primary">{b.name}{b.broken && <Badge tone="warning" size="sm">Needs fixing</Badge>}</span>
                    <span className={`${UNDER} max-w-[46ch] truncate max-sm:max-w-[44vw]`}>{b.broken ? "An item in it no longer exists" : parts.map((c) => `${(c.qty ?? 1) > 1 ? `${c.qty} × ` : ""}${c.name || ""}`).join(", ") || "Nothing in it yet"}</span>
                  </td>
                  <td className="max-sm:hidden">{b.category_name || cats.name(b.category_id) || DASH}</td>
                  {seePrice && <>
                    <td className="text-right tabular-nums max-sm:hidden">{b.sum_price == null ? DASH : money(b.sum_price)}</td>
                    <td className="text-right font-medium tabular-nums text-ink-primary">{price == null ? DASH : money(price)}</td>
                    <td className="text-right tabular-nums max-sm:hidden">{saves > 0 ? <span className="text-emerald-700">{money(saves)}</span> : DASH}</td>
                  </>}
                  <td className="text-right">{canEdit && <RowMenu label={`More actions for ${b.name}`} items={[
                    { label: "Edit", icon: "edit", onClick: () => onOpen(b) },
                    { label: "Delete", icon: "delete", danger: true, onClick: () => remove(`/bundles/${b.id}`, b.name || "this job kit", load) },
                  ]} />}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableSheet>
    </div>
  );
}
