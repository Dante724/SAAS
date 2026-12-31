// The job's Activity panel: the shape of GET /orders/{id}/activity and the words built from it.
// Everything here is pure, so the day groups, the folded runs and every sentence are tested
// without rendering (activity.test.ts).
import { serverDate } from "../../lib/serverTime";
import { shopLocale } from "../../lib/shopTime";

export type Attachment = { url: string; name?: string | null; mime?: string | null; image: boolean };
export type Delivery = { status: "sent" | "failed" | "skipped" | "not_sent"; reason?: string | null; from_staff_phone?: boolean };
export type EntryKind = "message_in" | "message_out" | "notification" | "note" | "file" | "signature"
  | "status" | "created" | "assignment" | "payment" | "refund" | "event";

export type ActivityEntry = {
  id: string; kind: EntryKind; at: string; who: string | null; by: "staff" | "customer" | "auto"; text: string | null;
  channel?: string | null; delivery?: Delivery | null; label?: string | null; to?: string;
  audience?: "team" | "customer"; attachments?: Attachment[];
  status?: { from: string | null; from_name: string | null; to: string; to_name: string | null };
  amount?: number | null; method?: string | null; prepayment?: boolean; voided?: boolean;
  role?: "technician" | "manager"; person?: string | null; previous?: string | null;
};

export type Group = "messages" | "notes" | "status" | "payments" | "files";
export type Waiting = { on: "us" | "customer"; since: string; text: string | null; who: string | null;
  direction: "in" | "out"; channel: string | null; delivered: boolean | null; finished?: boolean };

export type Activity = {
  items: ActivityEntry[]; next_cursor: string | null; total: number; counts: Record<Group, number>;
  waiting: Waiting | null; unread: number;
  customer: { id?: string; name: string; first_name: string | null; channel: string | null; address: string | null;
    /** Each way this customer can be written to. */ channels?: { channel: string; address: string | null }[];
    /** They have a phone or an email, and asked for no messages on either. */ opted_out?: boolean } | null;
  can: { see_messages: boolean; message: boolean; note: boolean; mark_read: boolean };
};

export const GROUP_LABEL: Record<Group, string> = {
  messages: "Messages", notes: "Notes", status: "Status changes", payments: "Payments", files: "Files",
};
export const GROUPS = Object.keys(GROUP_LABEL) as Group[];

const EVENT_KINDS: EntryKind[] = ["status", "created", "assignment", "payment", "refund", "event"];
/** An automatic message that never went out: one line saying so, not a message nobody received. */
export const unsentAutomatic = (e: ActivityEntry) => e.kind === "notification" && !!e.delivery && e.delivery.status !== "sent";
/** A one-line change (status, assignment, payment), as opposed to something a person wrote. */
export const isEvent = (e: ActivityEntry) => EVENT_KINDS.includes(e.kind) || unsentAutomatic(e);

type Money = (n: number) => string;
const lowerFirst = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
const words = (s?: string | null) => (s || "").replace(/[_-]+/g, " ").trim().toLowerCase();

/** "text", "email", "WhatsApp": how a message travelled, in the words the shop uses. */
export function channelWord(channel?: string | null): string {
  if (channel === "sms") return "text";
  if (channel === "whatsapp") return "WhatsApp";
  if (channel === "email") return "email";
  return "message";
}
const repliedHow = (channel?: string | null) => (channel === "sms" ? "by text" : channel === "whatsapp" ? "on WhatsApp" : channel === "email" ? "by email" : "online");
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The line above something a person wrote: who, then how. `strong` leads in the darkest ink. */
export function byline(e: ActivityEntry): { lead: string; rest: string; strong: boolean } {
  const by = e.who ? ` by ${e.who}` : "";
  switch (e.kind) {
    case "message_out":
      return { lead: "To customer", rest: e.channel ? `, ${channelWord(e.channel)}${by}` : by ? `,${by}` : "", strong: true };
    case "notification":
      return { lead: "To customer", rest: `, automatic ${channelWord(e.channel)}`, strong: true };
    case "message_in":
      return { lead: e.who || "Customer", rest: ` replied ${repliedHow(e.channel)}`, strong: false };
    case "file": {
      const what = e.attachments?.[0]?.image ? "photo" : "file";
      const seen = e.audience === "customer" ? " the customer can see" : "";
      return e.who ? { lead: e.who, rest: `, ${what}${seen}`, strong: false } : { lead: capital(what), rest: seen, strong: false };
    }
    case "signature":
      return e.who ? { lead: e.who, rest: ", signature", strong: false } : { lead: "Signature", rest: "", strong: false };
    default: {
      const what = e.audience === "customer" ? "note the customer can see" : "team note";
      return e.who ? { lead: e.who, rest: `, ${what}`, strong: false } : { lead: capital(what), rest: "", strong: false };
    }
  }
}

