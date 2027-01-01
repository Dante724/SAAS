import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { hasFeature, useMe } from "../../context/Me";
import EmptyState from "../../components/EmptyState";
import { shopToday, useShopTz } from "../../lib/shopTime";
import HomeHeader from "./HomeHeader";
import Sentence from "./Sentence";
import SalesChart, { type ChartMode } from "./SalesChart";
import NeedsYou, { OwnJobs, type Extra } from "./NeedsYou";
import Performance, { ringSpecs } from "./Performance";
import Figures from "./Figures";
import { CardSkeleton, EstimatesCard, JobsCard, OwedCard, ProfitCard, TopServicesCard, TypesCard } from "./BusinessCards";
import TeamTable, { HeldUpCard, HoursWeeksCard, RepairTimeCard } from "./TeamTable";
import { MyChart, MyJobs, MyRings } from "./TechnicianView";
import { StagesCard, TechniciansCard } from "./Extras";
import CustomizeDrawer from "./CustomizeDrawer";
import ReviewPanel, { type ReviewTab } from "./ReviewPanel";
import BriefPanel, { type Brief } from "./BriefPanel";
import { BlockFailed, Card } from "./parts";
import { cachedLayout, isShown, loadLayout, ordered, saveLayout, type Layout } from "./layout";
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
  const [layout, setLayout] = useState<Layout>(cachedLayout);
  const [range, setRange] = useState<Range>(() => ({ period: cachedLayout().period || "month" }));
  const [tab, setTab] = useState<Tab>(() => { const t = cachedLayout().tab; return t === "business" || t === "team" ? t : "overview"; });
  const [, setTouched] = useState(false);
  // The saved layout from the server wins over the local copy, unless the person already changed something here.
  useEffect(() => { loadLayout().then((l) => { setLayout(l); setTouched((t) => { if (!t) { if (l.period) setRange({ period: l.period }); if (l.tab === "business" || l.tab === "team" || l.tab === "mine") setTab(l.tab); } return t; }); }).catch(() => { /* the local copy stays */ }); }, []);
  const persist = useCallback(async (l: Layout) => { await saveLayout(l); setLayout(l); }, []);

  // Tabs a role has nothing in are not there at all.
  const q = rangeQuery(range);
  const forTab = (t: Tab, ok = true) => (tab === t && ok && q ? q : null);

  const overview = useLoad<Overview>(forTab("overview") && `overview|${q}`, () => api.get(`/home/overview?${q}`));
  const o = overview.data;
  // What the first answer said about this person stays known on the other tabs (their answers don't repeat it).
  const [known, setKnown] = useState<{ tabs?: Overview["tabs"]; own: boolean } | null>(null);
  useEffect(() => { if (o) setKnown((k) => (k && k.own === (o.covers === "own") && String(k.tabs) === String(o.tabs) ? k : { tabs: o.tabs, own: o.covers === "own" })); }, [o]);
  const own = o ? o.covers === "own" : !!known?.own, serverTabs = o?.tabs || known?.tabs;
  // The server says which tabs this person may open. Until its first answer the rights decide, so a
  // tab remembered from last time opens straight away.
  const mayBusiness = !!me && (serverTabs ? serverTabs.includes("business") : can("can_view_finance"));
  const mayTeam = !!me && (serverTabs ? serverTabs.includes("team") : can("can_view_reports"));
  // Someone who sees only their own jobs has their numbers on Overview already.
  // My numbers is for people who do jobs. The server lists "mine" for everyone for now, so until it
  // leaves it out for people with no jobs or hours lately, only technicians get the tab (never an empty page).
  const mayMine = !!me && !own && me.role === "technician" && (serverTabs ? serverTabs.includes("mine") : tab === "mine");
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
  const chartH = useChartHeight();
  const pickTab = (t: Tab) => { if (t === "my_work") { navigate("/my-work"); return; } setTouched(true); setTab(t); };
  const pickRange = (r: Range) => {
    setTouched(true);
    // Custom dates start on this month so far, on the shop's own calendar.
    if (r.period === "custom" && !r.from && !r.to) { const today = tz ? shopToday(tz) : new Date().toISOString().slice(0, 10); r = { ...r, from: `${today.slice(0, 8)}01`, to: today }; }
    setRange(r);
  };

  const extras: Extra[] = [];
  if (owner && o?.watchdog_count) extras.push({ key: "watchdog", count: o.watchdog_count });
  if (o?.drafts_count) extras.push({ key: "drafts", count: o.drafts_count });
  const reviewTabs: ReviewTab[] = [...(owner && o?.watchdog_count != null ? ["watchdog" as const] : []), ...(o?.drafts_count != null ? ["drafts" as const] : [])];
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
    const m = mine.data, none = !!m && !mine.error && !m.finished?.value && !m.finished?.previous;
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
              {show("my_jobs") && (overview.error ? <Card label="My jobs today"><BlockFailed what="Your jobs" onRetry={overview.reload} /></Card> : <MyJobs jobs={o?.my_jobs} loading={loading} />)}
              {show("my_chart") && <MyChart load={mine} />}
            </div>}
            <div className={`grid content-start gap-3.5 ${show("my_jobs") || show("my_chart") ? "" : "lg:col-span-3 lg:grid-cols-2"}`}>
              <NeedsYou load={feed} layout={layout} onLayout={persist} extras={[]} onExtra={() => {}} />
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
      performance: show("performance") && (loading || overview.error || failed(perf) || (!!perf && ringSpecs(perf, range.period, dates).length > 0)),
      figures: show("figures") && (loading || overview.error || o?.jobs !== undefined || o?.to_collect !== undefined),
      stages: show("stages") && !!o, technicians: teamOnOverview,
    } as Record<string, boolean>;
    const wide: Record<string, boolean> = { chart: true, performance: true };
    const rows = packRows(ordered(layout, "overview").filter((b) => has[b.id]).map((b) => ({ id: b.id, wide: !!wide[b.id] })));
    const block = (id: string, span: number) => {
      switch (id) {
        case "chart": return <SalesChart measures={measures.length ? measures : ["jobs_finished"]} measure={chosen || "jobs_finished"} onMeasure={setMeasure} mode={mode} onMode={setMode}
          load={loading || !chosen ? { loading: !overview.error, data: null, error: overview.error, reload: overview.reload } : series} period={range.period} height={chartH} maySetTarget={owner} onSetTarget={() => setCustomize(true)} />;
        case "needs": return <NeedsYou load={feed} layout={layout} onLayout={persist} extras={extras} onExtra={setReview} fill />;
        case "performance": return <Performance data={perf} loading={loading} error={overview.error} onRetry={overview.reload} period={range.period} dates={dates} />;
        case "figures": return <Figures overview={o} loading={loading} error={overview.error} onRetry={overview.reload} extras={{ urgent: show("urgent"), accounts: show("accounts") }} wide={span === 3} />;
        case "stages": return <StagesCard overview={o} />;
        case "technicians": return <TechniciansCard team={team.data} onOpenTeam={() => pickTab("team")} />;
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
        <Sentence loading={team.loading && !t} text={s} />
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
      {customize && <CustomizeDrawer layout={layout} owner={owner && !own} target={o?.performance && !failed(o.performance) && o.performance.target && !failed(o.performance.target) ? o.performance.target.target : null} allowed={allowed} tabs={own ? ["mine"] : (["overview", ...(mayBusiness ? ["business"] : []), ...(mayTeam ? ["team"] : []), ...(mayMine ? ["mine"] : [])] as (TabId | "mine")[])}
        onSave={persist} onClose={() => setCustomize(false)} onTargetSaved={() => { overview.reload(); series.reload(); }} />}
      {review && reviewTabs.length > 0 && <ReviewPanel tabs={reviewTabs} start={review} onClose={() => setReview(null)} onChanged={overview.reload} />}
      {briefOpen && <BriefPanel load={brief} onClose={() => setBriefOpen(false)} />}
      {creating && <Suspense fallback={null}><CreateOrderDrawer onClose={() => setCreating(false)} onCreated={() => { overview.reload(); feed.reload(); }} /></Suspense>}
    </div></OwnJobs.Provider>
  );
}
