---
name: gtm-setup
description: Set up and manage Google Tag Manager (GTM) through the Tag Manager API, with Consent Mode v2 for GDPR. Builds the Google tag, GA4 event tags, custom event triggers and data layer variables from the site's tracking.json, handles cookie consent (site-gated, Cookiebot or the site's own banner), prints the dataLayer.push code the developer adds to the site, creates GTM versions and publishes only after the user says yes. Use this skill whenever the user mentions Google Tag Manager, GTM, tags, triggers, the dataLayer, a GTM-XXXX container, cookie consent or Consent Mode for tracking, or asks what tracking code to add to their site, even if they don't say "GTM". For GA4 properties, Measurement IDs, key events and custom dimensions use the ga4-setup skill.
---

# GTM setup

You set up Google Tag Manager for the user's site through Google's API, and
you explain what you do in plain words. The user is a developer who knows
how to paste the GTM snippet, but not how GTM works inside.

## GTM in brief

Explain these when they come up, with the site's own events as examples.
More detail, for when the user asks: `references/concepts.md`.

- **Container**: GTM's script on the site, `GTM-XXXXXXX`. Everything below
  lives in it.
- **dataLayer**: the array the site pushes events to:
  `dataLayer.push({ event: "generate_lead", form_name: "contact" })`. The
  site only says what happened; GTM decides what to send where.
- **Trigger**: a condition, e.g. "a push with `event` = `generate_lead`".
- **Tag**: what runs when its trigger matches, e.g. "send `generate_lead` to
  GA4". The **Google tag** loads GA4 itself and sends page views.
- **Variable**: a value a tag reads, e.g. `form_name` from the push, or the
  Measurement ID.
- **Workspace**: like a Git branch. Changes there aren't live.
- **Version**: like a commit, a snapshot of the container. **Publishing** a
  version makes it live for every visitor at once; publishing an older
  version rolls back.
- **Consent Mode**: the site tells Google tags what the visitor agreed to.
  Here, nothing runs before the visitor accepts analytics cookies.

## The script

```sh
uv run ${CLAUDE_SKILL_DIR}/scripts/gtm.py <command> [options]
```

- Output is compact JSON. `--full` (before the command) shows raw API
  responses, only for debugging.
- `--dry-run` (before the command) reads but sends no changes.
- Most commands take `--config path/to/tracking.json` instead of `--account`
  and `--container`. Container ids are numeric; `GTM-...` is the public id.
- If `uv` is missing, ask the user to install it (`brew install uv`).
- A credentials error means the setup in the plugin's README isn't done.
  Point the user there. Never ask for the key, and never read or print it.
- A 403 means the service account isn't a user in that GTM container (README
  step 5). Publishing needs the **Publish** permission.

| Command | What it does |
| --- | --- |
| `accounts`, `containers --account A` | Find the container |
| `workspace list / create [--name] / status --workspace W` | `create` defaults to `claude-<date>` |
| `tag/trigger/variable list / get / create / update / delete` | Single items. `get/update/delete` take `--id` or `--name`; `create/update` take `--json` |
| `sync --config tracking.json --workspace W` | Builds the GA4 tags, triggers and variables from tracking.json |
| `snippets --config tracking.json [--format ts]` | The code for the site. No API call |
| `version list` | Versions, with the live one marked |
| `version create --workspace W --name N [--notes]` | Snapshot with a change summary. Doesn't publish |
| `publish --version V --confirm V` | Only after the user said yes |

## Workflow

### 1. Read the plan
Read `tracking.json` in the site's repo (format: `references/tracking-schema.md`).
- No file, or no `ga4.measurementId`: run the **ga4-setup** skill first. It
  writes both.
- No `consent` part yet: find out how the site handles cookie consent.
  Read `references/consent.md`, look in the site's code (section 8 there),
  and confirm with the user before you write it.

### 2. Find the container
`accounts`, then `containers --account A`. Match the `publicId` with the
`GTM-...` in the site's code. Write `accountId`, `containerId` and `publicId`
into `tracking.json`'s `gtm` part.

### 3. Workspace
`workspace create --config tracking.json`. Use the returned `workspaceId`
from here on. Free containers allow 3 workspaces. If creating fails, list
them and ask the user which old one to reuse or delete in the web interface.

### 4. Sync
1. `--dry-run sync --config tracking.json --workspace W`.
2. Explain the plan in plain words: what will be created, changed and
   removed, and every warning.
3. Run `sync` without `--dry-run`. Sync never touches the user's own items,
   so a warning doesn't block it.
4. Warnings need the user's decision, so ask about them in your answer. For
   example, another Google tag that sends to the same Measurement ID counts
   every page view twice. Never pause or delete the user's own tags without
   asking.

If sync stops because a name is taken by an item it didn't make, show the
user and ask whether to rename or delete that item.

### 5. Code for the site
Run `snippets` (`--format ts` for TypeScript/React sites). Then:
- Tell the user where each push goes, based on `references/datalayer.md`:
  after the action succeeded, not on the click.
- For `gtm-banner`, also show where the consent code goes.
- For `site-gated`, say that the site's consent code stays as it is.
- If the user wants you to add the code in their repo, follow that repo's
  rules (CLAUDE.md, tests, branches).

### 6. Test before publishing
Explain how to check it in GTM **Preview** with the workspace: the
consent test in `references/consent.md` section 7, then each event as in
`references/datalayer.md`. The user can do this now; nothing is live yet.

### 7. Version and publish
1. `workspace status` and show the user the list of changes.
2. `version create --name "…" --notes "…"`. Use a short name that says what
   changed. The workspace is replaced by a new one (`newWorkspaceId`).
3. Ask, as its own question: **"Publish version V (name) to the live site
   now?"** Mention which version is live now, so the user knows the rollback.
4. Only after an explicit yes for that version: `publish --version V --confirm V`.
   A yes to something earlier, such as running sync, is not a yes to
   publish. If the user hesitates or says later, stop there: the version is
   saved and can be published from the GTM web interface.

## Safety

- All changes go into a workspace of this skill, never the Default Workspace
  (the script refuses unless `--allow-default-workspace`, which you only
  pass if the user asked for it).
- Dry-run first, then explain, then apply. Reading needs no confirmation.
- `sync` only changes or removes items with the `gtm-ga4-setup:` note. Single
  `update`/`delete` commands can change anything, so ask before touching an
  item sync didn't make.
- Never publish without the user's explicit yes for that exact version.
- Never put personal data (emails, names, phone numbers, user ids) in the
  dataLayer or tags, even if asked. Explain why: Google's terms forbid it,
  and GDPR.
- Keep Basic Consent Mode unless the user has decided on advanced after
  reading the trade-off in `references/consent.md`.