/** A change as one plain line. The status row draws its own (the new status is emphasised). */
export function eventLine(e: ActivityEntry, money: Money): string {
  switch (e.kind) {
    case "status":
      return e.status?.from_name ? `${e.status.from_name} to ${e.status.to_name || words(e.status.to)}` : `Status ${e.status?.to_name || words(e.status?.to)}`;
    case "assignment": {
      const role = e.role === "manager" ? "Manager" : "Technician";
      return e.person ? `${role} ${e.person}` : `${role} removed`;
    }
    case "notification":
      return `Automatic ${channelWord(e.channel)} not sent${e.delivery?.reason ? `: ${lowerFirst(e.delivery.reason)}` : ""}`;
    case "payment":
    case "refund": {
      if (e.amount == null) return e.text || "";
      // The same words as the Billing tab. "refund" as a method only says no cash drawer was open.
      const what = e.kind === "refund" ? "Payout" : e.prepayment ? "Prepayment" : "Payment";
      const how = e.method && e.method !== "refund" ? `, ${words(e.method)}` : "";
      return `${what} ${money(e.amount)}${how}${e.voided ? ", cancelled" : ""}${e.text ? `. ${e.text}` : ""}`;
    }
    default:
      return e.text || "";
  }
}

/** Who made a change, in lighter words after it. */
export const eventBy = (e: ActivityEntry) => (e.who ? `by ${e.who}` : "");

export type Run = { type: "entry"; entry: ActivityEntry } | { type: "fold"; id: string; entries: ActivityEntry[] };
export type Day = { key: string; title: string; date: string; runs: Run[] };

export const FOLD_FROM = 4;

/** Entries of one day, newest first: four or more changes in a row become one folding line. */
export function foldRuns(entries: ActivityEntry[]): Run[] {
  const out: Run[] = [];
  let run: ActivityEntry[] = [];
  const flush = () => {
    if (run.length >= FOLD_FROM) out.push({ type: "fold", id: run[run.length - 1].id, entries: run });
    else run.forEach((entry) => out.push({ type: "entry", entry }));
    run = [];
  };
  for (const e of entries) {
    if (isEvent(e)) { run.push(e); continue; }
    flush();
    out.push({ type: "entry", entry: e });
  }
  flush();
  return out;
}

/** The closed line of a fold: two changes, then how many more. It names what matters most for the
    job first (created, who has it, status), and automatic messages that didn't go out last. */
const NAMED_FIRST: ActivityEntry["kind"][] = ["created", "assignment", "status"];
const nameRank = (e: ActivityEntry) => (e.kind === "notification" ? 9 : NAMED_FIRST.includes(e.kind) ? NAMED_FIRST.indexOf(e.kind) : 5);
export function foldSummary(entries: ActivityEntry[], money: Money): string {
  const oldestFirst = [...entries].reverse().sort((x, y) => nameRank(x) - nameRank(y)).slice(0, 2);
  // The reason an automatic message wasn't sent is in the open list; the closed line stays short.
  const [a, b] = oldestFirst.map((e) => (e.kind === "notification" ? eventLine({ ...e, delivery: { status: "skipped" } }, money) : eventLine(e, money)));
  const more = entries.length - 2;
  // Free text keeps its capital (it may be a name) unless it opens with one of our own field names.
  const keep = oldestFirst[1].kind === "status" || (oldestFirst[1].kind === "event" && !/^(Priority|Amount|Booked|Due|Deposit|Customer)\b/.test(b));
  const second = keep ? b : lowerFirst(b);
  return `${a}, ${second}, ${more} more ${more === 1 ? "change" : "changes"}`;
}

const dayOf = (d: Date, tz: string | null) => d.toLocaleDateString("en-CA", tz ? { timeZone: tz } : undefined);

export function timeOf(iso: string, tz: string | null): string {
  const d = serverDate(iso);
  return d ? d.toLocaleTimeString(shopLocale() ?? [], { hour: "numeric", minute: "2-digit", ...(tz ? { timeZone: tz } : {}) }) : "";
}

