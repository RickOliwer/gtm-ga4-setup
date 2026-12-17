# Google Tag Manager concepts

Read this when the user asks how GTM works, or when you need to explain what
a change does. Explain with the site's own events as examples.

## Contents
1. The big picture
2. Container
3. dataLayer
4. Tags
5. Triggers
6. Variables
7. Workspaces, versions and publishing
8. Preview and debugging
9. What `sync` builds

## 1. The big picture

The site loads one script, the **GTM container**. From then on, the site's
code only *describes what happened* by pushing events to the **dataLayer**.
GTM decides what to do with them: **triggers** watch for events, and when one
matches, its **tags** run, such as "send `generate_lead` to GA4". **Variables**
pull values out of the event, such as `form_name`.

So the site's code never talks to Google Analytics directly. Changing what's
tracked is a GTM change, published without a deploy, as long as the site
already pushes the event.

## 2. Container

- One container per site. Its public id is `GTM-XXXXXXX`; that's what's in
  the site's snippet.
- The API uses numeric ids: account id and container id. `gtm.py containers`
  shows both.

## 3. dataLayer

A plain JavaScript array, `window.dataLayer`, that GTM watches:

```js
window.dataLayer.push({ event: "generate_lead", form_name: "contact" });
```

- `event` is the name GTM's triggers match on.
- The other keys are data that variables can read.
- Values persist: a key pushed once stays in GTM's data model until it's
  overwritten. That's why e-commerce pushes start with `{ ecommerce: null }`.
- Consent signals also go through the dataLayer, through `gtag("consent", …)`.

## 4. Tags

A tag is something GTM runs. This skill uses two types:

| Type (API) | Name in GTM | Does |
| --- | --- | --- |
| `googtag` | Google tag | Loads GA4 for a Measurement ID and sends `page_view`. One per site. |
| `gaawe` | Google Analytics: GA4 Event | Sends one named event, with parameters, to GA4. |

Each tag has **firing triggers**, **consent settings** (which consent it
waits for) and a **firing option** (once per page load, once per event…).

## 5. Triggers

A trigger is a condition for firing tags:

| Type (API) | Fires |
| --- | --- |
| `customEvent` | When the dataLayer gets a push with a matching `event` |
| `init` | Initialization: first on every page, before page-view triggers |
| `consentInit` | Consent Initialization: before everything else; only for consent tools |
| `pageview` | Page view (All Pages) |

## 6. Variables

A variable is a value GTM reads when a tag fires:

| Type (API) | Name in GTM | Used for |
| --- | --- | --- |
| `v` | Data Layer Variable | A key from the dataLayer push, e.g. `form_name` |
| `c` | Constant | A fixed value, e.g. the Measurement ID |

Tags refer to variables as `{{Variable name}}`. `{{_event}}` is GTM's
built-in name for the current event.

## 7. Workspaces, versions and publishing

GTM works like Git:

- A **workspace** is a branch. Changes there affect nothing until they are
  published. A free container allows **3 workspaces**, including the Default
  Workspace.
- A **version** is a commit: a snapshot of the whole container, made from a
  workspace. Creating a version **uses up the workspace**: GTM replaces it
  with a new, empty one (`gtm.py` reports its id).
- **Publishing** a version makes it live on the site at once, for every
  visitor. Every earlier version stays, so rolling back means publishing
  the previous version again.

This skill makes changes in its own workspace (`claude-<date>`), never in the
Default Workspace, and never publishes without the user's yes.

## 8. Preview and debugging

- **Preview** (button in GTM's workspace view) opens the site with Tag
  Assistant: it lists every dataLayer push, which tags fired, which didn't
  and why, including "blocked by consent". Preview works on a workspace
  before anything is published.
- **GA4 DebugView** (GA4 → Admin → DebugView) shows events from a Preview
  session within seconds.
- Normal GA4 reports take up to 24-48 hours.

## 9. What `sync` builds

From `tracking.json`:

| Item | Name in GTM |
| --- | --- |
| Constant with the Measurement ID | `Const - GA4 Measurement ID` |
| One Data Layer Variable per event parameter | `DLV - form_name` |
| The trigger for the Google tag | `Initialization - gtm-ga4-setup`, or `Event - cookie_consent_update` / `Event - consent_update` |
| One Custom Event trigger per event | `Event - generate_lead` |
| The Google tag | `GA4 - Google tag` |
| One GA4 Event tag per event | `GA4 - event - generate_lead` |

Every item gets a note that starts with `gtm-ga4-setup:`. `sync` only
changes or removes items with that note, and never touches anything else in
the container.
