// The shapes Home reads (backend contract: /api/home/*, /api/reports/home-feed, /api/sense/*).
// A field that is ABSENT means this person has no right to it: the block is left out.
// A value of null means there is nothing to measure yet. `{error: true}` fails one block alone.
export type Period = "today" | "7d" | "30d" | "month" | "custom";
export type Range = { period: Period; from?: string; to?: string };
export type P = { value: number | null; previous: number | null };
export type Failed = { error: true };
export type Block<T> = T | Failed;
export const failed = (b: unknown): b is Failed => !!b && typeof b === "object" && (b as Failed).error === true;

export type Common = { period: Period; from: string; to: string; previous: { from: string; to: string }; covers: "shop" | "branch" | "branches" | "own"; checked_at?: string };

export type SentenceData = {
  // direction null: too few jobs to compare, so only `next` is said.
  measure: "sales" | "jobs"; direction: "up" | "down" | "same" | null; change_pct: number | null; change: number; previous_exists: boolean;
  driver: { kind: "service" | "type"; name: string; key?: string } | null;
  next: { kind: "quotes" | "late" | "ready" | "overdue" | "part_waiting"; count: number; amount?: number; order_id?: string; label?: string; to: string } | null;
};
export type Unconverted = { code: string; symbol?: string; amount: number };
export type Measure = "sales" | "profit" | "jobs_finished";
export type Stage = { group: string; count: number; to: string };
export type Performance = {
  target?: Block<{ pct: number; /** Sales so far this month, as money. */ reached: number; target: number; to_go: number } | null>;
  on_time?: Block<P & { done: number; counted: number }>;
  hours_billed?: Block<P & { billed: number; clocked: number }>;
  estimates?: Block<P & { approved: number; counted: number }>;
  // watching: jobs still inside their 30 days, so the figure can still fall.
  first_time?: Block<P & { came_back: number; finished: number; previous_came_back?: number; watching?: number }>;
};
export type MyJob = { id: string; number: string; item: string; work?: string; customer?: string; stage: string; stage_label: string; due_at: string | null; late: boolean; urgent: boolean };
export type Overview = Common & {
  sentence?: Block<SentenceData | null>;
  measures?: Measure[];
  tabs?: (TabId | "mine")[];   // the tabs this person may open
  jobs?: Block<{ waiting_to_start: number; in_progress: number; ready: number; urgent: number; stages: Stage[]; open?: number; late?: number; waiting_label?: string }>;
  // to: the jobs that owe (their own "To collect" is the same number); jobs + without_job = amount.
  to_collect?: Block<{ amount: number; invoices: number; overdue_amount: number; overdue_invoices?: number; to?: string; jobs?: number; without_job?: number; not_invoiced?: { amount: number; jobs: number } }>;
  accounts?: Block<{ total: number; cash: number; bank: number; unconverted?: { code: string; amount: number }[] }>;
  performance?: Block<Performance>;
  watchdog_count?: number; drafts_count?: number;
  my_jobs?: Block<MyJob[]>;
};
export type Point = { date?: string; hour?: number; value: number };
export type Series = Common & {
  points: Point[]; previous_points: Point[]; total: number; previous_to_date: number | null; previous_total: number | null;
  forecast: { total: number; points: { date: string; total: number }[] } | null;
  // refunds: they took so much that the month would end below what it has already made. No number is given.
  forecast_reason: "not_this_month" | "too_early" | "not_enough_history" | "not_for_profit" | "refunds" | null;
  // Profit only: spending in a currency with no exchange rate, which the figure leaves out.
  unconverted?: Unconverted[];
  // Profit only, with one branch picked: spending of the period that belongs to no branch. 0 = none.
  shop_costs_left_out?: number;
  target: number | null;
  measure?: Measure; unit?: Unit;
  list_to?: string;   // jobs finished: the list of those jobs. Profit: Finance › Profit & loss on the same dates
};
/** What one point of a chart covers. A long custom range comes by the week. */
export type Unit = "hour" | "day" | "week";
export type Business = Common & {
  profit?: Block<{ value: number | null; previous: number | null; points: Point[]; previous_points: Point[]; unit?: Unit; unconverted?: Unconverted[]; shop_costs_left_out?: number; /** Finance › Profit & loss on the same dates: the same number to the cent. */ to?: string }>;
  // A fourth row "other" (with its own label) appears when the three don't add up to the total.
  sales_types?: Block<{ total: number; rows: { key: "labour" | "parts" | "counter" | "other"; label?: string; amount: number; share_pct: number | null; margin_pct?: number | null; to?: string }[] }>;
  // buckets + not_invoiced = total = To collect on Overview
  owed?: Block<{ total: number; overdue: number; invoices: number; overdue_invoices?: number; to?: string; jobs?: number; without_job?: number; not_invoiced?: { amount: number; jobs: number }; buckets: { key: "not_due" | "1_7" | "8_14" | "15_30" | "30_plus"; amount: number; invoices: number }[] }>;
  estimates?: Block<{ approved: number; waiting: number; declined: number; approved_pct: number | null; previous_pct: number | null; counted?: number }>;
  top_services?: Block<{ name: string; amount: number; jobs: number }[]>;
  jobs?: Block<{ weeks: { from: string; created: number; finished: number }[] }>;
};
export type Person = { id: string; name: string; open: number; late: number; finished: number; billed_hours?: number; clocked_hours?: number; sales?: number; turnaround_hours: number | null; came_back: number; /** Their open jobs. */ to?: string; /** The jobs they finished in the period. */ finished_to?: string };
export type Team = Common & {
  sentence?: Block<{ most_finished: { id: string; name: string; count: number } | null; came_back: { id: string; name: string; count: number } | null }>;
  people?: Block<Person[]>; unassigned?: { open: number; late: number; finished?: number; sales?: number; to?: string; finished_to?: string };
  report_to?: string;   // the Technician performance report for the same dates
  // Quality, in plain words: how long repairs take against the shop's usual range, and what holds late jobs up.
  repair_time?: Block<RepairTime | null>;
  held_up?: Block<{ late_jobs: number; reasons: { key: string; label: string; jobs: number; to?: string }[] } | null>;
  // Off until switched on: the last 8 weeks of billed against clocked hours (payroll right).
  hours_weeks?: Block<{ from: string; billed: number; clocked: number }[]>;
};
export type RepairTime = { average_days: number | null; previous_days: number | null; usual: { from: number; to: number } | null; points: { date: string; days: number; jobs: number }[]; unusual: { date: string; days: number; jobs?: number }[];
  // While `usual` is null: how much history there is against what the range needs.
  history?: { days: number; jobs: number; needed_days: number; needed_jobs: number } };
export type Mine = Common & {
  finished?: Block<P & { to?: string }>; points?: Block<Point[]>; previous_points?: Block<Point[]>; unit?: Unit;
  on_time?: Block<P & { done: number; counted: number }>; hours_billed?: Block<P & { billed: number; clocked: number }>;
  turnaround_hours?: Block<P>; came_back?: Block<P>; first_time?: Block<P & { came_back: number; finished: number }>;
};
export type FeedItem = { key: string; kind: string; icon: string; count: number; title: string; to: string; snoozed?: boolean };
export type Feed = { items: FeedItem[]; ok: boolean; checked_at?: string };
export type TabId = "overview" | "business" | "team";
