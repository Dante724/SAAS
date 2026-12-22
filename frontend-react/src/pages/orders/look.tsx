// Shared look for jobs: initials avatars, an icon per kind of item, and dates in plain words.
// Used by the Work orders list and the work order drawer so both read the same.
import { M } from "../../components/Shell";
import { hueText, tint } from "../../lib/tint";
import { useTeamPhoto } from "../../lib/teamPhotos";
import type { Order } from "./types";

// No red, amber or green: those mean status (overdue, waiting, done), and a customer must never look like one.
const AVATAR_HUES = ["#378ADD", "#185FA5", "#0E7490", "#475569", "#0F766E", "#64748B"];
// `personId`: an employee's id. When they have set a photo (lib/teamPhotos), it shows instead of
// their initials. Customers have no photos and pass only a name.
export function Avatar({ name, size = 28, personId }: { name?: string | null; size?: number; personId?: string | null }) {
  const photo = useTeamPhoto(personId);
  const n = (name || "").trim();
  if (photo) return <img src={photo} alt="" className="rounded-full object-cover flex-shrink-0 bg-slate-100" style={{ width: size, height: size }} />;
  if (!n) return <span className="rounded-full bg-slate-100 grid place-items-center text-ink-tertiary flex-shrink-0" style={{ width: size, height: size }}><M n="person" c="text-xs" /></span>;
  const hue = AVATAR_HUES[[...n].reduce((a, ch) => a + ch.charCodeAt(0), 0) % AVATAR_HUES.length];
  // Initials never go below 11px (the app's smallest text); a small avatar shows one letter so it fits.
  const ini = n.split(/\s+/).map((w) => w[0]).slice(0, size < 24 ? 1 : 2).join("").toUpperCase();
  return <span className="rounded-full grid place-items-center font-semibold flex-shrink-0 leading-none" style={{ width: size, height: size, background: tint(hue), color: hueText(hue), fontSize: Math.max(11, Math.round(size * 0.4)) }}>{ini}</span>;
}

const DEVICE_ICON: [RegExp, string][] = [[/phone|iphone|galaxy|pixel|oneplus/i, "smartphone"], [/ipad|tab/i, "devices"], [/mac|laptop|book/i, "laptop"],
  [/watch/i, "devices"], [/boat|marine|engine|outboard|yacht/i, "sailing"], [/car|truck|vehicle|auto/i, "directions_car"], [/bike|cycle/i, "pedal_bike"]];
export const deviceIcon = (d: Order["device"]) => {
  const t = `${d?.asset_type || ""} ${d?.brand || ""} ${d?.model || ""}`;
  return DEVICE_ICON.find(([re]) => re.test(t))?.[1] || "devices";
};

// "Today 9:00", "Tomorrow", "Wed 16 Oct" — plain words for the date column.
export function friendlyDate(iso?: string | null) {
  if (!iso) return null;
  const d = new Date(iso); const t = new Date(); t.setHours(0, 0, 0, 0);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const diff = Math.round((day.getTime() - t.getTime()) / 86400000);
  const time = d.getHours() || d.getMinutes() ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "";
  const name = diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : diff === -1 ? "Yesterday" : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  return `${name}${time && Math.abs(diff) <= 1 ? ` ${time}` : ""}`;
}
// Due date in words, red once it's past and the job is still open.
export function dueText(iso: string | null | undefined, open: boolean): [string, boolean] | null {
  if (!iso || !open) return null;
  const t = new Date(); t.setHours(0, 0, 0, 0);
  const d = new Date(iso); const late = d.getTime() < Date.now();
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const days = Math.round((day.getTime() - t.getTime()) / 86400000);
  if (late) return [days >= 0 ? "Due earlier today" : `${-days} day${days === -1 ? "" : "s"} late`, true];
  return [days === 0 ? "Due today" : days === 1 ? "Due tomorrow" : `Due in ${days} days`, false];
}
