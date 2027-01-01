import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import Shell, { M } from "./Shell";
import { useMe, NAV_PERM, NAV_PERM_ANY, navAllowed } from "../context/Me";
import { useAssets } from "../hooks/useAssets";
import { needsPermission } from "./permissionText";
import { buttonClass } from "./Button";
import { useTerminology } from "../lib/useTerminology";

// QA 12-13 P3/P4: the menu hides an area a role can't use, but typing its address used to open it
// anyway, with Save buttons that then failed. Wrap such a route in this: someone without the
// permission (the same code the menu and the API use, NAV_PERM) sees a plain page saying so.

/** The area's name, and the permission's name as the role editor shows it. */
const AREAS: Record<string, { area: string; perm: string; title?: string }> = {
  "/settings": { area: "Settings", perm: "Manage company settings" },
  "/finance": { area: "Finance", perm: "Use finance: invoices, payments, cash shifts” or both “View payroll calculation” and “Manage payroll runs and schedules" },
  "/cash": { area: "Cash", perm: "Use finance: invoices, payments, cash shifts" },
  "/reports": { area: "Reports", perm: "Run and export reports (incl. custom reports)" },
  "/clients": { area: "Contacts", perm: "View the contact info" },
  "/assets": { area: "Assets", perm: "View the asset info" },
  "/invoices": { area: "Invoices", perm: "View invoices" },
  "/inquiries": { area: "Inquiries", perm: "See inquiries" },
  "/chats": { area: "Chats", perm: "See customer chats" },
  "/sales": { area: "Sales", perm: "Create sales" },
  "/activity": { area: "the Activity log", title: "Activity log", perm: "Run and export reports (incl. custom reports)" },
};

export default function RequirePermission({ path, children }: { path: string; children: ReactNode }) {
  const { me, loading, can } = useMe();
  const assets = useAssets();
  const code = NAV_PERM[path] ?? NAV_PERM_ANY[path]?.[0];
  if (!code) return <>{children}</>;
  if (!me && loading) return <div className="p-10 text-ink-tertiary text-sm">Loading…</div>;
  const a = AREAS[path] || { area: "this page", perm: code };
  if (navAllowed(can, path)) return path !== "/assets" || assets ? <>{children}</> : <AssetsOff />;
  return <Closed name={a.title || a.area} icon="lock" title={`You don't have access to ${a.area}`} text={needsPermission(a.perm)} />;
}

/** The Assets page of a shop that keeps no items (Settings › Industry › Asset tracking). */
export function AssetsOff() {
  const { can } = useMe();
  const word = useTerminology().assets;
  return <Closed name={word} icon="info" title="Asset tracking is off"
    text={`This shop doesn't keep a list of ${word.toLowerCase()}. Nothing was deleted, and it all comes back when tracking is on again.`}
    settings={can("can_manage_settings") ? "/settings?section=industry" : undefined} />;
}

function Closed({ name, icon, title, text, settings }: { name: string; icon: string; title: string; text: string; settings?: string }) {
  return (
    <Shell title={name}>
      <div className="flex-1 overflow-y-auto grid place-items-center p-10">
        <div className="max-w-md rounded-2xl border border-slate-200 bg-white p-6">
          <M n={icon} c="text-lg text-ink-tertiary" />
          <h1 className="mt-2 text-base font-semibold text-ink-primary">{title}</h1>
          <p className="mt-1.5 text-sm text-ink-secondary">{text}</p>
          <div className="mt-5 flex gap-2">
            {settings && <Link to={settings} className={buttonClass("primary")}>Open Settings</Link>}
            <Link to="/" className={buttonClass(settings ? "secondary" : "primary")}>Go to Home</Link>
          </div>
        </div>
      </div>
    </Shell>
  );
}
