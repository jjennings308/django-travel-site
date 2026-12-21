# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Family first, then public travellers. The core group is James's family and friends, who plan and follow shared trips
together (sign-up is invite-only by default, `SIGNUP_MODE`). Most use a phone, often while travelling, sometimes without
data. A wider audience of members builds bucket lists, browses the public catalogue and keeps profiles. Staff (the
`Staff` group) run the site from a mobile-first portal at `/staff/`. Members can also hold Vendor or Content Provider
roles, granted by approving a role request.

## Product Purpose

ShareBucketList (production sharebucketlist.com) is a trip planner and bucket list for travelling groups, backed by a
shared catalogue of countries, regions, cities, places, activities and events. A bucket-list item moves from an idea
(an activity, places or a city), to dated, to a trip, to done (agreed 2026-10-08). Success is a group that plans together,
reads the same up-to-date plan on the road, and ticks goals off afterwards.

## Positioning

The trip is planned by day, as a group: each day holds its legs, stays, activities, bookings, tickets, to-dos, budget
and options, shared between travellers with roles (viewers, editors, owners), invites, a change digest and change
history with undo. Trips read offline on a phone and print as a booklet. A neighbouring travel app would not copy this
because it is built around the family's actual trips (merged from the earlier itinerary project), not a generic
itinerary list.

## Operating Context

- Used on phones at 390 px and up, abroad, on trains, often offline; a service worker caches trip pages.
- Each person sees their own units (metric or imperial), currency and time zone. Trip leg times are wall-clock times in
  their own zone. Amounts are stored in metric and USD and converted for display; the budget works in several currencies
  (ECB rates).
- Data goes through email (smtp2go in production): invites, change digests, "how was your trip" prompts, verification.
- Trip documents (boarding passes, e-tickets, confirmations) are private files, served only through access-checked views.
- Content in the catalogue is moderated: members' submissions wait in an approval queue; staff publish directly.
- Runs as Django 6 with server-rendered templates, Tailwind v4 and Alpine.js, PostgreSQL, behind nginx on a Debian VPS.
  Production https://sharebucketlist.com; staging https://staging.sharebucketlist.com (basic auth). Built and owned
  through TAZ Computer and TAZ Holdings (recorded in the home page JSON-LD and footer).

## Capabilities and Constraints

- Trips: days, legs, stays, activities, bookings and tickets, to-dos and checklists, options and ideas shelf, budget plan,
  map, photos, people and invites, calendar feed, change digest, history and undo, printable booklet.
- Catalogue: locations, activities, events, catalogue notes, reviews, recommendations, rewards programs, notifications,
  CSV import and export for staff. A small `vendors` app exists but is unused.
- Account features: profile, travel preferences, settings, email change, recent sign-ins, data export and deletion.
- Constraints: no JavaScript bundler; pages must fit 390 px with no sideways scroll; tap targets at least 44 px below the
  `sm` breakpoint; third-party front-end files are pinned; page templates carry no colours (shared `sbl-*` component
  classes and design tokens hold presentation); sentence case for labels, buttons and titles.
- Undecided: no formal brand-voice guide is recorded.

## Brand Commitments

The name "ShareBucketList"; the site is built by TAZ Computer and owned by TAZ Holdings. Existing logos and favicons live in
`apps/core/static/core/branding/`. The standards in `AGENTS.md` and `AGENTS.project.md` are binding (design tokens, shared
components, help guide per page).

## Evidence on Hand

- Help guides written for members and staff: `apps/pages/help/*.md`.
- Plans and decisions: `docs/plans/`, `docs/decisions.md`, `docs/architecture/README.md`.
- Real family trips in the database (merged from the earlier itinerary project); the dev database is a nightly copy of
  production. No testimonials, press or benchmarks exist; do not invent any.

## Product Principles

- Plan by the day: the day is the unit people think in and the page they open.
- Work on the road: a phone with poor or no signal must still read the plan.
- Share without friction: invited companions see and edit the same plan, with clear roles and a record of changes.
- One catalogue, one look: shared components and design tokens beat per-page variations.
- Private by default: trip data and documents are visible only to people with access; no access shows nothing.

## Accessibility & Inclusion

Target WCAG 2.2 AA for new and changed design work (decided by James, 2026-12-21). Phone-first: 390 px with no sideways
scroll, 44 px tap targets below `sm`, alt text on images, real buttons for actions, inline confirmation instead of
`confirm()` / `alert()`. Per-user units, currency and time zone. Existing pages not yet checked against AA.
