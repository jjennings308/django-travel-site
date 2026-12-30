# Plan: help from a travel agent

Status: in progress (TA3 built, waiting for review). The agent stays switched off until "Before the agent goes live" is settled

Read with `AGENTS.md`, `AGENTS.project.md` and `docs/architecture/README.md` → Trips. Needs `docs/plans/done/visitor-shortlist.md`
VS1 and VS2 live first.

## Why

Members plan trips here but book them elsewhere. James has a travel agent, an individual with no website, who can
advise, quote and book. The site introduces the agent, takes requests, keeps the conversation in one place and, when the
member allows it, lets the agent put bookings straight into the trip.

A referral link or an API isn't possible: the agent has no site or system to connect to.

## Decisions (James, 2026-12-29)

**The arrangement**

1. One agent now. A second should be possible without rework, but there's no agent picker.
2. The agent advises, quotes, and books flights and hotels. No packages, tours or cruise catalogue.
3. The agent works alone today, with no host agency, so the traveller's agreement is with the agent and the travel
   suppliers. **The site never handles money or card details.**
4. No fee to ShareBucketList in version 1. Record which requests get booked.
5. The agent promises a reply within 2 business days.

**Requests**

6. Visitors can read about the agent. Asking for help needs an account, and the member must be 18 or older.
7. A request starts from a trip or from chosen bucket-list goals.
8. It asks for: rough dates and flexibility, adults and children, departure city, budget range, what help is wanted, and
   how to reach them.
9. Only a trip's creator can send a request for it. One open request per trip.
10. The conversation is on the site, with email alerts that link back. A quote is a message with an optional price,
    expiry date and PDF.
11. Stages: **New → Working → Quoted → Booked**, or **Closed** with a reason (declined, no reply, withdrawn). The agent
    moves it along; the member can withdraw at any time. "Booked" records the kind of travel, never the commission.
12. **Passport details, birth dates and card numbers never go through the site.** The message box says so.

**What the agent sees**

13. First only the request. Then the whole trip, if the creator grants it. The grant screen says plainly that this
    includes the budget and confirmations.
14. Inside a trip the agent has a new role that covers bookings only (table below).
15. The role comes only from a request, never from the People page's invite form. It ends when the request closes or the
    creator removes it. For a booked request it ends 14 days after the trip.
16. If the agent is already on the trip as a friend, that role stays as it is.

**Running it**

17. James sees stages and response times day to day, and opens a conversation only for a complaint or support issue. The
    privacy page says so. He's alerted when a request passes 2 business days with no reply.
18. **Away:** new requests pause and the page shows a return date. Open requests stay open.
19. **Leaving:** James switches the agent off, trip access ends at once, members are told, and they keep their
    conversations and bookings.
20. Requests and messages are deleted 12 months after closing, or 12 months after the trip if booked. Confirmations stay
    with the trip.
21. Booked trips show an emergency number, and say that messages aren't monitored around the clock.

**Vendors**

22. The agent is a **vendor** (`vendors.Vendor`, type "Travel agent") with an **agent profile**.
23. No general vendor features now: no directory, no public vendor pages, no self-service editing.
24. `vendors.Vendor` is the official business record. `accounts.VendorProfile` is left alone.

## The agent's role in a trip

| Can | Can't |
|---|---|
| Read the trip, comment, suggest ideas | Invite people, change roles or share the trip |
| Add journeys and stays | Change days, trip dates or settings |
| Add confirmations and booking documents | Edit or delete what other people added |
| Correct or remove what they added | See passport or trusted-traveller numbers |
| Tick off "To book" tasks | Delete the trip, or undo changes from its history |

## Settled while writing (confirmed by James 2026-12-29)

- **Any editor can remove the agent from a trip,** not only the creator. Editors can already remove anyone but the
  creator, and an exception would surprise them. Only the creator can let the agent in.
- **The agent may attach a confirmation to a journey, stay or activity someone else added.** That's most of the job. The
  item itself doesn't change.
- **A request made from goals has no trip.** The member can connect one of their trips later. One open request without a
  trip per member.
- **Business days are Monday to Friday, US Eastern.** Public holidays aren't counted.
- **The agent doesn't get the daily change emails** for trips they're helping with.
- **Trips aren't saved offline for the agent.** Otherwise a copy could stay on their device after access ends.
- **Three things are required on the request form:** what help is wanted, how to reach the member, and their home state.
  The first two are all the agent asked for. The rest of decision 8 stays on the form as optional.
- **The home state decides whether the request can be sent.** The agent profile lists the states the agent may sell to. A
  member elsewhere is told the agent can't help there, and no request is sent.
- **New requests pause at 20 in any 30 days,** the agent's stated capacity. The page says when to try again. The number
  is a setting on the agent profile.
- **A booked request closes itself 14 days after the trip ends.** With no trip connected, it closes 14 days after the
  request's latest date, or 12 months after booking if it has none.

## Design

### Where things live

| Module | Layer | Holds |
|---|---|---|
| `vendors` (existing) | 3 | Who the business is: name, description, city, phone, email, languages, verified, active |
| `agent_desk` (new) | 4 | Agent profile, requests, messages, attachments, stages, alerts, retention |
| `trips` (existing) | 4 | The agent role and what it may do |

