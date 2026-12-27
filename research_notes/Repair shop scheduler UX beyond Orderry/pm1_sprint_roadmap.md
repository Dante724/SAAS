# Smart Scheduling — Sprint Roadmap

**Product**: Tekly (repair shop management SaaS)
**Branch**: `claude/add-list-pagination-0783a9` → PR #360 against `roadmap/orderry-parity`
**Date**: 2026-12-27
**Constraint**: Single developer (AI-assisted), React+TS+Tailwind frontend, FastAPI backend
**Rule**: ALL "AI" features are in-house heuristics only — no external AI APIs

---

## Phase 1: Quick Wins (Frontend-Only or Minimal Backend)

**Goal**: Ship visible intelligence using data that already exists. No new DB columns, no migrations. These features make the board and scheduler feel smarter than any repair-shop competitor overnight.

**Estimated duration**: 3–5 days

---

### F1. Card Aging Indicators on Board

**Size**: S

**What it does**: Board cards visually age as work orders sit in one status too long. Fresh cards look normal. Cards sitting >50% of the status time limit get a warm amber left-border. Cards exceeding the time limit turn red with a subtle pulse. If the status has no `time_limit_min`, fall back to 24h/48h/72h thresholds with increasingly warm tints.

**Backend fields used (all existing)**:
- `Order.status_entered_at` — timestamp when order entered current status
- `OrderStatus.time_limit_min` — max minutes allowed in a status (already configured per status)

**Backend changes**: None. The frontend already fetches orders with `status_entered_at` and statuses with `time_limit_min`.

**Frontend changes**:
- `frontend-react/src/pages/orders/BoardView.tsx` — Add an `ageClass(order, status)` utility that computes `(now - status_entered_at) / time_limit_min` and returns a Tailwind class string. Apply as left-border color + optional background tint on each card `<div>`.
- Add a 3-line CSS keyframe for a subtle pulse on overdue cards (opacity 1→0.85→1 over 2s).

**What makes it better than Orderry**: Orderry's board has zero visual indicators for stuck work orders. AutoLeap has stage time limits that turn cards red, but only binary (red/not-red). Tekly's gradient aging (normal → warm → hot → pulsing) is a first in the category and immediately communicates urgency without opening the card.

**Dependencies**: None — ships independently.

---

### F2. WIP Limits on Board Columns

**Size**: S

**What it does**: Each board column header shows a count badge `(5/8)` where 8 is the WIP limit. When a column hits its limit, the header badge turns amber. Dragging a card into a full column shows a confirmation tooltip: "Diagnostics is at capacity (8/8). Add anyway?" — the drop still works (soft limit), but the friction makes overloading a conscious choice.

**Backend fields used**: None directly — WIP limits are stored in `localStorage` per-status as a simple JSON map (`ros_board_wip_limits`), editable from a gear-menu popover on each column header.

**Backend changes**: None for MVP. Future: persist WIP limits to a `StatusConfig` table so they sync across browsers.

**Frontend changes**:
- `frontend-react/src/pages/orders/BoardView.tsx` — Add `wipLimits` state from localStorage. Render `(count/limit)` badge in column headers. Add a small inline number input in the existing gear popover to set the limit per column. On drag-drop, if target column is at/over limit, show a confirm tooltip before completing the move.

**What makes it better than Orderry**: No repair-shop tool — including Orderry, AutoLeap, RepairDesk, or Fixably — has WIP limits. This is a basic lean/kanban practice that project management tools (Jira, Linear) have had for years but the entire repair-shop vertical has missed. The research report notes WIP limits can reduce cycle time 20–35%.

**Dependencies**: None.

---

### F3. "Could Not Fit" Capacity Warnings

**Size**: M

**What it does**: On the Scheduler view, a small capacity bar appears at the top of each tech's column (or day column) showing `scheduled hours / available hours`. When total scheduled `duration_min` exceeds the tech's available working hours for that day, the bar turns red and shows a "⚠ Over capacity" badge. Unscheduled orders with a `due_at` that falls on an already-full day show a yellow "At risk" chip on the board.

