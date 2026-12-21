---
name: ShareBucketList
description: A warm, plain, phone-first trip planner and bucket list for travelling groups.
colors:
  clay: "#7A4E2D"
  clay-deep: "#5A371F"
  tan: "#B98255"
  sand: "#F3E7DB"
  olive: "#556B2F"
  olive-deep: "#3E5121"
  sage: "#8CA66B"
  ochre: "#C58B2A"
  ochre-deep: "#9A6A1E"
  paper: "#FAF7F2"
  paper-100: "#F3EEE6"
  line: "#E7DED2"
  line-strong: "#D4C7B8"
  ink-muted: "#786A5F"
  ink-soft: "#564B43"
  ink: "#2A231E"
  surface: "#FFFFFF"
  danger: "#DC2626"
typography:
  display:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "2.25rem"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.875rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  title:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    lineHeight: 1.5556
  body:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.4286
  label:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 600
    lineHeight: 1.4286
  caption:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.3333
rounded:
  sm: "4px"
  md: "8px"
  lg: "12px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
components:
  button-primary:
    backgroundColor: "{colors.clay}"
    textColor: "{colors.surface}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-primary-hover:
    backgroundColor: "{colors.clay-deep}"
  button-secondary:
    backgroundColor: "{colors.olive}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-accent:
    backgroundColor: "{colors.ochre-deep}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-outline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-soft}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-danger:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "8px 12px"
  badge-primary:
    backgroundColor: "{colors.sand}"
    textColor: "{colors.clay-deep}"
    typography: "{typography.caption}"
    rounded: "{rounded.full}"
    padding: "2px 10px"
---

# Design System: ShareBucketList

## Overview

**Creative North Star: "The Field Notebook"**

