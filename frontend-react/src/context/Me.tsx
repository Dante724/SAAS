import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { setCurrencySymbol, symbolFor } from "../pages/orders/types";
import { getLocale } from "../i18n";
import { setLaborSpelling } from "../lib/labor";
import { SETTINGS_AREA_PERMS } from "../pages/settings/settingsRegistry";

// Global signed-in-user context — the React equivalent of legacy `App.me`.
// Boots once from /api/auth/me and exposes:
//   me      — the raw payload (permissions, currency, clock flags, mfa, …)
//   can()   — role permission check (deny-wins, default-allow; owner always true)
//   fmt()   — money formatting in the org currency
//   refresh — re-pull after a role/currency change so the UI updates live
export type Me = {
  id?: string; name?: string; email?: string; role?: string | null; org_name?: string | null;
  is_owner?: boolean; is_shop_owner?: boolean; permissions?: Record<string, boolean>; home_route?: string | null;
  currency?: string; currency_code?: string;
  country?: string | null;   // ISO alpha-2; decides "Labor" vs "Labour"
  clock_wo_enabled?: boolean; clock_attendance_enabled?: boolean;
  track_job_hours?: boolean; track_attendance?: boolean;
  mfa_enabled?: boolean; mfa_required?: boolean; email_verified?: boolean; has_photo?: boolean;
  pin_set?: boolean;   // Teckli Go payment PIN
  // PR C1: three-way rights. "approval" = allowed at the till with a manager's PIN; `permissions`
  // keeps saying only what this person may do outright.
  levels?: { sale_discount?: "allow" | "approval" | "deny"; sale_price?: "allow" | "approval" | "deny" };
  location_id?: string | null;
  // rp01: the reports and price levels this person's role is limited to (null = all of them)
  report_keys?: string[] | null; price_type_ids?: string[] | null;
  support?: { email?: string; url?: string };
  asset_tracking?: boolean;   // Settings › Industry: this shop keeps the items it works on
  several_items?: boolean;   // Settings › Industry: several items per job is on
  card_readers?: boolean;   // card readers switched on for this server (off by default)
  billing?: Billing | null;
  // Owner decision 7: the term ended (sub_end passed) and the shop is in its week of grace
  // (backend services/org_live.lapse_info). The owner sees a "renew" banner until grace_ends_at.
  subscription?: { lapsed: boolean; sub_end?: string | null; grace_ends_at?: string | null } | null;
};

// Tekly subscription (backend services/billing.py summary). `features` lists the plan features
// unlocked right now (all of them during the trial); `limits` are the plan's caps and included team members.
export type PlanId = "solo" | "shop" | "pro";
export type ProFeature =
  // Shop and up
  | "inventory" | "labels" | "time_clock" | "reports" | "notification_rules"
  // Pro
  | "purchase_orders" | "payroll" | "multi_location" | "ai_estimates" | "accounting_sync" | "sso" | "api_keys";
export type PlanLimits = { team_members: number; locations: number | null; jobs_per_month: number | null };
export type Billing = {
  status: string; plan: PlanId; effective_plan: PlanId; period: "month" | "year";
  billing_mode?: "stripe" | "custom";
  read_only: boolean; read_only_reason?: string | null;
  trial_ends_at?: string | null; trial_days_left?: number | null;
  features: ProFeature[]; limits?: PlanLimits | null;
  usage?: { team_members: number; locations: number; jobs_per_month: number };
  suggested_plan?: PlanId | null;
  price_locked_until?: string | null;
  extra_seats?: number; extra_seat_price?: number | null;
};

// Shop (4) and Pro (8) include a pool of team members; one more is billed as an extra seat. The
// sentence to confirm before adding someone, or null when adding is free (during the trial, inside
// the pool, or on Solo, which refuses it anyway).
export function extraSeatPrompt(me: Me | null): string | null {
  const b = me?.billing;
  const cap = b?.limits?.team_members;
  if (!b || b.status === "trial" || !b.extra_seat_price || cap == null || (b.usage?.team_members ?? 0) < cap) return null;
  return `Your plan includes ${cap} team members. Adding another costs $${b.extra_seat_price} a month, added to your next bill.`;
}

type Ctx = {
  me: Me | null;
  loading: boolean;
  can: (code?: string) => boolean;
  fmt: (n?: number) => string;
  refresh: () => Promise<void>;
};

const MeContext = createContext<Ctx>({ me: null, loading: true, can: () => true, fmt: (n) => `${n ?? 0}`, refresh: async () => {} });

export function useMe() { return useContext(MeContext); }

// The permission rule itself, as a pure function so it can be unit-tested without
// mounting the provider (which boots from /api/auth/me). deny-wins, default-allow:
// no code → allowed; before boot (me null) → allowed; owner → always; otherwise a
// permission is granted unless it is explicitly false.
export function canPerm(me: Me | null, code?: string): boolean {
  if (!code) return true;
  if (!me) return true;
  if (me.is_owner || me.is_shop_owner) return true;   // the server grants the shop owner everything
  return me.permissions?.[code] !== false;
}