**Backend fields used (all existing)**:
- `Order.duration_min` — estimated duration per work order
- `Order.scheduled_for` / `Order.scheduled_to` — scheduling window
- `Order.assigned_to_id` — assigned technician
- `Order.due_at` — deadline datetime
- `Location.working_hours` — per-day open/close times (already fetched in SchedulerView)

**Backend changes**: None. All computation is frontend: sum `duration_min` for orders assigned to tech X on day Y, compare against `(close - open)` from `working_hours` for that day of week.

**Frontend changes**:
- `frontend-react/src/pages/orders/SchedulerView.tsx` — Add a `capacityByTechDay` computed map. Render a thin progress bar (Tailwind `h-1.5 rounded-full`) at the top of each tech-day column. Green < 80%, amber 80–100%, red > 100%.
- `frontend-react/src/pages/orders/BoardView.tsx` — For orders with `due_at` falling on a day where their assigned tech is over capacity, show a small "At risk" chip on the card (amber text, no background).

**What makes it better than Orderry**: Motion's "Could not fit" warnings are the direct inspiration. No repair-shop tool displays technician utilization, capacity bars, or overload alerts. Orderry's scheduler shows time blocks but gives zero feedback about whether a tech's day is feasible. This is the single highest-impact smart feature that requires no backend work.

**Dependencies**: Working hours must be configured for the location (already a Settings feature).

---

## Phase 2: Smart Backend Logic (New Endpoints, Existing Data)

**Goal**: Add lightweight backend intelligence — scoring, gating, historical averages — that makes Tekly's suggestions feel like a co-pilot. All endpoints use existing database columns; no new models or migrations.

**Estimated duration**: 5–8 days

---

### F4. Smart Priority Scoring

**Size**: M

**What it does**: A new API endpoint returns a computed priority score (0–100) for each active work order. The formula weights existing fields:

```
score = (priority_weight × priority_normalized)
      + (urgency_weight × due_urgency)
      + (aging_weight × status_aging)
      + (value_weight × value_normalized)
```

Where:
- `priority_normalized` = `Order.priority` mapped: 0→0.0, 1→0.5, 2→1.0
- `due_urgency` = `max(0, 1 - hours_until_due / 72)` (ramps up as deadline approaches)
- `status_aging` = `min(1, (now - status_entered_at).minutes / time_limit_min)` per status
- `value_normalized` = `min(1, parts_total / median_parts_total)` (high-value jobs get a nudge)

Default weights: priority 0.35, urgency 0.30, aging 0.25, value 0.10. Configurable per shop in a future Settings section.

The board gets a "Smart sort" toggle that reorders cards within each column by this score (highest first). The scheduler sidebar shows a "Suggested next" section with the top 3 unscheduled orders.

**Backend fields used (all existing)**:
- `Order.priority` (0/1/2)
- `Order.due_at`
- `Order.status_entered_at`
- `Order.parts_total`
- `OrderStatus.time_limit_min`

**Backend changes**:
- `backend/routers/orders.py` — New endpoint `GET /staff/orders/smart-scores` that computes and returns `{order_id, score, factors: {priority, urgency, aging, value}}` for all active orders. Pure computation, no writes.

**Frontend changes**:
- `frontend-react/src/pages/orders/BoardView.tsx` — Add "Smart sort" toggle in the gear menu. When active, re-sort cards within each column by score. Show a small score badge (e.g., "87") in the top-right corner of each card, color-coded: red ≥80, amber ≥50, grey <50.
- `frontend-react/src/pages/orders/SchedulerView.tsx` — Add a collapsible "Suggested next" panel in the sidebar showing the top 3 unscheduled high-score orders, draggable onto the schedule.

**What makes it better than Orderry**: No repair-shop tool computes a composite priority score. AutoLeap has urgency tags (binary flag), Orderry has a priority field (dropdown). Tekly's weighted score is the first system in the category to tell a tech "this is the most important thing to work on next" with transparent reasoning — the `factors` breakdown shows *why* each order scored high.

**Dependencies**: Card aging indicators (F1) provide the visual foundation — this builds on the same `status_entered_at` logic.

---

### F5. Parts-Blocked Auto-Gating

**Size**: M

