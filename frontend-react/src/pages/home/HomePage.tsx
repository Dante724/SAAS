import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { hasFeature, useMe } from "../../context/Me";
import EmptyState from "../../components/EmptyState";
import { shopToday, useShopTz } from "../../lib/shopTime";
import HomeHeader from "./HomeHeader";
import Sentence from "./Sentence";
import SalesChart, { type ChartMode } from "./SalesChart";
import NeedsYou, { OwnJobs, type Extra, type Moved, type SnoozeActs } from "./NeedsYou";
import Performance, { ringSpecs, ringsFailed } from "./Performance";
import Figures from "./Figures";
import { CardSkeleton, EstimatesCard, JobsCard, OwedCard, ProfitCard, TopServicesCard, TypesCard } from "./BusinessCards";
import TeamTable, { HeldUpCard, HoursWeeksCard, RepairTimeCard } from "./TeamTable";
import { MyChart, MyJobs, MyRings } from "./TechnicianView";
import { StagesCard, TechniciansCard } from "./Extras";
import CustomizeDrawer from "./CustomizeDrawer";
import ReviewPanel, { type ReviewTab } from "./ReviewPanel";
import BriefPanel, { type Brief } from "./BriefPanel";
import { BlockFailed, Card } from "./parts";
import { cachedLayout, customizedPatch, isShown, loadLayout, ordered, patchLayout, snoozePatch, snoozeUntil, type Layout, type LayoutPatch } from "./layout";
import { packRows } from "./pack";
import { useLoad } from "./useLoad";
import { feedTitle, nextLine, overviewSentence, periodWords, teamSentence } from "./words";
import { failed, type Business, type Feed, type Measure, type Mine, type Overview, type Range, type Series, type TabId, type Team } from "./types";

const CreateOrderDrawer = lazy(() => import("../orders/CreateOrderDrawer"));
type Tab = TabId | "mine" | "my_work";

/** The query every Home request carries: the period (and the dates of a custom one). The branch is added by the picker. */
export function rangeQuery(r: Range): string | null {
  if (r.period !== "custom") return `period=${r.period}`;
  if (!r.from || !r.to || r.from > r.to) return null;   // half-picked dates ask for nothing
  return `period=custom&from=${r.from}&to=${r.to}`;
}
/** The shop's monthly target in an Overview answer: a number, null when none is set, undefined when
 *  the answer doesn't say (one location is picked, no right to it, or that block failed). */
export function targetOf(o: Overview | null | undefined): number | null | undefined {
  const p = o?.performance;
  if (!p || failed(p) || !("target" in p) || failed(p.target)) return undefined;
  return p.target ? p.target.target : null;
}
/** The chart is as tall as the window allows, so Overview fits 1440x900 and 1280x720 without scrolling. */
function useChartHeight() {
  // A phone gets a low chart so the figures under it are about a screen and a half away at most.
  const calc = () => (typeof window === "undefined" ? 260 : window.innerWidth < 640 ? 168 : Math.max(170, Math.min(340, window.innerHeight - 490)));
  const [h, setH] = useState(calc);
  useEffect(() => { const on = () => setH(calc()); window.addEventListener("resize", on); return () => window.removeEventListener("resize", on); }, []);
  return h;
}
const SPAN = { 1: "lg:col-span-1", 2: "lg:col-span-2", 3: "lg:col-span-3" } as const;