`agent_desk` may import `trips`, `bucketlists` and `vendors`. **`trips` never imports `agent_desk`:** it knows there's an
"agent" role, not why someone holds it. Add the app to `AGENTS.project.md`'s table, `scripts/check_layers.py` and
`docs/architecture/app_dependencies.md`.

### The agent profile

Linked one-to-one to the vendor and to the agent's login. Holds host agency (blank
today), credentials, states served, specialties, how they're paid, monthly limit, emergency number, away status and
return date, and whether the agent is active.

**An active profile is the only thing that opens the desk.** The `Vendors` group doesn't: any business can apply for it.
The agent must never be in the `Staff` group, because staff see every trip and every traveller's passport details.

`Vendor.address` is required today. Make it optional, and never show an address on the agent's page, since a solo agent
may work from home.

### The agent desk's interface

Views, the admin and scheduled jobs go through a small set of operations: open a request, reply (optionally with a
quote), change stage, let the agent into the trip, end that access, set away, and switch the agent off.

Behind them the module hides: which stage changes are allowed and by whom, who may read a request, alerts, attachment
checks, the reply clock, and keeping trip access in step with the stage. Closing a request by any route ends access in
the same transaction. No caller has to remember to do it.

Don't add an interface for other kinds of agent or an outside booking system. There's one way of working; add one
when a second really exists.

### The agent role

Roles are a ladder today (viewer < commentor < editor), and several places compare ranks. The agent isn't on the ladder.

- Give the role its own capabilities: view, comment, and a new **book**. Editors, and staff, get "book" too.
- `role_capabilities` looks the role up in `TRIP_ROLE_RANK` and would fail on an unknown role.
- `people.rank` returns -1 for an unknown role, so `roles_up_to` would **offer the agent role to every inviter**.
  Exclude it there, in `can_set`, and in `TripInvite`.
- About 50 checks ask for "edit". **Leave them alone** and open only these to "book": adding a journey or stay, adding
  and linking confirmations, adding booking documents, and marking a "To book" task done. Editing and deleting those
  same things is open to "book" only for the agent's own.
- "Their own" needs a record. Journeys, stays and confirmations don't say who added them (booking documents do). Add an
  optional "added by" to those three. Don't work it out from `TripChange`, which is history, not permission.
- Templates show buttons by "can edit". The agent must see only the ones that will work.

### Messages and files

- Alerts go through `notifications.services.notify`. Emails say there's a new message and link to it; they don't include
  the message, the quote or trip details.
- Attachments are PDFs in `private_storage`, checked by `apps/core/uploads.py`, served only to the member, the agent and
  staff.
- The request form carries a short notice: the agent is independent, the agreement and payment are with the agent and
  the travel suppliers (or a host agency, if they join one), how the agent is paid, and what is being shared. Record when it was accepted and which version.

### Private data elsewhere

- Dev and staging are copied from production. Add requests, messages, attachments and the agent's phone numbers to the
  staging disguise (`scripts/staging_disguise.sql`), and check what the dev copy brings over.
- Include a member's requests in their data download and in account deletion (`apps/pages/account_data.py`).
- Staff opening a conversation is recorded: who, when and why.

## Phases

One branch and PR per phase.

### TA1: the agent's page

Agent profile, vendor type, optional address, and one public page: photo, specialties, credentials, host agency, how
they're paid, reply time and away notice. Visitors get "Create an account to ask for help". Hidden until James switches
it on.

### TA1b: changes from the agent's answers

A small follow-up to TA1, before TA2:

- add **states served** (US states, empty by default) and **monthly limit** (default 20) to the agent profile;
- show the states served on the page. With none set, the agent can't be switched on;
- mention a host agency only when one is filled in. The "Paying" section names "their host agency" for everyone today;
- the page's sign-up button and "isn't open yet" line stay as they are until TA2.

**Done when tests show:** switching on is refused with no states; the page names a host agency only when there is one.

### TA2: requests and messages

The request form, the agent's list, the conversation, quotes, stages, alerts, the overdue alert, staff overview,
retention job, legal text and help guides. **Pilot with family before switching it on for everyone.**

The pilot is a list of **pilot members** on the agent profile: while the agent is switched off, only they (and staff, as a
preview) see the page, and only they can send requests. Switching on opens it to everyone.

**Done when tests show:**

- a visitor is sent to login; another member gets a 404 for someone else's request, messages and files;
- only a trip's creator can start a request for it, and a second open one is refused;
- each stage change works only for the right person, and closed requests can't be reopened by mistake;
- a user in the `Vendors` group with no active agent profile can't open the desk;
- the overdue alert fires once, skips weekends, and stops after a reply;
- away pauses new requests and leaves open ones working;
- email contains no message text, price or trip detail;
- the retention job deletes what it should, including files, and nothing else.

### TA3: the agent in the trip

The role, the "book" capability, "added by", the grant screen, and ending access.

**Done when tests show:**

