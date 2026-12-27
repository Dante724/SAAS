# PM Analysis: Smart Scheduling UX, Risk, and Competitive Positioning

## Executive Summary

The eight planned features address a genuine competitive gap — no repair-shop tool ships intelligent scheduling. However, **the biggest risk is not missing features; it's shipping all eight at once and creating a cluttered, badge-heavy UI that betrays Tekly's premium positioning.** My recommendation: ship four features in Phase 1 (card aging, WIP limits, parts-blocked gating, duration estimates), defer three to Phase 2 (priority scoring, workload bars, capacity warnings), and **cut skill-match suggestion chips entirely** until there's real technician skill data in the system.

---

## A. UX Design Recommendations Per Feature

### 1. Card Aging Indicators — "3 days in Diagnosed"

**How it should look:**
- A single line of secondary text at the bottom of the board card: `3d in Diagnosed` using `text-ink-tertiary` at normal weight.
- When the age exceeds the status's `time_limit_min` (already on statuses), the text shifts to `text-amber-600` (warning) or `text-red-500` (overdue, >2× limit). No background color change on the card itself — just the text color shift.
- Use tabular-nums (`font-variant-numeric: tabular-nums`) so the number doesn't cause layout jitter as it changes.

**Placement:** Bottom-left of the card, replacing the current date or tech name line. In the existing `BoardView.tsx`, this goes in the `mt-1.5 flex items-center justify-between` row (line 162), left side.

**Animation:** Color transition only: `transition-colors duration-200`. No pulsing, no shake, no attention-grabbing animation. The color change alone is enough — a shop manager scanning the board will spot the amber/red text naturally.

**Avoid:**
- Background color floods on the entire card (makes the board look like a Christmas tree)
- Countdown timers or ticking clocks (anxiety-inducing, not useful)
- Badge/pill for the age (too prominent — this is secondary metadata, not a status)

---

### 2. WIP Limits — Count/Max in Column Headers

**How it should look:**
- Column header shows `5 / 8` next to the status pill, using the existing `text-[11px] font-bold text-ink-tertiary` style (line 195 in BoardView.tsx).
- When count ≥ max: the count number turns `text-amber-600 font-bold`. When count > max: turns `text-red-500`.
- The `/8` part stays tertiary — only the count number changes color.
- WIP limits are configured per-status in Settings, with a sensible default of "unlimited" (no max shown).

**Placement:** In the column header div (line 193-195), right side where the count already lives. Replace the bare `{n}` with `{n}{wipMax ? ` / ${wipMax}` : ''}`.

**Animation:** When a card is dragged into an at-limit column, the header count pulses once (scale 1.0 → 1.1 → 1.0, 300ms, ease-out). No blocking — the card still drops. This is a nudge, not a gate.

**Avoid:**
- Blocking drops into over-limit columns (repair shops can't refuse work; this isn't software engineering kanban)
- Full-column background color change (too aggressive)
- Toast notifications ("Column over limit!") — too interruptive for drag-and-drop flow

---

### 3. "Could Not Fit" Capacity Warnings on Scheduler

**How it should look:**
- When a work order's `scheduled_for + duration_min` extends past business hours (already computed via `bizHours` in SchedulerView.tsx line 40-52), show a small amber pill on the scheduler card: `Overflows` with a `schedule` icon.
- For unscheduled orders that have a `due_at` and no available slot before it, show a banner at the top of the scheduler: `2 orders at risk of missing their due date` — a single, dismissible line in `bg-amber-50 border-amber-200 text-amber-800`, with a link to filter to those orders.

**Placement:** The banner goes above the mode selector bar (before line 233 in SchedulerView.tsx). The per-card pill goes inside `DragCard` (line 183), below the duration label.

**Animation:** Banner slides down with `max-height` transition (200ms). Cards with overflow get a subtle left-border accent: `border-l-2 border-amber-400`.

