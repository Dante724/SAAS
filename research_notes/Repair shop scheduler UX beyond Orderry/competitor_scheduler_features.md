# Repair Shop Scheduler & Board Features Beyond Orderry

## What scheduler/calendar features does each competitor offer?

### Takeaway
Most repair shop competitors offer basic calendar views (day/week/month) with drag-and-drop scheduling and technician assignment, but few go beyond Orderry's current scheduler which already has weekly overview, duration drag-resize, and per-employee/resource rows. The main gaps in Orderry that competitors exploit are: integrated online appointment booking (RepairDesk, Fixably), color-coded weekly job calendars with productivity tracking (AutoLeap), and Google Calendar sync (mHelpDesk, RepairDesk).

### Cited Findings

**Orderry (baseline):**
- Orderry's scheduler displays work orders by day of the week opposite the employee or resource responsible. Users can find available techs and equipment in the built-in calendar and create work orders immediately. — [Orderry Scheduler Feature Page](https://orderry.com/features/scheduler/)
- Recent enhancements include a weekly overview for all employees or resources, updated "Scheduled For" fields, and the ability to fine-tune order duration by dragging the edge of the order block on the calendar. — [Orderry Help: Scheduler Enhancements](https://help.orderry.com/en/articles/11012827)
- Orderry's scheduler, table, and board are three separate views that users can switch between. — [Orderry Help: Work Orders](https://help.orderry.com/en/articles/9133862)
- Route-aware scheduling is listed as "coming soon" and is not yet available. — [Orderry Features Page](https://orderry.com/features/)

**RepairDesk:**
- Offers Kanban, list, and calendar views for repair tickets. Tickets are sorted by due date, and overdue tickets get a red background. — [RepairDesk Ticket Management](https://repairdesk.co/feature/repair-ticket-management)
- An Appointments Pro add-on allows customers to book appointments from the shop's website. — [RepairDesk Blog: Appointment Scheduling](https://blog.repairdesk.co/2021/05/18/how-can-appointment-scheduling-in-your-repair-management-software-help-manage-work-load/)
- Employees can view scheduled tasks via Google Calendar mobile app integration. — [RepairDesk Blog: Job Scheduling 2025](https://blog.repairdesk.co/2025/10/31/best-job-scheduling-software-for-repair-shop/)

**RepairShopr / Syncro:**
- Syncro's Calendar page has a default view with an appointment-scheduling sidebar. A Toggle View switches to a horizontal timeline showing appointments for all technician accounts. — [Syncro Docs: Calendar Tab](https://docs.syncromsp.com/calendars-appointments/about-the-calendar-tabpage)
- RepairShopr added an "improved Schedule Viewer" for managing calendars with large teams, though details are sparse. — [RepairShopr Blog](https://www.repairshopr.com/?p=6043)
- Syncro supports a Calendar Token to view appointments in external calendar apps. — [Syncro Help: Calendar](https://syncro.helpjuice.com/en_US/about-the-calendar-tabpage)

**mHelpDesk:**
- Drag-and-drop calendar for assigning and rescheduling jobs, with text and email notifications on changes. — [mHelpDesk: Drag and Drop Calendar](https://mhelpdesk.com/features/drag-and-drop-calendar)
- Visibility into everyone's availability, automated assignment notifications, and automatic mobile device updates when a job is dispatched. — [mHelpDesk: Scheduling and Dispatch](https://mhelpdesk.com/features/scheduling-and-dispatch)
- Google Calendar sync. Described as "like Google Calendar and Outlook, but built specifically for field service businesses." — [mHelpDesk: Mobile Scheduling](https://mhelpdesk.com/features/mobile-scheduling)

**Fixably:**
- Appointment Manager with day and week view toggle. New-appointment form slides in from the right as a side panel. — [Fixably Help: Appointment Manager](https://fixably.helpjuice.com/en_US/appointment-manager-%E2%80%93-user-guide)
- Availabilities, closures, and appointments can be scoped to a single location or shared across all locations. — [Fixably Features](https://www.fixably.com/features/repair-order-management)
- Repair queue shows whether a device has been assigned, which technician is working on it, and how long it has been in service. Each location has its own queue. — [Fixably: Repair Order Management](https://www.fixably.com/features/repair-order-management)

**CellSmart POS:**
- No scheduler, calendar, or board view found. The product focuses on POS and repair ticket tracking with technician assignment via commission templates. — [CellSmart POS Repair](https://cellsmartpos.com/repair); [TrustRadius](https://www.trustradius.com/products/cellsmart-pos/details)

**RepairQ (ServiceCentral):**
- Offers a Repair Queue and custom workflow statuses but no confirmed visual board or calendar. Check-in combines customer, equipment, issues, diagnostics, and sales in one flow starting from appointments, quotes, or walk-ins. — [RepairQ Products](https://repairq.io/products/repairq)
- Online quotes and scheduling are mentioned, with a future release (1.17) expanding online capabilities. — [RepairQ Blog](https://www.repairq.io/?p=10291)

**AutoLeap (notable non-listed competitor):**
- Color-coded weekly job calendar with a productivity tracker built into the scheduler. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- Accept bookings, assign jobs to techs, and use empty bays directly from the work board. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)

### Inferences
- Orderry's scheduler is already above average for the repair-shop category — most competitors lack duration-resize and resource rows.
- The biggest feature Orderry is missing compared to competitors is **integrated online appointment booking** (customer-facing booking widget that feeds into the scheduler).
- **Google Calendar / external calendar sync** is offered by RepairDesk, mHelpDesk, and Syncro but not confirmed in Orderry.
- **Productivity tracking overlaid on the calendar** (AutoLeap's approach) is a differentiator no other repair-shop tool offers.

### Gaps
- Could not find detailed feature lists for RepairQ's scheduler — their website returned 404 on the features-repair page.
- CellSmart POS scheduler features are unconfirmed; the product may not have one.
- No competitor's help docs describe conflict detection or capacity planning in a repair-shop context.


## What kanban/board innovations exist beyond basic status columns?

### Takeaway
Repair-shop kanban boards are mostly basic: status columns with drag-and-drop cards. No repair-shop competitor was found to offer WIP limits, card aging indicators, or swimlanes natively. AutoLeap's time-limit-per-stage with red card highlighting is the most advanced board innovation in this space. SLA timers exist in general field-service tools (monday.com, TopLeft for MSPs) but not in repair-shop-specific software.

### Cited Findings

**Orderry Board:**
- Columns are status groups. Cards are customizable via Settings > Forms Editor. Drag a card to change its status; closed status groups appear only during drag. — [Orderry Help: Board View](https://help.orderry.com/en/articles/9756372-brand-new-board-view-for-work-orders-and-estimates-in-orderry)
- No WIP limits, swimlanes, card aging, SLA timers, or board-level filters documented. — [Orderry Help: Board View](https://help.orderry.com/en/articles/9756372-brand-new-board-view-for-work-orders-and-estimates-in-orderry)
- Board can be grouped by a chosen criterion (from Board settings), not just status. — [Orderry Help: Board View](https://help.orderry.com/en/articles/9756372-brand-new-board-view-for-work-orders-and-estimates-in-orderry)

**AutoLeap Work Board (strongest competitor board):**
- Custom stage columns with no apparent limit on number of stages. Common: Estimate, Parts Order, Pending Approval, Invoice. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Time limit per stage**: Each stage can have a configurable time limit. When exceeded, the card turns red — an overdue alert. This is the closest to card aging found in repair-shop software. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Per-service urgency tags on cards**: Each service item on a card is tagged Urgent, In Progress, or Completed, so techs can prioritize without opening the full job. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Technician filter**: Shows which techs are busy vs. available. Jobs can be filtered by tech and reassigned. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Live parts and stock on cards**: Ordered parts and current stock levels displayed on the board card. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Inspection status on cards**: Whether vehicle inspection is done shows on the card. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Invoice from board**: Send invoices by text/email and see payment status directly on the board. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- **Multi-location boards**: Each location has its own board, switchable after one login. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)

**RepairDesk Board:**
- Kanban view with due-date sorting and red overdue highlighting. Custom workflows with sequential steps. — [RepairDesk Ticket Management](https://repairdesk.co/feature/repair-ticket-management)
- No WIP limits, swimlanes, or card aging mentioned.

**General repair/field-service boards (not repair-shop-specific):**
- WIP limits described as standard lean practice: cap on tasks per column to prevent overload. One source claims 20-35% cycle time decrease with consistent WIP limits, but this figure is unsourced. — [Service.Works Blog: Kanban for Appliance Repair](https://blog.service.works/service-business/appliance-repair/kanban-board-for-appliance-repair-jobs/)
- MSP-focused TopLeft offers swimlanes by client or tech, WIP limits, and color-coded SLA alerts on a ConnectWise/Autotask kanban overlay. — [TopLeft: MSP Dispatchers](https://www.topleft.team/use-cases/for-dispatchers)
- GitScrum proposes bay-management boards with stages: Waiting > Diagnosing > Parts Ordered > Repairing > Ready. — [GitScrum: Auto Repair](https://gitscrum.com/en/solutions/verticals/auto-repair-shop-management)

### Inferences
- **Stage time limits with red cards (AutoLeap)** is the single best board innovation Tekly should adopt — it's simple, visual, and no other repair-shop tool has it besides AutoLeap.
- **WIP limits** are a classic kanban feature that NO repair-shop-specific tool implements natively. Adding this would be a genuine differentiator.
- **Card-level urgency tags** (per-service-item, not just per-order) is a useful AutoLeap pattern worth considering.
- **SLA timers on board cards** exist in MSP/field-service tools but not in repair-shop software — this is an opportunity.
- **Swimlanes** (grouping rows by tech, priority, or customer type) are absent from all repair-shop boards found.

### Gaps
- Could not find any repair-shop tool with true card aging (opacity fade or color shift based on time in column).
- Could not find any repair-shop tool with customer-facing status boards (public kanban).
- Priority lanes (dedicated board rows for rush/VIP jobs) not found in any repair-shop software.


## Do any competitors offer split-screen or multi-view layouts?

### Takeaway
No repair-shop competitor was found to offer a true split-screen or multi-pane layout. The closest patterns are Fixably's slide-in side panel for appointment creation, and Syncro's toggle between calendar-with-sidebar and full-width timeline views.

### Cited Findings
- Fixably's Appointment Manager uses a right-side slide-in panel for creating new appointments while viewing the calendar. — [Fixably Help: Appointment Manager](https://fixably.helpjuice.com/en_US/appointment-manager-%E2%80%93-user-guide)
- Syncro toggles between a calendar view with an appointment-scheduling sidebar and a horizontal timeline view without the sidebar. — [Syncro Docs: Calendar Tab](https://docs.syncromsp.com/calendars-appointments/about-the-calendar-tabpage)
- Orderry's own table/board/scheduler toggle is a view-switcher, not a split-screen layout.

### Inferences
- A split-screen layout (e.g., board + scheduler side by side, or list + calendar) would be genuinely novel in this category.
- Slide-over drawers (like Tekly already has) are the closest the industry gets to split-screen.

### Gaps
- No vendor demo or documentation confirmed a true dual-pane layout in any repair-shop tool.


## Do any competitors have appointment booking integrated with the work order scheduler?

### Takeaway
RepairDesk and Fixably offer customer-facing online booking that feeds into the repair workflow, but it's unclear how tightly either integrates with the internal scheduler view. AutoLeap's work board accepts bookings directly. mHelpDesk has online booking that pushes to its dispatch calendar.

### Cited Findings
- RepairDesk's Appointments Pro add-on lets customers book from the shop's website. The blog describes it as reducing walk-in chaos. — [RepairDesk Blog: Appointment Scheduling](https://blog.repairdesk.co/2021/05/18/how-can-appointment-scheduling-in-your-repair-management-software-help-manage-work-load/)
- Fixably's Appointment Manager supports online booking scoped by location, with day/week views. — [Fixably Help: Appointment Manager](https://fixably.helpjuice.com/en_US/appointment-manager-%E2%80%93-user-guide)
- AutoLeap says you can "accept bookings" from the work board and assign them to empty bays. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- RepairQ mentions appointments as a starting point for the check-in flow but doesn't describe how they're scheduled. — [RepairQ Products](https://repairq.io/products/repairq)

### Inferences
- Tight booking-to-scheduler integration (customer books online → slot appears on internal scheduler → tech sees it) is rare but expected by modern shops.
- Orderry does not appear to have a customer-facing booking widget; adding one that feeds directly into the scheduler would match RepairDesk/Fixably and exceed most competitors.

### Gaps
- Could not confirm how deeply RepairDesk's Appointments Pro integrates with internal scheduling vs. just creating a ticket.
- mHelpDesk's online booking page returned 404; details are from search snippets only.


## What is each tool's approach to technician workload visibility?

### Takeaway
Technician workload visibility is weak across the category. Most tools show assigned jobs per tech but don't provide utilization rates, capacity bars, or workload balancing. AutoLeap's tech filter (busy vs. available) and Orderry's per-employee scheduler rows are the best found.

### Cited Findings
- Orderry displays work orders opposite the responsible employee or resource, letting managers see workload at a glance or individually. — [Orderry Scheduler](https://orderry.com/features/scheduler/)
- AutoLeap's board has a technician filter showing busy vs. available techs, and technicians log start/stop times in their app. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)
- mHelpDesk provides "visibility into everyone's availability" for dispatchers. — [mHelpDesk: Scheduling and Dispatch](https://mhelpdesk.com/features/scheduling-and-dispatch)
- RepairDesk allows reassignment based on "technician's expertise or availability" but doesn't describe how availability is visualized. — [RepairDesk Blog: Job Scheduling](https://blog.repairdesk.co/2025/10/31/best-job-scheduling-software-for-repair-shop/)
- CellSmart POS tracks technician productivity via reports but has no visual workload view. — [CellSmart POS Blog](https://cellsmartpos.com/blog/mobile-repair-service-management-software)
- AutoLeap includes a "productivity tracker" alongside its weekly job calendar, though no details on what metrics it shows. — [AutoLeap Work Board](https://autoleap.com/features/work-board/)

### Inferences
- **Capacity bars or utilization percentages per tech** are not offered by any repair-shop tool found. This is a major opportunity for Tekly.
- Combining Orderry-style per-tech rows with AutoLeap-style busy/available indicators and time tracking would be best-in-class.
- A "workload heatmap" (color-coded by hours booked vs. available) would be entirely novel in this space.

### Gaps
- No tool describes smart scheduling (auto-suggest best tech based on skills + availability + proximity).
- No tool describes conflict detection (double-booking alerts).
- Fixably and RepairQ workload features could not be confirmed from available documentation.


## Summary: Features Orderry Does NOT Have (Opportunities for Tekly)

| Feature | Who Has It | Orderry Has It? |
|---------|-----------|----------------|
| Customer-facing online booking widget | RepairDesk, Fixably, AutoLeap | No |
| Stage time limits with red card alerts | AutoLeap | No |
| Per-service urgency tags on board cards | AutoLeap | No |
| Live parts/stock on board cards | AutoLeap | No |
| Inspection status on board cards | AutoLeap | No |
| Invoice from board (send + payment status) | AutoLeap | No |
| Google Calendar / external cal sync | RepairDesk, mHelpDesk, Syncro | No (unconfirmed) |
| Calendar Token for external apps | Syncro | No |
| Productivity tracker on calendar | AutoLeap | No |
| WIP limits on board columns | None in repair-shop software | No |
| Card aging / time-in-column indicators | None in repair-shop software | No |
| Swimlanes (by tech, priority, customer) | None in repair-shop software | No |
| SLA timers on board cards | Only in MSP tools (TopLeft) | No |
| Split-screen / dual-pane layout | None found | No |
| Workload heatmap / capacity bars | None found | No |
| Conflict detection / double-book alerts | None found | No |
| Smart scheduling (auto-suggest tech) | None found | No |
