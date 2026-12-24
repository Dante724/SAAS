---
name: Tekly
product: Repair-shop software for 1–10 person shops (staff app, Tekly Go, customer pages)
mode: operate            # a work tool: dense, calm, the interface disappears into the task
source_of_truth:
  tokens: frontend-react/theme.tokens.js
  tailwind: frontend-react/tailwind.config.js
colors:
  primary: "#0059ba"            # sapphire: main buttons, links, focus, active nav, selection
  primary_container: "#2c72d9"
  canvas: "#f7f8fd"             # page background
  surface: "#ffffff"            # cards, drawers, menus
  ink:
    primary: "#14213f"
    secondary: "#435577"
    tertiary: "#5e6b88"
    placeholder: "#63708c"
    disabled: "#a6b0c4"
  line: ["slate-100", "slate-200", "slate-300"]   # hairline borders
  semantic:                     # meaning only, never decoration
    success: emerald / green    # paid, done, in stock
    warning: amber              # waiting, due soon, low stock
    danger: red / rose          # late, overdue, delete, refused
    info: blue                  # new, neutral notices
  status_badges: status-*-bg / status-*-ink tokens in tailwind.config.js
typography:
  family: "Geist Variable"      # brand font; Geist Mono for codes, IMEI, serials, keyboard hints
  weights: [400, 500, 600]      # 700 only for the one big amount (hero)
  ramp_px:                      # the only sizes allowed in the staff app
    xs: 12        # floor: meta, table headers, badges, help text
    sm: 14        # body, table cells, inputs, buttons
    md: 15
    base: 16
    title: 17     # drawer and card titles
    lg: 18
    xl: 20        # page titles
    2xl: 24
    display: 28
    hero: 44      # the one big amount on a job (work-order drawer), nowhere else
  not_allowed: ["text-[11px]", "text-2xs (11px)", "text-[10px]", "any size below 12px"]
  case: sentence case everywhere; no uppercase labels, no letter-spaced kickers
rounded:                        # Tailwind names → real size
  control: 8      # rounded-lg (rounded-xl is the same 8px; prefer rounded-lg in new code)
  card: 12        # rounded-2xl: cards, panels, popovers
  sheet: 16       # rounded-3xl: large sheets only
  full: 9999      # rounded-full: status badges, avatars, toggles, count bubbles only
  not_allowed: ["rounded-md (6px)", "rounded-full on buttons, inputs or filter chips"]
elevation:
  card: shadow-clay-card        # hairline border + 1–2px lift
  menu: shadow-menu             # menus, popovers, dropdowns
  drawer: shadow-clay-drawer
  not_allowed: [glow, coloured shadows, drop-shadow on text, glass blur, gradients]
spacing: Tailwind 4px scale; page gutter 24px; card padding 16–20px; table row 44–52px
components: [Button, Tabs, Toolbar, PageLayout, PageSummary, EmptyState, Card, Drawer, SaveFooter, StatusBadge]
---

# Tekly design rules

This is the contract for every screen in the staff app (`frontend-react/src`), Tekly Go
(`src/go`) and the customer pages. Anti-slop checks (Impeccable's detector and critique) read
this file, so a value that is not listed here is a finding. When this file and a skill disagree,
**this file wins**.

## Look and feel

Light, quiet and Stripe-like. One accent colour (sapphire). Hairline borders, small shadows,
plain white surfaces on a pale canvas. Dense tables and drawers are normal: this is a work tool
used all day, not a landing page. A grey screen with one accent is the intended look, not a
missing one.

Light is the default. A dark theme exists for staff who switch it on, built from the same tokens.
Customer-facing pages (track, book, check-in, portal, pay, e-sign) are always light.

## Colour

- Sapphire (`primary`) is for the main button, links, focus rings, the active nav item and
  selection. Nothing else is filled with it.
- Colour carries meaning only: success, warning, danger, info, and job status. A chip, badge
  or icon that does not mean one of these is neutral grey (`bg-slate-100 text-ink-secondary`).
- Status badges use the `status-*` tokens, always with a text label (never colour alone).
- No purple, violet or fuchsia outside the existing `status-repair` token. No gradients, no glow,
  no glass. Never hard-code hex in components; use tokens (print/PDF CSS and the template editor
  are the exception, since they render on paper).

## Type

- Geist for everything; Geist Mono for codes, serials, IMEIs and keyboard hints.
- Sizes come only from the ramp above. **12px is the floor** for anything a person reads.
- Numbers in tables and totals use tabular figures (`tabular-nums`).
- Sentence case. No uppercase labels, no letter-spaced eyebrows above headings.

## Shape and depth

- 8px corners for controls (buttons, inputs, selects, filter chips), 12px for cards and panels,
  16px for large sheets. Round pills only for status badges, avatars, toggles and count bubbles.
- An inner corner is never larger than its container's.
- One level of box. Never put a bordered card inside a bordered card; inside a card, separate
  groups with a divider or spacing.

## Layout and actions

- Page actions sit on the **left**, main action first; search and filters sit on the right.
- Drawer and pop-up footers: the main button is first, on the left, in sapphire.
- A control that does not apply stays in place, greyed, with a short reason. It is never hidden,
  so nothing shifts. Exception: Settings sections a role can't open are left out of the menu and
  overview (owner decision, 17 Dec 2026).
- Show a number once per screen. Don't repeat the same counts in summary tiles and filter chips.

## Icons

- One stroke icon set, one colour (ink-secondary or the text colour). Icons label actions and
  nav items; they don't decorate.
- No icon tiles (an icon in a tinted square) as decoration. Product rows and cards show the
  product photo if there is one, otherwise nothing.

## Words

- Plain words, sentence case. Buttons say what happens ("Save changes", "Take payment").
- "Contacts" for the list, "Customer" for a person. Never "Client".
- Spelling follows the shop's country ("Labor" in the US, "Labour" elsewhere).
- No marketing taglines or slogans inside the app. Help text explains, it doesn't sell.
- Errors say what happened and how to fix it, without apologising.

## Kept on purpose (owner decisions, don't "clean" these away)

- Reports keeps an icon on every top tab.
- Home "Needs you" keeps its boxed rows and coloured action buttons; "Morning brief" keeps its
  lightbulb, its tagline and its three grey boxes.
- The job drawer keeps its status-colour line across the top.
- The Settings overview keeps its shortcut cards below the setup checklist.

## Notes for anti-slop tools

- Work in **operate** mode. Density is allowed.
- Geist is the brand font: ignore `overused-font` for Geist.
- Don't score or require dark mode; light is the product.
- Don't push extra colour, a "signature move", bolder type or motion. The commands `bolder`,
  `overdrive`, `delight` and `colorize` don't apply to Tekly.
- Any visible change needs the owner's before/after screenshot OK before it merges.
