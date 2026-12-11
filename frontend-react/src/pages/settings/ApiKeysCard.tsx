import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { createPortal } from "react-dom";
import { KeyRound } from "lucide-react";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { confirmDialog, promptDialog } from "../../lib/dialog";
import Switch from "../../components/Switch";
import { Drawer, ErrorNote, MoreMenu, btnGhost, btnPrimary, inputCls, labelCls } from "../invoices/billing";
import { Badge } from "../../components/Card";
import { serverDate } from "../../lib/serverTime";

// Settings › Integrations › API keys. Create a key with the access it needs (read only by
// default) — everything, or only some things (WS-C resource scopes, API v2) — an expiry, its own
// requests-a-minute limit, and optionally cost prices; the key is shown once. Rotate issues a new
// secret while the old one keeps working for 24 hours; Revoke stops it at once.
// A key acts as the person who made it (security fix wave PR B): it can do what they can do now.
// Rotating, and the owner making a key that can do everything, ask for the 2-step code (or the
// password for someone without 2-step).

export type ApiKey = {
  id: string; name: string; prefix: string; scopes: string; scope_list?: string[];
  status?: "active" | "expired" | "revoked"; active: boolean;
  expires_at?: string | null; previous_expires_at?: string | null; last_used_at?: string | null;
  created_at?: string | null; created_by_name?: string | null; creator_inactive?: boolean;
  creator_status?: string; rotated_by_name?: string | null;
  rate_limit_per_min?: number | null; effective_rate_limit_per_min?: number;
};

// What a key can be limited to (services/apikeys.py RESOURCES). Webhooks is never part of
// "Read only" / "Read and write": it has to be picked here on its own.
export const RESOURCES: [string, string][] = [
  ["inquiries", "Inquiries"], ["contacts", "Customers"], ["orders", "Jobs"], ["estimates", "Estimates"],
  ["products", "Products"], ["services", "Services"], ["bundles", "Bundles"], ["tags", "Tags"],
  ["appointments", "Appointments"], ["invoices", "Invoices"], ["credit_notes", "Credit notes"],
  ["time_entries", "Time entries"], ["locations", "Locations"], ["employees", "Staff directory"],
  ["tasks", "Tasks"],
  ["webhooks", "Webhooks"],
];
export const DEFAULT_RATE = 120;
type Access = "read" | "write" | "some";
type ScopePick = Record<string, "" | "read" | "write">;

/** The scope list the server expects, from the form. */
export function scopesFrom(access: Access, pick: ScopePick, costs = false): string[] {
  const out = access === "write" ? ["read", "write"] : access === "read" ? ["read"]
    : Object.entries(pick).filter(([, v]) => v).map(([k, v]) => `${k}:${v}`);
  if (costs && out.length) out.push("costs:read");
  return out;
}
type Fresh = { name: string; key: string; rotated: boolean };
type Me = { mfa_enabled?: boolean } | null | undefined;

/** The proof the server asks for: the 2-step code, or the password without 2-step. */
export function proofBody(me: Me, value: string): Record<string, string> {
  return me?.mfa_enabled ? { mfa_code: value.replace(/\s+/g, "") } : { password: value };
}

/** Ask for the 6-digit code (or the password) before a rotation. Null when they back out. */
async function askProof(me: Me): Promise<Record<string, string> | null> {
  const v = me?.mfa_enabled
    ? await promptDialog("Enter the 6-digit code from your authenticator app.", { title: "Confirm it's you", placeholder: "123456", confirmLabel: "Rotate" })
    : await promptDialog("Enter your password to rotate this key.", { title: "Confirm it's you", type: "password", confirmLabel: "Rotate" });
  return v && v.trim() ? proofBody(me, v) : null;
}

