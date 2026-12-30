# Plan: a new signed-out home page

Status: in progress (phase H2)

Mockups: `docs/mockups/homepage-options.html` (open in a browser; five boards). **A, "One day, morning to night", is the
one to build**, with the changes below. B and C are not being built.

Read with `AGENTS.md`, `AGENTS.project.md`, `DESIGN.md` and `docs/plans/done/visitor-shortlist.md`.

## Why

Sign-up is open again, and a visitor can keep a list without an account, but the home page was designed for
invite-only. It is plain, **Log in** is its main button, and it never offers the list.

## The page

Built in `apps/pages/templates/pages/home.html` on the real `base_marketing.html`: the real header and footer stay
(search, Terms, Safety, catalogue links, the TAZ Computer / TAZ Holdings line). The mockup's cut-down header and footer
are not copied.

1. **Hero.** "One plan for the whole trip, by the day." Then "Everyone you invite reads the same up-to-date plan, even
   on a train with no signal." Main button **Create an account**, second **Start a list first** (moves down to the list).
   Behind it, the drawn scene: hills, town, viaduct and train.
2. **Example day, "Day 3 in Florence".** Five times (08:10, 10:45, 11:30, 13:30, 19:40). Picking one changes the scene's
   light. Labelled "An example day, not a real trip."
3. **The list, "What have you always wanted to do?"** Catalogue items a visitor can tick, with "Your list" beside them,
   the published place and activity counts, and links to Places, Activities and Events.
4. **The trip, "Then turn it into a trip you plan together."** Four cards: what changed, shared with the people going,
   works without signal, everything on its own day. **See all features**.
5. **Close, "Where to first?"** Night scene, **Create an account** and **Log in**.

### Sign-up mode

The existing `signup_open` switch stays. While `SIGNUP_MODE` is "invite": the buttons read **Enter sign-up code**, no
text offers an account, and "No code? Ask whoever planned the trip, or contact us" stays on the page. The list still
works, but "Create an account to keep it" is replaced by **Log in to keep it**.

### Phones

- The headline is smaller than the mockup's: three lines at most at 390 px.
- The time picker is a sideways-scrolling strip directly under the scene, and the scene is shorter, so a tap changes
  something on screen.
- The night artwork never sits under a button.
- No sideways scroll on the page; tap targets at least 44 px.

### The list

- **Which items:** approved activities, cities, places and upcoming events that staff have marked featured **and** given
  a featured order above 0, highest first, six at most. Staff pick them in the admin; no model change. The event admin has
  `is_featured` but no featured-order field, so H2 adds it. Featured alone is
  not enough: 82 imported parks and stadiums already carry that flag.
- Each row shows the item's own name and where it is. No invented names.
- With fewer than three picked, the rows and the "Your list" box are left out and only the browse links show.
- Ticking posts to the existing `bucketlists:shortlist_add`; unticking to `shortlist_remove`. The rules stay in
  `bucketlists.shortlist` and nothing else touches the session key.
- With JavaScript: `fetch()` with the CSRF token and `X-Requested-With: fetch`; the two views answer with the new count
  and the newest six names. Without it: each row is a button that posts and returns to the list on the page.
- States: empty ("Nothing ticked yet"), some, full (the existing 25 message), and the request failing or being
  rate-limited (the tick goes back and a line says so).
- Wording: "You don't need an account to start. Your list is kept in this browser for 14 days."
- Nothing about the list goes to analytics.

### The header

`partials/_header_simple.html` has no "Your list" link, unlike `partials/_header.html`, so a visitor on the home page
can't get back to their list. Add the same link and count. On a phone the header's **Sign up** is hidden while
the link shows, because all of them don't fit beside the logo.

### Colours and drawing

The current palette stays. Five colours are added for the scene only, as `--color-scene-*` tokens in the `@theme` block
of `theme/static_src/src/styles.css`: four daytime skies (`#E8B45E`, `#EDC987`, `#E9D7A6`, `#D5D9AE`) and the sunset sun
(`#E39A3B`). Night uses `earth-clay-dark`. Hills, buildings, windows and the train use existing colours.

- The scene is its own partial with classes defined in `styles.css`; `home.html` holds no colours.
- Every text and button colour over every sky passes WCAG AA, checked in `test_tokens.py`.
- The light change is a short transition, off under `prefers-reduced-motion`. The drawing is decorative
  (`aria-hidden`); the picked time is a pressed button, and the tiles read in full without the scene.
- Without JavaScript the scene stays in morning light and all five times show their details.
- No web fonts, images or libraries. The mockup is React; build it with Alpine.

## Phases

One branch each, in order. After each: checks, ask before committing, PR, CI, James reviews on staging, merge, deploy.
The page is complete and honest after every phase.

| Phase | Branch | What |
|---|---|---|
| H1 | `homepage-hero` | Scene tokens and partial, hero, example day, button order, header "Your list" link |
| H2 | `homepage-list` | The list section replaces "Browse places, activities and events" |
| H3 | `homepage-trip` | Trip cards and the night scene in the closing section (the section colours came early, in H1); update `DESIGN.md`, `PRODUCT.md`, `docs/decisions.md` |

**Tests**

- H1: sign-up open and invite wording (`apps/pages/tests/test_views.py`), the example-day label, the header link and
  count, scene contrast.
- H2: which items are picked (order, unapproved, past events, fewer than three), tick and untick with and without
  `fetch`, the full list, a signed-in member still redirected, a query-count test for the home page.
- All: the existing template-colour, token, site-page, SEO and analytics tests.
- In a browser at 390 and 1280: no overflow, the time strip, keyboard use, reduced motion, JavaScript off.

**Docs:** `PRODUCT.md` and `DESIGN.md` still say sign-up is invite-only, and `DESIGN.md` rules out stock-photo heroes
and gradients but says nothing about drawn scenes. H3 records open sign-up, the scene colours and where drawings are
allowed (the signed-out home page only).

## Open question

- **Ask James (before H2 goes to production):** which six items should be on the list? Mark them featured with a
  featured order in the admin. The mockup's "Hike to Delicate Arch" and "Cross the Alps by train" have no catalogue
  entry; add them to the catalogue first if you want them.

## Next task

H2, on branch `homepage-list`. H1 shipped 2026-12-30.

## Design log

Newest first.

| Date | Decision | By | Status |
|---|---|---|---|
| 2026-12-30 | The lower sections take their colour blocks in H1: they ran together on staging | James | current |
| 2026-12-30 | Plan approved | James | current |
| 2026-12-30 | Keep the current palette and add five scene colours | James, on Claude's recommendation | current |
| 2026-12-30 | ~~Scene in existing colours (ochre or sand sky)~~: ochre reads heavy, sand washes out the drawing | Claude | not chosen |
| 2026-12-30 | ~~Full colour scheme change~~: only the drawing goes outside the palette | Claude | not chosen |
| 2026-12-30 | Headline stays "One plan for the whole trip, by the day." | James | current |
| 2026-12-30 | ~~Headline "Write it down. Then actually go."~~ (mockup B) | James | not chosen |
| 2026-12-30 | Build mockup A with fixes | James | current |
| 2026-12-30 | ~~B, "The list is the page"~~: little about trips, no phone layout | James | not chosen |
| 2026-12-30 | ~~C, "Follow the route"~~: sparse, shows cities instead of days, no phone layout | James | not chosen |