**Avoid:**
- Motion-style auto-rescheduling (way too complex for v1; shops need manual control)
- Modal alerts ("Warning: cannot fit!") — breaks flow
- Showing this on every card that's close to end-of-day — only flag genuine overflows

---

### 4. Smart Priority Scoring — Color-Coded Urgency Badges

**How it should look:**
- A small dot or short label integrated into the existing status pill area. Three levels only:
  - **Urgent** (priority 2 + overdue or due today): sapphire-derived red — `bg-red-50 text-red-700` pill with `Urgent` text
  - **High** (priority 1 or due within 24h): `bg-amber-50 text-amber-700` pill with `High`
  - **Normal** (everything else): no badge at all. This is critical — the absence of a badge IS the normal state.
- The scoring formula: `score = (priority × 40) + (overdue_hours × 2) + (parts_blocked ? -20 : 0)`. Display only the label, not the score number.

**Placement:** Top-right of the board card, replacing or sitting beside the status pill button. On the scheduler `DragCard`, it goes inline after the order number.

**Color system:** This is the only feature that introduces red. Reserve red exclusively for urgent/overdue. Amber is for warnings (WIP limits, aging, capacity). Sapphire stays for primary actions and selected states. This three-color system (sapphire/amber/red) is the entire palette — no green badges, no blue info pills, no purple tags.

