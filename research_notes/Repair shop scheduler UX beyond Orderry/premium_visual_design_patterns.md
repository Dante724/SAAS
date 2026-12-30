# Premium Visual Design Patterns for a Repair Shop Scheduler

## What specific design patterns make Linear, Vercel, and Stripe dashboards feel premium?

### Takeaway
Premium SaaS apps share a formula: perceptually uniform color systems (LCH), one workhorse typeface with a display variant for headings, text hierarchy through opacity rather than color changes, layered subtle shadows, near-transparent borders, and physics-based micro-animations under 200ms.

### Cited Findings
- Linear rebuilt its theme generator on the LCH color space (perceptually uniform) instead of HSL, reducing 98 theme variables to three inputs: base color, accent color, and contrast — [Linear blog: How we redesigned the Linear UI](https://linear.app/blog/how-we-redesigned-the-linear-ui)
- Linear uses Inter Display for headings and regular Inter for body text, keeping a single type family — [Linear blog: How we redesigned the Linear UI](https://linear.app/blog/how-we-redesigned-the-linear-ui)
- Text and neutral icons are darker in light mode and lighter in dark mode to improve contrast; LCH handles surface elevation across backgrounds, panels, dialogs, and modals — [Linear blog: How we redesigned the Linear UI](https://linear.app/blog/how-we-redesigned-the-linear-ui)
- Linear's layout uses an "inverted L" chrome shape; sidebar, tabs, and headers are aligned both vertically and horizontally to reduce visual noise — [Linear blog: How we redesigned the Linear UI](https://linear.app/blog/how-we-redesigned-the-linear-ui)
- A community analysis lists Linear's accent as `--accent-active #4752c4`, Inter as the primary typeface, Berkeley Mono for monospace — [CDN-hosted Linear design reference](https://cdn.jsdelivr.net/npm/oh-my-opencode@4.18.2/dist/skills/frontend/references/design/linear.app.md)
- One SaaS design guide recommends tabular figures (`font-variant-numeric: tabular-nums`) for any column of numbers, and names Inter, Geist, and IBM Plex Sans as premium SaaS typefaces — [DEV Community: premium dark UIs](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Text hierarchy through opacity: primary at `rgba(245,245,247,1.0)`, secondary at `0.6`, tertiary at `0.3` — keeping one base color — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Layered shadows: `box-shadow: 0 4px 24px rgba(0,0,0,0.4), 0 0 0 1px rgba(255,255,255,0.05)` pairs a deep low-opacity shadow with a faint light edge — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Subtle borders: `1px solid rgba(245,245,247,0.08)`, increased to `0.12` on interactive elements — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Surface gradient: `linear-gradient(rgba(255,255,255,0.02), transparent)` on cards to simulate light catch — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Eased transitions: `cubic-bezier(0.4, 0, 0.2, 1)` at 200ms for natural deceleration — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Focus rings with offset: `outline: 2px solid rgba(accent, 0.6); outline-offset: 2px` — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Near-black canvas (e.g., `#0A0E1A`) rather than pure `#000` avoids harsh contrast and shadow banding — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)
- Body font weight can drop one step (400→350/300) with letter-spacing 0.01–0.02em and line-height 1.6–1.65 for a lighter feel — [DEV Community: 8 CSS Properties](https://dev.to/raxxostudios/the-8-css-properties-that-make-dark-uis-feel-premium-1kh7)

### Inferences
- For Tekly's light-mode Stripe-style direction, the same principles apply inverted: near-white canvas (`#FAFAFA` or `#F8F9FB`), text hierarchy via darker shades at varying opacity, and 1px borders in `rgba(0,0,0,0.06–0.12)`.
- The LCH color-space approach would let Tekly generate consistent surface elevations from its sapphire accent without hand-tuning dozens of shades.
- Tabular figures are essential for a repair-shop dashboard where prices, times, and counts appear in columns.

### Gaps
- No official Linear design-system documentation was found; token values come from community sources and may be inaccurate.
- Stripe and Vercel's design systems are not publicly documented in detail; the findings above are primarily from Linear and general premium SaaS patterns.


## What card design innovations exist in modern kanban tools?

### Takeaway
Best-in-class kanban cards lead with a scannable title + 2–3 high-signal metadata bits (assignee avatar, priority marker, due date), use live-state indicators (blocked, overdue, aging) rendered consistently for filtering, and keep full details in a slide-over or expandable panel rather than the card face.

### Cited Findings
- Design the card face for scanning, not completeness; keep descriptions, long tag lists, and custom fields in the detail view — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Card face should lead with title, then assignee avatar, priority/status marker, due date, and an identifier; show one or two category labels at most — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Use color sparingly so a flagged card stands out; the article warns against "a rainbow where nothing stands out" — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Surface blocked, assigned-to-me, overdue, and unread-activity states directly on the card; render each state consistently so users can filter by it — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Add aging markers for cards stuck in a stage too long; mark blocked items so a stalled column isn't mistaken for a busy one — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Show WIP limits as count/max (e.g., "5/5") in column headers; flag over-limit columns with color or a subtle warning — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Horizontal swimlanes grouped by assignee, priority, or team; make "group by" a changeable control; offer collapsible lanes and hide-empty options — [SaaSUI: Kanban Board UX Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Kanban Tool recommends starting card titles with a verb for action orientation, e.g., "Review design mockups" — [Kanban Tool: Perfecting card design](https://kanbantool.com/blog/perfecting-the-kanban-card-design)
- Each card should represent a single, well-defined piece of work, with attachments such as mockups and a comment thread for decisions — [Superthread: Everything about Kanban cards](https://superthread.com/learn/everything-you-need-to-know-about-kanban-cards/)

### Inferences
- For a repair shop board, the card face should show: device type icon + customer name (title), technician avatar, status badge, and a due/promised date. Price and detailed notes stay in the drawer.
- An "aging" indicator (e.g., a subtle orange border glow on jobs older than estimated completion) would be highly valuable for a repair shop where SLA matters.
- WIP limits per technician column would directly show overloaded techs at a glance.

### Gaps
- No research found on inline editing patterns on kanban cards specifically (most tools open a detail view instead).
- Expandable card sections (nested checklists on the face) weren't covered in any source; this appears to be rare in production kanban tools.


## What timeline/Gantt-chart style views could work for repair scheduling?

### Takeaway
The most useful repair-scheduling timeline is a resource-row Gantt (technicians as rows, time as x-axis) with snap-to-slot drag, dependency arrows for parts-waiting states, and color-coded bars by job type or status. This is well-proven in field-service and maintenance tools.

### Cited Findings
- Oracle's Scheduling tab uses a list on the left with work-order details and a Gantt region on the right showing durations — [Oracle: Schedule work orders](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faumm/schedule-work-orders-and-assign-resources.html)
- IBM Maximo's Gantt view shows each resource's work-order assignments as bars on a timeline — [IBM Dispatching Dashboard](https://www.ibm.com/docs/en/SSLPL8_cd/com.ibm.msc.doc/dispatchingdashboard/t_dispdb_expl_graphgantt_view.html)
- ClickUp's service-advisor page describes a unified timeline showing technician and bay availability, with dependencies to prevent conflicts — [ClickUp: Gantt for Service Advisors](https://clickup.com/p/gantt-chart-software/service-advisor)
- ClickUp's vehicle-technician page maps repair tasks and part deliveries to prevent double-booking bays and technicians — [ClickUp: Gantt for Vehicle Technicians](https://clickup.com/p/gantt-chart-software/vehicle-technician)
- An academic paper on cooperative resource scheduling notes that scheduling visuals need to represent time intervals rather than time instants — [TU Wien research](https://www.cvast.tuwien.ac.at/sites/default/files/bibcite/43/PubDat_198182.pdf)
- Linear offers list, board, timeline, split, and fullscreen view modes from a single dataset — [Linear blog: How we redesigned the Linear UI](https://linear.app/blog/how-we-redesigned-the-linear-ui)

### Inferences
- Tekly's existing scheduler (day/week view with tech rows) is already close to a resource Gantt. Making bars draggable/resizable with snap-to-15-min increments and showing parts-waiting dependencies as arrows would differentiate it.
- A "split" view (Linear-style) showing the board on the left and a timeline on the right for the selected technician would be powerful for shop managers.
- After-hours shading (already built) is an established pattern; adding weekend/holiday shading completes it.

### Gaps
- Notion, Height, and Shortcut's specific timeline implementations are not publicly documented in enough detail to compare interaction patterns.
- No usability research was found comparing Gantt-style vs. calendar-style scheduling for repair shops specifically.


## What data visualization widgets would be useful on a repair shop scheduler?

### Takeaway
The most actionable dashboard widgets for a repair shop are utilization heatmaps (tech × day grid with 80% target), revenue-per-tech bar charts, SLA compliance gauges (% on-time), and work-in-progress trend lines. The heatmap is the highest-value single widget.

### Cited Findings
- Resource Guru's schedule heatmap uses color coding for overutilization, underutilization, and free capacity; most teams aim for ~80% total utilization — [Resource Guru: Schedule Heatmap](https://help.resourceguruapp.com/en/articles/3381954)
- Forecast uses a three-tier scheme: under-booked (≤92%, partial green), fully booked (93–106%, green), over-booked (≥107%, red) — [Forecast: People Schedule](https://support.forecast.app/hc/en-us/articles/4775562212753)
- IBM Maximo's utilization view shows scheduled hours, available hours, and percentage by craft/date in a grid — [IBM Maximo Scheduling](https://www.ibm.com/docs/SSLPL8_cd/com.ibm.msc.doc/schedulingdashboard/t_view_resource_util_dash.html)
- Oracle JD Edwards uses a Staff Utilization Chart showing availability (green) and scheduled staff (blue) as colored bars — [Oracle JD Edwards](https://docs.oracle.com/en/applications/jd-edwards/asset-lifecycle/9.2/eoara/understanding-the-staff-utilization-chart-1.html)
- Datadog's dashboard is built on a fully responsive grid; widgets snap to grid, support grouping in tabs, and can be resized — [Datadog blog: Dashboards](https://datadoghq.com/blog/datadog-dashboards)

### Inferences
- A tech × week heatmap (cells colored green/amber/red at 80%/90%/100%+ thresholds) would let a shop owner see at a glance who's overloaded and who has capacity, far beyond what Orderry offers.
- Revenue-per-tech charts and average-repair-time gauges would directly address shop profitability questions that Orderry doesn't surface visually.
- A Datadog-style widget grid (snap-to-grid, resizable, groupable) is probably overkill for v1; a fixed dashboard with 4–6 curated widgets is more appropriate.

### Gaps
- No repair-shop-specific dashboard benchmark was found; utilization targets (80%) come from general resource-management tools.
- Grafana's specific grid/widget patterns were not returned in search results.


## What modern status indicator designs go beyond basic colored dots?

### Takeaway
Modern status designs combine semantic shape (not just color) with optional animation: multi-step progress rings, pill-shaped badges with icons, timeline step indicators, and subtle pulse animations for active states. Accessibility requires that color is never the only signal.

### Cited Findings
- Material Design specifies that progress indicators should change in ways that reflect actual process status and should never be purely decorative — [Material Design: Progress indicators](https://m2.material.io/go/design-progress-indicators)
- Chrome's progress ring guide prefers the native `<progress>` element over SVG-only rings for better semantics and accessibility — [Chrome: Progress Ring](https://developer.chrome.com/docs/modern-web-guidance/guides/ui-components/progress-ring)
- Salesforce's progress ring's active-step variant (blue for ongoing) lacks icons or descriptive text and is not accessible — demonstrating that color alone shouldn't carry status — [Salesforce: Progress Ring](https://developer.salesforce.com/docs/component-library/bundle/lightning-progress-ring/specification)
- Framer's StepProgress component offers animated step indicators with configurable numbering, labels, and easing (linear, ease, spring) — [Framer: StepProgress](https://www.framer.com/marketplace/components/stepprogress/)
- Android's guidance warns that spinners can increase perceived wait time for unknown durations — [Android: Progress indicator](https://developer.android.com/training/wearables/components/progress-indicator)
- SaaSUI recommends rendering each live state (blocked, overdue, unread) the same way every time so users can learn it — [SaaSUI: Kanban Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)

### Inferences
- For repair-shop work orders, a multi-step horizontal indicator (Received → Diagnosed → In Repair → Testing → Ready) with filled segments would convey progress far better than a single colored dot.
- Each step could carry a timestamp (small text below) to show how long the job has been in each phase — directly useful for SLA tracking.
- A subtle pulse animation (CSS `@keyframes` with scale 1→1.05 at 2s interval) on "In Repair" status would signal active work without being distracting.
- Pill badges with an icon prefix (wrench for in-repair, clock for waiting-parts, checkmark for done) add shape differentiation for color-blind users.

### Gaps
- No comprehensive comparison of status indicator patterns across SaaS tools was found; sources are scattered across individual design-system docs.


## What drag-and-drop interaction patterns feel most polished?

### Takeaway
The most polished DnD uses a physics-based drop (weighted feel), a lifted ghost card with a subtle shadow, highlighted valid drop zones, a placeholder at the landing position, optimistic UI updates, and always a keyboard alternative. Keep animations under 200–400ms.

### Cited Findings
- react-beautiful-dnd's physics-based drop animation makes the card feel weighted rather than snapping instantly — [Atlassian: react-beautiful-dnd animations](https://github.com/ivan-pik/react-beautiful-dnd/blob/master/docs/about/animations.md)
- Once the centre of item A passes the edge of item B, B moves out of the way — this is the core interaction model — [Atlassian: react-beautiful-dnd design principles](https://raw.githubusercontent.com/atlassian/react-beautiful-dnd/HEAD//docs/about/design-principles.md)
- react-beautiful-dnd moves non-primary animations to the GPU to avoid jank during drags — [Atlassian: react-beautiful-dnd animations](https://github.com/ivan-pik/react-beautiful-dnd/blob/master/docs/about/animations.md)
- dnd-kit recommends 200–400ms for drag/drop motion — [dnd-kit: Custom Animations](https://mintlify.com/clauderic/dnd-kit/examples/custom-animations)
- SaaSUI recommends: show a grabbed state (card lifts), highlight valid drop targets, show placeholder at landing, apply optimistic updates, return card with explanation on failure — [SaaSUI: Kanban Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Pair drag with keyboard-driven move and an explicit "move to" action for accessibility — [SaaSUI: Kanban Patterns](https://www.saasui.design/blog/saas-kanban-board-ux-patterns)
- Motion (Framer Motion) offers physics-based drag with momentum for React — [Motion: React Drag](https://motion.dev/docs/react-drag)

### Inferences
- For the Tekly scheduler, dnd-kit is the best choice for a React + Tailwind stack (react-beautiful-dnd is in maintenance mode; @hello-pangea/dnd is the fork).
- The ghost card should use `box-shadow: 0 8px 32px rgba(0,0,0,0.15)` and a slight `scale(1.02)` transform on grab, with `cursor: grabbing`.
- Snap-to-15-minute grid on the timeline + snap-to-column on the board gives a repair shop the right level of precision.
- Vibration API (`navigator.vibrate(10)`) on mobile can provide haptic-like feedback on snap, though browser support varies.

### Gaps
- No A/B testing or usability research comparing DnD libraries was found; preferences are based on design philosophy rather than measured outcomes.


## What dashboard layout patterns could inform a repair shop dashboard?

### Takeaway
Datadog's approach — a responsive snap-to-grid with grouped/tabbed widget areas — is the gold standard for observability dashboards. For a repair shop, a simpler curated layout with 4–6 fixed widgets (utilization heatmap, revenue chart, SLA gauge, queue count, today's schedule) is more appropriate than full customization.

### Cited Findings
- Datadog dashboards use a fully responsive grid; widgets snap to grid on placement, dragging, and resizing — [Datadog: Dashboards](https://datadoghq.com/blog/datadog-dashboards)
- Widget groups follow the grid like individual widgets and can be edited together — [Datadog: Dashboards](https://datadoghq.com/blog/datadog-dashboards)
- Tabs help manage large dashboards by grouping related widgets, reducing visual clutter — [Datadog: Dashboards](https://docs.datadoghq.com/dashboards/)
- Datadog's layout supports a variety of objects including images, graphs, logs, and custom widgets — [Datadog: Dashboard docs](https://docs.datadoghq.com/dashboards/)

### Inferences
- A repair shop dashboard should start with a fixed 2×3 or 3×2 grid of curated widgets rather than a blank canvas; customization can come later.
- Top row: 3 stat tiles (jobs today, revenue today, avg turnaround time) using large numbers with trend arrows.
- Middle: utilization heatmap (left, wide) + SLA compliance donut or gauge (right, narrow).
- Bottom: today's schedule timeline or upcoming jobs list.
- Each widget should have a consistent card treatment: `rounded-xl`, `border border-gray-200`, `bg-white`, `p-5`, matching the Stripe-style light aesthetic in the brand guidelines.

### Gaps
- Grafana's dashboard grid patterns were not covered in search results.
- Mixpanel's specific layout patterns were not found.


## What empty state designs, onboarding flows, and skeleton loading patterns feel most premium?

### Takeaway
Premium empty states serve as the first-run experience: they explain the space's purpose, show what the populated state will look like (via sample data or a preview), and provide a single prominent CTA. Skeleton loaders should be specified separately from empty states to prevent flash-of-empty during loading.

### Cited Findings
- Designers define an empty state as a deliberately designed screen that explains the space's purpose, why it's empty, and the action that fills it; a bare "no data" label is a missing empty state — [Kompassify: Empty States Guide](https://kompassify.com/blog/empty-states-guide)
- Placeholder content (sample data or a preview of the populated view) helps users see what they're building toward — [Kompassify: Empty States Guide](https://kompassify.com/blog/empty-states-guide)
- Define loading behavior separately from zero-data behavior so default fallback text doesn't flash during fetches; skeleton animations should render before the empty state — [SaaSUI: Empty State Examples](https://www.saasui.design/blog/saas-empty-state-examples)
- Empty states should never leave users stuck (no dead ends); always provide a clear next action — [Eleken: Empty State UX](https://www.eleken.co/blog-posts/empty-state-ux)
- A skeleton during a connection failure feels less jarring and makes the product look like it's still trying — [UX Magic: Empty States](https://uxmagic.ai/blog/empty-states-ui-design)
- Sources disagree on decoration: one argues lean layouts and component skeletons beat decorative artwork; another advocates illustrations with CTAs — [Various sources above]
- SaaSFrame catalogs 151 SaaS empty state examples across product categories — [SaaSFrame: Empty State Patterns](https://www.saasframe.io/patterns/empty-state)

### Inferences
- Tekly should have purpose-built empty states for each major view: Board (no jobs yet → "Create your first work order"), Schedule (no techs → "Add your team"), Clients (no clients → "Import or add your first client").
- Each empty state should include a minimal illustration or icon, 1–2 lines of explanatory text, and a single primary action button.
- Skeleton loading should match the final layout (card placeholders on the board, row placeholders on lists) using `animate-pulse` on `bg-gray-100` shapes, as is standard in Tailwind.
- For the light Stripe-style brand, lean/minimal empty states (icon + text + CTA) will look better than heavy illustrations.

### Gaps
- No controlled studies comparing empty state approaches (illustration vs. minimal) were found.
- Specific onboarding flow patterns (checklists, tours, tooltips) were not covered in the results; the search focused on empty states.
