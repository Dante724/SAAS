// Settings registry — single source of truth for the Settings nav, the search
// index and the category grouping (build 144dy redesign). Kept separate from the
// 3,600-line SettingsHub so it is trivially unit-testable (see settingsRegistry.test.ts)
// and so the one data model drives nav + search without duplication.

import { FEATURES } from "../../lib/features";
import { permName } from "../../components/permissionText";

export type SectionId =
  | "general" | "billing" | "team" | "locations" | "statuses" | "checklists" | "forms"
  | "industry" | "pricing" | "finance" | "warehouses" | "directories"
  | "templates" | "feedback" | "public" | "notifications" | "integrations"
  | "ecommerce" | "sso" | "approvals" | "memberships" | "jobs";

const ALL_NAV: { id: SectionId; label: string; icon: string }[] = [
  { id: "general", label: "General", icon: "tune" },
  { id: "billing", label: "Billing & plan", icon: "credit_card" },
  { id: "team", label: "Team & roles", icon: "group" },
  { id: "locations", label: "Locations", icon: "storefront" },
  { id: "statuses", label: "Statuses", icon: "flag" },
  { id: "checklists", label: "Checklists", icon: "fact_check" },
  { id: "forms", label: "Forms & fields", icon: "fact_check" },
  { id: "industry", label: "Industry & assets", icon: "smartphone" },
  { id: "pricing", label: "Pricing", icon: "attach_money" },
  { id: "finance", label: "Finance & numbering", icon: "account_balance" },
  { id: "memberships", label: "Memberships", icon: "workspace_premium" },
  { id: "warehouses", label: "Inventory & warehouses", icon: "warehouse" },
  { id: "directories", label: "Directories", icon: "description" },
  { id: "templates", label: "Document templates", icon: "description" },
  { id: "feedback", label: "Customer feedback", icon: "reviews" },
  { id: "public", label: "Public pages", icon: "open_in_new" },
  { id: "notifications", label: "Notifications", icon: "notifications" },
  { id: "integrations", label: "Integrations", icon: "link" },
  { id: "ecommerce", label: "E-commerce", icon: "shopping_cart" },
  { id: "sso", label: "Single sign-on", icon: "lock" },
  { id: "approvals", label: "Approvals", icon: "fact_check" },
  { id: "jobs", label: "Job defaults", icon: "build" },
];

// E-commerce stays hidden until its sync is real (see lib/features).
export const NAV = ALL_NAV.filter((n) => n.id !== "ecommerce" || FEATURES.ecommerce);

export const CATS: { id: string; label: string; icon: string }[] = [
  { id: "workspace", label: "Workspace", icon: "tune" },
  { id: "workorders", label: "Work orders", icon: "flag" },
  { id: "money", label: "Money", icon: "payments" },
  { id: "inventory", label: "Inventory", icon: "warehouse" },
  { id: "comms", label: "Customers & comms", icon: "notifications" },
  { id: "connections", label: "Connections", icon: "link" },
];

export const SEC_CAT: Record<SectionId, string> = {
  general: "workspace", billing: "workspace", team: "workspace", locations: "workspace", sso: "workspace",
  statuses: "workorders", checklists: "workorders", forms: "workorders", industry: "workorders", approvals: "workorders", jobs: "workorders",
  pricing: "money", finance: "money", memberships: "money",
  warehouses: "inventory",
  public: "comms", notifications: "comms", templates: "comms", feedback: "comms", directories: "comms",
  integrations: "connections", ecommerce: "connections",
};

// keywords power search (so "invoice number", "reminder", "add tech" all land)
export const SEC_KW: Record<SectionId, string> = {
  general: "name timezone currency language region logo profile duplicate phone email keep old records sense teckli sense suggestions smart margin learning",
  billing: "billing plan subscription trial upgrade solo shop pro seats team members invoice card payment teckli",
  team: "staff employee invite role permission rbac mobile access payroll add tech person clock in out attendance time clock two-step 2fa sign-in devices",
  locations: "branch address hours location shop",
  sso: "sso saml oauth login security 2fa session single sign on",
  statuses: "status pipeline stage workflow color triggers invoice notification",
  checklists: "checklist diagnostic qa inspection steps",
  forms: "form custom field intake order type",
  industry: "asset device template vin imei serial category industry what you repair trade",
  jobs: "job defaults timer time tracking bill labour labor comments files photos private shown to customer visibility part arrived alerts waiting for parts",
  approvals: "approval discount refund threshold limit",
  pricing: "price rate labour labor tax vat discount price list",
  finance: "invoice number estimate numbering sequence prefix payment accounting quickbooks finance currency currencies exchange rate rounding round totals",
  warehouses: "inventory warehouse bin stock reorder moq supplier",
  public: "public online appointment booking page link branding slot window",
  notifications: "notification sms email reminder rule appointment status",
  templates: "template document estimate invoice receipt label print",
  feedback: "feedback review nps rating survey",
  memberships: "membership plan subscription member renewal recurring monthly yearly season grace lapse checkout offer",
  directories: "directory document export knowledge base files",
  integrations: "integration connect api webhook stripe quickbooks email",
  ecommerce: "ecommerce shop product sync online store shopify",
};