export default function HomePage() {
  const { me, can } = useMe();
  const navigate = useNavigate();
  const tz = useShopTz();
  const owner = !!(me?.is_owner || me?.is_shop_owner);
  // This browser's copy of the layout is this person's own (their id is in its name).
  const uid = me?.id || "";
  const [layout, setLayout] = useState<Layout>(() => cachedLayout(uid));
  const [range, setRange] = useState<Range>(() => ({ period: cachedLayout(uid).period || "month" }));
  const [tab, setTab] = useState<Tab>(() => { const t = cachedLayout(uid).tab; return t === "business" || t === "team" ? t : "overview"; });
  const touched = useRef(false);
  // The saved layout from the server wins over the local copy, unless the person already changed
  // something here. A layout with no tab or period of its own opens on Overview, this month.
  // Until it has been read, nothing may be saved over it: Customize waits, and says so when it can't be read.
  const [saved, setSaved] = useState<"loading" | "ok" | "failed">("loading");
  const askLayout = useCallback(() => {
    setSaved((s) => (s === "ok" ? s : "loading"));
    return loadLayout(uid).then((l) => {
      setLayout(l); setSaved("ok");
      if (!touched.current) { setRange({ period: l.period || "month" }); setTab(l.tab === "business" || l.tab === "team" || l.tab === "mine" ? l.tab : "overview"); }
    }, () => { setSaved((s) => (s === "ok" ? s : "failed")); /* the local copy stays on screen */ });
  }, [uid]);
  useEffect(() => { askLayout(); }, [askLayout]);
  // A save is one change: the server merges it into what it holds and answers with the whole layout.
  const changeLayoutHere = useCallback(async (patch: LayoutPatch) => { const l = await patchLayout(patch, uid); setLayout(l); setSaved("ok"); return l; }, [uid]);

  // Tabs a role has nothing in are not there at all.
  const q = rangeQuery(range);
  const forTab = (t: Tab, ok = true) => (tab === t && ok && q ? q : null);

  const overview = useLoad<Overview>(forTab("overview") && `overview|${q}`, () => api.get(`/home/overview?${q}`));
  const o = overview.data;
  // What the first answer said about this person stays known on the other tabs (their answers don't repeat it).
  const [known, setKnown] = useState<{ tabs?: Overview["tabs"]; own: boolean; counts: { watchdog?: number; drafts?: number } } | null>(null);
  useEffect(() => { if (o) setKnown((k) => (k && k.own === (o.covers === "own") && String(k.tabs) === String(o.tabs) && k.counts.watchdog === o.watchdog_count && k.counts.drafts === o.drafts_count ? k : { tabs: o.tabs, own: o.covers === "own", counts: { watchdog: o.watchdog_count, drafts: o.drafts_count } })); }, [o]);
  // The shop's monthly target, as last heard: a number, null for none, undefined while not known.
  const [target, setTarget] = useState<number | null | undefined>(undefined);
  useEffect(() => { const t = targetOf(o); if (t !== undefined) setTarget(t); }, [o]);
  const own = o ? o.covers === "own" : !!known?.own, serverTabs = o?.tabs || known?.tabs;
  // The server says which tabs this person may open. Until its first answer the rights decide, so a
  // tab remembered from last time opens straight away.
  const mayBusiness = !!me && (serverTabs ? serverTabs.includes("business") : can("can_view_finance"));
  const mayTeam = !!me && (serverTabs ? serverTabs.includes("team") : can("can_view_reports"));
  // Someone who sees only their own jobs has their numbers on Overview already.
  // My numbers is for people who do jobs: the server lists "mine" only for them.
  const mayMine = !!me && !own && (serverTabs ? serverTabs.includes("mine") : tab === "mine");
  const tabs = useMemo(() => {
    const t: { id: Tab; label: string }[] = [{ id: "overview", label: "Overview" }];
    if (own) { if (hasFeature(me, "time_clock")) t.push({ id: "my_work", label: "My work" }); return t; }
    if (mayBusiness) t.push({ id: "business", label: "Business" });
    if (mayTeam) t.push({ id: "team", label: "Team" });
    if (mayMine) t.push({ id: "mine", label: "My numbers" });
    return t;
  }, [own, mayBusiness, mayTeam, mayMine, me]);
  useEffect(() => { if (me && !tabs.some((t) => t.id === tab)) setTab("overview"); }, [tabs, tab, me]);

  const measures = useMemo(() => o?.measures || [], [o]);
  const [measure, setMeasure] = useState<Measure>("sales");
  const chosen = measures.includes(measure) ? measure : measures[0];
  const [mode, setMode] = useState<ChartMode>("running");
  const show = (id: string) => isShown(layout, id);
  const chartOn = !own && show("chart") && !!chosen;
  const series = useLoad<Series>(forTab("overview", chartOn) && `series|${q}|${chosen}`, () => api.get(`/home/series?measure=${chosen}&${q}`));
  const feed = useLoad<Feed>(tab === "overview" ? "feed" : null, () => api.get<Feed>("/reports/home-feed").then((f) => ({ ...f, items: (f.items || []).map((it) => ({ ...it, title: feedTitle(it) })) })));
  const [briefOpen, setBriefOpen] = useState(false);
  const brief = useLoad<Brief>(tab === "overview" && (o || briefOpen) ? "brief" : null, () => api.get("/sense/brief?watchdog=false"));
  const bizExtras = ["top_services", "jobs"].filter(show);
  const business = useLoad<Business>(forTab("business", mayBusiness) && `business|${q}|${bizExtras}`, () => api.get(`/home/business?${q}${bizExtras.length ? `&extras=${bizExtras.join(",")}` : ""}`));
  const teamOnOverview = tab === "overview" && !own && mayTeam && show("technicians") && !!q;
  const weeksOn = tab === "team" && show("hours_weeks");
  const team = useLoad<Team>(((tab === "team" && mayTeam && q) || teamOnOverview) ? `team|${q}|${weeksOn}` : null, () => api.get(`/home/team?${q}${weeksOn ? "&extras=hours_weeks" : ""}`));
  const mine = useLoad<Mine>((forTab("overview", own) || forTab("mine", mayMine)) && `mine|${q}`, () => api.get(`/home/mine?${q}`));

  const [customize, setCustomize] = useState(false), [review, setReview] = useState<ReviewTab | null>(null), [creating, setCreating] = useState(false);
  // Customize opened where Overview was never asked (Home opened on Business): ask for the target then.
  const targetAsk = useLoad<Overview>(customize && owner && !own && target === undefined && tab !== "overview" ? "target" : null, () => api.get("/home/overview?period=month"));
  useEffect(() => { const t = targetOf(targetAsk.data); if (t !== undefined) setTarget(t); }, [targetAsk.data]);
  const targetLoading = target === undefined && (tab === "overview" ? overview.loading : targetAsk.loading);

  // Needs you: what was just put away or brought back here shows at once; then the list is asked
  // for again, and once the server's answer says the same it is the server's word that counts.
  const [moved, setMoved] = useState<Moved>({});
  useEffect(() => { const f = feed.data; if (f) setMoved((m) => { const left = Object.fromEntries(Object.entries(m).filter(([k, v]) => f.items.some((it) => it.key === k && it.snoozed !== v.away))); return Object.keys(left).length === Object.keys(m).length ? m : left; }); }, [feed.data]);
  const feedRefresh = feed.refresh;
  const acts: SnoozeActs = useMemo(() => ({
    moved,
    onSnooze: async (it, how) => {
      const l = await changeLayoutHere(snoozePatch(it, how));
      const s = l.snooze?.[it.key];
      setMoved((m) => ({ ...m, [it.key]: { away: true, count: it.count, until: s && "until" in s ? s.until : how === "never" ? undefined : snoozeUntil(how, new Date(), tz) } }));
      feedRefresh();
    },
    onBack: async (key) => { await changeLayoutHere({ snooze: { [key]: null } }); setMoved((m) => ({ ...m, [key]: { away: false, count: 0 } })); feedRefresh(); },
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [moved, tz, uid, feedRefresh]);

  // Home left open: when the shop's day changes, everything on it is asked for again, quietly.
  // Nothing moves and an open panel stays open; the new numbers take the old ones' place.
  const [, setDay] = useState("");
  const loads = useRef<{ refresh: () => void }[]>([]);
  loads.current = [overview, series, feed, brief, business, team, mine];
  useEffect(() => {
    if (!tz) return;
    let was = shopToday(tz);
    const t = setInterval(() => {
      const now = shopToday(tz);
      if (now === was) return;
      was = now; setDay(now);   // "today" on screen moves on too
      if (document.visibilityState !== "hidden") loads.current.forEach((l) => l.refresh());
    }, 30_000);
    return () => clearInterval(t);
  }, [tz]);
  const chartH = useChartHeight();
  const pickTab = (t: Tab) => { if (t === "my_work") { navigate("/my-work"); return; } touched.current = true; setTab(t); };
  const pickRange = (r: Range) => {
    touched.current = true;
    // Custom dates start on this month so far, on the shop's own calendar.
    if (r.period === "custom" && !r.from && !r.to) { const today = tz ? shopToday(tz) : new Date().toISOString().slice(0, 10); r = { ...r, from: `${today.slice(0, 8)}01`, to: today }; }
    setRange(r);
  };

  const extras: Extra[] = [];
  if (owner && o?.watchdog_count) extras.push({ key: "watchdog", count: o.watchdog_count });
  if (o?.drafts_count) extras.push({ key: "drafts", count: o.drafts_count });
  // The panel's tabs go by what was last heard, so a refresh that fails doesn't close an open panel.
  const counts = o ? { watchdog: o.watchdog_count, drafts: o.drafts_count } : known?.counts || {};
  const reviewTabs: ReviewTab[] = [...(owner && counts.watchdog != null ? ["watchdog" as const] : []), ...(counts.drafts != null ? ["drafts" as const] : [])];
  const sentence = o?.sentence && !failed(o.sentence) ? o.sentence : null;
  const briefOn = !!brief.data?.enabled;
  const dates = o ? { from: o.from, to: o.to } : {};

  // Which blocks this person's rights allow at all (for Customize): money blocks need the money right.
  const allowed = (id: string) => {
    if (own) return ["sentence", "needs", "my_jobs", "my_rings", "my_chart"].includes(id);
    if (id === "my_jobs") return false;
    if (id === "my_rings" || id === "my_chart") return mayMine;
    if (id === "accounts") return can("can_view_finance") && can("can_view_balance");
    if (id === "technicians") return mayTeam;
    if (id === "hours_weeks") return can("can_view_payroll");
    return true;
  };

  /** What the top of Overview says. With too few jobs to compare (direction null) only the next thing
   *  to do is said; with nothing at all to say the line is calm, never an empty space. */
  function said(mine: boolean): { text: string | null; sub?: string; subTo?: string | null; textTo?: string | null } {
    if (!o || failed(o.sentence)) return { text: null };
    const next = sentence?.next ? nextLine(sentence.next) : undefined;
    if (sentence && sentence.direction != null) return { text: overviewSentence(sentence, range.period, mine), sub: next, subTo: sentence.next?.to };
    if (next) return { text: next, textTo: sentence?.next?.to };
    return { text: mine ? `Nothing needs you ${periodWords(range.period).now === "today" ? "right now" : "yet"}. Your numbers show here as you finish jobs.` : `Nothing to report yet ${periodWords(range.period).now}. Your numbers show here as jobs come in.` };
  }

  function mineBody() {
    // "None finished" is said only when the server counted and found none: a count that failed is not a zero.
    const m = mine.data, done = m && !failed(m.finished) ? m.finished : null;
    const none = !!m && !mine.error && !failed(m.finished) && !failed(m.points) && !ringsFailed(m) && !done?.value && !done?.previous;
    if (none) return <Card label="My numbers" className="px-5 py-6 text-sm text-ink-secondary">No jobs with your name on them were finished {periodWords(range.period).now}. Your own numbers show here once one is.</Card>;
    return (
      <div className="grid items-start gap-3.5 lg:grid-cols-3">
        {show("my_chart") && <div className="min-w-0 lg:col-span-2"><MyChart load={mine} /></div>}
        {show("my_rings") && <div className={`min-w-0 ${show("my_chart") ? "" : "lg:col-span-3"}`}><MyRings load={mine} /></div>}
      </div>
    );
  }

  function overviewBody() {
    const loading = overview.loading && !o;
    if (own) {
      return (
        <>
          {show("sentence") && <Sentence loading={loading} error={overview.error} onRetry={overview.reload} {...said(true)} onBrief={briefOn ? () => setBriefOpen(true) : undefined} />}
          <div className="grid items-start gap-3.5 lg:grid-cols-3">
            {(show("my_jobs") || show("my_chart")) && <div className="grid gap-3.5 lg:col-span-2">
              {show("my_jobs") && (overview.error ? <Card label="My jobs today"><BlockFailed what="Your jobs" onRetry={overview.reload} /></Card> : <MyJobs jobs={o?.my_jobs} loading={loading} onRetry={overview.reload} />)}
              {show("my_chart") && <MyChart load={mine} />}
            </div>}
            <div className={`grid content-start gap-3.5 ${show("my_jobs") || show("my_chart") ? "" : "lg:col-span-3 lg:grid-cols-2"}`}>
              <NeedsYou load={feed} layout={layout} acts={acts} extras={[]} onExtra={() => {}} />
              {show("my_rings") && <MyRings load={mine} />}
            </div>
          </div>
        </>
      );
    }
    const perf = o?.performance, has = {
      chart: chartOn || ((loading || overview.error) && show("chart") && can("can_view_reports")),
      needs: true,
      // A shop with nothing to measure yet has no rings: the block is left out and the rest close up.
      performance: show("performance") && (loading || overview.error || failed(perf) || (!!perf && (ringSpecs(perf, range.period, dates).length > 0 || ringsFailed(perf) > 0))),
      figures: show("figures") && (loading || overview.error || o?.jobs !== undefined || o?.to_collect !== undefined),
      stages: show("stages") && !!o, technicians: teamOnOverview,
    } as Record<string, boolean>;
    const wide: Record<string, boolean> = { chart: true, performance: true };
    const rows = packRows(ordered(layout, "overview").filter((b) => has[b.id]).map((b) => ({ id: b.id, wide: !!wide[b.id] })));
    const block = (id: string, span: number) => {
      switch (id) {
        case "chart": return <SalesChart measures={measures.length ? measures : ["jobs_finished"]} measure={chosen || "jobs_finished"} onMeasure={setMeasure} mode={mode} onMode={setMode}
          load={loading || !chosen ? { loading: !overview.error, data: null, error: overview.error, reload: overview.reload, refresh: overview.refresh } : series} period={range.period} height={chartH} maySetTarget={owner} onSetTarget={() => setCustomize(true)} />;
        case "needs": return <NeedsYou load={feed} layout={layout} acts={acts} extras={extras} onExtra={setReview} fill />;
        case "performance": return <Performance data={perf} loading={loading} error={overview.error} onRetry={overview.reload} period={range.period} dates={dates} />;
        case "figures": return <Figures overview={o} loading={loading} error={overview.error} onRetry={overview.reload} extras={{ urgent: show("urgent"), accounts: show("accounts") }} wide={span === 3} />;
        case "stages": return <StagesCard overview={o} />;
        case "technicians": return <TechniciansCard load={team} onOpenTeam={() => pickTab("team")} />;
        default: return null;
      }
    };
    return (
      <>
        {show("sentence") && <Sentence loading={loading} error={overview.error || failed(o?.sentence)} onRetry={overview.reload} {...said(false)} onBrief={briefOn ? () => setBriefOpen(true) : undefined} />}
        {rows.map((row) => (
          <div key={row.map((r) => r.id).join()} className="grid items-stretch gap-3.5 lg:grid-cols-3">
            {row.map((r) => <div key={r.id} className={`min-w-0 ${SPAN[r.span]}`}>{block(r.id, r.span)}</div>)}
          </div>
        ))}
      </>
    );
  }

  function businessBody() {
    const b = business.data;
    if (business.error) return <Card label="Business"><BlockFailed what="Business" onRetry={business.reload} className="py-12" /></Card>;
    if (!b) return <div className="grid gap-3.5 sm:grid-cols-2" aria-busy="true">{["Profit", "Sales by type", "Money owed", "Estimates"].map((l) => <CardSkeleton key={l} label={l} />)}</div>;
    const field: Record<string, unknown> = { profit: b.profit, types: b.sales_types, owed: b.owed, estimates: b.estimates, top_services: b.top_services, jobs: b.jobs };
    const cards = ordered(layout, "business").filter((c) => show(c.id) && field[c.id] !== undefined);
    if (!cards.length) return <Card label="Business"><EmptyState title="Nothing to show here" body="Every block on this tab is switched off, or your role doesn't include it. Customize brings blocks back." /></Card>;
    const el = (id: string) => id === "profit" ? <ProfitCard b={b} onRetry={business.reload} /> : id === "types" ? <TypesCard b={b} onRetry={business.reload} /> : id === "owed" ? <OwedCard b={b} onRetry={business.reload} />
      : id === "estimates" ? <EstimatesCard b={b} onRetry={business.reload} /> : id === "top_services" ? <TopServicesCard b={b} onRetry={business.reload} /> : <JobsCard b={b} onRetry={business.reload} />;
    return (
      <>
        <div className="grid gap-3.5 sm:grid-cols-2">{cards.map((c, i) => <div key={c.id} className={`min-w-0 ${cards.length % 2 === 1 && i === cards.length - 1 ? "sm:col-span-2" : ""}`}>{el(c.id)}</div>)}</div>
      </>
    );
  }

  function teamBody() {
    const t = team.data, s = t?.sentence && !failed(t.sentence) ? teamSentence(t.sentence) : null;
    const quality = t ? [show("repair_time") && t.repair_time !== undefined ? <RepairTimeCard key="r" team={t} onRetry={team.reload} /> : null, show("held_up") && t.held_up !== undefined ? <HeldUpCard key="h" team={t} onRetry={team.reload} /> : null].filter(Boolean) : [];
    return (
      <>
        <Sentence loading={team.loading && !t} text={s} error={!!t && failed(t.sentence)} onRetry={team.reload} />
        {show("team_table") && <TeamTable team={t} loading={team.loading && !t} error={team.error} onRetry={team.reload} />}
        {!show("team_table") && team.error && <Card label="Team"><BlockFailed what="The team" onRetry={team.reload} /></Card>}
        {quality.length > 0 && <div className={`grid gap-3.5 ${quality.length > 1 ? "sm:grid-cols-2" : ""}`}>{quality}</div>}
        {t && show("hours_weeks") && t.hours_weeks !== undefined && <HoursWeeksCard team={t} onRetry={team.reload} />}
      </>
    );
  }

  return (
    <OwnJobs.Provider value={own}><div className="grid grid-cols-1 content-start gap-3.5 px-7 pb-4 pt-2 max-sm:px-3">
      <HomeHeader tabs={tabs} tab={tab} onTab={pickTab} range={range} onRange={pickRange} onCustomize={() => setCustomize(true)} reportsLink={!own && can("can_view_reports") && hasFeature(me, "reports")}
        onOrder={!own && me && can("can_create_tickets") ? () => setCreating(true) : undefined} />
      {!q ? <Card label="Dates" className="px-5 py-6 text-sm text-ink-secondary">Choose a start and an end date to see this period.</Card>
        : tab === "business" ? businessBody() : tab === "team" ? teamBody() : tab === "mine" ? mineBody() : overviewBody()}
      {customize && <CustomizeDrawer key={saved === "ok" ? "ok" : "wait"} ready={saved === "ok" ? true : saved === "failed" ? false : null} onRetry={askLayout} layout={layout} owner={owner && !own} target={target} targetLoading={targetLoading} allowed={allowed} tabs={own ? ["mine"] : (["overview", ...(mayBusiness ? ["business"] : []), ...(mayTeam ? ["team"] : []), ...(mayMine ? ["mine"] : [])] as (TabId | "mine")[])}
        onSave={async (l) => { const patch = customizedPatch(layout, l); if (patch) await changeLayoutHere(patch); }} onClose={() => setCustomize(false)} onTargetSaved={(amount) => { setTarget(amount); overview.refresh(); series.refresh(); }} />}
      {review && reviewTabs.length > 0 && <ReviewPanel tabs={reviewTabs} start={review} onClose={() => setReview(null)} onChanged={overview.refresh} waiting={counts.drafts} />}
      {briefOpen && <BriefPanel load={brief} onClose={() => setBriefOpen(false)} />}
      {creating && <Suspense fallback={null}><CreateOrderDrawer onClose={() => setCreating(false)} onCreated={() => { overview.refresh(); feed.refresh(); }} /></Suspense>}
    </div></OwnJobs.Provider>
  );
}
