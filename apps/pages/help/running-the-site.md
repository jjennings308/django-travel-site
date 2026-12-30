title: Running the site
summary: The staff dashboards, approving submissions, role requests, member accounts, giving people access to trips, and importing the catalogue from spreadsheets.
audience: staff
section: Staff
order: 10
updated: 2026-12-29

# Running the site

For staff. Open **Staff dashboard** from your account menu (top right).

## The staff dashboard

The dashboard shows the site's numbers and a **needs attention** list, most urgent first. Each entry links to where you fix it:

| Entry | What to do |
| --- | --- |
| **Submissions waiting for review** | Approve or reject them in the approval queue. Overdue ones (past the review target) are marked. |
| **Role requests** | People asking to become a vendor or content provider. Approving adds them to the group. |
| **Reported reviews** | Keep or hide each review, then mark its reports resolved. A review with 3 open reports is already hidden. |
| **Events with a city that isn't in the catalogue** | Link each to a city, or create the city. |
| **Cities without a region**, **Cities whose region is in a different country** | Fix them in the admin. |
| **Yearly activities with no upcoming dates** | Add next year's event ("Add <year> dates" on the last one). |
| **Activities whose place isn't linked** | Pick the country and city on the activity. |
| **HEIC images most browsers can't show**, **Accounts with a placeholder email**, **Legal pages still have placeholders** | Re-upload, set a real email, or fill in the legal details. |

## Trips overview

**Trips** on the staff dashboard opens the trip totals: people, the planning pipeline, booking tasks, content, access and sharing, and the trips updated most recently. It counts every trip on the site, whoever it's shared with. A **needs attention** list there points at trips to look at.

## Approving submissions

New activities, events and places from members wait in the approval queue (linked from **Submissions waiting for review**). **Approvals** lists the queues and recent activity; open a queue to see what's waiting in it, newest first, then open an item to review it.

On an item, choose **Approve**, **Reject** or **Request changes**, with a note (it's kept in the item's history); the member is notified. Approved items are public at once. **Save priority only** moves an item up or down its queue without deciding. **Approval stats** shows decisions over a period, by action, by kind of content and by reviewer.

Restaurants, cafés, bars and markets use the **Food & drink** place type. Approve only notable ones: places people travel for (a famous market, a beer hall, a bucket-list restaurant). Turn down everyday lunch spots; a trip's meals work fine as typed text, and catalogue opening hours go stale.

## Role requests

