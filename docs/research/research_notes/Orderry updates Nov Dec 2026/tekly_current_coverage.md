# Tekly current feature coverage (codebase study, as of 2026-12-02)

Scope: local repo `/home/user/SAAS` (branch `claude/jolly-faraday-ur6znh`, main merged through PR #201, last commit 2026-11-11). Sources are repo files cited as `path:line` (backend routes are the line of the route decorator). No web sources used. 94 router files, ~1,088 HTTP routes (counted from decorators in `backend/routers/*.py`).

## What features exist per module?

### Takeaway
Tekly covers every module in the list with backend + React UI. The areas that are deep are work orders, inventory/PO/stock, finance/invoices, payroll, the public API and the Tekly Go phone app. The thinner ones are marketing (one campaigns page with 3 fixed segments), appointments (no resource/bay on the booking model, no recurrence), tasks (no recurrence), i18n (en/es/de/ar only), and AI (it runs without a model unless `ANTHROPIC_API_KEY` is set; several AI endpoints are stubs).

### Cited Findings

**Work orders (jobs)**: `backend/routers/orders.py`, `backend/routers/order_items.py`, `frontend-react/src/pages/orders/*`
- List, bulk actions, create, kanban board, archived/restore/delete — `backend/routers/orders.py:542,661,909,1208,1326,3732,3774,3784`
- Status changes with pre-checks, allowed transitions, and SLA timing flags/breaches — `orders.py:1495,1592,1447,1476,3799`; `backend/routers/statuses.py:421-464`
- Type, priority, currency, deposit, custom fields, notes, schedule, assign, code — `orders.py:2392,2432,2185,2358,4104,4143,4161,4200,4068`
- Intake photos with markup/labels — `orders.py:2246,2271,2303,2334`; UI `frontend-react/src/pages/orders/PhotoAnnotator.tsx`
- Lines and job kits (bundles) — `orders.py:4542,5162,5268,5386,5435`; split/collect items and "continue as linked job" — `order_items.py:228,261,324,360`
- Parts loop: create a PO from a job, receive stock to a line, reserve stock, incoming PO — `orders.py:3320,4240,3416,3499,2668,2712`
- Signatures, certificate PDF, comeback/warranty view, customer thread — `orders.py:2638,5533,5555,5582,5616,5653`
- Public track link (create/rotate/revoke), payment link, notify, duplicate, transfer between locations — `orders.py:3259,3281,3298,2838,3053,3169,3816`
- Scheduler (free slots, day and range views) and saved filters — `orders.py:3844,3930,4010,5481-5513`
- Checklists: templates, per-order checklists, recommend from a failed item, progress, auto-attach on status (Orderry Aug–Oct E4) — `backend/routers/checklists.py:225-747`
- Recommendations (deferred work) published to the customer, who approves them — `backend/routers/recommendations.py:110-341`
- Dropped jobs (reason required, balance written off, kept out of profit) — `docs/profit-and-dropped-jobs.md:1-30`
- Labour time per job, billed from the time clock — `orders.py:2752`; `backend/routers/timeclock.py:1132,1166`
- UI: `frontend-react/src/pages/orders/WorkOrdersHub.tsx` (696 lines), `WODrawer.tsx`, `CreateOrderDrawer.tsx`, `PartsPOPanel.tsx`, `RecommendationsPanel.tsx`, `JobTasks.tsx`

**Estimates**
- Estimates live on the order: edit, revisions, send, convert — `orders.py:2471,2503,2548,3117,2149`
- Estimate terms UI — `frontend-react/src/pages/orders/EstimateTerms.tsx`
- The customer accepts or declines from the track page or portal — `backend/routers/public.py:498,863`
- Expiry runs on the shop's day (commit 2026-11-06 "Memberships, warranty, pilot report and estimate expiry on the shop's day")
- AI estimate draft — `backend/routers/ai.py:60`; Sense draft — `backend/routers/sense.py:122`
- API: v1 estimates are read-only — `backend/routers/v1.py:632,639`
- Partial: no standalone estimate document; an estimate is an order state.

**Inquiries / leads**: `backend/routers/leads.py`, `frontend-react/src/pages/inbox/*`
- Board, paged list, inquiry types with respond-by time, missed-call settings, create, edit, convert to job — `leads.py:28,41,74-117,141,147,182,222,234`
- WS-C added device/IMEI, custom fields, an activity timeline, idempotent create, and missed call → inquiry with a call-back task — `CHANGELOG.md:125-160`
- Walk-in QR self check-in (points, posters, queue, convert) — `backend/routers/checkins.py:82-326`; `backend/routers/checkin_public.py:123-272`; UI `frontend-react/src/pages/inbox/WalkinsView.tsx`
- Chat → lead or order — `backend/routers/chats.py:405,435`

**Appointments**: `backend/routers/appointments.py`, `frontend-react/src/pages/appointments/AppointmentsHub.tsx`
- List, create, edit, availability, convert to order — `appointments.py:39,68,126,199,282`
- Public booking page (slug, slots, days, booking, request) and an embeddable widget — `public.py:1311-1632,1772`
- API v2 appointments with slots and cancel — `backend/routers/v2_bookings.py:264-509`
- Partial: the model has no resource/bay or recurrence field; it has employee, service, location, duration and status (booked|done|canceled|no_show) — `backend/models/__init__.py:856-870`. Resources exist as a separate CRUD — `backend/routers/resources.py:21-74`. Resource auto-assignment is listed under "Not doing for now" — `docs/roadmap/orderry-parity.md:99`.

**Chats / messaging**: `backend/routers/chats.py`, `frontend-react/src/pages/chats/ChatsHub.tsx`
- Thread list, messages, status/spam patch, create, send, inbound — `chats.py:52,99,118,144,185,209`
- Channels: whatsapp, sms, email, facebook, instagram — `chats.py:172-180`
- Inbound webhooks: Twilio SMS/WhatsApp, Meta (verify + post), and generic — `chats.py:250,300,318,380`
- Statuses new/reply_needed/replied/completed and spam (Orderry Aug–Oct C3) — `backend/models/__init__.py:887-905`; `docs/roadmap/orderry-parity.md:71`
- AI reply suggestion — `backend/routers/ai.py:88`
- Job conversation on the customer track page and portal — `public.py:1124,1224`
- Tekly Go hand-off: the phone opens SMS/WhatsApp with a template filled in — `backend/routers/mobile_messages.py:96-190`
- Notification templates, rules, quiet hours, variables, log — `backend/routers/notifications.py:49-510`
- Gmail/Outlook email connector — `backend/routers/integrations_email.py:19-177`; `backend/services/email_oauth.py:43-45`
- Partial: notifications are single-language (multilingual notifications are "Later / not planned" — `docs/roadmap/orderry-parity.md:108`). Sense agents do not send WhatsApp: "WhatsApp needs approved templates: not yet" — `backend/services/sense_agents.py` (CHANNELS constant).

**Clients / contacts**: `backend/routers/clients.py`, `frontend-react/src/pages/clients/*`
- CRUD, duplicates, merge preview/merge/undo, CSV import/export — `clients.py:102-501,258,807,855,918,654,978`
- Portal link — `clients.py:315,343`
- Documents, purchases, calls, feedback — `clients.py:554,572,1008,1029`
- Balance/store credit and payments — `clients.py:1048,1080,1129`
- Communication log with an AI suggestion — `clients.py:1155,1211,1247`
- Message templates — `clients.py:1284-1312`
- Tags with a filter (Orderry Aug–Oct D3) — `backend/routers/tags.py:33-179`; `frontend-react/src/pages/clients/TagFilterChip.tsx`
- Structured address — `CHANGELOG.md:155-157`
- Suppliers with ledger, pay, performance and price-list import — `backend/routers/suppliers.py:49-448`
- GDPR export/erase/consent — `backend/routers/compliance.py:60-322`
- Fleet accounts and statements — `backend/routers/analytics.py:153,180,295`

**Tasks**: `backend/routers/tasks.py`, `frontend-react/src/pages/tasks/TasksHub.tsx`
- CRUD, part request, feed, comments — `tasks.py:55,118,150,205,241,304,318,341`
- Subtasks (`parent_task_id`), multiple assignees, links to order/client/lead, priority, due date, on-time flag — `backend/models/__init__.py:1752-1775`; `tasks.py:224`
- Partial: no recurring tasks found (no recurrence field on Task).

**Timesheets / payroll**: `backend/routers/timeclock.py`, `backend/routers/payroll.py`
- Shift clock-in/out, roster, job timers (start/stop/switch), entries CRUD with approve/reopen/dispute/audit, My Work, timesheet approve, bill labour to an order — `timeclock.py:83-1166`
- Payroll: rules, balance, my earnings (`/me`, Orderry Aug–Oct E1), run/run-all, calculation with filters and detail (E2), CSV export, adjustments, accrue, attendance wages, runs pay/void, coefficients — `payroll.py:72-1218`
- Payroll statement print — `backend/routers/printing.py:388`
- UI: `frontend-react/src/pages/timesheets/*`, `frontend-react/src/pages/finance/PayrollCalcPanel.tsx`, `MyEarnings.tsx`, `EarningsBreakdown.tsx`
- Staff schedules — `backend/routers/schedules.py:42-118`
- Partial: there is no schedule/timesheet endpoint in the public API (only v1 time-entries — `v1.py:778,796`). This was listed as "Not doing for now" — `docs/roadmap/orderry-parity.md:99`.

**POS / sales**: `backend/routers/sales.py`, `frontend-react/src/pages/sales/SalesPOS.tsx`
- Quote, lookup by sku/barcode/code/mpn, list, create, pay, returns, receipt and emailed receipt, void — `sales.py:290,304,362,488,707,763,1125,1177,386`
- Scan-to-cart (keyboard wedge and camera, Orderry Aug–Oct F1) — `docs/roadmap/orderry-parity.md:92`
- Serialized items need an IMEI at the till — commit 2026-11-01
- Gift cards, coupons, loyalty — `backend/routers/engage.py:83-400`
- Card readers (Stripe/Square Terminal, simulated) — `backend/routers/terminals.py:61-236`
- Partial: card readers are off by default (`CARD_READERS_ENABLED`, commit 2026-11-06), sandbox only until live keys are added — `docs/roadmap/orderry-parity.md:107`. Tap to Pay on the phone is not built (needs native) — `docs/roadmap/orderry-parity.md:98`.

**Invoices / credit notes**: `backend/routers/finance.py`, `backend/routers/credit_notes.py`, `frontend-react/src/pages/invoices/*`
- Invoice list/get/create/patch/delete, attach/detach orders (group invoice), send, pay (partial, overpay keep/refund) — `finance.py:164-644`
- E-invoice UBL 2.1 / EN 16931 / Peppol BIS XML — `finance.py:270,295,315`. Not submitted to any authority — `backend/services/einvoice.py:1-15`
- Credit notes CRUD/issue/cancel (Aug–Oct B4) — `credit_notes.py:111-231`
- Display mode, record-payment drawer — `frontend-react/src/pages/invoices/RecordPaymentDrawer.tsx`
- Invoice-money rules (deposits, payment allocation, multi-job invoices) — `CHANGELOG.md:69-97`
- Legal entities and numbering — `backend/routers/settings_finance.py:43-221`
- Job fields on invoices (WS-B) — `docs/profit-and-dropped-jobs.md`
- Batch render — `backend/routers/documents.py:2298`
- Partial: no recurring invoices found (memberships do recurring billing — `backend/routers/memberships.py:564`).

**Catalog / price lists**: `backend/routers/catalog.py`, `catalog_products.py`, `bundles.py`, `pricing.py`
- Services CRUD with commissions, search, taxes — `catalog.py:148-566`
- Product categories, products CRUD, bulk, import/export, variants, serialize, barcodes (generate, multiple), serial generate, write-off — `catalog_products.py:85-1082`
- MPN, and the barcode source per label (Aug–Oct A3/A4) — `docs/roadmap/orderry-parity.md:54-55`
- Bundles/job kits — `bundles.py:58-236`
- Pricing types (price lists) with items, tiers, defaults, margin check — `pricing.py:64-460`
- Tax groups/rules/exceptions — `settings_finance.py:242-338`
- Currencies with rate history/lookup — `backend/routers/currencies.py:64-155`
- "Show on online booking" (A2) — `docs/roadmap/orderry-parity.md:53`
- Asset catalog (brands/models/groups/identifier rules, directory import) — `backend/routers/industry.py:80-520`
- Directories — `backend/routers/directories.py:120-487`
- Not doing: Shopify/WooCommerce tax and photo sync, bundle images — `docs/roadmap/orderry-parity.md:99`

**Inventory / purchase orders / stock**: `backend/routers/inventory.py`, `stock_docs.py`, `transfers.py`, `bins.py`, `serials.py`, `conversions.py`, `returns.py`, `sales.py` (`st_router` stocktake)
- Parts, scan, adjust, scan-adjust, bulk-adjust — `inventory.py:102-866`
- Postings with preview/commit/extract (AI from text or photo) — `inventory.py:467,504,673,826`
- Serial check and bulk IMEI entry (WS-A) — `inventory.py:735`
- Import resolve-products — `inventory.py:768`
- Movements, batches/FEFO, stock per warehouse — `inventory.py:992,1032,1089`
- Reservations — `inventory.py:1183-1248`
- PO list/create/edit, charge types, group, send, cancel, status, workflow, recost, supplier invoice, receive, receipts — `inventory.py:1385-2072`
- Reorder list, purchasing cockpit, reorder forecast → create POs, reorder digest — `inventory.py:2275-2499`
- Parts merge, apply markup, bulk — `inventory.py:2620-2767`
- Supplier returns and write-offs (with expired-stock suggestions) — `stock_docs.py:207-599`
- Transfers with status/receive/scan — `transfers.py:235-655`
- Bins with transfer and batches — `bins.py:65-417`
- Stocktake with lines/scan/import/post/settlement/export — `sales.py:1249-1972`
- Conversions asset↔product — `conversions.py:19-147`
- Serial units — `serials.py:43-153`
- Warehouses with access control — `backend/routers/warehouses.py:46-208`
- Assets: active/written-off filter, plate/IMEI search, transfer, write-off, convert — `backend/routers/assets.py:146-670`
- UI: `frontend-react/src/pages/inventory/InventoryHub.tsx` (1,451 lines), `PurchasingCockpit.tsx`, `StocktakeDrawer.tsx`, `PasteImport.tsx`, `BinsPanel.tsx`
- Deferred in the Jun–Jul sprint: per-warehouse replenishment (#14), expired write-off action (#13a), transfer custom statuses (#15), PO tax and payments (#13c) — `docs/plans/2026-10-24-orderry-jun-jul-sprint.md:53`. Also not doing: transfer shipments and delivery address — `docs/roadmap/orderry-parity.md:99,108`. No `delivery_address`/`shipping_address` field exists in models or routers (grep found none).

**Finance / cashboxes**: `backend/routers/cash.py`, `finance.py`, `frontend-react/src/pages/cash/*`, `finance/*`
- Cash accounts, total money, flow items (categories), transactions with correct/delete/restore, transfer between accounts — `cash.py:136-480`
- Order payment context/pay/prepay/refund/invoices — `cash.py:553-952`
- Balances and summary — `cash.py:1090,1103`
- Shifts open/current/movement/close, with a denomination count UI — `finance.py:1043-1143`; `frontend-react/src/pages/cash/DenomCountModal.tsx`
- Reconciliation, payouts, expenses, P&L, accountant CSV — `finance.py:912-1258`
- Supplier payments — `suppliers.py:107`
- Cash categories defaults — `backend/routers/staff.py:1284,1304`
- One open drawer per person; POS refunds go through the drawer (hardening PRs #129, #125 in the git log)

**Marketing**: `frontend-react/src/pages/marketing/MarketingHub.tsx`, `backend/routers/comms.py`, `engage.py`, `feedback.py`, `memberships.py`
- Campaigns (SMS/email) to fixed segments all/loyalty/lapsed, with send — `comms.py:443,453,479`; `MarketingHub.tsx:21,40,46`
- Call log tab — `MarketingHub.tsx:63`
- Gift cards, coupons (per client), loyalty — `engage.py:83-400`
- Feedback/reviews (five_point|like|nps) with a Google review URL — `feedback.py:31-174`
- Memberships/plans (recurring, pause/resume/transfer/pay-link, profitability report) — `memberships.py:227-665`
- Sense win-back agent (email only) — `backend/services/sense_agents.py`
- SMS budget cap counts win-back texts — commit 2026-11-05 "SMS cap"
- Partial: no segment builder, no A/B, no drip sequences, no campaign analytics beyond recipient count (inferred from `MarketingHub.tsx` being 163 lines).

**Reports**: `backend/routers/reports.py`, `custom_reports.py`, `insights.py`, `analytics.py`, `frontend-react/src/pages/reports/*`
- Dashboard, orders by status, low stock, report catalog run/export/CSV, company dashboard, job profitability, total profit (+CSV), home feed — `reports.py:61-1543`
- Custom report builder — `custom_reports.py:34-111`
- Insight cards — `insights.py:41-265`
- Analytics: technician productivity, location comparison, trends, fleet, business insights — `analytics.py:43-295`
- Go pilot report — `backend/routers/pilot.py:89`
- Feedback report — `feedback.py:174`
- Memberships profitability — `memberships.py:665`
- UI: `frontend-react/src/pages/reports/ReportsHub.tsx` (890 lines), `TotalProfit.tsx`

**Settings / roles / permissions**
- RBAC v2: permission catalog, roles, groups — `backend/routers/rbac.py:33-317`
- Staff roles, invites, employees, locations, company, inventory settings, public pages/subdomain — `backend/routers/staff.py:103-1262`
- Payroll scope (own/all/selected) — `docs/roadmap/orderry-parity.md:86`
- Statuses with reorder and transitions — `statuses.py:186-464`
- Forms/custom fields and layouts — `backend/routers/forms.py:25-984`
- Document templates with a GrapesJS/Tiptap editor, AI generate, auto-print — `documents.py:420-581,1468,2054`; commits 2026-11-10
- Brand & details setup — `frontend-react/src/pages/settings/documents/BrandDocumentsPage.tsx`
- Label templates — `printing.py:73-142`
- Numbering, legal entities, taxes — `settings_finance.py`
- Automations rules — `backend/routers/automations.py:101-189`
- SSO — `backend/routers/sso.py:66-149`; MFA — `backend/routers/mfa.py:23-74`; session/device management — `backend/routers/devices.py:39-125`
- Audit log and SIEM — `compliance.py:28`; `backend/routers/platform.py:114`
- Retention — `compliance.py:362`
- Branding/white-label — `platform.py:58-98`
- Prefs — `backend/routers/prefs.py`
- Subscription plans Solo/Shop/Pro with feature gating — `CHANGELOG.md:3-39`
- Platform admin portal (React) — `frontend-react/src/admin/AdminApp.tsx`; `backend/routers/admin.py:145-1107`
- UI: `frontend-react/src/pages/settings/SettingsHub.tsx` (2,633 lines) plus ~30 settings components

**Integrations / payments / telephony**
- Online payments via Stripe, Square, SumUp, simulated (intents, checkout, webhooks) — `backend/services/payments.py:160`; `backend/routers/payments.py:43-404`
- Terminals — `terminals.py`
- Telephony: Twilio voice (config/test/click-to-call/voice + status webhooks) and Aircall (behind `AIRCALL_ENABLED`) — `backend/routers/telephony.py:77-443`; `comms.py:120,221,291`
- Auto-create contacts from calls (D2) — `telephony.py:391,397`
- AI call insights — `backend/routers/comms_ai.py:39,69`
- Accounting: QuickBooks (connect/sync/pull/mappings/logs) — `backend/routers/integrations_qbo.py:19-108`; Xero (connect/sync) — `backend/routers/integrations_xero.py:17-57`
- E-commerce integration stub (sync-order) — `comms_ai.py:155-191`
- VIN/HIN/IMEI lookups — `backend/routers/lookups.py:15-25`
- Integration credentials store — `backend/routers/integrations_credentials.py`
- Web push (VAPID) — `backend/routers/push.py:28-68`
- Media offload — `backend/routers/media.py`
- Partial: payments and telephony are sandbox/test-mode by default. Live use needs `ALLOW_LIVE_PAYMENTS`/`ALLOW_LIVE_TELEPHONY` and live credentials — `docs/roadmap/orderry-parity.md:107`. Xero has only sync and no pull — `integrations_xero.py`. No Zapier/Make connector found in routers.

**Public API / webhooks**
- API v1: contacts, orders, estimates, products, appointments/bookings, invoices, credit notes, time entries, OpenAPI docs — `backend/routers/v1.py:254-883`
- API v2: contacts, inquiries (+convert), inquiry types, tags, services, bundles, products (writable), webhook subscriptions, OpenAPI — `backend/routers/v2.py:91-672`
- v2 records: locations, employees, contacts patch, orders (lines/patch/status/comments), invoices with payments — `backend/routers/v2_records.py:101-692`
- v2 appointments — `v2_bookings.py`
- Bulk export — `platform.py:135`
- API keys with scopes, rotation and per-key rate limits — `backend/routers/apikeys.py:81-190`; `CHANGELOG.md:98-124`
- Webhooks CRUD/rotate/test/deliveries/redeliver — `backend/routers/webhooks.py:68-260`
- Event catalogue (28 events): appointment.created/updated/cancelled, booking.created, bundle.*, contact.created/updated, estimate.accepted, inquiry.created/updated/converted, invoice.created/paid, lead.created, order.created/updated/status_changed/closed, payment.recorded, product.created/updated, tag.*, time_entry.stopped, webhook.test — `backend/services/webhooks.py` (EVENT_CATALOGUE)
- Developer docs — `docs/developers/10-api-v2.md`
- Partial: no API for tasks, POs/stock, sales/POS, cash, or schedules, and no webhook events for task, stock, sale or PO (inferred from the route list and event catalogue).

**Mobile / technician app**
- Tekly Go PWA at `/go`: screens Today, Tasks, Scan, Clock, More, Job, NewJob, Inquiries, PartAsset — `frontend-react/src/go/screens/*`
- Create jobs/estimates/tasks, photos, items, signature, finish & pay (cash/card/pay link), offline encrypted queue, PIN/Face ID lock, message hand-off, inquiries offline with idempotency — `CHANGELOG.md:167-278`
- Technician API: dashboard, notifications, preferences, client/device history — `backend/routers/tech.py:54-355`
- Legacy `/tech` page still served — `CHANGELOG.md:274-278`
- Partial: no native app. Tap to Pay and native SDKs are deferred — `docs/roadmap/orderry-parity.md:98`. Live push still needs a real-device test — `NEXT_TASK.md:88-91`.

**AI features**
- `/api/ai`: status, order summary, estimate draft (prices only from the catalog, hidden from staff who can't see prices), chat reply suggestion, product description, recognize items, transcribe, remove background — `backend/routers/ai.py:24-146`
- AI posting extraction from text or photo — `backend/services/ai.py:127`
- AI document template generation — `documents.py:1468`
- AI call insights — `comms_ai.py:39,69`
- Tekly Sense: learned estimate drafts, deferred work, margin check, daily brief (email/push), "together" upsell, service-due, watchdog with review, agents (collections, quote follow-up, win-back) as drafts the owner approves — `backend/routers/sense.py:24-276`; `backend/services/sense.py:149-830`; `backend/services/sense_agents.py`
- Partial: LLM calls go to Anthropic only when `ANTHROPIC_API_KEY` is set, otherwise a "stub" provider — `backend/services/ai.py:42-47`. `transcribe_audio(audio_present, hint)` and `remove_background(image_present)` take only flags, which suggests they are stubs — `backend/services/ai.py:394,408`. No AI voice agent or AI chatbot answering customers was found.

**Other**: memberships/service plans — `memberships.py`; self check-in kiosk — `checkins.py`; customer portal — `public.py:778-863`; i18n locales en/es/de/ar with RTL — `frontend-react/src/i18n.ts` (63 lines); `CHANGELOG.md:950`.

### Inferences
- The strongest parity is in work orders, inventory and finance, which match or exceed Orderry. Comparing against Orderry's Nov–Dec launches will mostly turn up gaps in marketing automation, scheduling/resources, multilingual notifications, native mobile/Tap to Pay, e-commerce sync, and live (non-sandbox) payments and telephony.
- Several capabilities exist but are switched off by default (card readers, Aircall, Sense agents, live payments and telephony). A Nov–Dec Orderry feature in these areas may be "built, not launched" in Tekly rather than missing.

### Gaps
- I did not open each frontend page to confirm that every backend endpoint is wired in the UI. `REACT-PARITY-MAP.md` is stale (it lists inventory tabs as "label only", but later commits and `InventoryHub.tsx` at 1,451 lines show them built).
- The legal-placeholder CI step is warn-only (commit 2026-11-10), so legal details are still pending. Its impact on features was not assessed.

## What did the earlier Orderry-parity work already cover?

### Takeaway
Two parity rounds have shipped:
- Orderry's **Aug–Oct 2026** releases: 24 features and 3 bugs, workstreams A–F, done 2026-10-22.
- Orderry's **Jun–Jul 2026** releases: 23 gaps, workstreams A, B and C, merged 25–26 Oct and hardened into November.

Payments and telephony are built but sandbox-only. A short list was explicitly deferred.

### Cited Findings
**Orderry Aug–Oct 2026 round** (`docs/roadmap/orderry-parity.md`)
- Matched ("Done"), Now: A1 service-save data loss, A2 show on online booking, A5 scheduled date on track page, B1 invoice display mode, B2 record invoice payment, C1 `{total}` currency, C2 template variables — `docs/roadmap/orderry-parity.md:105`
- Matched ("Done"), Next: A3 MPN, A4 barcode source per label, B3 overpayment, B4 credit notes, C3 chat statuses/spam, C4 retire dead inbox, E1 my earnings, E2 payroll filters/drill-down, E3 payroll scope, E4 checklist auto-attach, F1 scan-to-cart — `docs/roadmap/orderry-parity.md:106`
- Built in sandbox only, go-live pending live creds, webhooks, flags, Twilio Geo Permissions and a legal check on call consent: D1 Twilio voice, D2 auto-create contacts from calls, D3 tag filter, F2 Stripe Terminal, F3 Square Terminal, F4 guardrails — `docs/roadmap/orderry-parity.md:107`
- Outcome: merged with a 27-finding review fixed; 1,931 backend tests and 291 Vitest tests passing — `docs/roadmap/orderry-parity.md:134-147`
- Deferred ("Later", not planned): Tap to Pay native, multilingual notifications, delivery address + shipments, real e-commerce sync — `docs/roadmap/orderry-parity.md:108`
- "Not doing for now": Shopify/WooCommerce tax and photo sync, bundle images, per-contact currency ledgers, resource auto-assignment, schedule/timesheet API endpoints, transfer shipments, delivery address — `docs/roadmap/orderry-parity.md:99`

**Orderry Jun–Jul 2026 round** (`docs/plans/2026-10-24-orderry-jun-jul-sprint.md`; the source gap doc `orderry-jun-jul-2026-gap.md` is not in the repo)
- Before the sprint the gap analysis found 0 full, 13 partial and 10 missing — `docs/plans/2026-10-24-orderry-jun-jul-sprint.md:7`
- WS-A, stock intake: bulk IMEI/serial entry, asset active/written-off filter, product type on posting import, import into PO, custom line "Save to catalog", plate/IMEI/serial search. Shipped in commit 2026-10-25 "Stock intake: bulk IMEI/serial entry, asset filter, typed import, PO paste-import, custom catalog lines, plate search" (git log).
- WS-B, profit: total profit report, dropped jobs, profit of unsuccessful jobs, report filters, job fields on invoices, continue as linked job. Shipped 2026-10-25 "Workstream B: …" (git log); `docs/profit-and-dropped-jobs.md`.
- WS-C, inquiries: missed call → inquiry, richer inquiries, inquiries in Tekly Go, API v2 + webhooks, half-built settings switched on (comment/file visibility, public employee name, auto-print on create), structured address, Aircall adapter — `CHANGELOG.md:98-160`
- Deferred from Jun–Jul: per-warehouse replenishment (#14), expired write-off action (#13a), transfer custom statuses (#15), PO tax and payments (#13c) — `docs/plans/2026-10-24-orderry-jun-jul-sprint.md:53`

**Earlier settings-parity batch** (from `docs/ORDERRY_UI_RESEARCH.md`, `docs/BUILD_ROADMAP_PARITY.md`)
- P1 numbering + legal entities, P2 tax depth, P3 price lists, P4 parity pack, P5 RBAC v2 — `docs/BUILD_ROADMAP_PARITY.md:14-174`
- Implementation is visible in `backend/routers/settings_finance.py` (numbering, legal entities, tax groups/rules/exceptions), `pricing.py` (price types) and `rbac.py` (catalog/roles/groups). Docs: `docs/numbering-entities-tax.md`, `docs/price-lists.md`, `docs/parity-rbac.md`.

**Since then (Nov 2026)**, the work was mostly hardening and polish rather than new parity features (git log 2026-11-01..11-11):
- recheck permission fixes
- shop-clock time zones
- idempotency
- one-server deploy
- a template editor with Design/Text modes
- simple document brand setup
- subscription billing plans
- a design premium pass

### Inferences
- Tekly has no record of any Orderry release after October 2026. The Nov–Dec 2026 comparison is the first one for that window.
- The deferred items are likely candidates if Orderry's Nov–Dec launches touch the same areas: multilingual notifications, delivery/shipping, e-commerce sync, resource auto-assignment, per-warehouse replenishment, transfer statuses, PO tax/payments, and Tap to Pay.

### Gaps
- `orderry-jun-jul-2026-gap.md` (the 23-feature list) is not in the repo, so the Jun–Jul features can't be mapped one-to-one by Orderry name. Only the gap numbers in the sprint plan survive.
- Whether each Jun–Jul item reached full parity (versus partial) was not re-verified feature by feature. The evidence is commit messages and changelog entries.

## What is listed as open/next work in ROADMAP.md and NEXT_TASK.md?

### Takeaway
Both files are older planning documents and partly stale. NEXT_TASK.md leaves two environment-bound items open: an e2e/Lighthouse CI run and a live web-push test. ROADMAP.md lists phases, several of which have since been delivered in whole or in part.

### Cited Findings
- NEXT_TASK.md open item 1: run the Playwright + Lighthouse suite in CI and confirm thresholds ≥ 90 — `NEXT_TASK.md:83-86`
- NEXT_TASK.md open item 2: live-fire web push (VAPID keys, real device, foreground and background) — `NEXT_TASK.md:88-91`
- NEXT_TASK.md points to two tracks:
  - Track A, Orderry parity: payments breadth incl. Square/SumUp/terminals, gift cards/promotions/loyalty, VIN/IMEI decode, Xero, AI depth, Gmail/Outlook connector, VoIP + campaigns + Zapier, fleet accounts, owner insights.
  - Track B, enterprise: SSO/MFA/SCIM, RBAC v2, audit/GDPR/PII encryption, rate limiting, job queue, media offload, observability, franchises/white-label, SIEM + bulk APIs.
  - Source: `NEXT_TASK.md:93-101`
- Most of Track A/B exists in code:
  - Square/SumUp: `services/payments.py:160`
  - gift cards and loyalty: `engage.py`
  - VIN/IMEI: `lookups.py`
  - Xero: `integrations_xero.py`
  - Gmail/Outlook: `integrations_email.py`
  - campaigns: `comms.py:443`
  - fleet: `analytics.py:153`
  - SSO/MFA: `sso.py`, `mfa.py`
  - RBAC v2: `rbac.py`
  - SIEM and bulk APIs: `platform.py:114,135`
  - white-label branding: `platform.py:58`
  - Zapier and SCIM: no router found.
- ROADMAP.md phases:
  - Phase 0: cleanup.
  - Phase 1: wire existing backend into React (asset catalog admin, stock adjust/FEFO, fleet analytics, loyalty/coupon/gift redemption, supplier ledger, special-order parts loop, archived/bulk orders, AI call insights).
  - Phase 2: scanning, deep stocktake, conversions, webhook log.
  - Phase 3: i18n full port, PWA/offline/push, technician app, platform-admin console.
  - Phase 4: AI-assisted migration/onboarding, agentic shop assistant, multi-trade positioning.
  - Source: `ROADMAP.md:11-51`
- Evidence that ROADMAP.md is largely delivered:
  - the technician app is Tekly Go (`frontend-react/src/go/`)
  - the platform admin is in React (`frontend-react/src/admin/`)
  - the agentic assistant is Tekly Sense agents (`backend/services/sense_agents.py`)
  - scanning: `backend/routers/scan.py`, `inventory.py:152`
  - stocktake depth: `sales.py:1328-1972`
  - webhook deliveries: `webhooks.py:230-260`
- i18n is still partial: `frontend-react/src/i18n.ts` is 63 lines with en/es/de/ar keys, against the legacy 287-line dictionary that `ROADMAP.md:42` calls critical.
- AI-assisted migration: there is a generic import pipeline with templates, mapping, preview, commit and undo (`backend/routers/imports.py:53-183`) and AI posting extraction (`inventory.py:826`). No full "import a shop's old system in a day" AI flow was found.

### Inferences
- The real open backlog sits in the deferred lists of the two parity docs, plus go-live items (live payments/telephony/push, the e2e CI run), i18n depth, Zapier/SCIM, and native mobile. ROADMAP.md and NEXT_TASK.md were not updated after the Oct–Nov parity work, and NEXT_TASK.md still describes "Phase 3 … 50 pytest pass".

### Gaps
- No current (Nov–Dec 2026) backlog file was found. The latest plan is `docs/plans/2026-11-10-simple-document-setup.md`, which was not read in detail.
