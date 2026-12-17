# Choosing GA4 events

Use this file when you help the user decide what goes in `tracking.json`'s
`events` and `customDimensions`.

## Contents
1. Rules of thumb
2. What GA4 already collects (don't send these)
3. Catalog by family: leads, e-commerce, accounts, engagement
4. Key events
5. Custom dimensions
6. Limits

## 1. Rules of thumb

- **Use Google's recommended event names** when one fits (`generate_lead`,
  `purchase`, `sign_up`…). GA4 builds reports around them. Invent a name only
  when nothing fits, in snake_case.
- **One event per user action, told apart by parameters.** Use
  `generate_lead` with `form_name: "contact"` and `form_name: "quote"`, not
  `contact_form_sent` and `quote_form_sent`.
- **Never send personal data**: no email addresses, names, phone numbers,
  street addresses or personal ID numbers, not even hashed. Google's terms
  forbid it, and under GDPR it is personal data sent to Google.
- **Track outcomes, not every click.** A short list that the user looks at
  beats a long list nobody reads.
- `value` always needs `currency` next to it (`"SEK"`).

## 2. What GA4 already collects

With **Enhanced measurement** on (the default for web streams), GA4 sends these
by itself. Don't add them to `tracking.json`, or they are counted twice:

| Event | When |
| --- | --- |
| `page_view` | Every page load and history change |
| `scroll` | The visitor reaches 90% of the page |
| `click` | Click on a link to another domain (outbound) |
| `file_download` | Click on a link to a document, PDF, zip… |
| `view_search_results` | Page URL has a search parameter such as `?q=` or `?s=` |
| `video_start`, `video_progress`, `video_complete` | Embedded YouTube videos |
| `form_start`, `form_submit` | Form interactions (unreliable: prefer `generate_lead`) |

GA4 also collects `first_visit`, `session_start` and `user_engagement`. These
names are reserved, and `ga4.py sync` refuses them.

## 3. Catalog

### Leads and forms
| Event | Params | Key event | Notes |
| --- | --- | --- | --- |
| `generate_lead` | `form_name`, optionally `value` + `currency` | yes | Contact form, quote request, booking request. Newsletter signups too, with `form_name: "newsletter"`. |

Register `form_name` as a custom dimension.

### E-commerce
Params go inside an `ecommerce` object; set `"ecommerce": true` on the event.

| Event | Params | Key event |
| --- | --- | --- |
| `view_item_list` | `item_list_id`, `item_list_name`, `items` | no |
| `select_item` | `item_list_id`, `item_list_name`, `items` | no |
| `view_item` | `currency`, `value`, `items` | no |
| `add_to_cart` | `currency`, `value`, `items` | no |
| `remove_from_cart` | `currency`, `value`, `items` | no |
| `view_cart` | `currency`, `value`, `items` | no |
| `begin_checkout` | `currency`, `value`, `coupon`, `items` | no |
| `add_shipping_info` | `currency`, `value`, `shipping_tier`, `items` | no |
| `add_payment_info` | `currency`, `value`, `payment_type`, `items` | no |
| `purchase` | `transaction_id`, `currency`, `value`, `tax`, `shipping`, `coupon`, `items` | yes |
| `refund` | `transaction_id`, `currency`, `value`, `items` | no |

Each item in `items`: `item_id` and/or `item_name` (one is required),
`price`, `quantity`, and optionally `item_brand`, `item_category` (up to
`item_category5`), `item_variant`, `discount`, `coupon`, `index`.

`purchase` needs a unique `transaction_id`, which GA4 uses to drop duplicates
when the thank-you page is reloaded. GA4 marks `purchase` as a key event by
itself in most new properties. `sync` then reports it under `exists`.

For a small shop, `view_item`, `add_to_cart`, `begin_checkout` and `purchase`
are enough to see the funnel.

### Accounts
| Event | Params | Key event |
| --- | --- | --- |
| `sign_up` | `method` (e.g. `"email"`, `"google"`) | yes |
| `login` | `method` | no |

Never send the user's id, email or name. If the user wants to tie sessions to
logged-in users (GA4 `user_id`), that's a privacy decision: explain it and let
them choose. It isn't part of this skill.

### Engagement
| Event | Params | Key event | Notes |
| --- | --- | --- | --- |
| `cta_click` | `cta_name`, `cta_location` | no | Important buttons only ("Book a demo", "Buy"). Custom event. |
| `contact_click` | `method` (`phone`, `email`, `whatsapp`) | maybe | `tel:` and `mailto:` link clicks. Custom event. Key event if calls are leads. |
| `share` | `method`, `content_type`, `item_id` | no | Share buttons. Recommended event. |
| `select_content` | `content_type`, `content_id` | no | E.g. choosing a tab or a recipe variant. Recommended event. |

Outbound links and file downloads are already covered by Enhanced measurement.

## 4. Key events

Key events (called "conversions" until 2024) are the events that count as a
success for the business. Mark only outcomes: `generate_lead`, `purchase`,
`sign_up`, maybe `contact_click`. A key event shows up in GA4's key event
reports and can later be imported into Google Ads.

Counting: `once-per-event` (default) counts every time;
`once-per-session` counts at most once per visit. Use `once-per-session` when
one visit with three leads should count as one (rare).

## 5. Custom dimensions

A custom event parameter (`form_name`, `cta_name`…) is collected, but it only
appears in reports and explorations once it's registered as a custom
dimension. Register the parameters the user will want to filter or group by.

Don't register:
- parameters GA4 already knows (`currency`, `value`, `transaction_id`,
  `items` and item fields, `method`, `content_type`, `item_id`);
- values that are unique per event, like ids or timestamps: they make reports
  unreadable and use up the quota.

Registration is not retroactive: data only fills in from the moment the
dimension exists. That's a reason to run `sync` before the site starts
pushing events.

## 6. Limits (standard GA4 property)

| What | Limit |
| --- | --- |
| Event name | 40 characters |
| Parameters per event | 25 |
| Parameter name | 40 characters |
| Parameter value | 100 characters |
| Event-scoped custom dimensions | 50 |
| User-scoped custom dimensions | 25 (parameter name at most 24 characters) |
| Item-scoped custom dimensions | 10 |
| Key events | 30 |
| Event data retention | 2 or 14 months |
