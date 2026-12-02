# Orderry's November ships phone features, not modules

Between 1 November and 2 December 2026, Orderry (the repair-shop SaaS formerly called RemOnline, now sold as "RO App" in Ukraine and the CIS) has **no dated entry in its own official release notes**. The only launches with dates come from app-store listings. The RO App Android app updated on **24 November 2026** with **Caller ID**, which shows the client's name on incoming calls. An Orderry iOS release, **v7.13 / 7.13.1** (probably 7–9 November 2026, though the year is not shown), added **marketplace chat channels (OLX, Rozetka, Prom), starting new conversations, message reactions and replies, a chat details view, and checklists in the mobile app**. The bigger launch announced for this quarter, a **Deals sales pipeline alongside a separate CRM product "coming in Q4 2026"**, still shows as "in progress" and has not been confirmed as shipped. The main limit on all of this: **Orderry's websites, help center, app stores, API docs and the web archive could not be read directly from this environment.** The network policy blocked orderry.com, help.orderry.com, roapp.io, help.roapp.io, roapp.readme.io, apps.apple.com, play.google.com and web.archive.org. Every Orderry fact below therefore comes from search-engine snippets and summaries of those pages, and each item carries a confidence label. For Tekly, the gap is narrower than the headlines suggest. Tekly already has chat statuses and spam, credit notes, partial invoice payments, checklists on the job screen in Tekly Go, and a call-direction setting for auto-created contacts. The useful responses are mostly small:

- connect the incoming-call card that already exists in the backend;
- give Tekly Go a real chats inbox;
- decide now whether to answer Orderry's Deals pipeline before it launches.

## The evidence comes from snippets, so every item carries a confidence level