ShareBucketList looks like a well-kept travel notebook: warm paper, earthy inks, plain readable pages. A cream page
(`paper`, #FAF7F2) carries white cards with hairline warm borders; clay brown does the work of an accent and links; olive
and ochre handle the few secondary actions. Type is the system sans-serif at small, practical sizes, because people use
it one-handed on a train, often offline.

The mood is warm, calm and practical. It is not a booking site: no glossy travel-brand gloss, stock-photo heroes, neon
gradients, cool grey or blue palettes, or dense dashboards. Pages read as lists, days and cards, in the order a person
needs them. Colour is carried by shared `sbl-*` component classes and the theme tokens; page templates never hold colour.

**Key Characteristics:**
- Warm neutral ground (cream page, white cards) with clay as the single dominant accent.
- Hairline borders and small soft shadows instead of heavy elevation.
- System sans-serif, small sizes (14px body), bold tracking-tight headings.
- Sentence-case labels, buttons and titles everywhere.
- Phone-first: 390 px with no sideways scroll, tap targets of at least 44 px below `sm`.
- Status is never colour alone: badges add a dot or a tick, and statuses carry words.

## Colors

A restrained earth palette: one dominant clay accent over cream neutrals, with olive and ochre as quiet supporting
accents and standard red, green, amber and sky only for status.

### Primary
- **Clay Brown** (#7A4E2D): primary buttons, links, focus rings (at 30% opacity), active tabs. Hover is **Deep Clay** (#5A371F). The trips `accent-*` scale is this colour, light to dark.

### Secondary
- **Trail Olive** (#556B2F): secondary buttons (white text); hover **Deep Olive** (#3E5121).
- **Dried Ochre** (#C58B2A): decoration and the accent. Never behind white text; white-text accent buttons use **Deep Ochre** (#9A6A1E, 4.7:1).
- **Sage** (#8CA66B) and **Tan** (#B98255): supporting decoration only; never behind white text.

### Neutral
- **Notebook Paper** (#FAF7F2, `warm-50`): the page background. `warm-100` (#F3EEE6) is hover and quiet fills.
- **Pencil Line** (#E7DED2, `warm-200`): card and header borders; **Ruled Line** (#D4C7B8, `warm-300`) for input and outline-button borders.
- **Warm Ink** (#2A231E, `warm-900`): headings and body text; **Soft Ink** (#564B43, `warm-700`) for labels; **Muted Ink** (#786A5F, `warm-500`) for secondary text (4.9:1 on paper, 5.2:1 on white).
- **Sand** (#F3E7DB): primary badges. **White** (#FFFFFF): cards and inputs.

### Named Rules
**The One Warm Palette Rule.** Inside `.trips-ui` every zinc shade is re-pointed to the matching warm shade; never introduce a cool grey.
**The Contrast Floor Rule.** `warm-500` is the lightest text colour allowed; `warm-400` (#B9AA99) is decoration only (icons, chevrons, separators). White text goes only on clay, olive or deep ochre.
**The Tokens Not Hex Rule.** Pages use token classes (`bg-warm-50`, `text-earth-clay`), never hex. The only stored hex are members' bucket-list category colours and staff-set approval-queue colours, which are data.

## Typography

**Display / Body / Label Font:** the system UI sans-serif stack (Tailwind's default `font-sans`). No web fonts are loaded; text renders in each device's own font, which keeps pages fast and offline-safe.

### Hierarchy
- **Display** (700, 2.25rem at `md`, tight tracking): page titles (`sbl-page-title`) on desktop; 1.875rem on phones.
- **Headline** (700, 1.875rem): page titles on phones; dialog titles are 1.5rem bold.
- **Title** (700, 1.125rem): section titles (`sbl-section-title`).
- **Body** (400, 0.875rem, line-height 1.43): nearly all text. Cap long prose (help guides use the typography plugin's `prose`) near 65-75ch.
- **Label** (600, 0.875rem): form labels (`sbl-label`), table headers.
- **Caption** (400, 0.75rem): help text, errors, badges, counts.

Trips pages add tabular numerals for times, prices and codes in `dd` and `td`.

## Layout

Server-rendered pages inside a centred `container` with 16px side padding. A header with the logo and a mobile drawer (below `lg`) sits above content; some areas add a sidebar. Spacing follows Tailwind's 4px scale; cards and form sections use 16-24px inner padding and 16-24px gaps. Breakpoints are Tailwind's defaults (`sm` 640, `md` 768, `lg` 1024). Every page fits 390 px with no sideways scroll; tables that cannot shrink scroll inside their own box. Interactive targets are at least 44px below `sm` (header icon buttons are `min-h-11 min-w-11`). Lists and day-by-day blocks are the main structure; tabs on trip pages scroll sideways when they overflow.

## Elevation & Depth

Flat with hairline borders. Depth comes from a 1px warm border on white against the cream page, not from shadow.

**Shadow Vocabulary:**
- **Card and input** (`shadow-sm`: `0 1px 3px 0 rgb(0 0 0 / 0.1), 0 1px 2px -1px rgb(0 0 0 / 0.1)`): resting cards, inputs, form sections.
- **Hover lift** (`shadow-md` with a 2px upward nudge): `sbl-card-hover`, only on cards that link somewhere.
- **Print:** the trip page is printed as a booklet; header, sidebar and footer carry `print:hidden`.

### Named Rules
**The Hairline Rule.** Separate with a 1px `warm-200` border first, a small shadow second, never a heavy drop shadow.

## Shapes

Gently rounded. Cards and form sections 12px (`rounded-xl`); buttons, inputs, alerts and menus 8px (`rounded-lg`); badges, chips and avatars fully round. Borders are always 1px in `warm-200` or `warm-300`; the active tab uses a 2px bottom border in clay.

## Components

### Buttons
Compact, friendly, sentence case. `sbl-btn` is 14px medium, 8px radius, 8px 16px padding (`sbl-btn-sm` 6px 12px at 12px; `sbl-btn-lg` 10px 20px at 16px). Variants: **primary** clay with white text (hover deep clay); **secondary** olive with white text; **accent** deep ochre with white text; **outline** white with a `warm-300` border and soft-ink text (hover paper-100); **danger** red-600 with white text; **outline-danger**; **link** clay text, underline on hover. Disabled is 50% opacity with a not-allowed cursor. Destructive actions ask inline (Yes / No) through `_confirm_button.html`, never `confirm()`.

### Cards
`sbl-card`: white, 12px radius, 1px `warm-200` border, `shadow-sm`. Padding is set by the page (commonly 16-24px). Linked cards add `sbl-card-hover`. No nested cards.

### Inputs
`sbl-input`: full width, white, 8px radius, 1px `warm-300` border, 8px 12px padding, 14px text in warm ink, placeholder in muted ink, `shadow-sm`. Focus: clay border plus a 2px clay ring at 30% opacity. Labels (`sbl-label`) sit above in 14px semibold soft ink; help text (`sbl-help`) and errors (`sbl-error`, red-700) at 12px below. Checkboxes and radios (`sbl-check`) are 16px with a clay accent. Dates and times use the browser's pickers through shared widgets.

### Badges and alerts
Badges are full-round pills, 12px medium text: **primary** (sand with deep clay), **success** (emerald), **warning** (amber), **danger** (red), **info** (sky), **neutral** (paper-100). Trips statuses add a dot or tick so colour is never the only signal. Alerts (`sbl-alert-*`) are 8px-radius, 1px-bordered, 14px tinted boxes in the same four status colours.

### Navigation
White header with a bottom `warm-200` border; logo left, icon buttons right, a mobile drawer below `lg`. Breadcrumbs sit above page titles (chevrons in `warm-400`). Trip pages use scrolling tabs: 14px medium, inactive `warm-600`, active clay with a 2px clay underline, optional count pill.

### Lists and tables
`sbl-list` stacks rows with hairline dividers (`warm-100`); action rows highlight to paper on hover. `sbl-table` is 14px with `warm-200` header rules, `warm-100` row rules, and tabular numerals on the trips pages.

### Empty states
One shared `components/feedback/empty_state.html`: icon, title, message and up to two actions, centred in a card.

## Do's and Don'ts

### Do:
- **Do** use the `sbl-*` component classes and token classes (`bg-warm-50`, `text-earth-clay`) so pages hold no colour.
- **Do** keep secondary text at `warm-500` or darker (#786A5F); use `warm-400` only for decoration.
- **Do** put white text only on clay (#7A4E2D), olive (#556B2F) or deep ochre (#9A6A1E).
- **Do** keep tap targets at least 44px below `sm` and every page free of sideways scroll at 390 px.
- **Do** write labels, buttons and titles in sentence case, and confirm destructive actions inline.
- **Do** pair status colour with a word, dot or tick.
- **Do** target WCAG 2.2 AA for new and changed work (PRODUCT.md).

### Don't:
- **Don't** use hex values, `style="color:…"`, or `var(--color-…)` in page templates; the only exceptions are members' bucket-list category colours and staff-set queue colours.
- **Don't** introduce cool greys, blues or neon accents; inside `.trips-ui` zinc already maps to warm.
- **Don't** put white text on ochre, sage or tan.
- **Don't** add heavy shadows, gradients or glassy effects; separate with 1px warm borders first.
- **Don't** use browser `alert()` or `confirm()`, or `!important` utilities.
- **Don't** load unpinned third-party files, or add web fonts, without a decision.
