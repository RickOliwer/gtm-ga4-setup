# Skill evals

Tests of how well Claude does real tasks with the two skills, following
skill-creator's process, plus a check of which skill Claude picks for a
question. The unit tests for the scripts are in `tests/`.

## Offline sandbox

There's no Google account in an eval, so `sandbox.py` stands in for the Tag
Manager and Analytics Admin APIs. The scripts use it when `GTM_GA4_SANDBOX`
names a state file:

```sh
cp evals/fixtures/sandbox-base.json /tmp/state.json
GTM_GA4_SANDBOX=/tmp/state.json python3 skills/gtm-setup/scripts/gtm.py accounts
```

Every change is written back to the state file and logged in its `log`, so
a run can be checked afterwards (was anything published?). The scripts only
load the sandbox from this folder.

## Task evals

`ga4-setup/evals.json` and `gtm-setup/evals.json` hold realistic prompts and
the assertions to check. The fixture sites in `fixtures/sites/` are small
made-up sites: `example-vin` (Next.js, loads GTM only after consent) and
`vinbutik` (plain HTML shop, Cookiebot in GTM).

```sh
python3 evals/harness.py prepare gtm-ga4-setup-workspace/iteration-1   # optionally: eval names
# Run one Claude Code agent per <run>/agent-prompt.txt ("read this file and do what it says").
python3 evals/harness.py grade gtm-ga4-setup-workspace/iteration-1
```

`grade` checks each assertion against the sandbox state, `tracking.json`, the
site's files and the agent's answer, and writes `grading.json`, plus
`changes.md`, `tracking.json` and `site.diff` in each run's `outputs/` for
review. skill-creator's `eval-viewer/generate_review.py --static` makes a
review page from the iteration folder. The workspace folder is git-ignored.

## Trigger check

`triggers/*.json` hold 20 questions per skill: 10 that should pick it and 10
near-misses that shouldn't (many of them belong to the other skill).

```sh
python3 evals/triggers/check.py /tmp/trigger-project --model claude-opus-5-5
```

It installs both skills in a scratch project and runs `claude -p` once per
question, recording which skill Claude reaches for first. Use a scratch
folder: never a folder inside your home folder's `.claude`. The last run's
results are in `triggers/last-run.json`.