- **every trip URL** has an expected answer for the agent role, so a new page can't be opened to them by accident;
- the agent can't edit or delete another person's journey, stay, confirmation or document, including by posting directly;
- the role never appears in the invite form and is refused when posted to it;
- access ends when a request closes by every route: agent, member, 14-day job, and switching the agent off;
- an existing friend role is neither raised nor removed;
- what viewers, commentors, editors and creators can do hasn't changed;
- the agent's page doesn't register the offline worker.

## Before the agent goes live

### The agent's answers (2026-12-29)

| Question | Answer |
|---|---|
| Host agency | None |
| Credentials or registrations | "Online system access" (not a registration; see below) |
| Paid by | Hotels, airlines and other suppliers. Whether travellers are charged fees wasn't answered |
| Kinds of travel | Any; nothing excluded |
| Passport and card details | By personal phone call |
| Capacity and reply time | 20 requests a month; 2 business days is realistic |
| Trouble during a trip | The agent's own number, answered by the agent |
| Wanted in a first request | General needs and contact information |

### Blockers

TA1b and TA2 can be built, but the agent stays switched off until these are settled. A family pilot of TA2 counts as
selling travel too, so check the family's states first:

1. **State registration.** Some states require sellers of travel to register, and the rules can apply to sellers located
   elsewhere. With no host agency, the exemptions for hosted agents don't help. The agent confirms which registrations
   they hold; a lawyer confirms which are needed. "States served" is filled in from that, and is empty until then.
   Start with https://oag.ca.gov/travel/reg-faqs and https://hostagencyreviews.com/blog/do-you-need-a-travel-agent-license.
2. **Accreditation.** Which system the agent has access to, in whose name, and under which number (ARC, IATA/IATAN, CLIA
   or similar). It decides whether they can issue air tickets and be paid by suppliers.
3. **Fees.** Whether travellers ever pay the agent directly.
4. **Emergency cover.** Who answers when the agent is asleep, ill or away. Until there's a backup, the site doesn't promise
   round-the-clock help and tells travellers to call the airline or hotel first.

**James:** have the lawyer also check the Terms, the notice on the request form, and whether the site itself needs any
registration, now or if it later takes a referral fee.

## How we'll know it worked

90 days after TA2: requests sent, median time to first reply, share answered within 2 business days, and requests booked.
If the 2-day promise is often missed, fix that before adding features.

## Not changing

- Viewer, commentor and editor roles, and trip invites.
- The public share link.
- `accounts.VendorProfile` and the vendor role request.

## Later, not now

Reviews of the agent, referral fees, several agents, structured quotes that become trip choices, packages, and general
vendor pages.

## Next task

TA3 is built on `ta3-agent-in-trip` and waits for review; it was the last phase. What's left is "Before the agent goes
live" above. Before that: if the agent joins a host agency, update decision 3 and the blockers first. James sends the
agent the follow-up questions.

## Design log

- 2026-12-29 (Claude): the emergency number goes on a booked trip as an ordinary "Travel agent" contact, so it is in
  the booklet and the offline copy without trips knowing about requests. It stays after access ends.
- 2026-12-29 (Claude): no offline copy is a response header the offline worker honours (`X-SBL-No-Offline`).
- 2026-12-29 (Claude): the role has "comment" in full, so the agent can also vote, tick checklists and add photos.
- 2026-12-29 (Claude): documents the agent added to a member's trip are left out of the agent's data download.
- 2026-12-29 (James): the family pilot is a list of pilot members on the agent profile, not a second switch for everyone.
- 2026-12-29 (Claude): the 18-or-older rule is a tick box, plus refusal when the account's birth date says otherwise.
- 2026-12-29 (Claude): the agent's first reply moves a new request to Working; a quote moves it to Quoted. A booked
  request can only be withdrawn or close itself.

- 2026-12-29 (agent, through James): no host agency, 20 requests a month, details taken by phone.
- 2026-12-29 (James): requests limited to the states the agent is cleared for; any editor can remove the agent; the agent
  can attach confirmations to other people's items; no offline copies for the agent; a trip can be connected later.
- 2026-12-29 (James): ask the agent to consider a host agency. If they join one, revisit decision 3, the agent profile, the
  request notice and blockers 1, 2 and 4.
- 2026-12-29 (Claude): monthly limit and a shorter required form, from the agent's answers.
- 2026-12-29 (James): the agent is a vendor plus an agent profile; no general vendor features yet.
- 2026-12-29 (James): the agent gets a role of their own for bookings only, rather than commentor or editor.
- 2026-12-29 (Claude): requests live in a new app, not `vendors`, because `vendors` is below `trips` and can't import it.
- 2026-12-29 (Claude): the active agent profile opens the desk, so no "Travel Agents" group.
- 2026-12-29 (James): TA1 is built before VS2 (it was to follow it); confirmed the "Settled while writing" points.
- 2026-12-29 (Claude): the page shows no address, phone or email, and is linked from About only, so no page gains a query.
- 2026-12-29 (Claude): "States served" is the 50 states and DC. A profile with none is also hidden, not just refused, so no database constraint is needed.