**What it does**: When a work order has line items that reference parts with insufficient stock (`part.stock_level < required_qty`), the system:
1. Shows a "⏳ Waiting for parts" chip on the board card (amber, with the count of missing parts)
2. Prevents the order from being dragged into "In Progress" status columns without a confirmation ("2 parts still pending — start anyway?")
3. When parts arrive (stock level updates), the chip auto-clears on the next board refresh

**Backend fields used (all existing)**:
- Order line items → `Part.id`, quantity
- `Part.stock_level` (current stock)
- `Part.min_stock` (reorder threshold — not directly used here but confirms the model exists)

**Backend changes**:
- `backend/routers/orders.py` — Enhance the board/list endpoint to include a computed `parts_blocked: bool` and `missing_parts_count: int` for each order, by joining order lines to parts and checking `stock_level < line_qty`.

**Frontend changes**:
- `frontend-react/src/pages/orders/BoardView.tsx` — Render "⏳ Waiting for parts (2)" chip on cards where `parts_blocked` is true. On drag to an in-progress column, show a confirmation dialog if parts are blocked.
- `frontend-react/src/pages/orders/WODrawer.tsx` — Show a banner at the top of the drawer when parts are blocked: "2 parts not in stock" with links to each part.

**What makes it better than Orderry**: AutoLeap shows parts status on board cards, but it's read-only — techs can still drag a job to In Progress with zero parts on hand. Orderry has no parts visibility on the board at all. Tekly's soft-gate (confirm to override) prevents wasted bench time without being rigid. The auto-clear on restock is a true "smart" behavior.

**Dependencies**: Parts/inventory models must be populated. The existing `Part` model and stock tracking are sufficient.

---

### F6. Workload Balancing Bars

**Size**: S

**What it does**: A "Team workload" mini-dashboard appears as a collapsible row above the board or in the scheduler sidebar. For each active technician, it shows:
- A horizontal bar: `(sum of duration_min for today's assigned orders) / (available hours from working_hours)`
- Color: green (<70%), amber (70–90%), red (>90%)
- Hovering a tech's bar highlights their cards on the board

**Backend fields used (all existing)**:
- `Order.duration_min`
- `Order.assigned_to_id`
- `Order.scheduled_for`
- `Location.working_hours`

**Backend changes**:
- `backend/routers/orders.py` — New endpoint `GET /staff/orders/workload?date=YYYY-MM-DD` returning `[{tech_id, tech_name, scheduled_min, available_min, utilization_pct}]`. Simple aggregation query.

**Frontend changes**:
- `frontend-react/src/pages/orders/BoardView.tsx` — Add collapsible "Team workload" row above columns with horizontal utilization bars per tech.
- `frontend-react/src/pages/orders/SchedulerView.tsx` — Same bars in the sidebar, always visible in the "techs" scheduler mode.

**What makes it better than Orderry**: The research report confirms: "No competitor offers technician workload visibility — no utilization rates, capacity bars, or workload heatmaps." This is a wide-open gap across the entire repair-shop vertical. Even field-service tools like ServiceTitan show workload only to dispatchers, not in a self-serve board view.

**Dependencies**: Capacity warnings (F3) lay the groundwork — this feature reuses the same `capacityByTechDay` computation but presents it as a persistent dashboard element.

---

### F7. Duration Estimates from History

**Size**: M

**What it does**: When creating or editing a work order, if the user hasn't set `duration_min`, the system suggests an estimate based on historical averages. The suggestion appears as ghost text in the duration field: "~45 min (avg for iPhone screen repair)" with a one-click "Use" button.

The backend computes: `AVG(duration_min) WHERE type_id = X AND device.type = Y AND duration_min IS NOT NULL`, falling back to just `type_id` if the device-type combination has <5 data points, then to a global default.

**Backend fields used (all existing)**:
- `Order.type_id` — work order type
- `Order.device_id` → `Device.type` / `Device.brand` / `Device.model`
- `Order.duration_min` — historical completed orders

**Backend changes**:
- `backend/routers/orders.py` — New endpoint `GET /staff/orders/duration-estimate?type_id=X&device_type=Y` returning `{estimate_min, sample_size, breakdown: "iPhone + Screen Repair"}`. Simple SQL AVG with fallback tiers.