// Sections that only exist on a plan feature (hidden from nav and search otherwise; the server
// refuses the API anyway). Values are ProFeature codes from context/Me.
export const SEC_FEATURE: Partial<Record<SectionId, "sso" | "inventory" | "notification_rules">> = {
  sso: "sso", warehouses: "inventory", notifications: "notification_rules",
};

// Permission each section needs (any one of them opens it), the same codes its API checks.
// Everything not listed needs "Manage company settings". A section the role can't use is left out
// of the menu (owner 2026-12-17); a typed link to one explains why it won't open.
/** Any one of these opens the people, roles and commissions parts of Team & roles. */
export const TEAM_PERMS = ["can_manage_employees", "can_manage_roles", "can_manage_payroll"];
const SEC_PERM: Partial<Record<SectionId, string[]>> = {
  // people, roles, commissions; company settings opens only its sign-in and time clock tab
  team: [...TEAM_PERMS, "can_manage_settings"],
  checklists: ["can_manage_checklist_templates"],
  memberships: ["can_manage_membership_plans"],
  integrations: ["can_manage_settings", "can_manage_terminals"],             // card readers live here
};
const DEFAULT_PERM = ["can_manage_settings"];
/** The names the role editor shows for these codes. */
const PERM_LABEL: Record<string, string> = {
  can_manage_settings: "Manage company settings",
  can_manage_employees: "Manage employees",
  can_manage_roles: "Manage roles and permissions",
  can_manage_payroll: "Manage payroll runs and schedules",
  can_manage_checklist_templates: "Manage checklist templates",
  can_manage_membership_plans: "Set up membership plans and settings",
  can_manage_terminals: "Add and remove card readers",
};

export const sectionPerms = (id: string): string[] => SEC_PERM[id as SectionId] ?? DEFAULT_PERM;

/** Every permission that opens some part of Settings: holding any one of them lets you in. */
export const SETTINGS_AREA_PERMS: string[] = [...new Set([...DEFAULT_PERM, ...Object.values(SEC_PERM).flat()])];

/** Why a section won't open for this role (shown only for a typed link), or null when the role can use it. */
export function sectionLock(id: string, can: (code?: string) => boolean): string | null {
  const codes = sectionPerms(id);
  if (codes.some((c) => can(c))) return null;
  const names = codes.map((c) => permName(PERM_LABEL[c] || c));
  const list = names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}`;
  return `Needs the ${list} permission. Ask the owner to add it to your role.`;
}

/** The sections this role can open. Owner 2026-12-17: the rest are left out of Settings rather
 *  than shown locked; a direct link to one still explains why it won't open. */
export function openSections<T extends { id: string }>(nav: T[], can: (code?: string) => boolean): T[] {
  return nav.filter((n) => !sectionLock(n.id, can));
}

/** The setup guide is for whoever sets up the shop: its first step opens General, so a role that
 *  can't open General (a tech who only manages checklists) doesn't get the guide at all. */
export const canRunSetup = (can: (code?: string) => boolean): boolean => !sectionLock("general", can);

// Setup guide: each step is checked against real data (SetupChecklist loadSetupState), with a
// rough time to finish. `go` is the settings section to open, or an app route for actions.
export type SetupStep = { id: string; t: string; d: string; min: number; go: SectionId | `/${string}`; skippable?: boolean };
export const SETUP: SetupStep[] = [
  { id: "shop", t: "Add your shop details", d: "Name, phone and address for receipts and texts", min: 2, go: "general" },
  { id: "tax", t: "Set up sales tax", d: "So invoices charge the right tax", min: 2, go: "finance", skippable: true },
  { id: "team", t: "Invite your team", d: "Give each tech their own sign-in", min: 2, go: "team", skippable: true },
  { id: "payments", t: "Get paid online", d: "Card payments on invoices and the tracking page", min: 5, go: "integrations", skippable: true },
  { id: "texts", t: "Turn on text messages", d: "Customers get updates by text, not just email", min: 5, go: "integrations", skippable: true },
  { id: "booking", t: "Take bookings online", d: "Share a link customers can book from", min: 3, go: "public", skippable: true },
  { id: "first", t: "Check in your first repair", d: "Try the whole flow with a real job", min: 3, go: "/orders" },
];

/** Search the settings index by label + keywords. Empty query → no results. */
export function searchSections(query: string): typeof NAV {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  return NAV.filter((n) => n.label.toLowerCase().includes(q) || (SEC_KW[n.id] || "").includes(q));
}
