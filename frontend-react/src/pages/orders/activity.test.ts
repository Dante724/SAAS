// The Activity panel's words and grouping, without rendering.
import { describe, it, expect } from "vitest";
import {
  byline, eventLine, foldRuns, foldSummary, groupDays, isEvent, messageTarget, standing, standingEntryId,
  type Activity, type ActivityEntry, type Waiting,
} from "./activity";

const money = (n: number) => `$${n.toFixed(2)}`;
const e = (id: string, kind: ActivityEntry["kind"], at: string, more: Partial<ActivityEntry> = {}): ActivityEntry =>
  ({ id, kind, at, who: "Priya Patel", by: "staff", text: null, ...more });
const NOW = new Date("2026-12-30T12:00:00Z");

describe("bylines", () => {
  it("names the person and how the message travelled", () => {
    expect(byline(e("1", "message_out", "2026-12-30T06:20:00Z", { channel: "sms" }))).toEqual({ lead: "To customer", rest: ", text by Priya Patel", strong: true });
    expect(byline(e("2", "message_in", "2026-12-30T06:35:00Z", { who: "Ananya Iyer" }))).toEqual({ lead: "Ananya Iyer", rest: " replied online", strong: false });
    expect(byline(e("3", "note", "2026-12-30T06:12:00Z", { audience: "team" })).rest).toBe(", team note");
    expect(byline(e("4", "note", "2026-12-30T06:12:00Z", { audience: "customer" })).rest).toBe(", note the customer can see");
    expect(byline(e("5", "notification", "2026-12-30T06:12:00Z", { who: null, channel: "email" }))).toEqual({ lead: "To customer", rest: ", automatic email", strong: true });
  });
});

describe("changes", () => {
  it("an automatic message that never went out is a one-line change with its reason", () => {
    const n = e("n", "notification", "2026-12-30T06:10:00Z", { who: null, channel: "email", delivery: { status: "skipped", reason: "Customer has no email on file" } });
    expect(isEvent(n)).toBe(true);
    expect(eventLine(n, money)).toBe("Automatic email not sent: customer has no email on file");
    expect(isEvent({ ...n, delivery: { status: "sent" } })).toBe(false);
  });

  it("folds four or more changes in a row, and leaves three alone", () => {
    const run = (n: number) => Array.from({ length: n }, (_, i) => e(`s${i}`, "event", `2026-12-29T03:4${9 - i}:00Z`, { text: `Change ${i}` }));
    expect(foldRuns(run(3)).map((r) => r.type)).toEqual(["entry", "entry", "entry"]);
    const folded = foldRuns([e("m", "note", "2026-12-29T05:00:00Z", { text: "hi" }), ...run(4)]);
    expect(folded.map((r) => r.type)).toEqual(["entry", "fold"]);
    expect(folded[1].type === "fold" && folded[1].entries).toHaveLength(4);
  });

  it("sums a fold up from its oldest change", () => {
    const list = [
      e("c", "event", "2026-12-29T03:45:00Z", { text: "Priority changed: Normal → High" }),
      e("b", "assignment", "2026-12-29T03:43:00Z", { role: "technician", person: "Priya Patel" }),
      e("a", "created", "2026-12-29T03:42:00Z", { text: "Work order created" }),
    ];
    expect(foldSummary(list, money)).toBe("Work order created, technician Priya Patel, 1 more change");
  });
  it("names changes to the job before automatic messages that didn't go out", () => {
    const list = [
      e("5", "assignment", "2026-12-29T03:45:00Z", { person: "Priya Patel", role: "technician" }),
      e("4", "event", "2026-12-29T03:44:00Z", { text: "Priority changed: Normal → High" }),
      e("3", "notification", "2026-12-29T03:43:00Z", { delivery: { status: "skipped", reason: "Customer has no email on file" } }),
      e("2", "created", "2026-12-29T03:42:00Z", { text: "Work order created" }),
    ];
    expect(foldSummary(list, money)).toBe("Work order created, technician Priya Patel, 2 more changes");
  });
});