// The API sends UTC without an offset.
const utc = (iso: string) => serverDate(iso) ?? new Date(NaN);
const day = (iso?: string | null) => (iso ? utc(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "");

export function accessText(k: { scopes?: string | null; scope_list?: string[] }): string {
  const list = k.scope_list || (k.scopes || "").split(",").map((x) => x.trim()).filter(Boolean);
  const s = new Set(list);
  const name = (r: string) => RESOURCES.find(([x]) => x === r)?.[1] || r;
  const some = list.filter((x) => x.includes(":") && x !== "costs:read")
    .map((x) => { const [r, a] = x.split(":"); return `${name(r)} (${a === "write" ? "read and change" : "read"})`; });
  const broad = s.has("write") || s.has("*") ? "Read and write" : s.has("read") ? "Read only" : "";
  const base = [broad, ...some].filter(Boolean).join(", ") || "No access";
  return s.has("costs:read") ? `${base}, with cost prices` : base;
}

export function limitText(k: Pick<ApiKey, "rate_limit_per_min" | "effective_rate_limit_per_min">): string {
  const n = k.effective_rate_limit_per_min || k.rate_limit_per_min || DEFAULT_RATE;
  return `${n.toLocaleString()} requests a minute`;
}

export function lastUsedText(iso?: string | null): string {
  if (!iso) return "Never used";
  const mins = Math.round((Date.now() - utc(iso).getTime()) / 60000);
  if (mins < 2) return "Used just now";
  if (mins < 60) return `Used ${mins} minutes ago`;
  const h = Math.round(mins / 60);
  if (h < 24) return `Used ${h} ${h === 1 ? "hour" : "hours"} ago`;
  const d = Math.round(h / 24);
  return d < 60 ? `Used ${d} ${d === 1 ? "day" : "days"} ago` : `Last used ${day(iso)}`;
}

function StatusPill({ k }: { k: ApiKey }) {
  const status = k.status || (k.active ? "active" : "revoked");
  if (status === "active") return null;
  return <Badge tone={status === "expired" ? "warning" : "neutral"} size="sm">{status === "expired" ? "Expired" : "Revoked"}</Badge>;
}

export default function ApiKeysCard() {
  const { can, me } = useMe();
  const canManage = can("can_manage_settings");
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [fresh, setFresh] = useState<Fresh | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const flash = (m: string) => { setMsg(m); setTimeout(() => setMsg(null), 2600); };

  const load = () => {
    setErr(null);
    api.get<{ items: ApiKey[] }>("/api-keys").then((r) => setKeys(r.items || [])).catch((e) => setErr(e.message || "Couldn't load API keys"));
  };
  useEffect(() => { if (canManage) load(); }, [canManage]);
  if (!canManage) return null;

  async function rotate(k: ApiKey) {
    if (!(await confirmDialog(`Rotate "${k.name}"? You get a new key now, and the current one keeps working for 24 hours so you can swap it in.`, { confirmLabel: "Rotate" }))) return;
    const proof = await askProof(me);
    if (!proof) return;
    try { const r = await api.post<{ key: string }>(`/api-keys/${k.id}/rotate`, proof); setFresh({ name: k.name, key: r.key, rotated: true }); load(); }
    catch (e: any) { flash(e.message || "Couldn't rotate the key"); }
  }
  async function revoke(k: ApiKey) {
    if (!(await confirmDialog(`Revoke "${k.name}"? Anything using it stops working straight away.`, { danger: true, confirmLabel: "Revoke" }))) return;
    try { await api.del(`/api-keys/${k.id}`); flash(`${k.name} revoked`); load(); }
    catch (e: any) { flash(e.message || "Couldn't revoke the key"); }
  }

  const live = (keys || []).filter((k) => (k.status || (k.active ? "active" : "revoked")) !== "revoked");
  const gone = (keys || []).filter((k) => (k.status || (k.active ? "active" : "revoked")) === "revoked");

  return (
    <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
      <div className="p-3.5 border-b border-slate-100">
        <h3 className="text-sm font-semibold text-ink-primary">API keys</h3>
        {keys && <div className="text-xs text-ink-tertiary mt-0.5 tabular-nums">{live.length} {live.length === 1 ? "key" : "keys"}</div>}
        {keys && keys.length > 0 && <div className="mt-3"><button onClick={() => setCreating(true)} className={btnPrimary}><M n="add" c="text-sm" />Create key</button></div>}
      </div>

      {!keys && !err && <div className="p-4 text-xs text-ink-tertiary">Loading API keys…</div>}
      {err && <div role="alert" className="p-4 text-xs text-rose-600 flex items-center gap-2"><M n="error" c="text-sm" />{err}<button onClick={load} className="ml-auto font-semibold text-primary hover:underline">Retry</button></div>}

      {keys && (
        <div className="p-3.5 space-y-3">
          {keys.length === 0 && (
            <div className="py-4 text-center space-y-3">
              <p className="text-xs text-ink-secondary">No API keys yet. A key lets another system, like Zapier or your own website, read your jobs and customers or add new ones.</p>
              <button onClick={() => setCreating(true)} className={btnPrimary}><M n="add" c="text-sm" />Create key</button>
            </div>
          )}
          {live.length > 0 && <KeyList keys={live} onRotate={rotate} onRevoke={revoke} />}
          {gone.length > 0 && (
            <details className="text-xs text-ink-tertiary">
              <summary className="cursor-pointer font-semibold text-ink-secondary">Revoked keys ({gone.length})</summary>
              <div className="mt-2"><KeyList keys={gone} /></div>
            </details>
          )}
          <p className="text-xs text-ink-tertiary leading-relaxed">
            Send the key as <span className="font-mono">Authorization: Bearer tk_…</span>. The full reference is at <a href="/api/v1/openapi.json" target="_blank" rel="noreferrer" className="font-semibold text-primary hover:underline">/api/v1/openapi.json</a> and, for API v2 (inquiries, tags, services, bundles, locations, staff, contact search, job status changes, invoice lines and webhooks), <a href="/api/v2/openapi.json" target="_blank" rel="noreferrer" className="font-semibold text-primary hover:underline">/api/v2/openapi.json</a>.
          </p>
        </div>
      )}

      {creating && <CreateKeyDrawer onClose={() => setCreating(false)} onCreated={(f) => { setCreating(false); setFresh(f); load(); }} />}
      {fresh && <ShowKeyOnce fresh={fresh} onClose={() => setFresh(null)} />}
      {msg && createPortal(<div role="status" className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-drawer z-[95]">{msg}</div>, document.body)}
    </div>
  );
}

function KeyList({ keys, onRotate, onRevoke }: { keys: ApiKey[]; onRotate?: (k: ApiKey) => void; onRevoke?: (k: ApiKey) => void }) {
  return (
    <ul className="divide-y divide-slate-100 border border-slate-200/80 rounded-xl overflow-hidden">
      {keys.map((k) => {
        const active = (k.status || (k.active ? "active" : "revoked")) === "active";
        return (
          <li key={k.id} className="flex items-center gap-2.5 pl-3 pr-1.5 py-2.5">
            <KeyRound size={16} strokeWidth={2} aria-hidden className="text-ink-tertiary flex-shrink-0" />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-sm font-semibold text-ink-primary truncate">{k.name}</span>
                <span className="font-mono text-xs text-ink-tertiary flex-shrink-0">{k.prefix}…</span>
                <StatusPill k={k} />
              </div>
              <div className="text-xs text-ink-tertiary tabular-nums">
                {accessText(k)} · {limitText(k)} · {lastUsedText(k.last_used_at)}
                {active && (k.expires_at ? ` · Expires ${day(k.expires_at)}` : " · Never expires")}
              </div>
              {k.created_by_name && <div className="text-xs text-ink-tertiary">This key can do what {k.created_by_name} can do.</div>}
              {k.previous_expires_at && active && <div className="text-xs text-ink-secondary">The previous key still works until {utc(k.previous_expires_at).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}.</div>}
              {k.creator_inactive && active && <div className="text-xs text-amber-800">Made by {k.created_by_name || "someone"}, who no longer works here. Check it is still needed.</div>}
            </div>
            {onRotate && onRevoke && (
              <MoreMenu label={`More actions for ${k.name}`} items={[
                { label: "Rotate", icon: "autorenew", onClick: () => onRotate(k), hidden: !active },
                { label: "Revoke", icon: "block", danger: true, onClick: () => onRevoke(k) },
              ]} />
            )}
          </li>
        );
      })}
    </ul>
  );
}

const EXPIRY: [string, number | null][] = [["30 days", 30], ["90 days", 90], ["1 year", 365], ["Never", null]];

function CreateKeyDrawer({ onClose, onCreated }: { onClose: () => void; onCreated: (f: Fresh) => void }) {
  const { can, me } = useMe();
  const canCosts = can("can_view_purchase_price");
  const [name, setName] = useState("");
  const [access, setAccess] = useState<Access>("read");
  const [pick, setPick] = useState<ScopePick>({});
  const [costs, setCosts] = useState(false);
  const [expiry, setExpiry] = useState("1 year");
  const [rate, setRate] = useState("");
  const [proof, setProof] = useState("");
  const [busy, setBusy] = useState(false);
  // Only the owner makes a key that can do everything, and confirms it's them (the server checks both).
  const needsProof = access === "write" && !!(me?.is_shop_owner || me?.is_owner);
  const [err, setErr] = useState<string | null>(null);

  async function create() {
    if (!name.trim()) { setErr("Give the key a name, for example the app that will use it."); return; }
    const scopes = scopesFrom(access, pick, costs && canCosts);
    if (!scopes.length) { setErr("Pick at least one thing this key can use."); return; }
    const perMin = rate.trim() ? Number(rate) : null;
    if (perMin !== null && (!Number.isInteger(perMin) || perMin < 1 || perMin > 6000)) { setErr("Requests a minute must be a whole number from 1 to 6,000."); return; }
    if (needsProof && !proof.trim()) { setErr(me?.mfa_enabled ? "Enter the 6-digit code from your authenticator app." : "Enter your password."); return; }
    setBusy(true); setErr(null);
    const ttl = EXPIRY.find(([l]) => l === expiry);
    const days = ttl ? ttl[1] : 365;   // null = never expires
    const body: Record<string, unknown> = { name: name.trim(), scopes, expires_in_days: days };
    if (perMin !== null) body.rate_limit_per_min = perMin;
    if (needsProof) Object.assign(body, proofBody(me, proof));
    try {
      const r = await api.post<{ key: string }>("/api-keys", body);
      onCreated({ name: name.trim(), key: r.key, rotated: false });
    } catch (e: any) { setErr(e.message || "Couldn't create the key"); setBusy(false); }
  }

  const radio = (value: Access, title: string, hint: string) => (
    <label className={`flex items-start gap-2.5 p-3 rounded-xl border cursor-pointer ${access === value ? "border-primary bg-primary/5" : "border-slate-200 hover:bg-slate-50"}`}>
      <input type="radio" name="ak-access" value={value} checked={access === value} onChange={() => setAccess(value)} className="mt-0.5" />
      <span><span className="block text-sm font-semibold text-ink-primary">{title}</span><span className="block text-xs text-ink-tertiary">{hint}</span></span>
    </label>
  );

  return createPortal(
    <Drawer z={90} width={448} label="Create API key" title="Create API key" onClose={onClose}
      footer={<>
        <button onClick={create} disabled={busy} className={btnPrimary}>{busy ? "Creating…" : "Create key"}</button>
        <button onClick={onClose} className={btnGhost}>Cancel</button>
      </>}>
      <div><label htmlFor="ak-name" className={labelCls}>Name</label>
        <input id="ak-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder="e.g. Zapier" className={inputCls} /></div>
      <fieldset className="space-y-2">
        <legend className={labelCls}>Access</legend>
        {radio("read", "Read only", "See customers, jobs, inquiries, products, appointments, invoices and time.")}
        {radio("write", "Read and write", "Also add and change them. Managing webhooks is never included.")}
        {radio("some", "Only some things", "Choose each thing it can use. Works with API version 2 only.")}
      </fieldset>
      {access === "some" && (
        <div className="rounded-xl border border-slate-200 divide-y divide-slate-100" role="group" aria-label="What this key can use">
          {RESOURCES.map(([k, label]) => (
            <div key={k} className="flex items-center justify-between gap-3 px-3 py-2">
              <label htmlFor={`ak-scope-${k}`} className="text-sm text-ink-primary">{label}</label>
              <TeklySelect id={`ak-scope-${k}`} value={pick[k] || ""} onChange={(e) => setPick({ ...pick, [k]: e.target.value as ScopePick[string] })}
                className="glass-input rounded-xl px-3 py-2 text-sm">
                <option value="">No access</option><option value="read">Read</option><option value="write">Read and change</option>
              </TeklySelect>
            </div>
          ))}
        </div>
      )}
      {needsProof && (
        <div><label htmlFor="ak-proof" className={labelCls}>{me?.mfa_enabled ? "6-digit code from your authenticator app" : "Your password"}</label>
          <input id="ak-proof" value={proof} onChange={(e) => setProof(e.target.value)}
            type={me?.mfa_enabled ? "text" : "password"} inputMode={me?.mfa_enabled ? "numeric" : undefined}
            autoComplete={me?.mfa_enabled ? "one-time-code" : "current-password"} maxLength={me?.mfa_enabled ? 12 : 200}
            className={inputCls} />
          <p className="text-xs text-ink-tertiary mt-1">A key that can do everything needs this, to check it's you.</p></div>
      )}
      {canCosts && (
        <div className="flex items-start gap-3 text-sm text-ink-primary">
          <span className="min-w-0 flex-1"><span className="block font-medium">Include cost prices</span><span className="block text-xs text-ink-tertiary">Product costs and staff pay rates. Leave off unless the other system needs them.</span></span>
          <Switch label="Include cost prices" on={costs} onChange={setCosts} />
        </div>
      )}
      <div className="grid grid-cols-2 gap-3">
        <div><label htmlFor="ak-exp" className={labelCls}>Expires after</label>
          <TeklySelect id="ak-exp" value={expiry} onChange={(e) => setExpiry(e.target.value)} className={inputCls}>
            {EXPIRY.map(([l]) => <option key={l} value={l}>{l}</option>)}
          </TeklySelect></div>
        <div><label htmlFor="ak-rate" className={labelCls}>Requests a minute</label>
          <input id="ak-rate" type="number" inputMode="numeric" min={1} max={6000} value={rate} onChange={(e) => setRate(e.target.value)} placeholder={String(DEFAULT_RATE)} className={`${inputCls} tabular-nums`} /></div>
      </div>
      <ErrorNote msg={err} />
    </Drawer>, document.body);
}

function ShowKeyOnce({ fresh, onClose }: { fresh: Fresh; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(fresh.key); setCopied(true); } catch { setCopied(false); }
  }
  return createPortal(
    <Drawer z={91} width={448} label="Your new API key" title="Your new API key" sub={fresh.name} onClose={onClose}
      footer={<button onClick={onClose} className={btnPrimary}>I've saved it</button>}>
      <p className="text-sm text-ink-secondary">Copy it now and keep it somewhere safe. You won't be able to see it again.</p>
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
        <div className="font-mono text-xs text-ink-primary break-all select-all" data-testid="fresh-key">{fresh.key}</div>
      </div>
      <button onClick={copy} className={btnGhost}><M n={copied ? "check" : "content_copy"} c="text-sm" />{copied ? "Copied" : "Copy key"}</button>
      {fresh.rotated && <p className="text-xs text-ink-tertiary">The old key keeps working for 24 hours, so you have time to swap this one in.</p>}
    </Drawer>, document.body);
}