**Frontend changes**:
- `frontend-react/src/pages/orders/CreateOrderDrawer.tsx` — When `type_id` and/or device are selected and `duration_min` is empty, call the estimate endpoint and show the suggestion as placeholder text with a "Use" action button.
- `frontend-react/src/pages/orders/WODrawer.tsx` — Same suggestion in the duration field when editing.

**What makes it better than Orderry**: No repair-shop tool offers data-driven duration estimates. Orderry requires manual entry every time. This turns historical data into a co-pilot — over time, as more orders complete, estimates get more accurate. The research report notes that even simple averages by (device_type, issue_category) are effective.

**Dependencies**: Requires a meaningful number of completed orders with `duration_min` populated. Should show "Not enough data" gracefully when <5 historical orders match.

---

## Phase 3: New Data Model + Advanced Features

**Goal**: Add the one missing data model (employee skills) and build the highest-value "smart" feature that requires it. Also scope the notification infrastructure needed for predictive ETAs.

**Estimated duration**: 5–7 days

---

### F8. Employee Skills & Skill-Match Suggestion Chips

**Size**: L

**What it does**: Employees get a `skills` JSON field listing their specialties (e.g., `["screen_repair", "board_level", "data_recovery", "apple", "samsung"]`). Skills are managed in Settings > Employees. Work order types are tagged with `required_skills`.

When assigning a tech to a work order (board drag-to-tech-swimlane, scheduler drag, or drawer assignment), the system shows suggestion chips:

> **Suggested**: 🟢 Alex (screen repair, 2h free) · 🟡 Jordan (screen repair, 30min free)
> **Available but no skill match**: ⚪ Sam (4h free)

The chips show skill match + availability in one glance. Clicking a chip assigns the tech.

**Backend changes — NEW model field**:
- `Employee.skills: JSON` — array of skill slugs (new column, requires Alembic migration)
- `OrderType.required_skills: JSON` — array of skill slugs needed for this type (new column)
- `backend/routers/staff.py` — Endpoint to manage employee skills (CRUD on the JSON field)
- `backend/routers/orders.py` — New endpoint `GET /staff/orders/{id}/assignment-suggestions` returning ranked techs: `[{tech_id, name, skill_match: bool, matched_skills: [...], available_min_today, score}]`

**Frontend changes**:
- `frontend-react/src/pages/settings/` — New `SkillsSettings.tsx` component: manage the skill taxonomy (simple tag list) and assign skills to employees via multi-select.
- `frontend-react/src/pages/orders/BoardView.tsx` — When dropping a card on a tech swimlane, show a brief suggestion popover if a better-matched tech is available.
- `frontend-react/src/pages/orders/WODrawer.tsx` — In the "Assigned to" field, show ranked suggestion chips below the dropdown.
- `frontend-react/src/pages/orders/SchedulerView.tsx` — When dragging an unscheduled order onto the schedule, highlight tech rows by match quality (green border = skill match + capacity, amber = skill match but tight, grey = no match).

**What makes it better than Orderry**: No repair-shop tool has skill-based assignment suggestions. ServiceTitan's Dispatch Pro uses ML for this in field service, but no shop-level tool offers it. Tekly's approach is transparent (the chip shows *why* — skill name + availability) unlike ServiceTitan's opaque ML. The reasoning chips are directly inspired by Motion's scheduling explanations.

**Dependencies**: Requires Phase 2 workload data (F6) for the "available_min" computation. Requires migration for the new JSON columns.

---

### F9. Predictive Customer Notifications

**Size**: L

**What it does**: The system estimates when a work order will be ready and can notify the customer when the ETA shifts significantly. The prediction uses:
- Current status position in the workflow
- Historical duration per remaining status (from completed orders)
- Current tech workload and remaining scheduled work ahead of this order

Notifications are sent via the existing notification infrastructure (email or SMS based on customer preference):
- "Your device is now being repaired. Estimated ready: ~3:00 PM today."
- "Update: Your repair is taking longer than expected. New estimate: tomorrow by noon."

**Backend fields used (existing)**:
- `Order.status_entered_at`, `Order.due_at`, `Order.duration_min`
- `OrderStatus.time_limit_min` and status ordering
- Historical order completion times by type