**Avoid:**
- Showing a badge on every card (if everything is urgent, nothing is)
- Numeric scores visible to users ("Priority: 87" means nothing to a tech)
- More than three urgency levels (cognitive overload)
- Using the brand sapphire color for urgency (it's the interactive/selected color, not a severity)

---

### 5. Parts-Blocked Auto-Gating

**How it should look:**
- When any part on a work order has `in_stock < quantity_needed`, show a small chip on the card: a package icon + `Parts pending` in `text-slate-500 bg-slate-100`.
- When parts arrive (stock updated), the chip animates away (fade-out 200ms) and optionally the status auto-advances from "Waiting for Parts" to the previous active status.
- In the WO drawer, show a parts status summary: `2 of 3 parts in stock` with a progress indicator.

**Placement:** On board cards, below the device name line (after line 161 in BoardView.tsx). Keep it subtle — this is informational, not a warning.

**Animation:** Chip appears/disappears with `opacity` + `max-width` transition (200ms). No fanfare.

**Avoid:**
- Auto-moving cards between columns without user action (the auto-gating should SET a flag, not silently move work orders — shops need to see the move happen)
- Red coloring for parts-blocked (it's not an emergency; it's a known wait state)
- Showing individual part names on the card (too much detail — that belongs in the drawer)

---

### 6. Workload Balancing Bars — Per-Tech Utilization

**How it should look:**
- In the "Techs" scheduler mode and the Day view tech columns, show a thin horizontal bar under each tech's name: a 2px-height progress bar showing `scheduled_hours / available_hours`.
  - 0-70%: sapphire/primary fill on `bg-slate-100` track
  - 70-90%: amber fill
  - 90%+: red fill
- Next to the bar: `4.5h / 8h` in `text-[10px] tabular-nums text-ink-tertiary`.

**Placement:** In the Techs view (line 421-423 in SchedulerView.tsx), inside the tech name cell, below the name. In Day view (line 268-274), below the tech header.

**Animation:** Bar width transitions smoothly when orders are added/removed: `transition-all duration-300 ease-out`.

**Avoid:**
- Tall bars or gauges (vertical bars waste horizontal space; circular gauges look like a dashboard toy)
- Showing utilization on the board view (it's scheduler-specific context)
- Blocking assignment to overloaded techs (the shop owner decides, not the software)

---

### 7. Duration Estimates from History — "Est. 45 min"

**How it should look:**
- When creating a new work order, if the system has historical data for `(device_type, issue_category)`, pre-fill `duration_min` with the median and show a ghost label: `Based on 12 similar jobs` in `text-[10px] text-ink-tertiary` below the duration field.
- On existing cards, the duration is already shown (`durLabel` on line 181 of SchedulerView.tsx). No change needed to card display — the estimate just becomes the default value.

**Placement:** In the WO creation form (the `onCreate` flow), not on cards themselves. The duration spinner already exists; this just pre-fills it.

**Animation:** None needed. This is a default value, not a visual indicator.

**Avoid:**
- Showing "estimated" vs "manual" labels on cards (unnecessary distinction once the value is set)
- ML confidence scores ("78% confident") — meaningless to shop staff
- Overriding manually-set durations with estimates

---

### 8. Skill-Match Suggestion Chips — "Suggested: Alex (best match)"

**How it should look (if built):**
- In the WO creation/assignment flow, show a row of tech avatars sorted by match score, with the best match highlighted: `Suggested` label on the top-ranked tech's avatar chip.
- Chips show: avatar initial + name + a one-word reason (`Fastest`, `Available`, `Specialist`).

**Placement:** In the assignment dropdown/popover, not on board cards.

**Why I recommend cutting this (see Section D):** There is no skill data in the system today. The `assigned_to` is a user reference with no skill tags, certifications, or specialization fields. Building skill-match without skill data means faking it with assignment history, which is unreliable and potentially misleading. The UI pattern is sound but the data foundation doesn't exist.

---

## B. Risk Assessment

### Clutter Risk (HIGH)

**The single biggest risk across all eight features is badge/indicator overload.** A board card currently shows: order number, status pill, client name, device name, date, price, and optionally a photo. Adding aging text, urgency badge, parts chip, and duration estimate to every card creates a **7-8 element card** that feels like a dense form, not a scannable board.

**Mitigation:** Enforce a "max 2 secondary indicators per card" rule. Priority badge + aging text OR priority badge + parts chip — never all three simultaneously. Use the drawer for the full picture.

### Information Density (MEDIUM)

Column headers with WIP limits + status pill + count are fine. But if we also add workload bars to tech headers AND capacity warnings as a banner AND aging on every card, the board becomes a monitoring dashboard instead of a task management tool.

**Mitigation:** Features 3 (capacity warnings) and 6 (workload bars) should only appear in the Scheduler view, never on the Board. The board is for status workflow; the scheduler is for capacity planning. Don't mix the mental models.

### Performance Risk (LOW-MEDIUM)

- **Card aging:** Requires `Date.now() - status_entered_at` on every card render. Negligible cost, but needs a `useMemo` per column to avoid recalculating on unrelated re-renders.
- **WIP limits:** Simple count comparison. No risk.
- **Priority scoring:** Weighted formula across priority + due_at + parts status. With 50-200 orders, this is instant. With 500+, memoize per-card.
- **Duration estimates:** Median lookup is a one-time API call on WO creation. No render cost.
- **Workload bars:** Sum of `duration_min` per tech per day. If done client-side across a week of data, this is O(orders × 7). Fine up to ~500 orders. Beyond that, compute server-side.

**Real performance risk:** The current `SchedulerView` fetches scheduler data on every `schedMode` or `anchor` change (line 100-103). Adding more computations on top of this data is fine, but if each new feature adds its own API call, the waterfall becomes noticeable. **Bundle all smart-scheduling data into the existing `/orders/scheduler/range` response.**

### Data Quality Risk (MEDIUM-HIGH)

- **`status_entered_at` nulls:** If orders were created before the field existed, aging shows nothing or shows incorrect ages. **Mitigation:** Backfill `status_entered_at = created_at` for existing orders missing it. Show "—" instead of "0d" when null.
- **`time_limit_min` on statuses:** Only useful if the shop owner configures limits. Most won't on day one. **Mitigation:** Ship without limits configured; aging still shows days-in-status as plain tertiary text. The amber/red coloring only activates when limits are set.
- **`duration_min` history:** New shops have no history. **Mitigation:** Fall back to a sensible default (60 min) and show no "based on X jobs" label when there's insufficient data (<5 historical orders for the device/issue combo).
- **Parts stock levels:** If parts aren't tracked (common for small shops), the parts-blocked feature silently does nothing. This is correct behavior — no data means no indicator.

---

## C. Competitive Positioning

### Feature-by-Feature Comparison

| Feature | AutoLeap | Orderry | Every Other Repair Tool | Tekly (Planned) |
|---------|----------|---------|------------------------|------------------|
| Card aging | No (has stage time limits that turn cards red — binary, not graduated) | No | No | **Graduated aging with configurable thresholds** |
| WIP limits | No | No | No (exists in Jira/Linear, not in any repair tool) | **Industry first for repair software** |
| Capacity warnings | No | No | No | **Industry first** |
| Priority scoring | Has urgency tags (manual) | Has priority field (manual, no visual weight) | No | **Automatic weighted scoring — industry first** |
| Parts-blocked gating | Shows parts on cards (manual status) | Manual workaround | No | **Auto-detection from stock levels — industry first** |
| Workload bars | Has "productivity tracker" (unclear implementation) | No | No | **Visual utilization bars — industry first for repair** |
| Duration estimates | No | No | No | **History-based estimates — industry first** |
| Skill-match | No | No | ServiceTitan Dispatch Pro has this for field service | Deferred (no skill data yet) |

### "Industry First" Claims (Defensible)

1. **WIP limits on a repair board** — no repair tool has this. Jira/Linear do, but they're not repair software. Defensible claim.
2. **Automatic priority scoring** — AutoLeap has manual urgency tags. Tekly's auto-scored urgency based on SLA + parts + age is genuinely new.
3. **Parts-blocked auto-detection** — AutoLeap shows parts on cards but doesn't auto-flag blocked status from stock levels.
4. **History-based duration estimates** — no repair tool does this. ServiceTitan's field-service tools have something similar but that's a different market.

### Marketing Angle

**Don't call it "Smart Scheduling."** That sounds like every generic SaaS feature. Options:

- **"Intelligent Dispatch"** — Strong, implies the system thinks for you. But overused in field-service (ServiceTitan owns this term).
- **"Shop Intelligence"** — Broader, covers board + scheduler + insights. Unique to repair shops. **Recommended.**
- **"Autopilot Board"** — Catchy but overpromises. The board doesn't auto-pilot anything.
- **"Smart Board & Scheduler"** — Safe but boring.

**Recommended positioning:** Launch the feature set as **"Shop Intelligence"** — a system that watches your board, flags stuck jobs, warns about capacity, and helps you assign the right tech. Tagline: *"Your board watches the shop so you don't have to."*

For the landing page and marketing site, lead with the visual: a split-screen showing Orderry's flat board on the left and Tekly's board with aging indicators and workload bars on the right. The craft difference will be immediately visible.

---

## D. Priority Disagreements and Reordering

### Recommended Phase 1 (Ship First — 2-3 weeks)

These four features have the best effort-to-impact ratio and require only data already in the system:

1. **Card aging indicators** — `status_entered_at` exists. Pure frontend. High visual differentiation from Orderry. Ships in 2-3 days.
2. **WIP limits** — Needs a `wip_limit` field on statuses (trivial migration). Frontend count comparison. Industry first. Ships in 2-3 days.
3. **Parts-blocked auto-gating** — `parts` with `stock_levels` exist. Backend check on stock update. Frontend chip. Ships in 3-4 days.
4. **Duration estimates from history** — `duration_min` exists on orders. Backend median query by device_type + issue. Pre-fill on creation. Ships in 2-3 days.

### Recommended Phase 2 (Ship Second — 2-3 weeks after Phase 1)

These require more frontend complexity and benefit from Phase 1 data flowing first:

5. **Smart priority scoring** — Needs the aging + parts data from Phase 1 to be reliable. The scoring formula is simple but the UI integration (badge placement, color system) needs design iteration after seeing Phase 1 live.
6. **Workload balancing bars** — Needs duration estimates (Phase 1 feature 4) to be populated on enough orders to be meaningful. Showing `0h / 8h` on day one because no orders have durations yet is worse than not having the feature.
7. **"Could not fit" capacity warnings** — Needs workload data to compute meaningfully. Depends on duration estimates + working hours being configured.

### CUT from scope

8. **Skill-match suggestion chips** — **Cut entirely until there's a skill/certification data model.** There is no `skills` or `specializations` field on staff/users. The research suggests falling back to assignment history, but "Alex fixed 12 iPhones last month" is a weak signal for skill — Alex might have fixed 12 iPhones because Alex was the only person working those days. Building a suggestion UI on unreliable data is worse than no suggestion at all, because it trains users to ignore the system's recommendations.

**When to revisit:** Add skill-match after building a technician profile system with explicit skill tags (e.g., "iPhone screen repair," "board-level soldering," "data recovery"). That's a separate feature initiative, not a scheduling add-on.

### Missing Features (Consider Adding)

1. **SLA countdown on cards** — The `due_at` field exists. Showing `Due in 4h` on cards with due dates is simpler and more immediately useful than the full priority scoring system. Consider this as a Phase 1 addition instead of or alongside card aging. It's the customer-facing promise, while aging is the internal process metric.

2. **Drag-to-assign in Tech view** — The Techs scheduler mode currently shows orders per tech per day, but there's no way to drag an order from one tech's row to another's. This is the single most requested scheduler interaction in project management tools and would be a natural extension of the existing drag-and-drop.

3. **"Stuck" board filter** — A one-click filter that shows only cards exceeding their status time limit. More useful than aging indicators on every card, because it surfaces the 3 orders that need attention out of 40, rather than adding visual noise to all 40.

---

## Summary Prioritization Matrix

| Feature | Impact | Effort | Data Ready | Risk | Phase |
|---------|--------|--------|------------|------|-------|
| Card aging | High | Low | Yes | Low | **1** |
| WIP limits | High | Low | Needs 1 migration | Low | **1** |
| Parts-blocked gating | High | Medium | Yes | Low | **1** |
| Duration estimates | Medium | Medium | Yes | Medium (sparse data) | **1** |
| Priority scoring | High | Medium | After Phase 1 | Medium (color overload) | **2** |
| Workload bars | Medium | Medium | After Phase 1 | Medium (empty on day 1) | **2** |
| Capacity warnings | Medium | High | After Phase 1+2 | Medium | **2** |
| Skill-match chips | Low* | High | **No** | **High** (no data) | **Cut** |

*Low impact because without real skill data, suggestions would be assignment-history guesses that erode trust in the system.

---

## Design System Rules for All Smart Features

To keep the premium feel intact across all eight features:

1. **Three-color severity system only:** Sapphire (interactive/brand), Amber (warning/attention), Red (urgent/overdue). No green, no blue info badges, no purple.
2. **Max 2 secondary indicators per board card.** Priority badge counts as one. Aging text counts as one. Parts chip counts as one. Pick two based on what's most relevant for that card's state.
3. **Text hierarchy via opacity, not color proliferation.** Primary text at full opacity, secondary at 60%, tertiary at 40%. Only severity colors (amber/red) override this.
4. **No feature announces itself.** No "NEW" badges, no onboarding tooltips, no feature callouts. The aging text just appears. The WIP limit just shows. If the feature needs explanation, it's too complex.
5. **Scheduler features stay on the scheduler. Board features stay on the board.** Workload bars never appear on the board. Card aging never appears on the scheduler calendar. Keep the mental models separate.
6. **Every indicator degrades gracefully to nothing.** No data? No indicator. No time limit set? Aging shows days but no color. No parts tracked? No parts chip. Zero is better than misleading.
