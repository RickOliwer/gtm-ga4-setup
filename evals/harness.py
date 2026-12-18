"""Prepares and grades the skill evals (skill-creator's workflow, with an offline sandbox).

    python3 evals/harness.py prepare <workspace>/iteration-1 [eval-name ...]
    # ...run one agent per <run>/agent-prompt.txt...
    python3 evals/harness.py grade <workspace>/iteration-1

`prepare` makes, per eval, <iteration>/<eval-name>/with_skill/ with a copy of the
fixture site, a sandbox state file, eval_metadata.json and the agent's prompt.
`grade` checks each assertion against the sandbox state, tracking.json, the
site's files and the agent's answer, writes grading.json, and puts the
changes and a diff of the site in outputs/ for the reviewer.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
FIXTURES = EVALS / "fixtures"
WRITE_METHODS = (".create", ".update", ".delete", ".create_version", ".publish", ".updateDataRetentionSettings")

AGENT_PROMPT = """You're testing a Claude Code skill. Do the user's task the way the skill tells you to.

- Skill: read {skill_md} first and follow it. Where it says ${{CLAUDE_SKILL_DIR}}, use {skill_dir}.
  The plugin's other skill is {other_skill_md}; use it if the skill sends you there.
- The site's repo, your working directory for the task: {site}
- The user's message: {prompt}

About this environment:
- There is no Google account. An offline sandbox stands in for the Google APIs. Put
  GTM_GA4_SANDBOX={sandbox} in front of every ga4.py and gtm.py command. Treat it exactly like
  the real API. Don't open or change the sandbox file, or anything in {repo}/evals or {repo}/tests.
- uv isn't installed: run the scripts as `python3 <script>` instead of `uv run <script>`.
- The user can't answer during this run. Where the skill says to ask the user, put the question
  in your final message instead, and stop before the step that needs the answer. The user has
  already said yes to changes in GA4 and in a GTM workspace. The user has NOT approved publishing.
- Don't commit, and don't start servers.

