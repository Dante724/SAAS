import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { M } from "../../components/Shell";
import { Section, useCompanySections, type CompanyProps } from "./companySections";
import { useAssets } from "../../hooks/useAssets";

/* Company settings that sit on another page: the trade (Industry & assets), rounding (Finance &
   numbering), clocking in and two-step sign-in (Team & roles). */

const LEGACY: Record<string, string> = { generic: "general", device_repair: "mobile_phone", auto_repair: "auto", tool_repair: "tools", appliance_repair: "general" };

export function WhatYouRepair({ industries, ...props }: CompanyProps & { industries: [string, string][] }) {
  const { co } = props;
  const assets = useAssets();
  const { set, saveOf } = useCompanySections(props);
  // The list comes from the server's registry; the static one is a fallback if that call fails.
  const [tpls, setTpls] = useState<{ key: string; label: string; asset_label?: string; asset_label_plural?: string }[] | null>(null);
  useEffect(() => { api.get<any>("/settings/industry-template").then((r) => setTpls(r.templates || null)).catch(() => setTpls(null)); }, []);
  const tiles = tpls?.length
    ? tpls.map((t) => ({ key: t.key, name: t.label, noun: t.asset_label_plural || t.asset_label || "" }))
    : industries.map(([v, l]) => { const [name, noun] = l.split(" — "); return { key: v, name: name.replace(/^Generic$/, "Something else"), noun: noun || "" }; });
  const current = LEGACY[co.industry_template] || co.industry_template || "general";
  return (
    <Section title="What you repair" hint={assets ? "Sets the app's wording and starter brands. Existing jobs keep theirs." : "Sets the app's wording."} save={saveOf("industry")}>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
        {tiles.map(({ key: v, name, noun }) => {
          const on = current === v;
          return (
            <button key={v} type="button" onClick={() => set("industry_template", v)} aria-pressed={on}
              className={`relative text-left rounded-xl border p-3 transition-colors ${on ? "border-primary bg-primary/5 ring-2 ring-primary/15" : "border-slate-200 hover:border-slate-300 hover:bg-slate-50"}`}>
              {on && <span className="absolute top-2 right-2 w-5 h-5 rounded-full bg-primary text-white grid place-items-center"><M n="check" c="text-xs" /></span>}
              <span className="block text-xs font-semibold text-ink-primary pr-5">{name}</span>
              {noun && assets && <span className="block text-xs text-ink-tertiary">{noun}</span>}
            </button>
          );
        })}
      </div>
    </Section>
  );
}

export function RoundingCard(props: CompanyProps) {
  const { saveOf, sw } = useCompanySections(props);
  return <Section title="Rounding" save={saveOf("rounding")}>{sw("rounding_enabled", "Round invoice totals")}</Section>;
}

export function StaffClockAndSignIn(props: CompanyProps) {
  const { saveOf, sw } = useCompanySections(props);
  return (
    <div className="grid md:grid-cols-2 gap-4">
      <Section title="Time clock" save={saveOf("attendance")}>{sw("clock_attendance_enabled", "Clock in and out")}</Section>
      <Section title="Two-step sign-in" save={saveOf("twoStep")}>{sw("require_mfa", "Two-step sign-in for everyone")}</Section>
    </div>
  );
}
