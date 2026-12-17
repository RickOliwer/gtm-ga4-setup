# tracking.json

Each site keeps one `tracking.json` in the root of its repo. It is the site's
tracking plan, and it is how the `ga4-setup` and `gtm-setup` skills share IDs.
It holds no secrets, so it is safe to commit.

Both skills read the whole file. Each writes only its own part:

| Part | Written by | Read by |
| --- | --- | --- |
| `site`, `consent`, `events`, `customDimensions` | whichever skill runs first, after the user agrees | both |
| `ga4` | `ga4-setup` | both (`gtm-setup` needs `ga4.measurementId`) |
| `gtm` | `gtm-setup` | `gtm-setup` |

## Example

```json
{
  "site": { "name": "Example AB", "url": "https://www.example.se" },
  "consent": { "mode": "basic", "setup": "site-gated" },
  "ga4": {
    "accountId": "111",
    "propertyId": "222",
    "streamId": "444",
    "measurementId": "G-ABC123",
    "dataRetentionMonths": 14
  },
  "gtm": { "accountId": "6001", "containerId": "42", "publicId": "GTM-ABC123" },
  "events": [
    {
      "name": "generate_lead",
      "description": "Contact form sent",
      "keyEvent": true,
      "params": { "form_name": "string" }
    },
    {
      "name": "purchase",
      "description": "Order completed",
      "keyEvent": true,
      "ecommerce": true,
      "params": { "transaction_id": "string", "value": "number", "currency": "string", "items": "items" }
    },
    {
      "name": "cta_click",
      "description": "Click on a call-to-action button",
      "params": { "cta_name": "string", "cta_location": "string" }
    }
  ],
  "customDimensions": [
    { "parameter": "form_name", "name": "Form name", "scope": "event" },
    { "parameter": "cta_name", "name": "CTA name", "scope": "event" }
  ]
}
```

## Fields

### `site`
- `name`: shown to the user and used as the GA4 property name.
- `url`: the site's address with `https://`. Used for the GA4 web stream.

### `consent`
- `mode`: `basic` (default) or `advanced`. Basic: no Google tag runs before
  the visitor accepts. Advanced: Google tags send cookieless pings before
  consent. Use `basic` unless the user has decided otherwise.
- `setup`: how the site collects consent. One of:
  - `site-gated`: the site's own code loads GTM only after consent and sends
    the consent signals itself.
  - `cookiebot`: Cookiebot runs inside GTM.
  - `gtm-banner`: the site's own banner pushes a dataLayer event and GTM sets
    consent.
  The `gtm-setup` skill explains each setup in detail.

### `ga4`
All ids are the numbers without their prefix (`222`, not `properties/222`).
- `accountId`, `propertyId`, `streamId`: GA4 ids.
- `measurementId`: the web stream's `G-...` id. GTM's Google tag uses it.
- `dataRetentionMonths`: event data retention, `14` by default. Standard
  properties allow `2` or `14`.

### `gtm`
- `accountId`, `containerId`: numeric ids used by the API.
- `publicId`: the container's `GTM-...` id from the site's snippet.

### `events`
One entry per event the site's code pushes to the dataLayer.
- `name` (required): GA4 event name. Use a recommended event name when one
  fits (see `ga4-events.md`), otherwise snake_case. At most 40 characters;
  no `google_`, `ga_` or `firebase_` prefix.
- `description`: when it fires, in plain words. Shown to the user.
- `params`: parameter name → type: `string`, `number` or `items` (the
  e-commerce items list). At most 25 per event.
- `keyEvent`: `true` to mark it as a key event (a conversion) in GA4.
- `keyEventCounting`: `once-per-event` (default) or `once-per-session`.
- `ecommerce`: `true` for e-commerce events. Their params are pushed inside
  an `ecommerce` object, and the GA4 tag sends them as e-commerce data.

### `customDimensions`
Event parameters only show up in GA4 reports once they are registered as a
custom dimension.
- `parameter`: the event parameter's name.
- `name`: the name shown in reports. Letters, digits, spaces and `_`.
- `scope`: `event` (default), `user` or `item`.
- `description`: optional.

## What sync does with differences

`ga4.py sync` only adds. Anything in GA4 that the file doesn't mention is
listed under `notInConfig` and left alone. A dimension whose report name
differs is listed under `differs` and not renamed, because renaming changes
existing reports.