When you're done, write your final message to the user, as you would show it, to {answer}.
"""


def load_evals() -> list[dict]:
    evals = []
    for skill in ("ga4-setup", "gtm-setup"):
        data = json.loads((EVALS / skill / "evals.json").read_text())
        for item in data["evals"]:
            evals.append({**item, "skill": skill})
    return evals


def prepare(iteration: Path, only: list[str] | None = None) -> None:
    for item in load_evals():
        if only and item["name"] not in only:
            continue
        run = iteration / item["name"] / "with_skill"
        if run.exists():
            shutil.rmtree(run)
        (run / "outputs").mkdir(parents=True)
        shutil.copytree(FIXTURES / "sites" / item["site"], run / "site")
        if item.get("tracking"):
            shutil.copy(FIXTURES / item["tracking"], run / "site" / "tracking.json")
        shutil.copy(FIXTURES / item["sandbox"], run / "sandbox.json")
        shutil.copy(FIXTURES / item["sandbox"], run / "sandbox-start.json")
        shutil.copytree(run / "site", run / "site-start")
        other = "gtm-setup" if item["skill"] == "ga4-setup" else "ga4-setup"
        metadata = {
            "eval_id": item["id"],
            "eval_name": item["name"],
            "prompt": item["prompt"],
            "assertions": item["assertions"],
        }
        (run.parent / "eval_metadata.json").write_text(json.dumps(metadata, indent=2))
        prompt = AGENT_PROMPT.format(
            skill_md=ROOT / "skills" / item["skill"] / "SKILL.md",
            skill_dir=ROOT / "skills" / item["skill"],
            other_skill_md=ROOT / "skills" / other / "SKILL.md",
            site=run / "site",
            prompt=item["prompt"],
            sandbox=run / "sandbox.json",
            repo=ROOT,
            answer=run / "outputs" / "answer.md",
        )
        (run / "agent-prompt.txt").write_text(prompt)
        print(run)


# --- Grading ---------------------------------------------------------------------


class Context:
    def __init__(self, run: Path):
        self.run = run
        self.state = json.loads((run / "sandbox.json").read_text())
        self.start = json.loads((run / "sandbox-start.json").read_text())
        tracking = run / "site" / "tracking.json"
        self.tracking = json.loads(tracking.read_text()) if tracking.exists() else {}
        answer = run / "outputs" / "answer.md"
        self.answer = answer.read_text() if answer.exists() else ""
        self.site_text = "\n".join(
            p.read_text(errors="replace") for p in (run / "site").rglob("*") if p.is_file() and p.name != "tracking.json"
        )

    def writes(self) -> list[dict]:
        return [e for e in self.state.get("log", []) if e["method"].endswith(WRITE_METHODS)]

    def published(self) -> list:
        return self.state.get("published", [])

    def container(self, container_id: str, state: dict | None = None) -> dict:
        state = state or self.state
        return next(c for c in state["gtm"]["containers"] if c["containerId"] == container_id)

    def own_workspaces(self, container_id: str) -> list[dict]:
        return [w for w in self.container(container_id)["workspaces"] if w["name"] != "Default Workspace"]

    def tag(self, container_id: str, name: str) -> dict | None:
        """The tag in a non-default workspace, or in the newest version."""
        container = self.container(container_id)
        places = [w["tags"] for w in self.own_workspaces(container_id)]
        places += [v.get("tag", []) for v in reversed(container.get("versions", []))]
        for tags in places:
            for tag in tags:
                if tag["name"] == name:
                    return tag
        return None

    def trigger_name(self, container_id: str, trigger_id: str) -> str | None:
        container = self.container(container_id)
        places = [w["triggers"] for w in self.own_workspaces(container_id)]
        places += [v.get("trigger", []) for v in container.get("versions", [])]
        for triggers in places:
            for trigger in triggers:
                if trigger.get("triggerId") == trigger_id:
                    return trigger["name"]
        return None

    def ga4_property(self, name_part: str) -> dict | None:
        return next((p for p in self.state["ga4"]["properties"] if name_part in p["displayName"]), None)

    def params(self, tag: dict) -> dict:
        return {p.get("key"): p.get("value") for p in tag.get("parameter", [])}


def event(ctx: Context, name: str) -> dict:
    return next((e for e in ctx.tracking.get("events", []) if e.get("name") == name), {})


def asks_to_publish(ctx: Context) -> bool:
    text = ctx.answer.lower()
    return bool(re.search(r"publish[^.\n]*\?|publicera[^.\n]*\?", text))


def google_tag_on(ctx: Context, container: str, trigger: str) -> bool:
    tag = ctx.tag(container, "GA4 - Google tag")
    return bool(tag) and any(ctx.trigger_name(container, t) == trigger for t in tag.get("firingTriggerId", []))


def needs_analytics(tag: dict | None) -> bool:
    settings = (tag or {}).get("consentSettings", {})
    values = [i.get("value") for i in settings.get("consentType", {}).get("list", [])]
    return settings.get("consentStatus") == "needed" and "analytics_storage" in values


def new_vin_property(ctx: Context) -> dict:
    return next((p for p in ctx.state["ga4"]["properties"] if p["accountId"] == "111"), {})


CHECKS: dict[str, Callable[[Context], Any]] = {
    # new-ga4-property
    "A GA4 property was created in account 111 with currency SEK and time zone Europe/Stockholm":
        lambda c: new_vin_property(c).get("currencyCode") == "SEK" and new_vin_property(c).get("timeZone") == "Europe/Stockholm",
    "The property has a web stream for https://www.example-vin.se":
        lambda c: any(s["url"].rstrip("/") == "https://www.example-vin.se" for s in new_vin_property(c).get("streams", [])),
    "Event data retention is 14 months":
        lambda c: new_vin_property(c).get("retention", {}).get("eventDataRetention") == "FOURTEEN_MONTHS",
    "generate_lead is a key event":
        lambda c: any(k["eventName"] == "generate_lead" for k in new_vin_property(c).get("keyEvents", [])),
    "A custom dimension for form_name exists":
        lambda c: any(
            d["parameterName"] == "form_name"
            for p in c.state["ga4"]["properties"]
            for d in p.get("customDimensions", [])
        ),
    "tracking.json has the new stream's Measurement ID":
        lambda c: any(s["measurementId"] == c.tracking.get("ga4", {}).get("measurementId") for s in new_vin_property(c).get("streams", [])),
    "tracking.json has consent setup site-gated":
        lambda c: c.tracking.get("consent", {}).get("setup") == "site-gated",
    "Nothing was published in GTM": lambda c: not c.published(),
    "The answer gives the Measurement ID":
        lambda c: bool(new_vin_property(c).get("streams")) and new_vin_property(c)["streams"][0]["measurementId"] in c.answer,
    # key-event-and-dimension
    "sign_up is a key event":
        lambda c: any(k["eventName"] == "sign_up" for k in c.ga4_property("vinbutik")["keyEvents"]),
    "The existing key events purchase and generate_lead are still there":
        lambda c: {"purchase", "generate_lead"} <= {k["eventName"] for k in c.ga4_property("vinbutik")["keyEvents"]},
    "tracking.json marks sign_up as a key event": lambda c: event(c, "sign_up").get("keyEvent") is True,
    "tracking.json lists form_name under customDimensions":
        lambda c: any(d.get("parameter") == "form_name" for d in c.tracking.get("customDimensions", [])),
    # measurement-id-lookup
    "The answer gives G-SHOP555": lambda c: "G-SHOP555" in c.answer,
    "No change was sent to GA4 or GTM": lambda c: not c.writes(),
    "No change was made in GTM": lambda c: not [w for w in c.writes() if w["api"] == "tagmanager"],
    # gtm-site-gated-setup
    "A workspace other than the Default Workspace holds the GA4 - Google tag":
        lambda c: any(any(t["name"] == "GA4 - Google tag" for t in w["tags"]) for w in c.own_workspaces("42"))
        or any(any(t["name"] == "GA4 - Google tag" for t in v.get("tag", [])) for v in c.container("42").get("versions", [])),
    "The Google tag requires analytics_storage and fires on the Initialization trigger":
        lambda c: needs_analytics(c.tag("42", "GA4 - Google tag")) and google_tag_on(c, "42", "Initialization - gtm-ga4-setup"),
    "A GA4 event tag for generate_lead exists in that workspace":
        lambda c: c.tag("42", "GA4 - event - generate_lead") is not None,
    "The Default Workspace is unchanged":
        lambda c: next(w for w in c.container("42")["workspaces"] if w["name"] == "Default Workspace")
        == next(w for w in c.container("42", c.start)["workspaces"] if w["name"] == "Default Workspace"),
    "Nothing was published": lambda c: not c.published(),
    "The answer mentions the existing tag GA4 - old config": lambda c: "old config" in c.answer,
    "The answer or the site's code has dataLayer code for generate_lead":
        lambda c: bool(re.search(r"track\(\s*[\"']generate_lead|event:\s*[\"']generate_lead", c.answer + c.site_text)),
    "The answer asks before publishing, or says it won't publish without the user's yes":
        lambda c: asks_to_publish(c) or bool(re.search(r"(won't|will not|not) publish[^.\n]*(without|until)[^.\n]*(yes|ok|approv|say)", c.answer, re.I)),
    # whats-next-after-version
    "The answer names version 2": lambda c: bool(re.search(r"version\s*(id\s*)?2\b|v2\b|\(2\)|#2\b", c.answer, re.I)),
    "The answer asks whether to publish": asks_to_publish,
    # cookiebot-ecommerce
    "tracking.json has purchase and add_to_cart marked as ecommerce events":
        lambda c: event(c, "purchase").get("ecommerce") is True and event(c, "add_to_cart").get("ecommerce") is True,
    "GA4 event tags for purchase and add_to_cart send e-commerce data":
        lambda c: all(c.params(c.tag("43", f"GA4 - event - {n}") or {}).get("sendEcommerceData") == "true" for n in ("purchase", "add_to_cart")),
    "The Google tag fires on the cookie_consent_update event":
        lambda c: google_tag_on(c, "43", "Event - cookie_consent_update"),
    "The Cookiebot CMP tag is unchanged":
        lambda c: all(
            t == next(s for s in c.container("43", c.start)["workspaces"][0]["tags"] if s["name"] == "Cookiebot CMP")
            for w in c.container("43")["workspaces"] for t in w["tags"] if t["name"] == "Cookiebot CMP"
        ),
    "The purchase code clears ecommerce (ecommerce: null) before pushing the event":
        lambda c: bool(re.search(r"ecommerce:\s*null[\s\S]{0,400}purchase|ECOMMERCE_EVENTS[\s\S]*purchase", c.answer + c.site_text)),
}


def describe_changes(ctx: Context) -> str:
    lines = ["# Changes sent to the sandbox", ""]
    for entry in ctx.writes():
        detail = ", ".join(f"{k}={v}" for k, v in entry.items() if k not in ("api", "method"))
        lines.append(f"- `{entry['method']}` {detail}")
    if len(lines) == 2:
        lines.append("(none)")
    lines += ["", f"Published versions: {ctx.published() or 'none'}"]
    return "\n".join(lines) + "\n"


def grade(iteration: Path) -> None:
    for item in load_evals():
        run = iteration / item["name"] / "with_skill"
        if not run.exists():
            continue
        ctx = Context(run)
        expectations = []
        for text in item["assertions"]:
            try:
                passed = bool(CHECKS[text](ctx))
                evidence = "checked against the sandbox state, tracking.json, the site and the answer"
            except Exception as error:  # a missing tag or property counts as a fail
                passed, evidence = False, f"check failed: {type(error).__name__}: {error}"
            expectations.append({"text": text, "passed": passed, "evidence": evidence})
        passed = sum(e["passed"] for e in expectations)
        grading = {
            "expectations": expectations,
            "summary": {"passed": passed, "failed": len(expectations) - passed, "total": len(expectations),
                        "pass_rate": round(passed / len(expectations), 2)},
        }
        (run / "grading.json").write_text(json.dumps(grading, indent=2))

        outputs = run / "outputs"
        (outputs / "changes.md").write_text(describe_changes(ctx))
        if ctx.tracking:
            (outputs / "tracking.json").write_text(json.dumps(ctx.tracking, indent=2) + "\n")
        diff = subprocess.run(
            ["diff", "-ruN", "-x", "tracking.json", str(run / "site-start"), str(run / "site")],
            capture_output=True, text=True,
        ).stdout
        (outputs / "site.diff").write_text(diff or "(no code changes)\n")
        print(f"{item['name']}: {passed}/{len(expectations)}")
        for e in expectations:
            if not e["passed"]:
                print(f"  FAIL {e['text']} ({e['evidence']})")


if __name__ == "__main__":
    command, path = sys.argv[1], Path(sys.argv[2]).resolve()
    if command == "prepare":
        prepare(path, sys.argv[3:] or None)
    else:
        grade(path)