describe("a finished job", () => {
  it("waits for nobody, whoever wrote last", () => {
    const w: Waiting = { on: "us", since: "2026-12-30T06:35:00Z", text: "Thanks!", who: "Ananya Iyer", direction: "in", channel: "online", delivered: null, finished: true };
    expect(standing(w, "Ananya", null, NOW)).toMatchObject({ head: "Last message", ours: false, foot: "Ananya replied online. This job is finished." });
  });
});

it("yesterday is the date before today, also after a 23-hour day", () => {
  const sunday: ActivityEntry = { id: "x", kind: "note", at: "2026-03-08T20:00:00Z", who: null, by: "staff", text: "n" };
  expect(groupDays([sunday], "America/New_York", new Date("2026-03-09T04:30:00Z"))[0].title).toBe("Yesterday");
});

describe("days", () => {
  it("cuts the list into Today, Yesterday and weekdays on the shop's clock", () => {
    const days = groupDays([
      e("1", "note", "2026-12-30T06:12:00Z", { text: "a" }),
      e("2", "note", "2026-12-29T19:00:00Z", { text: "b" }),   // 00:30 on the 30th in Kolkata
      e("3", "note", "2026-12-29T11:50:00Z", { text: "c" }),
      e("4", "note", "2026-12-27T11:50:00Z", { text: "d" }),
    ], "Asia/Kolkata", NOW);
    expect(days.map((d) => d.title)).toEqual(["Today", "Yesterday", "Sunday"]);
    expect(days[0].runs).toHaveLength(2);
    expect(days[2].date).toMatch(/27/);
  });
});

describe("the Waiting block", () => {
  const w = (more: Partial<Waiting>): Waiting => ({ on: "us", since: "2026-12-30T06:35:00Z", text: "Yes, please go ahead.", who: "Ananya Iyer", direction: "in", channel: "online", delivered: null, ...more });

  it("waits for us after the customer's reply", () => {
    const s = standing(w({}), "Ananya", "Asia/Kolkata", NOW);
    expect(s.head).toBe("Waiting for us");
    expect(s.ours).toBe(true);
    expect(s.foot).toBe("Ananya replied online. Nothing sent since.");
    expect(s.since).toMatch(/^since 12:05/);
  });

  it("waits for the customer after our delivered message, and for us when it wasn't delivered", () => {
    const out = w({ on: "customer", direction: "out", who: "Priya Patel", channel: "sms", delivered: true });
    expect(standing(out, "Ananya", null, NOW)).toMatchObject({ head: "Waiting for Ananya", ours: false, foot: "Text sent by Priya Patel. No reply yet." });
    expect(standing({ ...out, on: "us", delivered: false }, "Ananya", null, NOW)).toMatchObject({ head: "Waiting for us", foot: "Text by Priya Patel was not delivered." });
    expect(standing(out, null, null, NOW).head).toBe("Waiting for the customer");
  });

  it("names the list entry it already shows", () => {
    const a = { waiting: w({}), items: [e("feed:9", "message_in", "2026-12-30T06:35:00Z"), e("x", "note", "2026-12-30T06:35:00Z")] } as Activity;
    expect(standingEntryId(a)).toBe("feed:9");
    expect(standingEntryId({ ...a, waiting: null })).toBeNull();
  });
});

describe("where a message goes", () => {
  it("says text, email or the job page from what is on file", () => {
    expect(messageTarget({ name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: "+91-9777888999" }))
      .toMatchObject({ button: "Text Ananya", send: "Send text to Ananya", where: "Text to +91-9777888999" });
    expect(messageTarget({ name: "Ananya Iyer", first_name: "Ananya", channel: "sms", address: null }).where).toBe("Text to their mobile number");
    expect(messageTarget({ name: "Ananya Iyer", first_name: null, channel: "email", address: "a@example.com" }))
      .toMatchObject({ button: "Email Ananya Iyer", where: "Email to a@example.com", replyHint: null });
    expect(messageTarget({ name: "Ananya Iyer", first_name: "Ananya", channel: null, address: null }).where).toMatch(/job page/);
  });
});