/** "12:05 PM" today, "Dec 28, 5:20 PM" before that. */
export function sinceOf(iso: string, tz: string | null, now: Date = new Date()): string {
  const d = serverDate(iso);
  if (!d) return "";
  if (dayOf(d, tz) === dayOf(now, tz)) return timeOf(iso, tz);
  return d.toLocaleString(shopLocale() ?? [], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", ...(tz ? { timeZone: tz } : {}) });
}

/** Newest-first entries cut into days on the shop's clock: Today, Yesterday, then the weekday. */
export function groupDays(entries: ActivityEntry[], tz: string | null, now: Date = new Date()): Day[] {
  const zone = tz ? { timeZone: tz } : {};
  const today = dayOf(now, tz);
  // The date before today's, from the date itself: a day with a clock change isn't 24 hours long.
  const [y, m, d0] = today.split("-").map(Number);
  const yesterday = new Date(Date.UTC(y, m - 1, d0 - 1)).toISOString().slice(0, 10);
  const days: { key: string; at: Date; entries: ActivityEntry[] }[] = [];
  for (const e of entries) {
    const d = serverDate(e.at);
    if (!d) continue;
    const key = dayOf(d, tz);
    const last = days[days.length - 1];
    if (last && last.key === key) last.entries.push(e);
    else days.push({ key, at: d, entries: [e] });
  }
  const thisYear = now.toLocaleDateString("en-CA", { year: "numeric", ...zone });
  return days.map(({ key, at, entries: list }) => {
    const sameYear = key.startsWith(thisYear);
    const date = at.toLocaleDateString(shopLocale() ?? [], { weekday: "short", month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }), ...zone });
    const title = key === today ? "Today" : key === yesterday ? "Yesterday" : at.toLocaleDateString(shopLocale() ?? [], { weekday: "long", ...zone });
    return { key, title, date, runs: foldRuns(list) };
  });
}

export type Standing = { head: string; ours: boolean; since: string; quote: string; foot: string };

/** The "Waiting for" block: who has the last word, what it was, and what happened since. */
export function standing(w: Waiting, firstName: string | null, tz: string | null, now: Date = new Date()): Standing {
  const them = firstName || "the customer";
  const sent = capital(channelWord(w.channel));
  const last = w.direction === "in" ? `${capital(them)} replied ${repliedHow(w.channel)}.` : `${sent}${w.who ? ` by ${w.who}` : ""}${w.delivered === false ? " was not delivered." : "."}`;
  const base = { since: `since ${sinceOf(w.since, tz, now)}`, quote: w.text || "" };
  if (w.finished) return { ...base, since: sinceOf(w.since, tz, now), head: "Last message", ours: false, foot: `${last} This job is finished.` };
  if (w.direction === "in") return { ...base, head: "Waiting for us", ours: true, foot: `${last} Nothing sent since.` };
  if (w.delivered === false) return { ...base, head: "Waiting for us", ours: true, foot: last };
  return { ...base, head: `Waiting for ${them}`, ours: false, foot: `${sent} sent${w.who ? ` by ${w.who}` : ""}. No reply yet.` };
}

/** The message the "Waiting for" block already shows in full, so the list doesn't repeat it. */
export function standingEntryId(a: Activity): string | null {
  if (!a.waiting) return null;
  const kind = a.waiting.direction === "in" ? "message_in" : "message_out";
  return a.items.find((e) => e.kind === kind && e.at === a.waiting!.since)?.id ?? null;
}

/** What the composer says about where a message goes. */
export function messageTarget(c: NonNullable<Activity["customer"]>): { button: string; send: string; where: string; replyHint: string | null } {
  const name = c.first_name || c.name;
  if (c.channel === "email") return { button: `Email ${name}`, send: `Send email to ${name}`, where: `Email to ${c.address || "their email address"}`, replyHint: null };
  if (c.channel === "sms" || c.channel === "whatsapp") {
    const w = c.channel === "sms" ? "Text" : "WhatsApp";
    return { button: `${w} ${name}`, send: `Send ${w === "Text" ? "text" : w} to ${name}`, where: `${w} to ${c.address || "their mobile number"}`,
      replyHint: c.channel === "sms" ? "If they text back, the reply goes to Chats." : "If they reply, it goes to Chats." };
  }
  return { button: `Message ${name}`, send: `Send to ${name}`, where: `Shown on their job page. ${c.opted_out ? "They asked not to get texts or emails." : "No mobile number or email on file."}`, replyHint: null };
}