All three research tracks hit the same wall. Direct fetches of every Orderry-owned host, the app stores and the Wayback Machine failed with DNS or proxy-403 errors. So no article body, sitemap, "updated" timestamp, version-history page or API changelog was read in full. Orderry publishes in two official places. The first is the Intercom help-center **"Product Updates" collection, with one sub-collection per month**. The second is the marketing changelog at orderry.com/whats-new, whose month headings **show no year** ([Product Updates](https://help.orderry.com/en/collections/9051931-product-updates); [What's New](https://orderry.com/whats-new/)). Searches in English, Ukrainian and Russian found **no "November 2026" or "December 2026" sub-collection**. The newest one indexed with its full contents was **July 2026** ([July 2026](https://help.orderry.com/en/collections/19678253-july-2026)). The Spanish RO App help center's newest collections were September and October 2026 ([Actualizaciones de RO App](https://help.roapp.io/es/collections/7393621-actualizaciones-de-ro-app)).

Intercom article IDs grow over time. The newest Orderry ID seen was about **17.26 million (September 2026)**, so any Nov–Dec 2026 article would carry a higher ID, and none surfaced. The most likely explanation is that Orderry either had not yet posted its November roundup (it usually publishes these early in the following month) or search engines had not indexed it by 2 December. Either way, the findings below are a lower bound and need a re-check once those hosts are allowed.

**The undated "November" sections are a trap.** The "November" items on orderry.com/whats-new are new Public API methods, bulk order duplication, bulk status change and emailing a supplier. They match the help center's **November 2025** collection ("Other November Updates: Bulk Order Duplication and More"; "Purchase Orders Improvements") ([November 2025](https://help.orderry.com/en/collections/16459674-november-2025)). The RO App "November" section (bulk duplication, Nova Poshta, notifications in the client's language, Public API v2 endpoints for tasks, stock and invoices) overlaps those same items. That section is also most likely **November 2025**, around the time RemOnline was renamed RO App ([roapp.io/uk/whats-new](https://roapp.io/uk/whats-new/); [RO App What's New](https://roapp.io/whats-new/)). The "December System Updates: Automatic Contact Creation from Calls" article is from **December 2025**: its search metadata gave an age of about 364 days ([help article 12982848](https://help.orderry.com/en/articles/12982848-december-system-updates-automatic-contact-creation-from-calls-and-more)). This report counts none of these as 2026.

| Item | Date evidence | Source type | Confidence it shipped in Nov–Dec 2026 |
|---|---|---|---|
| Caller ID on incoming calls (mobile) | Google Play "Updated Nov 24, 2026" (RO App) | App-store snippet | **Medium-high** for RO App Android; medium for Orderry-branded and iOS apps |
| Chats: OLX/Rozetka/Prom channels, start conversation, reactions/replies, chat details | iOS v7.13/7.13.1 "Nov 9" (no year); one summary says Google Play 2026-11-07 | App-store snippet | **Medium** |
| Checklists in mobile release notes | Same v7.13 notes; help articles probably from ~Aug–Sep 2026 | App store + help-center snippets | **Medium** for the mobile release; the feature itself is older |
| Deals pipeline + CRM product | Announced "coming in Q4 2026"; homepage says "in progress" | Official blog/homepage snippets | **Low** (announced, not shown as shipped) |
| Contacts from calls: call-direction setting | Undated; article ID suggests ~Aug–Sep 2026 | Help-center snippet | **Low** for the window (probably shipped before it) |
| Pricing/plan change | None found; tiers still $39/$69/$99/$199 | Third-party aggregators | No change found |

## Caller ID and mobile chats are the only dated November launches

**Caller ID (24 November 2026, medium-high confidence).** The RO App Android listing (`ru.remonline.staff`) reads "Updated on Nov 24, 2026" with the notes "Caller ID: see the client's name on incoming calls. Bug fixes and minor improvements." ([Google Play, RO App](https://play.google.com/store/apps/details?id=ru.remonline.staff&hl=en_US)). The same Caller ID line appears in the Orderry iOS version history, but its date was not visible there ([App Store, Orderry](https://apps.apple.com/us/app/orderry/id1570616546)). The store note gives no detail on how it works.

The closest documented behaviour is the older web feature. For VoIP calls, an **incoming Call card in the bottom-right corner** shows the client whose mobile number matches the caller, or "Unknown client" if none matches, together with **the amounts of that client's open work orders** ([VoIP Telephony in Orderry](https://help.orderry.com/en/articles/9134428-voip-telephony-in-orderry)). The mobile Caller ID most likely brings that client match to the phone. Four things remain unknown:

- whether the name appears on the phone's native incoming-call screen or only inside the app;
- which telephony providers it supports;
- whether it needs a permission;
- whether the Orderry-branded Android app has it too.

**Mobile chats in v7.13 (early November 2026, medium confidence).** The US App Store "what's new" text for v7.13 lists a Chats update with these items:

- "New channels: OLX, Rozetka, Prom";
- starting new conversations from the app;
- message reactions and replies;
- a chat details view.

The 7.13.1 entry repeats these notes ([App Store, Orderry](https://apps.apple.com/us/app/orderry/id1570616546); [Orderry Work Orders](https://apps.apple.com/us/app/orderry-work-orders/id1570616546)). The snippet showed "Nov 9" without a year, and the page-age metadata did not match. One separate summary put the release on Google Play on **7 November 2026**. OLX, Rozetka and Prom are Ukrainian marketplaces. Their appearance in the international iOS notes points to a **shared codebase with RO App**, so these channels matter little to US or EU shops. The reactions, replies and "start a conversation" features are the parts that carry over to any market.

**Checklists in mobile (medium confidence on the release; the feature is older).** The same App Store notes say "Checklists are here — standardize inspections and keep the results in the work order." The help center describes how they work:

- checklists attach to orders and can be filled on web or mobile;
- each item gets a result of **Pass, Fail, Caution or Unknown**;
- each item can take file uploads;
- templates are controlled by a "create and customise checklist templates" permission.

([Checklists: A New Tool for Standardizing Checks in Orders](https://help.orderry.com/en/articles/16774841-checklists-a-new-tool-for-standardizing-checks-in-orders); [How to Use Checklists in the Mobile App](https://help.orderry.com/en/articles/16775316-how-to-use-checklists-in-the-mobile-app)). One summary placed checklists under September 2026. The most consistent reading is that checklists launched on the web around September and reached the mobile release notes in November.

Taken together, the mobile releases run at roughly **two- to four-week intervals**: RO App 7.12 on 23 October ([AppBrain](https://www.appbrain.com/app/ro-app/ru.remonline.staff)), 7.13/7.13.1 in early November, and the Caller ID build on 24 November. They point to a clear Q4 theme: **client communications and call-to-client matching on the phone.** No December 2026 store release, social post, YouTube video, press release or partner announcement was found. Users have not reacted yet either. Capterra stays at about **4.7 from 35 reviews** and was last updated in March 2026 ([Capterra](https://capterra.com/p/151174/Orderry/reviews/)). G2 shows about 4.4 from about 16 reviews ([G2](https://www.g2.com/products/orderry/reviews)). No review mentions the November features.

## Deals and CRM were promised for Q4 but have not been shown as shipped

The biggest possible launch in the window has not been confirmed. When RO App announced its new plan structure, effective **1 September 2026**, it said: "CRM (coming in Q4 2026) A dedicated solution for customer management, launching alongside our new Deals module" ([Introducing New RO App Plans](https://roapp.io/blog/introducing-new-ro-app-plans-for-every-stage-of-business-growth-10493/)). Orderry's homepage lists Deals as **"in progress": "a sales pipeline to track every deal from first contact to close"** ([orderry.com](https://orderry.com/)). No dated launch note, help article, store note or third-party mention of Deals going live was found, so it should be treated as **announced and imminent, not shipped**.

Little is known about how it will work. From the wording, it is a stage-based pipeline that sits before (or beside) Orderry's existing Inquiries/Lead Funnel and covers the path "from first contact to close". Making CRM a separate product in RO App's lineup suggests it may be sold as an add-on or tier, but that is inference. Orderry's own pricing shows no change: third-party listings agree on **Hobby $39, Startup $69, Business $99, Enterprise $199 per month**, with Hobby capped at 2 employees and 1 location ([Orderry Pricing](https://orderry.com/pricing/); [Capterra](https://www.capterra.com/p/151174/Orderry/)). Whether Orderry's international plans adopted RO App's September restructure is not confirmed.

Two adjacent items sit just before the window. Both look like groundwork for a CRM push:

- **The call-to-contact automation update (probably Aug–Sep 2026, low confidence on date).** It adds a call-direction setting, "Incoming" (the default) or "All". It puts the phone number first in the names of new auto-created contacts. It assigns a manager automatically: the user who placed the call when the call is made inside Orderry, or a user with access to the extension when it is made outside ([Update to Auto-Created Contacts from Calls](https://help.orderry.com/en/articles/16250993-update-to-auto-created-contacts-from-calls); [RO App copy](https://help.roapp.io/en/articles/16250988-update-to-auto-created-contacts-from-calls)).
- **The October 2026 items: "Chat Statuses and a Spam Folder", "Credit Notes and Partial Payments for Invoices", and "Public API v2: new endpoints for Work Schedules and Timesheets"** ([Product Updates](https://help.orderry.com/en/collections/9051931-product-updates); [What's New](https://orderry.com/whats-new/)). Only the headlines were retrievable. The help-center October entry reportedly leaves out credit notes, so their year is not fully settled.

## Tekly already matches most of what Orderry shipped this autumn

The coverage check against the repo (as of 2 December 2026) shows that the two earlier parity rounds (Orderry's Jun–Jul and Aug–Oct 2026 releases) already absorbed most of the features above:

- **Chat statuses and spam.** Tekly has the statuses new, reply_needed, replied and completed, plus spam (`backend/models/__init__.py:887-905`).
- **Credit notes.** Tekly has full credit notes (`backend/routers/credit_notes.py:111-231`).
- **Invoice payments.** Partial payments and overpayment handling are covered (`backend/routers/finance.py:164-644`).
- **Checklists.** Templates, auto-attach on status, and a **ChecklistCard on the Tekly Go job screen** (`backend/routers/checklists.py:225-747`; `frontend-react/src/go/components/ChecklistCard.tsx`).
- **Contacts from calls.** The call-to-contact automation already has an **incoming/all direction setting, tag assignment and an assign-manager flag**, and names new contacts by their formatted phone number (`backend/routers/telephony.py:383-414`; `backend/services/call_contacts.py:231`). That matches Orderry's update point for point, but it is sandbox-only until live telephony is switched on (`docs/roadmap/orderry-parity.md:107`).

The real gaps sit around the November themes:

1. **Caller ID / incoming-call card.** Tekly has the backend half: `GET /api/telephony/incoming` returns ringing inbound calls with the matched `client_name`, and its docstring says it "powers the incoming-call card" (`backend/routers/telephony.py:443-465`). A search of `frontend-react/src` found **no React code calling it** and no incoming-call component. The endpoint also does not return open-order amounts, which Orderry's card shows.
2. **Chats in Tekly Go.** Tekly Go has no chats screen. Its screens are Today, Tasks, Scan, Clock, More, Job, NewJob, Inquiries and PartAsset (`frontend-react/src/go/screens/`), and its messaging is a hand-off that opens the phone's own SMS or WhatsApp app (`backend/routers/mobile_messages.py:96-190`). The data model has no message reactions or reply-to fields.
3. **Deals.** Tekly's `Lead` is a single inquiry with the statuses new, in_progress, won and lost. It has no stages, deal value, probability or expected close date (`backend/models/__init__.py:2513-2546`).
4. **Marketplace channels.** Tekly's channels are WhatsApp, SMS, email, Facebook and Instagram (`backend/routers/chats.py:172-180`). OLX, Rozetka and Prom are irrelevant unless Tekly targets Ukraine.

The tables below follow that order. Sizes: **S** means 3 days or less, **M** means 1–2 weeks, **L** means 3 weeks or more.

### (a) Responses to confirmed Orderry Nov–Dec 2026 launches

**No launch in the window meets the bar of "confirmed from Orderry's own release notes".** The help center has no November or December 2026 entries, and the store-listing items could only be seen as snippets. So this tier holds one task: verification.

| # | What to build | Why | Size | Module |
|---|---|---|---|---|
| A1 | Re-read help.orderry.com Product Updates, orderry.com/whats-new, roapp.io/uk/whats-new, roapp.readme.io changelog, both app-store version histories, and orderry.com/pricing (with Wayback diff) once the network allows those hosts; then re-tier the items below | Orderry's November roundup is probably about to publish; every item below is snippet-level | S (0.5–1 day) | Research / roadmap docs |

### (b) Responses to likely or unverified launches

| # | What to build | Why | Size | Module |
|---|---|---|---|---|
| B1 | **Incoming-call card (Caller ID) on web and Tekly Go.** Poll the existing `/api/telephony/incoming` endpoint (or push via web push/VAPID). Show the matched client, "Unknown caller" plus a "create contact/inquiry" button when there is no match, and add open-job count and outstanding balance to the endpoint's response. On Tekly Go, show it as an in-app banner plus a push notification. Native OS incoming-call ID is out of reach for a PWA. | Best-evidenced November launch (24 Nov); Tekly's backend is already done, so this is mostly UI; it pairs with D1/D2 telephony going live | S–M (4–6 days) | Telephony / Shell / Tekly Go |
| B2 | **Chats screen in Tekly Go**: thread list with Tekly's status filters, reply in-app through the existing send endpoint, start a new conversation with a client, a thread-details panel (client, linked jobs, assignee). Later: reply-to-message (quote) and emoji reactions on Meta/WhatsApp channels that support them. | Orderry v7.13 put full chats on the phone. Tekly Go only hands off to the native SMS/WhatsApp app, so replies are never logged in Tekly. | M (1.5–2 weeks; reactions/replies another ~1 week) | Chats / Tekly Go |
| B3 | **Deals pipeline (decide now, build next).** Extend `Lead` (or add a `Deal` linked to client and lead) with configurable stages, value, probability, expected close date, owner, and lost reason. Add a kanban with drag between stages, a weighted pipeline total, convert-to-job or convert-to-estimate, webhook events (`deal.created`, `deal.stage_changed`) and an API v2 resource. Tekly Sense's quote-follow-up agent can nudge stalled deals. | Announced by Orderry for Q4 2026 and shown as "in progress". If it lands, it is the largest new module in the window. Tekly's leads board is one step short of it, and B2B or fleet shops need quote-to-close tracking. | M–L (2–3 weeks) | Inquiries/Leads → CRM |
| B4 | **Mobile checklist parity check**: confirm the Go ChecklistCard supports a Caution/Unknown result and photo/file upload per item, and works offline; fill any gaps | Orderry's checklist model has four outcomes plus per-item files; Tekly's Go card exists but its detail was not verified | S (1–2 days) | Work orders / Tekly Go |
| B5 | Marketplace channels (OLX/Rozetka/Prom) | Only relevant if Tekly targets Ukraine; **do not build** otherwise | — | Chats |

### (c) Still-open gaps from earlier Orderry releases

| # | What to build | Why | Size | Module |
|---|---|---|---|---|
| C1 | **Take payments and telephony live**: production keys, webhooks, Twilio Geo Permissions, the call-consent legal check, and turning on `CARD_READERS_ENABLED`/Aircall | D1, D2, F2 and F3 from the Aug–Oct round are built but run in sandbox only (`docs/roadmap/orderry-parity.md:107`). B1 is worth little until calls are real. | M | Integrations / payments / telephony |
| C2 | **Public API v2: schedules and timesheets endpoints**, plus webhook events for tasks, stock, sales and POs | Orderry shipped schedule/timesheet endpoints in October 2026. Tekly listed them as "Not doing for now" (`docs/roadmap/orderry-parity.md:99`) and has no API for tasks, POs, stock, sales or cash. | M | Public API / payroll |
| C3 | **Multilingual client notifications**: a language field on the client, plus templates per language, falling back to the default | Orderry has notifications in the client's language (listed Sep 2026); Tekly deferred it (`docs/roadmap/orderry-parity.md:108`); it fits Tekly's en/es/de/ar UI locales | M | Notifications / clients |
| C4 | **Official MCP server / AI-assistant access to the Tekly API** | Orderry launched a remote MCP server in April 2026 ([MCP server](https://help.orderry.com/en/articles/14641381-orderry-mcp-server-ai-assistants-integration-with-api)); Tekly has neither MCP nor Zapier | S–M | Public API / AI |
| C5 | **Inventory leftovers from Jun–Jul**: one-click write-off from the expired-stock report (#13a), per-warehouse replenishment (#14), transfer custom statuses (#15), PO tax and payments (#13c) | Orderry shipped these in July 2026 ([Inventory Improvements](https://help.orderry.com/en/articles/15859448-inventory-improvements-write-off-of-expired-products-import-in-purchase-orders-and-more)); Tekly deferred them (`docs/plans/2026-10-24-orderry-jun-jul-sprint.md:53`) | M (four S items) | Inventory |
| C6 | **Tap to Pay on phone** via a native wrapper (Capacitor) using the Stripe Terminal SDK | Orderry has had Tap to Pay on Android since July 2026; Tekly Go is a PWA and cannot do it (`docs/roadmap/orderry-parity.md:98`) | L | Tekly Go / payments |
| C7 | **E-commerce order sync** (WooCommerce, Etsy, Shopify tax sync), delivery address and shipments | Orderry added these through Q2–Q3 2026 ([Product Updates](https://help.orderry.com/en/collections/9051931-product-updates)); Tekly has only a stub (`backend/routers/comms_ai.py:155-191`) | L | Integrations / inventory |

**Recommended order.** Do A1 first, because it costs a day and could reshape tiers (a) and (b). Then build B1 and C1 together, since Caller ID only matters once real calls arrive. Next comes B2, then the B3 Deals decision. After that, work through C2–C5 for API and inventory depth. C6 and C7 are larger bets that need their own product case.

## Conclusion

Orderry's November is easy to overstate. The dated work is two mobile releases about calls and chats, plus a Deals module that has been promised but not shown as shipped. The repo check also shows Tekly is closer to Orderry than its own parity docs imply: the call-direction automation, the incoming-call endpoint and mobile checklists are already in the code. What Tekly lacks is not features but **finishing and going live**. The caller card has no UI yet. Telephony and payments are still sandboxed. Tekly Go still sends conversations out to the phone's own SMS and WhatsApp apps, so they are never logged in Tekly.

Deals is where Tekly can act ahead of the evidence. Tekly's Lead model is one migration away from a pipeline, and shipping it before or alongside Orderry's launch would remove the one structural CRM gap Orderry is about to open. Until the blocked hosts can be read, treat every Orderry date in this report as provisional. The next Orderry roundup, probably published in early December, is the item to re-check first.
