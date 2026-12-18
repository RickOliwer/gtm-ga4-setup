# gtm-ga4-setup

Claude Code skills that set up **Google Analytics 4** and **Google Tag Manager**
for you through Google's APIs, with no MCP server. Claude creates the GA4
property and tracking, sets up GTM tags with **Consent Mode v2** (GDPR), and
tells you exactly which `dataLayer.push` calls to add to your site's code.

The plugin has two skills:

| Skill | What it does |
| --- | --- |
| `ga4-setup` | GA4 through the Analytics Admin API: accounts, properties, web streams and Measurement IDs, data retention (14 months), key events, custom dimensions. |
| `gtm-setup` | GTM through the Tag Manager API v2: workspaces, tags, triggers, variables, the Google tag with Consent Mode, GA4 event tags, versions and publishing (only after you say yes). |

Each site keeps its IDs and tracking plan in a `tracking.json` in its own repo.
That file holds no secrets, so it's safe to commit.

> **Status:** both skills work against the API as designed but haven't been
> run against a real account yet. See [PLAN.md](PLAN.md).

## Using it

In Claude Code, in your site's repo, ask in your own words, for example:

- "Set up GA4 and GTM tracking for this site."
- "What should I track on this site, and what code do I add?"
- "Add a purchase event to our tracking."
- "Publish the GTM changes."

Claude writes a `tracking.json` with you, sets up GA4 (`ga4-setup`), builds
the tags in a GTM workspace (`gtm-setup`), gives you the `dataLayer.push`
code, and asks before anything goes live.

## Setup

You do this once. After that, every site uses the same service account.

### 1. Install uv

The scripts run with [uv](https://docs.astral.sh/uv/), which installs their
Python dependencies on the first run.

```sh
brew install uv
```

### 2. Create a Google Cloud project

1. Open <https://console.cloud.google.com/projectcreate>.
2. Name it, for example `gtm-ga4-setup`, and create it.

### 3. Enable the two APIs

In the new project, open **APIs & Services → Library** and enable:

- **Tag Manager API**
- **Google Analytics Admin API**

Or with the gcloud CLI:

```sh
gcloud services enable tagmanager.googleapis.com analyticsadmin.googleapis.com --project <project-id>
```

### 4. Create a service account and a key

1. Open **IAM & Admin → Service Accounts → Create service account**.
2. Name it, for example `gtm-ga4-setup`. It needs **no** Google Cloud roles: its
   access comes from GTM and GA4 (steps 5 and 6).
3. Copy its email address, which looks like
   `gtm-ga4-setup@<project-id>.iam.gserviceaccount.com`.
4. Open the service account → **Keys → Add key → Create new key → JSON**. A
   key file downloads.
5. Move the key out of your downloads and out of any Git repo, and make it
   readable only by you:

   ```sh
   mkdir -p ~/.config/gtm-ga4-setup
   mv ~/Downloads/<key-file>.json ~/.config/gtm-ga4-setup/service-account.json
   chmod 600 ~/.config/gtm-ga4-setup/service-account.json
   ```

The key gives access to every GTM container and GA4 property you add the
service account to. Treat it like a password: never commit it or paste it into
a chat. If your Google Workspace organization blocks key creation
(`iam.disableServiceAccountKeyCreation`), an admin has to allow it for this
project.

### 5. Add the service account to Google Tag Manager

In <https://tagmanager.google.com>, for each GTM account:

1. **Admin → User Management** (account level) → **+ → Add users**.
2. Enter the service account's email.
3. Account permission: **User**.
4. Container permissions, for each container Claude should manage:
   - **Publish** if Claude may publish versions (always after your yes), or
   - **Edit** if you'd rather publish yourself in the GTM web interface.
     Claude can still prepare a version for you.

The API can't create GTM accounts. Create a new site's account and container in
the web interface once, and Claude takes it from there.

### 6. Add the service account to Google Analytics

In <https://analytics.google.com>:

1. **Admin → Account access management** → **+ → Add users**.
2. Enter the service account's email and give it the **Editor** role.
3. Turn off "Notify new users by email", since the account has no inbox.

Account-level access lets Claude create new properties. If you only want
Claude to manage existing properties, add it under **Property access
management** instead. As with GTM, the API can't create GA4 accounts.

### 7. Point the scripts to the key

Set `GOOGLE_APPLICATION_CREDENTIALS` in the shell that starts Claude Code.

fish:

```fish
set -Ux GOOGLE_APPLICATION_CREDENTIALS ~/.config/gtm-ga4-setup/service-account.json
```

zsh or bash (add to `~/.zshrc` or `~/.bashrc`):

```sh
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/gtm-ga4-setup/service-account.json"
```

The scripts only read the key through this variable. They never print the key
or its path.

### 8. Install the plugin in Claude Code

From GitHub:

```
/plugin marketplace add RickOliwer/gtm-ga4-setup
/plugin install gtm-ga4-setup@capace-tools
```

Or from a local clone:

```
/plugin marketplace add ~/path/to/gtm-ga4-setup
/plugin install gtm-ga4-setup@capace-tools
```

### 9. Check that it works

From the repo folder:

```sh
uv run skills/ga4-setup/scripts/ga4.py accounts
uv run skills/gtm-setup/scripts/gtm.py accounts
```

Each prints a short JSON list of the accounts the service account can see. An
empty list (`[]`) means it hasn't been added as a user yet (steps 5 and 6).

## Safety

- Changes in GTM are only made in a workspace, never straight in the live
  container.
- Before a GTM version is created, Claude shows a summary of the changes.
- Claude never publishes without asking you first, and the script refuses to
  publish unless the version id is confirmed.
- Every change can be previewed with `--dry-run`, which sends nothing to Google.
- `.gitignore` ignores every JSON file except the plugin's own, as well as
  `.env` files, so a key dropped in the repo isn't committed by mistake.

## Development

```sh
uv run pytest
```

The tests use a fake Google client and never call Google. They also run
without uv: `python3 -m unittest discover -s tests`.

How well Claude does real tasks with the skills, offline: see
[evals/README.md](evals/README.md).
