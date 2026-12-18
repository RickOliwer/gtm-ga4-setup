# Plan: `gtm-ga4-setup` Claude Code skill + plugin marketplace repo

## Context
The owner pastes the GTM snippet into sites but doesn't know GTM/GA4 well. They want a reusable
skill (many Swedish sites, different consent setups) that configures GA4 + GTM through
Google's APIs (no MCP server), keeps Consent Mode v2 / GDPR right, and tells them which
`dataLayer.push` calls to add. First real target: dinvinguide.

Interview results:
- Event families: leads/forms, e-commerce, accounts, engagement clicks (catalog, per site pick).
- Consent Mode **Basic** by default (no Google tags before consent). GA4 only, no Ads tags,
  but ad_* signals are always set (denied).
- Three consent setups:
  1. `site-gated`: the site loads GTM only after consent and pushes consent default/update
     itself. This is dinvinguide (`src/lib/consent/google-consent.ts`,
     `src/components/shared/analytics/consent-gated-google-tag-manager.tsx`).
     GTM then needs no consent tag; GA4 tags still require `analytics_storage` as a backstop.
  2. `cookiebot`: Cookiebot CMP template tag in GTM on Consent Initialization.
  3. `gtm-banner`: a consent-default tag in GTM (all denied, on Consent Initialization) plus
     a `consent_update` dataLayer event the site's own banner pushes; the skill gives the snippet.
- Per-site state lives in `tracking.json` in each site repo (IDs + tracking plan, no secrets).
- Repo: `~/Desktop/code/gtm-ga4-setup`, with skill-creator eval runs.
- Work split into small PRs (per saved preference): PLAN.md in the repo, one PR at a time,
  no commits by me.

skill-creator isn't installed in this session. I follow its SKILL.md process and run its
scripts from `~/.claude/plugins/marketplaces/claude-plugins-official/plugins/skill-creator/skills/skill-creator/`
(or the owner runs `/plugin install skill-creator@claude-plugins-official`).

## Language: Python + uv (the owner asked Rust vs Python; decided Python)
Official Google clients for both APIs (Rust only has community-generated crates, a supply
chain risk next to credentials), no compile/binary step, scripts reviewable in PRs. Speed is
network-bound; token cost is controlled by filtered output, not language. Dependencies pinned
in `uv.lock`; scripts carry PEP 723 metadata.

## Two skills, one plugin (decided after the owner's review)
- `ga4-setup`: GA4 Admin API only. Accounts/properties/streams, create property + stream →
  Measurement ID, retention 14 months, key events, custom dimensions. Writes `ga4` IDs into
  `tracking.json` and marks key events / dimensions from its `events` list.
- `gtm-setup`: Tag Manager API only. Workspaces, tags/triggers/variables, consent setups,
  `sync`, `snippets`, version + guarded publish. Reads the Measurement ID from `tracking.json`.
  If it's missing, SKILL.md tells Claude to run the `ga4-setup` skill first.
- Contract between them: `tracking.json` (schema documented once in each skill's references,
  same file contents). Each script is self-contained (PEP 723 deps, ~30 lines of auth code
  duplicated rather than a shared module, so each skill folder works alone).

## File structure (repo root = marketplace and plugin)
```
gtm-ga4-setup/
├── .claude-plugin/
│   ├── marketplace.json        # marketplace "capace-tools", one plugin, source "./"
│   └── plugin.json             # plugin "gtm-ga4-setup" (contains both skills)
├── skills/
│   ├── ga4-setup/
│   │   ├── SKILL.md            # GA4 concepts in brief (property, stream, key event, dimension, retention), workflow
│   │   ├── scripts/ga4.py
│   │   └── references/{tracking-schema.md, ga4-events.md}
│   └── gtm-setup/
│       ├── SKILL.md            # GTM concepts in brief, workflow, safety rules
│       ├── scripts/gtm.py
│       └── references/
│           ├── concepts.md         # tags/triggers/variables/dataLayer/workspaces/versions, longer
│           ├── consent.md          # Consent Mode v2, Basic vs Advanced, the 3 setups, Sweden/IMY notes
│           ├── events.md           # event catalog: recommended events + params + snippets
│           └── tracking-schema.md  # same schema as in ga4-setup
├── tests/{test_ga4.py, test_gtm.py}  # pytest, fake API client: filtering, dry-run, publish guard, sync diff
├── evals/evals.json            # skill-creator test prompts
├── README.md                   # GCP setup, APIs, service account, GTM/GA4 user access, install
├── PLAN.md                     # this plan + PR breakdown
├── pyproject.toml              # dev deps (pytest) + same runtime deps as the script
└── .gitignore                  # *.json keys (except tracked config), .env*, credentials, __pycache__, workspace dirs
```

## Script design (`ga4.py` = the `ga4 …` commands below, `gtm.py` = the rest; `sync` is split:
`ga4.py sync` does key events + dimensions, `gtm.py sync` does the container)
- Auth: `google.auth.default()` reading `GOOGLE_APPLICATION_CREDENTIALS`. Never print the
  path contents or key; errors only say "credentials missing/invalid".
  Scopes: `tagmanager.edit.containers`, `tagmanager.edit.containerversions`,
  `tagmanager.publish`, `tagmanager.readonly`, `analytics.edit`.
- Output: compact JSON with whitelisted fields per resource (id, name, type, key params),
  no `fingerprint`/`tagManagerUrl` noise. `--full` for raw output when debugging.