// Is a Pro feature unlocked for this shop? Same rule the API enforces (403 otherwise). Before boot,
// or from a server without billing, nothing is hidden — the server still has the final say.
export function hasFeature(me: Me | null, feature: ProFeature): boolean {
  if (!me?.billing) return true;
  return me.billing.features.includes(feature);
}

export function useFeature(feature: ProFeature): boolean {
  return hasFeature(useMe().me, feature);
}

// Render children only when the shop's plan includes `feature`.
export function FeatureGate({ feature, children }: { feature: ProFeature; children: ReactNode }) {
  return useFeature(feature) ? <>{children}</> : null;
}

// Render children only if the role allows `perm` — the React equivalent of legacy
// `data-perm="code"` (deny-wins). Owners/absent-me see everything.
export function Gate({ perm, children }: { perm?: string; children: ReactNode }) {
  const { can } = useMe();
  return can(perm) ? <>{children}</> : null;
}

// F12: always replace the cached symbol with this shop's, derived from the code when /me sends
// none, so a symbol left from another shop never survives the boot.
export function applyMeCurrency(m: Pick<Me, "currency" | "currency_code">) {
  setCurrencySymbol(m.currency || symbolFor(m.currency_code) || undefined);
}

export function MeProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  async function refresh() {
    try {
      const m = await api.get<Me>("/auth/me");
      setMe(m);
      applyMeCurrency(m); // wire money() to the org currency
      setLaborSpelling(m.country, m.currency_code);  // "Labor" for US shops, "Labour" elsewhere
    } catch { /* keep prior me; unauthenticated flows are handled elsewhere */ }
    finally { setLoading(false); }
  }
  useEffect(() => { refresh(); }, []);

  // deny-wins, default-allow — identical rule to legacy App.can and the API's require_perm
  const can = (code?: string) => canPerm(me, code);
  const fmt = (n?: number) => `${me?.currency || symbolFor(me?.currency_code)}${(n ?? 0).toLocaleString(getLocale(), { maximumFractionDigits: 0 })}`;

  return <MeContext.Provider value={{ me, loading, can, fmt, refresh }}>{children}</MeContext.Provider>;
}


// Nav route → plan feature it needs (hidden on plans without it; the API refuses it anyway).
export const NAV_FEATURE: Record<string, ProFeature> = {
  "/inventory": "inventory",
  "/reports": "reports",
  "/timesheets": "time_clock",
  "/my-work": "time_clock",
};

// Nav route → permission that grants access to that area (mirrors legacy App.NAV_PERM).
export const NAV_PERM: Record<string, string> = {
  "/clients": "can_view_client_info",
  "/assets": "can_view_asset_info",
  // Same codes the API checks, so a page is never shown when its data is refused (or hidden while open).
  "/finance": "can_view_finance",
  "/invoices": "can_view_invoices",
  "/cash": "can_view_finance",
  "/reports": "can_view_reports",
  // Re-check 24 Dec 2026: a payroll-only role saw these and every action there was refused.
  "/inquiries": "can_view_leads",
  "/chats": "can_view_chats",
  "/sales": "can_create_sales",
};

// Areas any one of several permissions opens. Settings holds company settings, team, roles,
// checklists, card readers and more: someone who may use one part gets in, and the parts their
// role can't use are greyed there with the reason (settingsRegistry.sectionLock).
// The rights the Payroll tab needs, all of them: the server refuses its calculation and runs
// without either (QA 21 Dec 2026, H1: Manage payroll alone showed everyone's pay).
export const PAYROLL_PERMS = ["can_view_payroll", "can_manage_payroll"];
export const NAV_PERM_ANY: Record<string, string[]> = {
  "/settings": SETTINGS_AREA_PERMS,
  // Re-check 24 Dec 2026: own bulk changes (work orders, contacts, stock), or every change with View
  // reports. A role with none of these saw only "You don't have the right to see every change".
  "/activity": ["can_view_reports", "can_edit_tickets", "can_create_clients", "can_manage_inventory"],
};
// Areas a second set of rights also opens, when the role has every one of them.
// Owner 2026-12-17: someone with only payroll rights opens Finance and sees just its Payroll tab.
export const NAV_PERM_ALSO_ALL: Record<string, string[]> = {
  "/finance": PAYROLL_PERMS,
};

/** May this role open the area at `path`? One rule for the menu, the command bar and the route guard. */
export function navAllowed(can: (code?: string) => boolean, path: string): boolean {
  const also = NAV_PERM_ALSO_ALL[path];
  if (also && also.every((c) => can(c))) return true;
  const any = NAV_PERM_ANY[path];
  if (any) return any.some((c) => can(c));
  return can(NAV_PERM[path]);
}
