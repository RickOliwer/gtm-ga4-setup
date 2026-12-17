# Consent Mode v2 and the three setups

Read this before you set `consent` in `tracking.json`, or when the user asks
about cookies, GDPR or consent. This is how the skill works, not legal
advice: for legal questions, the user should ask someone qualified.

## Contents
1. Why consent matters in Sweden
2. Consent Mode v2 in brief
3. Basic or advanced
4. Setup: site-gated
5. Setup: cookiebot
6. Setup: gtm-banner
7. Testing consent
8. Finding a site's setup

## 1. Why consent matters in Sweden

- Under the Swedish Electronic Communications Act (LEK) and GDPR, analytics
  cookies need the visitor's consent first. "Necessary" cookies don't.
- The Swedish regulator IMY has fined Swedish companies over their use of
  Google Analytics (2023), and treats analytics data as personal data.
- The EU-US Data Privacy Framework (since July 2023) makes the transfer to
  Google in the US legal again, but it doesn't remove the need for consent.

So: no Google Analytics cookies, and in this skill no Google tags at all,
before the visitor says yes. That's Basic Consent Mode.

## 2. Consent Mode v2 in brief

Google tags read four consent signals:

| Signal | Controls |
| --- | --- |
| `analytics_storage` | Analytics cookies (GA4) |
| `ad_storage` | Advertising cookies |
| `ad_user_data` | Sending user data to Google for ads |
| `ad_personalization` | Personalized ads (remarketing) |

The site (or its consent tool) sets **defaults** before any tag, all
`denied`, and sends an **update** when the visitor chooses. These sites only
use GA4, so only `analytics_storage` is ever granted; the three ad signals
stay `denied`.

## 3. Basic or advanced

| | Basic (default) | Advanced |
| --- | --- | --- |
| Before consent | No Google tag runs at all | Google tags send cookieless pings |
| After consent | Normal tracking | Normal tracking |
| GA4 data | Only visitors who said yes | Gaps filled in by Google's modeling |
| Risk | Lowest | Pings without consent may be questioned under GDPR/LEK |

Use **basic** unless the user has decided otherwise. In `sync`, basic means
every tag requires `analytics_storage` (GTM's "Additional consent checks"),
so GTM blocks the tags until consent is granted.

## 4. Setup: `site-gated`

**The site doesn't load GTM at all until the visitor accepts.** The site's
own code pushes the consent default and update to the dataLayer, then adds
the GTM snippet. Example: a Next.js site that renders `<GoogleTagManager>`
only when consent is given.

- What sync builds: the Google tag fires on `Initialization`, and all tags
  still require `analytics_storage`, as a backstop.
- What the site needs: nothing new. Keep its consent code.
- Always basic: GTM isn't there before consent, so advanced can't work.
- Check in the site's code that `analytics_storage: "granted"` is pushed
  *before* GTM loads, and that `gtag()` pushes the `arguments` object, not an
  array (GTM ignores arrays).
- When the visitor withdraws, the site should push
  `analytics_storage: "denied"` and delete the `_ga` cookies.

## 5. Setup: `cookiebot`

**Cookiebot runs inside GTM** as a tag from the Template Gallery.

Add it once in the GTM web interface. The API can import gallery templates,
but it needs a pinned template version and a permissions acknowledgment, so
this skill leaves it to the user:
1. **Templates → Tag Templates → Search Gallery** → "Cookiebot CMP" → Add to
   workspace.
2. **Tags → New → Cookiebot CMP**. Enter the Cookiebot ID (from the Cookiebot
   admin). Leave "Enable Google Consent Mode" checked, with every default
   consent state set to **denied**.
3. Trigger: **Consent Initialization - All Pages**. Save.

What sync builds: the Google tag fires on the `cookie_consent_update` event,
which Cookiebot pushes on every page once consent is known. Google and
Cookiebot both recommend that trigger instead of page load. Sync warns if
it can't find a Cookiebot tag.

What the site needs: only the GTM snippet. No consent code.

## 6. Setup: `gtm-banner`

**The site has its own (or a free) cookie banner, and GTM does the rest.**

What the site needs (`gtm.py snippets` prints the code):
1. In `<head>`, **before** the GTM snippet: `gtag("consent", "default", …)`
   with everything `denied`.
2. In the banner, when the visitor chooses, **and on every page load** once
   a stored choice has been read: `gtag("consent", "update", …)`, then
   `dataLayer.push({ event: "consent_update" })`.
3. On withdrawal: update to `denied` and delete the `_ga` cookies.

What sync builds: the Google tag fires on `consent_update` (once per page),
and every tag requires `analytics_storage`.

Setting the defaults in code, before GTM, avoids a race: a consent tag
inside GTM can run after other tags.

## 7. Testing consent

In GTM **Preview**:
1. Load the site before answering the banner. In Tag Assistant, the
   **Consent** tab should show all four signals `denied`. The GA4 tags are
   listed as not fired / blocked by consent.
2. Accept. `analytics_storage` turns `granted`, and the Google tag fires.
3. Reload. The tags fire again without asking.
4. Withdraw consent (the banner's settings). The tags stop, and the `_ga`
   cookies are gone.

Also check in the browser's DevTools (Network) that nothing goes to
`google-analytics.com` or `googletagmanager.com` before consent, when the
setup is basic.

## 8. Finding a site's setup

Search the site's code for:
- `googletagmanager.com/gtm.js` or `GoogleTagManager`: where GTM loads. If it
  loads only after a consent check: `site-gated`.
- `gtag("consent"` or `'consent', 'default'`: consent code in the site.
- `cookiebot` / `consent.cookiebot.com`: Cookiebot. If loaded in the site's
  HTML rather than in GTM, ask the user. Moving it into GTM is the
  `cookiebot` setup.
- A banner component with accept/reject buttons: `gtm-banner` or
  `site-gated`, depending on how GTM loads.

If unsure, ask the user. Don't guess.