**Backend changes**:
- `backend/routers/orders.py` — New endpoint `GET /staff/orders/{id}/eta` returning `{estimated_ready_at, confidence: "high"|"medium"|"low", factors: [...]}`.
- `backend/routers/notifications.py` — New background job or webhook trigger: on status change, recompute ETA; if it shifted >30 min from last notified ETA, queue a notification.
- Requires a notification queue/worker (could be a simple DB-backed queue with a cron check, or integrate with existing notification patterns in `backend/routers/notifications.py`).

**Frontend changes**:
- `frontend-react/src/pages/orders/WODrawer.tsx` — Show "Estimated ready: ~3:00 PM (high confidence)" in the drawer header.
- `frontend-react/src/pages/orders/BoardView.tsx` — Optional ETA badge on cards (togglable in gear menu).
- Settings page for notification preferences: auto-notify on ETA shift, templates for messages.

**What makes it better than Orderry**: The research report confirms "55% of customers find it important to receive updates via app or text." No repair-shop tool offers predictive ETAs — only manual status-change notifications. OxMaint (field service) auto-sends SMS when ETAs shift by >15 minutes; Tekly would be the first shop-level tool to do this.

**Dependencies**: F7 (duration estimates from history) provides the statistical foundation. Notification infrastructure must exist (email/SMS provider integration). The existing `backend/routers/notifications.py` router suggests some notification plumbing is already in place.

---

## Summary Matrix

| # | Feature | Phase | Size | Backend Change | New DB Fields | Deps |
|---|---------|-------|------|----------------|---------------|------|
| F1 | Card aging indicators | 1 | S | None | None | — |
| F2 | WIP limits on board columns | 1 | S | None | None | — |
| F3 | "Could not fit" capacity warnings | 1 | M | None | None | Working hours configured |
| F4 | Smart priority scoring | 2 | M | New endpoint | None | F1 (shared logic) |
| F5 | Parts-blocked auto-gating | 2 | M | Enhanced endpoint | None | Parts data populated |
| F6 | Workload balancing bars | 2 | S | New endpoint | None | F3 (shared logic) |
| F7 | Duration estimates from history | 2 | M | New endpoint | None | Historical data |
| F8 | Skill-match suggestion chips | 3 | L | New endpoints + migration | `Employee.skills`, `OrderType.required_skills` | F6 |
| F9 | Predictive customer notifications | 3 | L | New endpoints + background job | None (uses existing) | F7, notification infra |

---

## Implementation Order (Recommended)

```
Week 1 (Phase 1):
  Day 1:  F1 Card aging — pure frontend, ship fast ✅
  Day 2:  F2 WIP limits — localStorage, ship fast ✅
  Day 3-4: F3 Capacity warnings — scheduler + board, test with real hours ✅

Week 2 (Phase 2, batch 1):
  Day 5:  F6 Workload bars — backend endpoint + frontend bars
  Day 6-7: F4 Smart priority scoring — backend formula + board sort toggle

Week 3 (Phase 2, batch 2):
  Day 8-9: F5 Parts-blocked gating — join query + board chips + drag confirm
  Day 10: F7 Duration estimates — AVG query + CreateOrderDrawer ghost text

Week 4 (Phase 3):
  Day 11: F8 migration + skills Settings UI
  Day 12-13: F8 assignment suggestions endpoint + suggestion chips
  Day 14: F9 ETA computation + drawer display (notifications deferred to infra readiness)
```

---

## Competitive Positioning Summary

After all three phases, Tekly will have:
- **6 features no repair-shop tool has** (card aging, WIP limits, capacity warnings, smart scoring, workload bars, skill-match chips)
- **2 features only AutoLeap partially has** (parts visibility on board, stage time awareness) — but Tekly's versions are smarter (soft-gating vs. read-only, gradient aging vs. binary red)
- **1 feature from field-service tools** brought to the shop level for the first time (predictive ETAs with auto-notifications)

The key differentiator: every "smart" feature shows its reasoning. The score shows its factors. The suggestion chip shows the skill match and availability. The capacity bar shows the math. Transparency builds trust — repair techs adopt tools they can understand, not black boxes.