Members ask to become a **vendor** or a **content provider** from their account. **Role requests** lists the ones waiting, then the ones decided recently. Open one to see what they wrote and any document they attached, then choose **Approve** or **Reject** (a rejection needs a reason, which they're told) and **Save decision**. Approving adds them to that group straight away.

## Member accounts

**Accounts** lists every member; search by email or name, and filter by verified, premium or active. Open an account to see its details and activity. **Verify** marks the email as checked; **Deactivate** stops the person signing in without deleting anything (**Activate** undoes it).

Members change their own email address in **Settings → Change email**: the change waits until they open a link sent to
the new address, and the old address gets a note ([your account](/help/your-account/#changing-your-email)). For someone
who can't get in at all (forgotten password **and** a mailbox they've lost), check who they are, then open their user in
the **admin** (Users → the account) and change **Email address**; they can then use **Forgot password?** as usual.

An account's page also lists its **Sign-ins**: the last 25 sign-ins and failed attempts (time, what happened, browser
and device, IP address) and how many attempts failed in the past 24 hours. Many failures in a day from addresses the
member doesn't recognise mean someone is guessing; suggest a new password. Records are kept 90 days, and members see
their own under Settings → Recent sign-ins. Superusers can also browse them all in the admin (Accounts → Login events).

## Staff access

Staff are the members of the **Staff** group. To make someone staff, add them to that group on their account in the admin; to stop, take them out. Don't give the "Can access staff dashboard" permission to a person directly: the group carries it. Superusers can always reach the staff pages.

## Access to trips

Trip access is per person and per trip, set in the admin:

- **Give someone access to a trip**: on the trip in the admin, add a trip grant for the person, with their role (viewer, commentor or editor). They're notified.
- **Let someone create trips**: on the person in the admin, give them the **creator** role. Anyone can still start a trip from a bucket-list goal.
- **Remove access**: delete the grant.

Staff see every trip, with no grant needed. See [sharing and access](/help/sharing-and-access/) for what each role can do.

## Importing and exporting the catalogue

**Import CSV** on the staff dashboard opens **Import from CSV**, which adds or updates countries, regions, cities, places, activities or events from a spreadsheet.

1. Pick **What are you importing?** and upload the **CSV file**. Import in this order, since each looks up the ones before it: countries, regions, cities, places, activities, events.
2. Click **Preview import**. Each row shows **New**, **Update** or **Error**; "Nothing has been saved yet."
3. Click **Import N rows** (rows with errors are skipped), or **Cancel**. When nothing can be imported, the page offers **Upload a corrected file** instead.

Dates are month/day/year, like 9/18/2027 (how Excel shows them); 2027-09-18 works too, but day-first dates such as 18/9/2027 are refused. Times are 20:00 or 8:00 PM.

A **blank template** shows the columns; **export what's loaded now** downloads the published items in the same columns, ready to edit and import again. Imported items are published straight away. An activity's **tags** column holds tag names with "; " between them; a blank cell keeps the activity's tags, and a name that doesn't exist yet is an error, so add new tags in the admin first.

## Country flags

Every country's picture is its flag, shown whole (never cropped) on its page, in the country list, on shared links and on any activity or event card that has no picture of its own. A new country gets its flag when it's added (on the site, by CSV import or by the seed command). On a country's **Edit** page, choosing an image makes it the picture instead; **Use the flag** puts the flag back.

For the countries already on the site, the `country_flags` command (run on the server; `--dry-run` first lists what it would change, `--country DE` does one) makes each flag the picture. A photo a country had stops being its picture but isn't deleted, and the command lists those countries.

## Nightly counts

"Members who've been", "On trips" and badges are recounted automatically, once a night. If a count looks wrong after fixing data, ask whoever runs the server to run the recount.

## Public sign-up

`SIGNUP_MODE` in the server's `.env` decides who may register: `open` for anyone, `invite` for trip invites and sign-up codes only. Change it and restart the service. Existing accounts work either way.

Someone who signs up can't log in until they verify their email. Accounts never verified are deleted after 30 days. A new sign-up always gets its own empty traveller record, even if the name is already on a trip; link them in Django admin if they're the same person.

## Travel agent

The agent's page is at `/travel-agent/`. Set it up in Django admin (superusers):

1. Give the agent an ordinary member account. Never a staff one.
2. Under **Vendors**, add their business with the type **Travel services - Travel agent**. Leave the address blank.
3. Under **Agent profiles**, add a profile for that vendor and account, with a photo, specialties, credentials, how they're paid and the **States served**. The page can't be switched on with no states, so tick only those they're cleared to sell to. **Monthly limit** starts at 20.
4. Open `/travel-agent/` to preview it. Only staff can see it until you tick **Switched on**.

Tick **Away** and set **Back on** when they're not taking requests. The agent can do this from their desk too.

**Trying it with family first.** Leave **Switched on** unticked and add members to **Pilot members**. Only they, the agent and staff see the page, and only pilot members can send requests. Send them the address: there's no link to it until it's switched on. A pilot still counts as selling travel, so check their states first.

**The agent leaving.** Untick **Switched on** and empty **Pilot members**. Every open request closes, their access to members' trips ends and those members are told; they keep their conversations. To pause for a while, use **Away** instead.

### Watching requests

**Travel agent** on the staff dashboard lists each request's stage and response times, without the messages. A request with no reply after 2 business days (Monday to Friday, US Eastern) appears under what needs attention, and staff are told once.

Open a conversation only for a complaint or a support issue. You're asked why, and your name, the time and the reason are recorded.

Closed requests are deleted 12 months after closing, or 12 months after the trip if something was booked, along with their messages and files. A booked request closes itself 14 days after the trip.

## Problems

| Problem | What to do |
| --- | --- |
| A member can't see a trip | Check they have a grant on it. |
| A member has no **New trip** button | Give them the creator role, or point them to **Plan a trip** on a goal. |
| An import row says **Error** | Fix that row (the details say why) and upload the corrected file. |
