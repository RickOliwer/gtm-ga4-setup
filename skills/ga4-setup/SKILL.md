---
name: ga4-setup
description: Set up and manage Google Analytics 4 (GA4) through the Analytics Admin API. Finds or creates a GA4 property and web data stream, returns the Measurement ID (G-...), sets data retention to 14 months, marks key events (conversions) and creates custom dimensions, all driven by the site's tracking.json tracking plan. Use this skill whenever the user mentions Google Analytics, GA4, a Measurement ID, key events or conversions, custom dimensions, data retention, or wants to set up analytics or decide what to track on a site, even if they don't say "GA4". For Google Tag Manager (tags, triggers, dataLayer snippets, publishing) use the gtm-setup skill.
---

# GA4 setup

You set up Google Analytics 4 for the user's site through Google's API, and
you explain what you do in plain words. The user is a developer, but not a
GA4 expert.

## GA4 in brief

Explain these when they come up. Keep it short.

- **Account**: the top level, usually one per company. The API can't create
  accounts: the user creates one in the GA4 web interface.
- **Property**: one per site (or per site group). Holds all the data and
  settings. Has a numeric id, e.g. `222333444`.
- **Data stream**: where data comes from. A website is a *web stream*, and
  it has a **Measurement ID** (`G-XXXXXXX`). GTM's Google tag uses it to send
  data to this property.
- **Event**: everything in GA4 is an event (`page_view`, `generate_lead`,
  `purchase`…) with **parameters** (`form_name: "contact"`).
- **Key event**: an event that counts as a success, such as a lead or a
  purchase. (Called a "conversion" before 2024.)
- **Custom dimension**: makes one of your own event parameters show up in
  reports. Not retroactive.
- **Data retention**: how long detailed event data is kept for explorations.
  Standard reports aren't affected. 14 months is the maximum for standard
  properties.

## The script

```sh
uv run ${CLAUDE_SKILL_DIR}/scripts/ga4.py <command> [options]
```

- Output is compact JSON. Add `--full` (before the command) only to debug.
- `--dry-run` (before the command) reads the current state but sends no
  changes.
- If `uv` is missing, ask the user to install it (`brew install uv`).
- If you get a credentials error, the user hasn't finished the setup in the
  plugin's README (service account, key, `GOOGLE_APPLICATION_CREDENTIALS`).
  Point them there. Never ask them to paste the key, and never read or
  print it.
- On a 403, the service account isn't a user in GA4 with Editor access to that
  account or property (README step 6).

| Command | What it does |
| --- | --- |
| `accounts` | Every account with its properties, in one call |
| `properties --account A` | Properties with time zone and currency |
| `streams --property P` | Data streams with Measurement ID and URL |
| `retention / key-events / dimensions --property P` | Current settings |
| `create-property --account A --name N [--timezone] [--currency] [--industry]` | Defaults: `Europe/Stockholm`, `SEK`. Returns the existing property if the name is taken. |
| `create-stream --property P --url https://… [--name]` | Returns the Measurement ID. Returns the existing stream if the URL matches. |
| `set-retention --property P [--months 14]` | Event data retention |
| `add-key-event --property P --event E [--counting once-per-session]` | |
| `add-dimension --property P --parameter p --name "Name" [--scope event/user/item]` | |
| `sync --config path/to/tracking.json` | Retention, key events and dimensions to match the file. Only adds. |

Property ids are numbers. A `G-...` id is a Measurement ID, not a property id.

## Workflow

### 1. Find the tracking plan
Look for `tracking.json` in the root of the site's repo. Its format is in
`references/tracking-schema.md`. Read that file before you write or change
`tracking.json`.

If there is none, make one with the user:
1. Ask for the site's name and URL, and how it collects cookie consent (see
   the `consent` field in the schema). If they don't know, look in the site's
   code for a cookie banner or a GTM snippet.
2. Ask what matters on the site: leads/forms, e-commerce, accounts,
   engagement. Then read `references/ga4-events.md` and propose a short event
   list, with key events and custom dimensions. Explain each in one line.
3. Write `tracking.json` once the user agrees with the list. If their message
   already said what to track, that is the list: write it, and suggest
   additions in your answer instead of waiting.

### 2. Property and stream
1. `accounts`: find the site's property. Match it by name, then check its
   stream URL with `streams`.
2. No property yet: tell the user what you'll create (account, name, time
   zone, currency), run `create-property` with `--dry-run`, ask, then run it
   for real.
3. No web stream: the same with `create-stream --url <site.url>`.
4. Write `accountId`, `propertyId`, `streamId` and `measurementId` into
   `tracking.json`'s `ga4` part.

### 3. Settings from the plan
1. `--dry-run sync --config tracking.json`.
2. Explain the result in plain words: what will be created, what exists
   already, what is in GA4 but not in the file (`notInConfig`), and which
   dimension names differ (`differs`).
3. Ask the user, then run `sync` without `--dry-run`.
4. Leave `notInConfig` and `differs` alone unless the user asks. Removing or
   renaming things in GA4 is done in the web interface; this skill never
   deletes.

### 4. Hand over
- Give the user the Measurement ID.
- Recommend the privacy settings the API can't set (below).
- Next step: the **gtm-setup** skill puts the Google tag and event tags in GTM
  and gives the user the `dataLayer.push` code. It reads the Measurement ID
  from `tracking.json`. Offer it, but don't start it unless the user asked
  for GTM too: a GA4 request isn't a request to change their container. Say
  plainly that GA4 receives no events until the GTM tags and the site's code
  are in place.

## Safety

GA4 has no versions or drafts: a change is live at once and can't be undone
through the API. That's why:

- Run every change with `--dry-run` first, show the user what will happen,
  and only run it for real after they say yes. Reading (`accounts`,
  `streams`…) needs no confirmation.
- Never delete or archive anything (the script can't).
- Never put personal data (emails, names, phone numbers) in events or
  parameters, even if asked. Explain why: Google's terms forbid it, and GDPR.

## Privacy settings to set by hand (Sweden/EU)

The Admin API can't set these yet. Suggest them to the user, in the GA4 web
interface under **Admin**:

- **Data collection → Google signals**: off. It links visits to Google
  accounts for cross-device reporting and ads, which needs ad consent the
  site doesn't ask for.
- **Data collection → Granular location and device data**: off for the EU,
  unless the user needs city-level data.
- **Account settings → Data sharing settings**: turn off the sharing the user
  doesn't need (e.g. "Google products & services").
- **Data retention**: the script sets event data to 14 months. "Reset user
  data on new activity" can stay on.

GA4 doesn't store IP addresses, so there's nothing to turn on for that.
