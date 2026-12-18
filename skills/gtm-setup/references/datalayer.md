# Adding the dataLayer pushes to the site's code

Read this when you tell the user where to add the code from `gtm.py snippets`,
or when you add it yourself in their repo. To choose events, see the
ga4-setup skill's `references/ga4-events.md`.

## Where each push goes

Push when the thing has **actually happened**, not when it was attempted:

| Event | Push it… | Not… |
| --- | --- | --- |
| `generate_lead` | after the form was sent and the server answered OK | on the submit click (validation can still fail) |
| `sign_up` | after the account was created | when the sign-up form opens |
| `login` | after a successful login | on the login button |
| `purchase` | on the order confirmation, once per order | on "Pay" |
| `add_to_cart` | after the cart was updated | |
| `view_item` | when the product page has rendered | |
| `cta_click` | on click; the link can navigate right away, GTM still gets it | |

- **`purchase` once:** confirmation pages get reloaded. GA4 drops a second
  `purchase` with the same `transaction_id`, but don't rely on it alone: push
  only when the order was just completed (e.g. a flag in the redirect, or
  `sessionStorage`).
- **Page views:** don't push them. The Google tag sends the first one, and
  GA4's enhanced measurement ("Page changes based on browser history
  events", on by default) sends the rest in single-page apps such as
  Next.js.
- **No personal data:** never put emails, names, phone numbers or user ids in
  a push, not even hashed.

## Frameworks

### Plain JavaScript / HTML

Paste the `window.dataLayer.push(…)` code from `snippets` in the success
handler.

### React / Next.js

Use `snippets --format ts`. It gives a typed `tracking.ts` module with a
`track()` function, so a wrong event name or parameter is a type error.
Put it with the site's other client helpers (e.g. `src/lib/tracking.ts`).

```tsx
"use client";
import { track } from "@/lib/tracking";

async function onSubmit(values: FormValues) {
  const result = await sendContactForm(values); // server action or fetch
  if (result.ok) track("generate_lead", { form_name: "contact" });
}
```

- Call `track` in client code only (event handlers, effects), never during
  server rendering. It does nothing on the server.
- With server actions: push in the client, after the action returns success.
- For an event on page view (e.g. `view_item`), use a `useEffect` with the
  item's id as its dependency. In development, React's Strict Mode runs
  effects twice, so Preview may show the event twice; in production it runs
  once.

### WordPress

Add the push in the theme's or plugin's JavaScript after success (e.g. a
form plugin's success event, such as Contact Form 7's `wpcf7mailsent`).

## Pushes before consent

With basic consent, pushing before consent is fine: the events land in the
dataLayer, and GTM's tags don't fire for them because consent is missing.
Nothing reaches Google. With `site-gated`, GTM isn't loaded yet, and the
pushes simply wait in the array.

## Testing

1. GTM → **Preview**, enter the site's URL (local dev URLs work if the GTM
   snippet runs there).
2. Accept cookies, then do the action: fill in the form, buy…
3. In Tag Assistant, the push shows up under its event name, and
   `GA4 - event - <name>` should be under **Tags fired**. Click it to see
   the parameters sent.
4. In GA4 → Admin → **DebugView**, the event appears within seconds.
