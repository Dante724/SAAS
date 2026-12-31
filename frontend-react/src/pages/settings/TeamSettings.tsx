import { useEffect, useMemo, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import Drawer from "../../components/Drawer";
import EmptyState, { ErrorState } from "../../components/EmptyState";
import Switch from "../../components/Switch";
import { api } from "../../api/client";
import { confirmDialog } from "../../lib/dialog";
import { Avatar } from "../orders/look";
import { clickable } from "../../lib/clickable";
import { useMe } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import { laborText } from "../../lib/labor";

/* Settings › Team & roles — people (with pending invites), roles (who has each one and what it
   can see), and commission rules. Same endpoints as before; the drawers for people and
   commission rules live in the hub, the role editor lives here. */

const LANDING_PAGES: [string, string][] = [
  ["", "Home (default)"], ["/my-work", "My work"], ["/orders", "Work orders"],
  ["/inquiries", "Inquiries"], ["/appointments", "Appointments"], ["/invoices", "Invoices"],
  ["/inventory", "Inventory"], ["/reports", "Reports"],
];
// Home-feed signal keys (must match backend reports.home_feed item keys).
const FEED_SIGNALS: [string, string][] = [
  ["overdue", "Overdue work orders"], ["messages", "Customer messages waiting"],
  ["ready", "Ready for pickup"], ["urgent", "Urgent orders"],
  ["unpaid", "Unpaid invoices"], ["lowstock", "Low / out of stock"],
  ["tasks", "Open tasks"], ["inquiries", "Inquiries awaiting reply"],
];
const PRESETS: [string, string, string][] = [
  ["Full access", "Everything, like the owner", "verified_user"],
  ["Manager", "Runs the shop, no billing setup", "badge"],
  ["Specialist", "Works on jobs; doesn't take payments or give discounts", "build"],
  ["Partner", "Outside partner, limited view", "group"],
];

// One avatar look app-wide: the tinted initials from the work order screens (re-exported for SettingsHub).
export { Avatar };

// Rights about customers' items: not listed (or counted) while the shop keeps none. What a role has saved stays.
const ITEM_RIGHTS = new Set(["can_view_asset_info", "can_see_asset_cost", "can_convert_product_to_asset", "can_convert_asset_to_product"]);
function listedRights<T extends { code: string }>(catalog: Record<string, T[]>, assets: boolean): Record<string, T[]> {
  return assets ? catalog : Object.fromEntries(Object.entries(catalog).map(([g, codes]) => [g, codes.filter((c) => !ITEM_RIGHTS.has(c.code))]));
}

type Tab = "people" | "roles" | "pay" | "signin";

export function TeamPage({ team, roles, invites, rules, catalog, payLabel, onEditPerson, onNewPerson, onInvite, onEditRole, onNewRole, onEditRule, onNewRule, onChanged, onFlash, showPay = true, follows, showPeople = true, signIn }: {
  team: any[] | null | undefined; roles: any[] | null; invites: any[] | null; rules: any[] | null | undefined; catalog: Record<string, any[]> | null;
  payLabel: (r: any) => { event: string; amount: string };
  onEditPerson: (e: any) => void; onNewPerson: () => void; onInvite: () => void;
  onEditRole: (r: any) => void; onNewRole: () => void; onEditRule: (r: any) => void; onNewRule: () => void;
  onChanged: () => void; onFlash: (m: string) => void; showPay?: boolean; follows?: RoleFollows;
  /** Off for a role that only runs company settings: it gets the sign-in tab alone. */
  showPeople?: boolean;
  /** The company settings on the sign-in tab. Left out for a role that can't change them, and the tab with it. */
  signIn?: React.ReactNode;
}) {
  const [tab, setTab] = useState<Tab>(showPeople ? "people" : "signin");
  const [q, setQ] = useState("");
  const [showBlocked, setShowBlocked] = useState(false);
  const people = team || [];
  const roleName = (id?: string) => roles?.find((r) => r.id === id)?.name;
  const assets = useAssets();
  const liveCodes = catalog ? Object.values(listedRights(catalog, assets)).flat().map((c: any) => c.code as string) : [];
  const totalPerms = liveCodes.length;
  const blocked = people.filter((p) => p.active === false).length;
  const ql = q.trim().toLowerCase();
  const shown = people.filter((p) => (showBlocked || p.active !== false)
    && (!ql || [p.name, p.email, p.phone, p.position, roleName(p.role_id)].some((v) => (v || "").toLowerCase().includes(ql))));

  async function cancelInvite(i: any) {
    if (!(await confirmDialog(`Cancel the invite for ${i.email}? The link stops working.`, { title: "Cancel invite", confirmLabel: "Cancel invite", danger: true }))) return;
    try { await api.del(`/staff/invites/${i.id}`); onFlash("Invite cancelled"); onChanged(); } catch (e: any) { onFlash(e?.message || "Couldn't cancel"); }
  }

  // Commissions are part of payroll, a Pro feature.
  const tabs: [Tab, string, number | undefined][] = [
    ...(showPeople ? [["people", "People", people.length], ["roles", "Roles", roles?.length]] as [Tab, string, number | undefined][] : []),
    ...(showPeople && showPay ? [["pay", "Commissions", rules?.length] as [Tab, string, number | undefined]] : []),
    ...(signIn ? [["signin", "Sign-in & clock", undefined] as [Tab, string, number | undefined]] : [])];
  const primary = tab === "people" ? { label: "Invite someone", icon: "person_add", on: onInvite }
    : tab === "roles" ? { label: "Role", icon: "add", on: onNewRole } : { label: "Commission rule", icon: "add", on: onNewRule };

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-ink-primary">Your team</h2>
        {showPeople && <p className="text-xs text-ink-tertiary">Who works here, what they can do, and how commission is paid.</p>}
      </div>

      {tabs.length > 1 && (
        <div className="inline-flex flex-wrap max-w-full rounded-xl bg-slate-100 p-1">
          {tabs.map(([id, label, n]) => (
            <button key={id} onClick={() => setTab(id)} aria-pressed={tab === id}
              className={`hit44 px-2.5 sm:px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors ${tab === id ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>
              {label}{n != null && <span className="hidden sm:inline ml-1.5 text-ink-tertiary font-normal">{n}</span>}
            </button>
          ))}
        </div>
      )}

      {/* Actions sit under the tabs, so the tab bar stays put on Sign-in (which has none). */}
      {tab !== "signin" && (
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={primary.on} className={buttonClass("primary", "md")}><M n={primary.icon} c="text-sm" />{primary.label}</button>
          {tab === "people" && <button onClick={onNewPerson} className={buttonClass("secondary", "md")}>Add without invite</button>}
        </div>
      )}

      {tab === "people" && (
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-2">
          <div className="flex items-center gap-2 px-2 pt-1 pb-2">
            <div className="relative flex-1">
              <M n="search" c="absolute left-3 top-2.5 text-base text-ink-tertiary pointer-events-none" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name, email, role…" aria-label="Search people"
                className="w-full bg-slate-50 border border-transparent focus:border-slate-200 focus:bg-white rounded-xl pl-9 pr-3 h-9 text-sm outline-none" />
            </div>
            {blocked > 0 && (
              <button onClick={() => setShowBlocked((v) => !v)} aria-pressed={showBlocked} className={`hit44 px-3 py-2 rounded-xl text-xs font-semibold ${showBlocked ? "bg-slate-100 text-ink-primary" : "text-ink-tertiary hover:text-ink-secondary"}`}>{showBlocked ? "Hide" : "Show"} blocked ({blocked})</button>
            )}
          </div>

          {(invites || []).length > 0 && !ql && (
            <div className="mb-1">
              {(invites || []).map((i) => (
                <div key={i.id} className="group flex items-center gap-3 px-3 py-2.5 rounded-xl hover:bg-slate-50">
                  <span className="w-9 h-9 rounded-full border-2 border-dashed border-slate-300 grid place-items-center text-ink-tertiary flex-shrink-0"><M n="mail" c="text-sm" /></span>
                  <span className="min-w-0">
                    <span className="block text-sm text-ink-primary truncate">{i.name || i.email}</span>
                    <span className="block text-xs text-ink-tertiary truncate">{i.name ? `${i.email} · ` : ""}{roleName(i.role_id) || "No role yet"}</span>
                  </span>
                  <span className={`ml-auto text-xs font-semibold px-2 py-0.5 rounded-full ${i.expired ? "bg-rose-50 text-rose-600" : "bg-amber-50 text-amber-700"}`}>{i.expired ? "Invite expired" : "Invited"}</span>
                  <button onClick={() => cancelInvite(i)} aria-label={`Cancel invite for ${i.email}`} className="w-7 h-7 rounded-lg grid place-items-center text-ink-tertiary hover:bg-rose-50 hover:text-rose-600 opacity-0 group-hover:opacity-100 focus:opacity-100"><M n="close" c="text-base" /></button>
                </div>
              ))}
              <div className="mx-3 my-1 border-t border-slate-100" />
            </div>
          )}

          {team == null && <div className="p-4 text-xs text-ink-tertiary">Loading your team…</div>}
          {team && shown.length === 0 && <div className="p-6 text-center text-xs text-ink-tertiary">{ql ? `No one matches "${q}".` : "No one here yet. Invite your first teammate."}</div>}
          {shown.map((p) => (
            <div key={p.id} {...clickable(() => onEditPerson(p))} className={`flex items-center gap-3 px-3 py-2.5 rounded-xl cursor-pointer hover:bg-slate-50 ${p.active === false ? "opacity-60" : ""}`}>
              <Avatar name={p.name} personId={p.id} />
              <span className="min-w-0">
                <span className="block text-sm font-medium text-ink-primary truncate">{p.name}</span>
                <span className="block text-xs text-ink-tertiary truncate">{[p.position, p.email].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="ml-auto flex items-center gap-2 flex-shrink-0">
                {roleName(p.role_id)
                  ? <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-slate-100 text-ink-secondary inline-block first-letter:uppercase">{roleName(p.role_id)}</span>
                  : <span className="text-xs px-2 py-0.5 rounded-full border border-dashed border-slate-300 text-ink-tertiary">No role</span>}
                {p.active === false && <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-rose-50 text-rose-600">Blocked</span>}
                <M n="chevron_right" c="text-base text-ink-tertiary" />
              </span>
            </div>
          ))}
        </div>
      )}

      {tab === "roles" && (
        <div className="grid sm:grid-cols-2 gap-3">
          {(roles || []).map((r) => {
            const members = people.filter((p) => p.role_id === r.id && p.active !== false);
            const allowedN = totalPerms ? liveCodes.filter((c) => roleAllows(r, c, follows)).length : null;
            const denied = totalPerms - (allowedN ?? 0);
            const limits = [r.order_scope === "own" && "Only work orders assigned to them", r.contact_scope === "own" && "Only their own customers",
              r.location_scope && r.location_scope !== "all" && "Some locations", (r.hidden_status_keys || []).length > 0 && "Some statuses hidden",
              Array.isArray(r.report_keys) && roleAllows(r, "can_view_reports", follows) && "Some reports", Array.isArray(r.price_type_ids) && "Some price levels"].filter(Boolean) as string[];
            return (
              <button key={r.id} onClick={() => onEditRole(r)} className="text-left bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 hover:border-slate-300 transition-colors">
                <div className="flex items-center gap-2">
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-ink-primary truncate">{r.name}</span>
                    <span className="block text-xs text-ink-tertiary">{allowedN == null ? "" : denied === 0 ? "Can do everything" : `Can do ${allowedN} of ${totalPerms} things`}</span>
                  </span>
                </div>
                {totalPerms > 0 && <div className="mt-3 h-1.5 rounded-full bg-slate-100 overflow-hidden"><div className="h-full rounded-full bg-primary" style={{ width: `${Math.round(((allowedN ?? 0) / totalPerms) * 100)}%` }} /></div>}
                <div className="flex flex-wrap gap-1 mt-3 min-h-[22px]">
                  {limits.length ? limits.map((l) => <span key={l} className="text-xs px-2 py-0.5 rounded-md bg-amber-50 text-amber-700">{l}</span>)
                    : <span className="text-xs text-ink-tertiary">Sees all records</span>}
                </div>
                <div className="flex items-center gap-2 mt-3 pt-3 border-t border-slate-100">
                  <span className="flex -space-x-1.5">{members.slice(0, 4).map((m) => <span key={m.id} className="ring-2 ring-white rounded-full"><Avatar name={m.name} personId={m.id} size={24} /></span>)}</span>
                  <span className="text-xs text-ink-tertiary">{members.length ? `${members.length} ${members.length === 1 ? "person" : "people"}` : "No one has this role"}</span>
                </div>
              </button>
            );
          })}
          <button onClick={onNewRole} className="rounded-2xl border border-dashed border-slate-300 p-4 text-xs font-semibold text-ink-secondary hover:bg-white hover:border-slate-400 grid place-items-center min-h-[150px]">
            <span className="flex flex-col items-center gap-1.5"><M n="add_circle" c="text-xl" />New role</span>
          </button>
        </div>
      )}

      {tab === "signin" && signIn && <>{signIn}<DeviceLimitCard onFlash={onFlash} /></>}

      {tab === "pay" && (
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-2">
          {(rules || []).length === 0 && (
            <EmptyState size="section" icon={<M n="percent" c="text-lg" />} title="No commission rules yet"
              body="Pay a percent or a flat amount when work is done or a part is sold."
              action={<button onClick={onNewRule} className={buttonClass("secondary", "md")}>Create a rule</button>} />
          )}
          {(rules || []).map((r) => {
            const who = people.find((p) => p.id === r.employee_id);
            const l = payLabel(r);
            return (
              <div key={r.id} {...clickable(() => onEditRule(r))} className="flex items-center gap-3 px-3 py-3 rounded-xl cursor-pointer hover:bg-slate-50">
                <span className="min-w-0">
                  <span className="block text-sm font-medium text-ink-primary truncate">{r.name}</span>
                  <span className="block text-xs text-ink-tertiary truncate">{l.event} · {who ? who.name : "Everyone it applies to"}</span>
                </span>
                <span className="ml-auto text-sm font-semibold text-ink-primary whitespace-nowrap">{l.amount}</span>
                <M n="chevron_right" c="text-base text-ink-tertiary" />
              </div>
            );
          })}
        </div>
      )}

      {tab === "pay" && <TaskCommissionCard onFlash={onFlash} />}
    </div>
  );
}

// How a task's commission is paid when several people share the task. Shop-wide, one choice.
// GET/PUT /api/payroll/settings: `task_commission_mode` (default split) and `task_commission_modes`,
// the values the server accepts. Labels below; a value the server adds later shows as it is.
export const TASK_COMMISSION_MODES: [string, string, string][] = [
  ["split", "Split the amount between them", "Two people on a task each get half."],
  ["each_full", "Pay each person the full amount", "Everyone on the task gets the whole amount."],
  ["first_only", "Pay only the main person", "The task's main person gets it all."],
];

export function TaskCommissionCard({ onFlash }: { onFlash: (m: string) => void }) {
  const { can } = useMe();
  const mayEdit = can("can_manage_payroll");
  const [mode, setMode] = useState<string | null>(null);
  const [allowed, setAllowed] = useState<string[] | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "missing" | "forbidden" | "error">("loading");
  const [saving, setSaving] = useState(false);
  function load() {
    setState("loading");
    api.get<{ task_commission_mode?: string; task_commission_modes?: string[] }>("/payroll/settings")
      .then((r) => { setMode(r?.task_commission_mode || "split"); setAllowed(Array.isArray(r?.task_commission_modes) && r.task_commission_modes.length ? r.task_commission_modes : null); setState("ready"); })
      .catch((e: any) => setState(e?.status === 404 ? "missing" : e?.status === 403 ? "forbidden" : "error"));
  }
  useEffect(() => { if (mayEdit) load(); }, [mayEdit]);
  async function save(next: string) {
    const prev = mode;
    setMode(next); setSaving(true);
    try { await api.put("/payroll/settings", { task_commission_mode: next }); onFlash("Saved. Tasks closed from now on are paid this way."); }
    catch (e: any) { setMode(prev); onFlash(e?.status === 403 ? "Only people who manage payroll can change this" : "Couldn't save. Try again."); }
    finally { setSaving(false); }
  }
  // Like Orderry: a role without payroll rights doesn't see this card at all.
  if (!mayEdit || state === "forbidden") return null;
  const off = state !== "ready" || saving;
  const reason = state === "missing" ? "This setting isn't available for your shop."
    : state === "error" ? "Couldn't load this setting."
    : undefined;
  const hint = TASK_COMMISSION_MODES.find(([v]) => v === (mode || "split"))?.[2];
  return (
    <section aria-labelledby="task-commission-h" className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 flex flex-col sm:flex-row sm:items-center gap-3">
      <div className="min-w-0 flex-1">
        <h3 id="task-commission-h" className="text-sm font-semibold text-ink-primary">When a task has several people</h3>
        <p className="text-xs text-ink-tertiary">How commission on a task is paid when more than one person is on it. {state === "ready" && hint} Changes apply to tasks closed from now on.</p>
        {/* The reason is on screen (not a hover tooltip), so it reads on a phone too. */}
        {reason && <p id="task-commission-why" className="mt-1 text-xs font-medium text-ink-secondary">{reason}</p>}
        {state === "error" && <button onClick={load} className={buttonClass("link", "sm", "mt-1")}>Try again</button>}
      </div>
      <span className="sm:w-64 flex-shrink-0">
        <TeklySelect value={mode || "split"} onChange={(e) => save(e.target.value)} disabled={off} aria-label="When a task has several people" aria-describedby={reason ? "task-commission-why" : undefined}
          className="glass-input h-9 w-full px-3 text-xs rounded-xl">
          {(allowed || TASK_COMMISSION_MODES.map(([v]) => v)).map((v) => <option key={v} value={v}>{TASK_COMMISSION_MODES.find(([k]) => k === v)?.[1] || v.replace(/_/g, " ")}</option>)}
        </TeklySelect>
      </span>
    </section>
  );
}

// The editor's segmented control (one of a few choices), used for scopes and the till's three-way rights.
export function Choice({ value, set, options, disabled }: { value: string; set: (v: string) => void; options: [string, string][]; disabled?: boolean }) {
  return (
    <div className="inline-flex flex-wrap max-w-full gap-0.5 rounded-xl bg-slate-100 p-1">
      {options.map(([v, l]) => (
        <button key={v} type="button" onClick={() => set(v)} aria-pressed={value === v} disabled={disabled}
          className={`hit44 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors disabled:opacity-60 ${value === v ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>{l}</button>
      ))}
    </div>
  );
}

// PR C2: GET /settings/rbac/catalog `levels` (three-way rights, each a pair of codes: the base code is
// off for "No"; the second is on for "Yes", off for "Needs approval") and `limits` (role numbers).
export type RoleLevels = Record<string, { codes: string[]; group: string; label: string }>;
export type RoleLimits = Record<string, { group: string; label: string; min?: number; max?: number }>;
// Rights a role has no value for read as the rights they follow (backend permissions.role_allows):
// "all" = on when every one of them is on, "any" = on when one of them is. From GET /settings/rbac/catalog.
export type RoleFollows = { all: Record<string, string[]>; any: Record<string, string[]> };

// Whether a role can do something, as the server decides it (backend permissions.role_allows). The
// role list sends `effective` (role_allows for every catalogue code), so the role card and the editor
// show the same count as what the API enforces: legacy deny-wins roles, the always-opt-in codes and
// rights that follow others included. `changed` = the editor's unsaved switches; a right the role has
// no value for and that follows others is worked out from them, so the editor updates as you toggle.
export function roleAllows(role: any, code: string, follows: RoleFollows = { all: {}, any: {} },
  changed: Record<string, boolean> = {}, explicitNew = true, seen: string[] = []): boolean {
  if (code in changed) return changed[code] === true;
  const stored: Record<string, unknown> = role?.permissions || {};
  const legacyAdmin = !role?.perms_explicit && stored.all === "write";
  if (!(code in stored) && !legacyAdmin && !seen.includes(code)) {
    const next = [...seen, code];
    const all = follows.all[code], any = follows.any[code];
    if (all) return all.length > 0 && all.every((c) => roleAllows(role, c, follows, changed, explicitNew, next));
    if (any) return any.some((c) => roleAllows(role, c, follows, changed, explicitNew, next));
  }
  const eff = role?.effective;
  if (eff && code in eff) return eff[code] === true;
  // No `effective` (a new role, or an older server): the stored values.
  const explicit = role ? !!role.perms_explicit : explicitNew;
  if (code in stored) return explicit ? stored[code] === true : stored[code] !== false;
  return !explicit;
}

// One row of "What they see" / "Their home screen". Module scope: defined inside the editor it
// was a new component on every keystroke, so a field in it lost focus after one character.
function Row({ title, titleId, hint, children }: { title: string; titleId?: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-3 py-3.5 border-t border-slate-100 first:border-0">
      <div className="flex-1 min-w-0">
        <div id={titleId} className="text-sm text-ink-primary">{title}</div>
        {hint && <div className="text-xs text-ink-tertiary mb-2">{hint}</div>}
        {children}
      </div>
    </div>
  );
}

// The pill chip used for Locations, people and price levels / reports: aria-pressed with a tick.
function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={on}
      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border ${on ? "bg-white border-primary/40 text-ink-primary shadow-sm" : "border-dashed border-slate-300 text-ink-tertiary"}`}>
      {on && <M n="check" c="text-xs text-primary" />}{children}
    </button>
  );
}

const toggleIn = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
// "Also allowed: …" under a limited editor's list: what the role has that the editor can't see.
const alsoAllowed = (n: number | "all", what: string) =>
  n === "all" ? `Also allowed: all the ${what} you can't manage.` : `Also allowed: ${n} ${n === 1 ? what.replace(/s$/, "") : what} you can't manage.`;

type ReportGroup = { name: string; reports: { key: string; title: string }[] };
type Level = "yes" | "approval" | "no";
const LEVEL_CHOICES: [string, string][] = [["yes", "Yes"], ["approval", "Needs approval"], ["no", "No"]];
const LEVEL_HINT: Record<string, string> = {
  sale_discount: "Needs approval: a manager enters their PIN at the till. Jobs and coupons need Yes.",
  sale_price: "Needs approval: a manager enters their PIN at the till.",
};

const NO_FOLLOWS: RoleFollows = { all: {}, any: {} };

export function RoleEditor({ role, catalog, levels = {}, limits = {}, follows = NO_FOLLOWS, statuses, members = 0, onClose, onSaved }: {
  role: any | null; catalog: Record<string, { code: string; label: string }[]>; levels?: RoleLevels; limits?: RoleLimits;
  follows?: RoleFollows; statuses: any[]; members?: number; onClose: () => void; onSaved: () => void;
}) {
  const isNew = !role?.id;
  // rp01: the editor's own reports and price levels (null = all). A limited editor hands out only
  // those; what the role has beyond them is kept by the server (they can't see it to take it away).
  const { me } = useMe();
  const myReports: string[] | null = me?.report_keys ?? null;
  const myPrices: string[] | null = me?.price_type_ids ?? null;
  const startList = (saved: string[] | null | undefined, mine: string[] | null): string[] | null => {
    if (mine === null) return saved ?? null;
    return isNew || saved == null ? [...mine] : saved.filter((k) => mine.includes(k));
  };
  const hiddenOf = (saved: string[] | null | undefined, mine: string[] | null): number | "all" => {
    if (mine === null || isNew) return 0;
    return saved == null ? "all" : saved.filter((k) => !mine.includes(k)).length;
  };
  const hiddenReports = hiddenOf(role?.report_keys, myReports);
  const hiddenPrices = hiddenOf(role?.price_type_ids, myPrices);
  const [name, setName] = useState<string>(role?.name || "");
  const [preset, setPreset] = useState<string | null>(null);
  // Keep only real permission codes with yes/no values. Roles saved in the old format
  // ({"orders": "write", "finance": "none"}) carry keys the API rejects and that grant or deny nothing.
  // An existing role starts from what the server grants (`effective`, see roleAllows), so `perms`
  // holds only what is switched here. Without `effective` (an older server), the stored yes/no values.
  const [perms, setPerms] = useState<Record<string, boolean>>(() => {
    if (role?.effective) return {};
    const known = new Set(Object.values(catalog).flat().map((c) => c.code));
    return Object.fromEntries(Object.entries(role?.permissions || {}).filter(([k, v]) => known.has(k) && typeof v === "boolean")) as Record<string, boolean>;
  });
  const [contactScope, setContactScope] = useState<string>(role?.contact_scope || "all");
  const [orderScope, setOrderScope] = useState<string>(role?.order_scope || "all");
  const [locScope, setLocScope] = useState<string>(role?.location_scope || "all");
  const [locIds, setLocIds] = useState<string[]>(role?.location_ids || []);
  const [payrollDays, setPayrollDays] = useState<string>(role?.payroll_visibility_days != null ? String(role.payroll_visibility_days) : "");
  const [payrollScope, setPayrollScope] = useState<string>(role?.payroll_scope || "all");
  const [payrollIds, setPayrollIds] = useState<string[]>(role?.payroll_employee_ids || []);
  const [people, setPeople] = useState<{ id: string; name: string }[]>([]);
  const [hiddenStatuses, setHiddenStatuses] = useState<string[]>(role?.hidden_status_keys || []);
  const [feedSources, setFeedSources] = useState<string[]>(role?.home_feed_sources || []);
  const [homeRoute, setHomeRoute] = useState<string>(role?.home_route || "");
  // Empty = the shop's discount-approval limit (else 25%). Always sent back, so saving keeps it.
  const [maxPct, setMaxPct] = useState<string>(role?.max_discount_pct != null ? String(role.max_discount_pct) : "");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [tab, setTab] = useState<"can" | "sees" | "home">("can");
  const [q, setQ] = useState("");
  const [locations, setLocations] = useState<any[]>([]);
  // rp01 (Orderry: a tick per report, and "Access to prices"): null = all of them.
  const [reportKeys, setReportKeys] = useState<string[] | null>(() => startList(role?.report_keys, myReports));
  const [priceIds, setPriceIds] = useState<string[] | null>(() => startList(role?.price_type_ids, myPrices));
  // null = loading, "error" = couldn't load. The catalog's `choices`: every report the editor may
  // hand out, whatever other rights a report also needs.
  const [reportTabs, setReportTabs] = useState<ReportGroup[] | null | "error">(null);
  const [priceTypes, setPriceTypes] = useState<{ id: string; name: string }[] | null | "error">(null);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.get<any>("/reports/catalog").then((r) => setReportTabs(r?.choices || r?.tabs || [])).catch(() => setReportTabs("error")); }, []);
  useEffect(() => { api.get<any>("/pricing/types").then((r) => setPriceTypes(r?.items || [])).catch(() => setPriceTypes("error")); }, []);
  useEffect(() => { api.get<any>("/staff/locations").then((r) => setLocations(r.items || r || [])).catch(() => setLocations([])); }, []);
  useEffect(() => { api.get<any>("/staff/employees").then((r) => setPeople((r.items || r || []).map((e: any) => ({ id: e.id, name: e.name })))).catch(() => setPeople([])); }, []);

  // Saved roles are allow-lists on the server: a code they don't list is off, so show it off
  // (otherwise a permission added later looks granted here while the API refuses it).
  // A new role with no preset starts with nothing on: the server grants only what's sent.
  const explicit = !!role?.perms_explicit || (isNew && !preset);
  // A right the role has no value for reads as what it follows, as on the server (role_allows):
  // "Run marketing campaigns" shows On for a role that manages company settings.
  // The same function as the role card, so both show the same count.
  const shownRole = role?.effective ? role : (role ? { ...role, permissions: {} } : null);
  const allowed = (code: string): boolean => roleAllows(shownRole, code, follows,
    role?.effective ? perms : Object.fromEntries(Object.entries(perms).map(([k, v]) => [k, explicit ? v === true : v !== false])), explicit);
  const toggle = (code: string) => { const on = allowed(code); setPerms((p) => ({ ...p, [code]: !on })); };
  const grantAll = (codes: { code: string }[], on: boolean) => setPerms((p) => { const n = { ...p }; codes.forEach((c) => { n[c.code] = on; }); return n; });
  // Three-way rights show once, as Yes / Needs approval / No in their group; their codes are not
  // also listed as switches (wherever the catalog files them).
  const levelCodes = useMemo(() => new Set(Object.values(levels).flatMap((l) => l.codes)), [levels]);
  const levelOf = (key: string): Level => {
    const [base, direct] = levels[key].codes;
    return !allowed(base) ? "no" : allowed(direct) ? "yes" : "approval";
  };
  const setLevel = (key: string, v: string) => {
    const [base, direct] = levels[key].codes;
    setPerms((p) => ({ ...p, [base]: v !== "no", [direct]: v === "yes" }));
  };
  const ql = q.trim().toLowerCase();
  const assets = useAssets();
  const listed = useMemo(() => listedRights(catalog, assets), [catalog, assets]);
  const filtered = useMemo(() => Object.entries(listed)
    .map(([g, codes]) => {
      const hit = (label: string) => !ql || label.toLowerCase().includes(ql) || g.toLowerCase().includes(ql);
      const lv = Object.entries(levels).filter(([, l]) => l.group === g && hit(l.label)).map(([k]) => k);
      const lim = Object.entries(limits).filter(([, l]) => l.group === g && (lv.length > 0 || hit(l.label))).map(([k]) => k);
      return [g, codes.filter((c) => !levelCodes.has(c.code) && hit(c.label)), lv, lim] as [string, { code: string; label: string }[], string[], string[]];
    })
    .filter(([, codes, lv]) => codes.length + lv.length > 0), [listed, levels, limits, levelCodes, ql]);
  const all = Object.values(listed).flat();
  const totalOn = all.filter((c) => allowed(c.code)).length;

  async function save() {
    if (!name.trim()) { setErr("Give the role a name"); return; }
    if (locScope !== "all" && locIds.length === 0) { setErr("Pick at least one location, or allow all locations"); return; }
    if (payrollScope === "selected" && payrollIds.length === 0) { setErr("Pick at least one person whose pay they can see, or choose another payroll option"); return; }
    // Reports row hidden (the role can't view reports): its saved value goes back unchanged.
    const seesReports = allowed("can_view_reports");
    const reportsOut = seesReports ? reportKeys : (isNew ? myReports : (role?.report_keys ?? null));
    // Only levels that still exist (a deleted one may linger on the role); kept as is if they didn't load.
    const priceOut = priceIds === null || !Array.isArray(priceTypes) ? priceIds : priceIds.filter((id) => priceTypes.some((p) => p.id === id));
    if (seesReports && reportsOut && reportsOut.length === 0 && hiddenReports === 0) { setErr("Pick at least one report, or allow all reports"); return; }
    if (priceOut && priceOut.length === 0 && hiddenPrices === 0) { setErr("Pick at least one price level, or allow all price levels"); return; }
    const cap = maxPct.trim() === "" ? null : Number(maxPct);
    if (cap != null && !(cap >= 0 && cap <= 100)) { setErr("Max discount must be between 0 and 100%, or empty for the shop's default"); return; }
    setBusy(true); setErr(null);
    // Rights shown through what they follow are saved as shown (not for a new role from a preset:
    // the server fills those from the preset itself).
    // An existing role sends every switch as shown, so saving with no changes changes nothing.
    const followed = isNew && preset ? {} : Object.fromEntries(Object.values(catalog).flat().map((c) => c.code)
      .filter((c) => !(c in perms) && (!!role?.effective || c in follows.all || c in follows.any)).map((c) => [c, allowed(c)]));
    const body: any = {
      name: name.trim(), permissions: { ...perms, ...followed },
      contact_scope: contactScope, order_scope: orderScope,
      // Sent back as they are so saving never widens a role's reach (the API resets missing ones to "all").
      location_scope: locScope, location_ids: locScope === "all" ? [] : locIds,
      warehouse_scope: role?.warehouse_scope || "all", warehouse_ids: role?.warehouse_ids || [],
      account_ids: role?.account_ids || [],
      payroll_visibility_days: payrollDays === "" ? null : Number(payrollDays),
      payroll_scope: payrollScope, payroll_employee_ids: payrollScope === "selected" ? payrollIds : [],
      hidden_status_keys: hiddenStatuses, home_feed_sources: feedSources, home_route: homeRoute,
      max_discount_pct: cap,
      report_keys: reportsOut, price_type_ids: priceOut,
    };
    if (isNew && preset) body.template = preset;
    try {
      if (isNew) await api.post("/settings/rbac/roles", body); else await api.put(`/settings/rbac/roles/${role.id}`, body);
      onSaved();
    } catch (e: any) { setErr(e?.message || "Couldn't save the role"); setBusy(false); }
  }

  async function remove() {
    if (!(await confirmDialog(`Delete the role "${role.name}"?`, { title: "Delete role", confirmLabel: "Delete", danger: true }))) return;
    setBusy(true);
    try { await api.del(`/settings/rbac/roles/${role.id}`); onSaved(); }
    catch (e: any) { setErr(e?.message || "Couldn't delete the role"); setBusy(false); }
  }

  return (
    <Drawer size="md" flush label={isNew ? "New role" : `Edit ${name}`} onClose={onClose}
      header={
        <div className="px-5 pt-5 pb-3">
          <div className="flex items-center gap-3">
            <div className="flex-1 min-w-0">
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Role name, like Front desk" autoFocus={isNew} aria-label="Role name"
                className="w-full text-lg font-semibold text-ink-primary bg-transparent outline-none placeholder:text-ink-tertiary placeholder:font-normal border-b border-transparent focus:border-slate-200 py-0.5" />
              <div className="text-xs text-ink-tertiary">{isNew && preset ? `Starts like ${preset}` : `Can do ${totalOn} of ${all.length} things`}</div>
            </div>
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-100 grid place-items-center text-ink-tertiary flex-shrink-0"><M n="close" c="text-base" /></button>
          </div>
          <div className="mt-4 inline-flex rounded-xl bg-slate-100 p-1">
            {([["can", "What they can do"], ["sees", "What they see"], ["home", "Their home screen"]] as [typeof tab, string][]).map(([id, l]) => (
              <button key={id} onClick={() => setTab(id)} aria-pressed={tab === id}
                className={`hit44 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${tab === id ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>{l}</button>
            ))}
          </div>
        </div>
      }
      footer={<>
          <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : isNew ? "Create role" : "Save"}</button>
          <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
          {!isNew && (members > 0
            ? <span className="ml-auto text-xs text-ink-tertiary">{members} {members === 1 ? "person has" : "people have"} this role</span>
            : <button onClick={remove} disabled={busy} className="ml-auto px-3 py-2 rounded-xl text-xs font-semibold text-rose-600 hover:bg-rose-50">Delete role</button>)}
      </>}>
        <div className="px-5 pb-5 space-y-3">
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}

          {tab === "can" && (<>
            {isNew && (
              <div>
                <div className="text-xs font-semibold text-ink-secondary mb-1.5">Start like</div>
                <div className="grid grid-cols-2 gap-2">
                  {PRESETS.map(([k, blurb, icon]) => (
                    <button key={k} type="button" onClick={() => { setPreset(preset === k ? null : k); setPerms({}); }} aria-pressed={preset === k}
                      className={`text-left rounded-xl border p-3 transition-colors ${preset === k ? "border-primary bg-primary/5 ring-2 ring-primary/15" : "border-slate-200 hover:border-slate-300"}`}>
                      <span className="flex items-center gap-2 text-xs font-semibold text-ink-primary"><M n={icon} c="text-sm text-primary" />{k}</span>
                      <span className="block text-xs text-ink-tertiary mt-0.5">{blurb}</span>
                    </button>
                  ))}
                </div>
                {preset ? <p className="text-xs text-ink-tertiary mt-2">Changes you make below are added on top of {preset}. You can fine-tune everything after saving.</p>
                  : <p className="text-xs text-ink-tertiary mt-2">Nothing is switched on yet. Pick a starting point, or switch on what this role needs below.</p>}
              </div>
            )}
            <div className="flex items-center gap-2 pt-1">
              <div className="relative flex-1">
                <M n="search" c="absolute left-3 top-2.5 text-base text-ink-tertiary pointer-events-none" />
                <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a permission…" aria-label="Find a permission"
                  className="w-full bg-slate-50 border border-transparent focus:border-slate-200 focus:bg-white rounded-xl pl-9 pr-3 h-9 text-sm outline-none" />
              </div>
              <button type="button" onClick={() => grantAll(all, true)} className="px-3 py-2 rounded-xl text-xs font-semibold text-ink-secondary hover:bg-slate-100 whitespace-nowrap">Allow all</button>
              <button type="button" onClick={() => grantAll(all, false)} className="px-3 py-2 rounded-xl text-xs font-semibold text-ink-secondary hover:bg-slate-100 whitespace-nowrap">Allow none</button>
            </div>
            {filtered.length === 0 && <div className="text-xs text-ink-tertiary py-4 text-center">Nothing matches "{q}".</div>}
            {filtered.map(([group, codes, lvKeys, limKeys]) => {
              const isOpen = (open[group] ?? false) || !!ql;
              // the group switch turns the three-way rights to Yes / No along with the rest
              const live = [...codes, ...lvKeys.flatMap((k) => levels[k].codes.map((code) => ({ code })))];
              const onCount = codes.filter((c) => allowed(c.code)).length + lvKeys.filter((k) => levelOf(k) === "yes").length;
              const items = codes.length + lvKeys.length;
              const allOn = items > 0 && onCount === items;
              return (
                <div key={group} role="group" aria-label={group.replace(/_/g, " ")} className="rounded-2xl border border-slate-200 overflow-hidden">
                  <div className="flex items-center gap-3 px-4 py-3">
                    <button type="button" onClick={() => setOpen((o) => ({ ...o, [group]: !isOpen }))} aria-expanded={isOpen} className="flex items-center gap-2 min-w-0 flex-1 text-left">
                      <M n={isOpen ? "expand_more" : "chevron_right"} c="text-base text-ink-tertiary" />
                      <span className="text-sm text-ink-primary capitalize truncate">{group.replace(/_/g, " ")}</span>
                      {items > 0 && <span className={`text-xs px-1.5 py-0.5 rounded-md ${onCount === 0 ? "bg-slate-100 text-ink-tertiary" : allOn ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>{allOn ? "All" : onCount === 0 ? "None" : `${onCount} of ${items}`}</span>}
                    </button>
                    {live.length > 0 && <Switch size="sm" on={allOn} onChange={() => grantAll(live, !allOn)} label={`${allOn ? "Turn off" : "Turn on"} all ${group.replace(/_/g, " ")}`} />}
                  </div>
                  {isOpen && (
                    <div className="border-t border-slate-100 bg-slate-50/50">
                      {lvKeys.map((k) => (
                        <div key={k}>
                          <div role="group" aria-label={levels[k].label} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 pl-11 pr-4 py-2.5 border-t border-slate-100 first:border-0">
                            <span className="text-xs flex-1 min-w-[160px] text-ink-primary">{levels[k].label}
                              {LEVEL_HINT[k] && <span className="block text-xs text-ink-tertiary">{LEVEL_HINT[k]}</span>}</span>
                            <Choice value={levelOf(k)} set={(v) => setLevel(k, v)} options={LEVEL_CHOICES} />
                          </div>
                          {k === "sale_discount" && limKeys.includes("max_discount_pct") && (
                            <div className="flex items-center gap-3 pl-11 pr-4 py-2.5 border-t border-slate-100">
                              <span className="text-xs flex-1 text-ink-primary">{limits.max_discount_pct.label}
                                <span className="block text-xs text-ink-tertiary">{levelOf(k) === "no" ? "Not used while discounts are No." : "Over this, a manager enters their PIN. Empty: the shop's default."}</span></span>
                              <div className="flex items-center gap-1.5">
                                <input type="number" min={0} max={100} step={1} inputMode="decimal" value={maxPct} onChange={(e) => setMaxPct(e.target.value)}
                                  placeholder="Shop default" aria-label={limits.max_discount_pct.label} disabled={levelOf(k) === "no"}
                                  className="w-28 bg-white border border-slate-200 rounded-xl px-3 h-9 text-sm outline-none focus:border-primary tabular-nums disabled:opacity-60 disabled:bg-slate-50" />
                                <span className="text-xs text-ink-secondary">%</span>
                              </div>
                            </div>
                          )}
                        </div>
                      ))}
                      {codes.map((c) => (
                        <div key={c.code} className="flex items-center gap-3 pl-11 pr-4 py-2.5 border-t border-slate-100 first:border-0">
                          <span className="text-xs flex-1 text-ink-primary">{c.label}</span>
                          <Switch size="sm" on={allowed(c.code)} onChange={() => toggle(c.code)} label={c.label} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </>)}

          {tab === "sees" && (
            <div>
              <Row title="Work orders" hint="“Assigned to them” means they're the technician or the manager on it.">
                <Choice value={orderScope} set={setOrderScope} options={[["all", "All work orders"], ["own", "Only work orders assigned to them"]]} />
              </Row>
              <Row title="Contacts">
                <Choice value={contactScope} set={setContactScope} options={[["all", "All contacts"], ["own", "Only their own"]]} />
              </Row>
              <Row title="Locations" hint={locations.length < 2 ? "You have one location, so this only matters once you add another." : undefined}>
                <Choice value={locScope === "all" ? "all" : "some"} set={(v) => setLocScope(v === "all" ? "all" : "selected")} options={[["all", "All locations"], ["some", "Only some"]]} />
                {locScope !== "all" && (
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {locations.map((l) => { const on = locIds.includes(l.id); return (
                      <button key={l.id} type="button" onClick={() => setLocIds((s) => (on ? s.filter((x) => x !== l.id) : [...s, l.id]))} aria-pressed={on}
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border ${on ? "bg-white border-primary/40 text-ink-primary shadow-sm" : "border-dashed border-slate-300 text-ink-tertiary"}`}>
                        {on && <M n="check" c="text-xs text-primary" />}{l.name}
                      </button>
                    ); })}
                  </div>
                )}
              </Row>
              <Row title="Whose pay" hint="Whose pay they can see. Their own pay is set below.">
                <Choice value={payrollScope} set={setPayrollScope} options={[["all", "Everyone"], ["own", "Only themselves"], ["selected", "Only some people"]]} />
                {payrollScope === "selected" && (
                  <div className="flex flex-wrap gap-1.5 mt-2" role="group" aria-label="People whose pay they can see">
                    {people.length === 0 && <EmptyState size="inline" title="No team members yet." />}
                    {people.map((p) => { const on = payrollIds.includes(p.id); return (
                      <button key={p.id} type="button" onClick={() => setPayrollIds((s) => (on ? s.filter((x) => x !== p.id) : [...s, p.id]))} aria-pressed={on}
                        className={`inline-flex items-center gap-1.5 pl-1 pr-2.5 py-1 rounded-full text-xs border ${on ? "bg-white border-primary/40 text-ink-primary shadow-sm" : "border-dashed border-slate-300 text-ink-tertiary"}`}>
                        <span aria-hidden="true" className="contents"><Avatar name={p.name} personId={p.id} size={16} /></span>{p.name}{on && <M n="check" c="text-xs text-primary -mr-0.5" />}
                      </button>
                    ); })}
                  </div>
                )}
              </Row>
              <Row title="Pay history" hint="How far back they can see payroll. Leave empty for all of it.">
                <div className="flex items-center gap-2">
                  <input type="number" min={0} value={payrollDays} onChange={(e) => setPayrollDays(e.target.value)} placeholder="All" aria-label="Days of pay history"
                    className="w-24 bg-white border border-slate-200 rounded-xl px-3 h-9 text-sm outline-none focus:border-primary" />
                  <span className="text-xs text-ink-secondary">days</span>
                </div>
              </Row>
              <Row title="Hidden statuses" hint="Work orders in these statuses don't appear for this role.">
                {statuses.length === 0 ? <EmptyState size="inline" title="No statuses yet." /> : (
                  <div className="flex flex-wrap gap-1.5">
                    {statuses.map((s) => { const on = hiddenStatuses.includes(s.key); return (
                      <button key={s.key} type="button" onClick={() => setHiddenStatuses((h) => (on ? h.filter((k) => k !== s.key) : [...h, s.key]))} aria-pressed={on}
                        className={`hit44 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border ${on ? "bg-rose-50 border-rose-200 text-rose-700" : "border-slate-200 text-ink-secondary hover:border-slate-300"}`}>
                        {on ? <M n="visibility_off" c="text-xs" /> : <span className="w-2 h-2 rounded-full" style={{ background: s.color }} />}{s.name}
                      </button>
                    ); })}
                  </div>
                )}
              </Row>
              {allowed("can_view_reports") && (
                <Row title="Reports" hint="Which reports they can open. Some reports also need their own right, like Payroll.">
                  <div role="group" aria-label="Reports">
                    {reportTabs === null && <div className="text-xs text-ink-tertiary">Loading reports…</div>}
                    {reportTabs === "error" && <div className="text-xs text-rose-600">Couldn't load the reports. Close and open the role again.</div>}
                    {Array.isArray(reportTabs) && (<>
                      {myReports === null && (
                        <Choice value={reportKeys === null ? "all" : "some"} set={(v) => setReportKeys(v === "all" ? null : (reportKeys ?? []))} options={[["all", "All reports"], ["some", "Only some"]]} />
                      )}
                      {reportKeys !== null && (
                        <div className={myReports === null ? "mt-2" : ""}>
                          <div className="text-xs text-ink-tertiary mb-2">Tick the reports they can open.</div>
                          <div className="space-y-3">
                            {reportTabs.map((t) => {
                              const gid = `role-reports-${t.name.replace(/\W+/g, "-").toLowerCase()}`;
                              const keys = t.reports.map((r) => r.key);
                              return (
                                <div key={t.name} role="group" aria-labelledby={gid}>
                                  <div className="flex items-center gap-2 mb-1.5">
                                    <span id={gid} className="text-xs font-semibold text-ink-tertiary">{laborText(t.name)}</span>
                                    <button type="button" onClick={() => setReportKeys((cur) => [...(cur ?? []).filter((k) => !keys.includes(k)), ...keys])} className="text-xs text-primary hover:underline">All</button>
                                    <button type="button" onClick={() => setReportKeys((cur) => (cur ?? []).filter((k) => !keys.includes(k)))} className="text-xs text-primary hover:underline">None</button>
                                  </div>
                                  <div className="flex flex-wrap gap-1.5">
                                    {t.reports.map((r) => (
                                      <Chip key={r.key} on={reportKeys.includes(r.key)} onClick={() => setReportKeys((cur) => toggleIn(cur ?? [], r.key))}>{laborText(r.title)}</Chip>
                                    ))}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}
                      {hiddenReports !== 0 && <div className="text-xs text-ink-tertiary mt-2">{alsoAllowed(hiddenReports, "reports")}</div>}
                    </>)}
                  </div>
                </Row>
              )}
              <Row title="Price levels" titleId="role-price-levels" hint={Array.isArray(priceTypes) && priceTypes.length === 0 && hiddenPrices === 0 ? "No price levels yet. Add them in Settings › Pricing." : "Price levels they can see and give to customers."}>
                {priceTypes === null && <div className="text-xs text-ink-tertiary">Loading price levels…</div>}
                {priceTypes === "error" && <div className="text-xs text-rose-600">Couldn't load the price levels. Close and open the role again.</div>}
                {Array.isArray(priceTypes) && (priceTypes.length > 0 || hiddenPrices !== 0) && (
                  <div role="group" aria-labelledby="role-price-levels">
                    {myPrices === null && (
                      <Choice value={priceIds === null ? "all" : "some"} set={(v) => setPriceIds(v === "all" ? null : (priceIds ?? []))} options={[["all", "All price levels"], ["some", "Only some"]]} />
                    )}
                    {priceIds !== null && (
                      <div className={myPrices === null ? "mt-2" : ""}>
                        <div className="text-xs text-ink-tertiary mb-2">Tick the price levels they can use.</div>
                        <div className="flex flex-wrap gap-1.5">
                          {priceTypes.map((p) => (
                            <Chip key={p.id} on={priceIds.includes(p.id)} onClick={() => setPriceIds((cur) => toggleIn(cur ?? [], p.id))}>{p.name}</Chip>
                          ))}
                        </div>
                      </div>
                    )}
                    {hiddenPrices !== 0 && <div className="text-xs text-ink-tertiary mt-2">{alsoAllowed(hiddenPrices, "price levels")}</div>}
                  </div>
                )}
              </Row>
            </div>
          )}

          {tab === "home" && (
            <div>
              <Row title="Opens on" hint="Where someone with this role lands when they open the app.">
                <TeklySelect value={homeRoute} onChange={(e) => setHomeRoute(e.target.value)} aria-label="Landing page"
                  className="w-full bg-white border border-slate-200 rounded-xl px-3 h-9 text-sm outline-none focus:border-primary">
                  {LANDING_PAGES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </TeklySelect>
              </Row>
              <Row title="Alerts on Home" hint="Pick what shows up. Pick none to show everything.">
                <div className="flex flex-wrap gap-1.5">
                  {FEED_SIGNALS.map(([key, label]) => { const on = feedSources.includes(key); return (
                    <button key={key} type="button" onClick={() => setFeedSources((s) => (on ? s.filter((k) => k !== key) : [...s, key]))} aria-pressed={on}
                      className={`hit44 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border ${on ? "bg-white border-primary/40 text-ink-primary shadow-sm" : "border-slate-200 text-ink-secondary hover:border-slate-300"}`}>
                      {on && <M n="check" c="text-xs text-primary" />}{label}
                    </button>
                  ); })}
                </div>
              </Row>
            </div>
          )}
        </div>
    </Drawer>
  );
}


// How many devices one login may use at once. At the limit, signing in somewhere new asks the
// person to pick one of their devices to sign out; nobody is signed out without being asked.
const LIMITS: [string, string][] = [["", "No limit"], ["2", "2 devices"], ["3", "3 devices"], ["5", "5 devices"], ["10", "10 devices"]];

export function DeviceLimitCard({ onFlash }: { onFlash: (m: string) => void }) {
  const [value, setValue] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);   // never shown as "No limit"
  const load = () => {
    setFailed(false);
    api.get<any>("/staff/company").then((c) => setValue(c?.max_sessions_per_login ? String(c.max_sessions_per_login) : "")).catch(() => setFailed(true));
  };
  useEffect(() => { load(); }, []);
  async function save(v: string) {
    const before = value;
    setValue(v); setBusy(true);
    try {
      await api.put("/staff/company", { max_sessions_per_login: v ? Number(v) : null });
      onFlash(v ? `Each person can be signed in on ${v} devices at once` : "No device limit");
    } catch (e: any) { setValue(before); onFlash(e?.message || "Couldn't save"); }
    finally { setBusy(false); }
  }
  if (failed) return <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card"><ErrorState title="The device limit didn't load" onRetry={load} /></div>;
  return (
    <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-5">
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-[220px] flex-1">
          <label htmlFor="device-limit" className="block text-sm font-semibold text-ink-primary">Devices per person</label>
          <p className="mt-1 text-xs text-ink-tertiary">How many devices one login can use at the same time. When someone hits the limit,
            they pick a device to sign out before they can sign in somewhere new. The phone app counts as a device.</p>
        </div>
        <TeklySelect id="device-limit" value={value ?? ""} disabled={value === null || busy} onChange={(e) => save(e.target.value)}
          className="glass-input h-9 rounded-xl px-3 text-sm font-semibold text-ink-primary">
          {LIMITS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </TeklySelect>
      </div>
      <p className="mt-3 text-xs text-ink-tertiary">People already over a new limit stay signed in until they sign out.
        Each person can see and sign out their devices under Security &amp; sign-in.</p>
    </div>
  );
}