- Global `--dry-run`: every write prints the request it would send and exits 0.
- Subcommands:
  - `ga4 accounts|properties|streams` (list)
  - `ga4 create-property --account --name --timezone Europe/Stockholm --currency SEK`
  - `ga4 create-stream --property --url` → prints Measurement ID
  - `ga4 set-retention --property` (14 months), `ga4 key-event add|list`, `ga4 dimension add|list`
  - `gtm accounts|containers|workspaces`, `gtm workspace create|status`
  - `gtm tag|trigger|variable list|get|create|update|delete` (create/update from flags or `--json`)
  - `gtm version create --name --notes`: always prints a workspace change summary first
  - `gtm publish --version ID --confirm ID`: refuses unless `--confirm` repeats the version id.
    SKILL.md says to ask the owner in chat first and only pass `--confirm` after an explicit yes.
  - `sync --config tracking.json [--dry-run]`: declarative and idempotent (matched by name,
    owned by a `gtm-ga4-setup:` notes prefix). Creates/updates the Google tag (tagId = Measurement ID,
    consent setting per setup), data layer variables, Custom Event triggers, GA4 event tags
    (`gaawe`), and the consent tag for `cookiebot`/`gtm-banner`; GA4 key events + custom dimensions.
    Shows a diff, doesn't create a version.
  - `snippets --config tracking.json [--format js|ts]`: `dataLayer.push` code per event,
    including `ecommerce: null` reset before e-commerce events.
- Never writes outside a workspace; never touches the Default Workspace unless asked (creates
  `claude-<date>` workspace by default).
- API facts to verify during build: built-in trigger ids (All Pages / Consent Initialization),
  `consentSettings` shape, Cookiebot template import (`templates.import_from_gallery`) or manual
  fallback, v1beta vs v1alpha for retention/key events.

## Changes made while building PR 4
- `gtm-banner`: the consent defaults are set in the site's code before the GTM
  snippet (Google's documented setup for a custom banner) instead of a consent
  tag inside GTM, which could race with other tags. In basic mode the Google
  tag fires on the consent event (`consent_update`, or Cookiebot's
  `cookie_consent_update`) instead of on page load, as Google and Cookiebot
  recommend.
- Cookiebot's template is added by hand in GTM (documented in consent.md);
  `templates.import_from_gallery` needs a pinned gallery SHA. Sync warns
  when the tag is missing.
- Sync creates its own Initialization trigger instead of relying on GTM's
  built-in trigger ids, which aren't documented.
- `references/events.md` became `references/datalayer.md` (where pushes go
  in code); choosing events stays in ga4-setup's `ga4-events.md`.
- To verify on the first real run: the Google tag's API type `googtag` with
  parameter `tagId` (not found in official docs; GA4 event tag keys were
  confirmed from container exports).

## PR 5 (lean evals, decided with the owner)
- Offline sandbox (`evals/sandbox.py`) instead of Google, loaded by the scripts
  only when `GTM_GA4_SANDBOX` is set.
- 6 task evals run with the skill only (no baselines), graded by
  `evals/harness.py`, reviewed in skill-creator's static viewer.
- One trigger check (`evals/triggers/check.py`, both skills side by side,
  1 run per question) instead of skill-creator's tuning loop. skill-creator's
  own scripts need Python 3.10+, which isn't installed.

## Workflow across the two skills (what Claude does)
1. Either skill: read `tracking.json` in the site repo; if missing, interview (site URL,
   consent setup, event families) and write it.
2. `ga4-setup`: discover/create GA4 property + stream, set retention 14 months → save IDs;
   `ga4.py sync` for key events + custom dimensions.
3. `gtm-setup`: pick GTM container, create a workspace.
4. `sync --dry-run` → explain the changes in plain words → `sync`.
5. `snippets` → tell the owner where in the code each push goes (and for `site-gated`, that the
   existing consent code stays as it is).
6. `version create` → show summary → ask "publish?" → only then `publish --confirm`.
7. Explain how to test with GTM Preview / GA4 DebugView.

## PR breakdown (one at a time, the owner reviews and commits)
Status: PR 1-4 merged, PR 5 in review.

1. Scaffold: marketplace/plugin manifests, README, .gitignore, pyproject, PLAN.md, auth +
   read-only list commands in both scripts + output filtering, tests.
2. `ga4-setup` complete: writes (property, stream, retention, key events, dimensions,
   `ga4.py sync`), its SKILL.md + references.
3. `gtm-setup` primitives: workspace, tag/trigger/variable CRUD, version create with summary,
   guarded publish.
4. `gtm-setup` `sync` + the 3 consent setups + `snippets`, its SKILL.md + references.
5. skill-creator evals for both skills (with/without skill, dry-run/fake client), description
   tuning so GA4-only and GTM-only requests trigger the right one.
6. Try it on dinvinguide: write its `tracking.json` and `snippets` output. No commits there, and
   no publish without the owner's yes.

## Verification
- `uv run pytest`: fake client tests cover field filtering, `--dry-run` sends nothing,
  publish refuses without a matching `--confirm`, sync is idempotent (second run = no changes).
- `uv run skills/gtm-setup/scripts/gtm.py --help`, and each list command against the owner's real
  account once the service account is set up (read-only).
- skill-creator `quick_validate.py` on each skill folder; eval runs reviewed in its viewer.
- `claude plugin marketplace add ./` + install locally, check that the skill triggers.
- No dev servers or ports needed.
