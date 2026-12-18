#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "google-api-python-client>=2.100",
#   "google-auth>=2.20",
# ]
# ///
"""Google Tag Manager (API v2) from the command line, with compact output.

Credentials come from the service account key file named by the
GOOGLE_APPLICATION_CREDENTIALS environment variable. Nothing about the key is
ever printed.

Changes are made in a workspace, never in the live container. Every command
that changes something takes --dry-run, which reads but sends no changes.
Publishing needs --confirm with the version id, given only after the user said yes.

Examples:
  uv run gtm.py accounts
  uv run gtm.py containers --account 6001234567
  uv run gtm.py workspace create --config tracking.json
  uv run gtm.py tag list --config tracking.json --workspace 12
  uv run gtm.py --dry-run sync --config tracking.json --workspace 12
  uv run gtm.py snippets --config tracking.json --format ts
  uv run gtm.py version create --config tracking.json --workspace 12 --name "GA4 events"
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from typing import Any, Callable, Iterable

SCOPES = [
    "https://www.googleapis.com/auth/tagmanager.edit.containers",
    "https://www.googleapis.com/auth/tagmanager.edit.containerversions",
    "https://www.googleapis.com/auth/tagmanager.publish",
    "https://www.googleapis.com/auth/tagmanager.readonly",
]

# Only these fields are printed, so that Claude reads as few tokens as possible.
# `--full` prints the API's response as it is.
FIELDS = {
    "account": ["accountId", "name"],
    "container": ["containerId", "name", "publicId", "usageContext"],
    "workspace": ["workspaceId", "name", "description"],
}

CREDENTIALS_HELP = (
    "Set GOOGLE_APPLICATION_CREDENTIALS to the path of your service account "
    "key file (see README.md)."
)


class CliError(Exception):
    """An error the user can fix. Printed as a short JSON message."""


# --- Google API plumbing (the same in ga4.py) ---------------------------------


def load_credentials():
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not path:
        raise CliError("GOOGLE_APPLICATION_CREDENTIALS is not set. " + CREDENTIALS_HELP)
    if not os.path.isfile(path):
        # The path is not secret, but there's no need to echo it either.
        raise CliError("GOOGLE_APPLICATION_CREDENTIALS does not point to a file. " + CREDENTIALS_HELP)

    try:
        import google.auth
        from google.auth.exceptions import DefaultCredentialsError
    except ImportError:
        raise CliError(
            "Google's Python libraries are missing. Run the script with `uv run`, "
            "which installs them (see README.md)."
        ) from None

    try:
        credentials, _project = google.auth.default(scopes=SCOPES)
    except DefaultCredentialsError:
        # The exception text can quote parts of the file, so it is not printed.
        raise CliError("The credentials file could not be loaded. " + CREDENTIALS_HELP) from None
    return credentials


SANDBOX_ENV = "GTM_GA4_SANDBOX"


def load_sandbox(state_path: str):
    """Offline mode for the skill evals: a JSON file stands in for Google.
    The sandbox code is only loaded from the repo's evals/ folder."""
    import importlib.util
    from pathlib import Path

    module_path = Path(__file__).resolve().parents[3] / "evals" / "sandbox.py"
    if not module_path.is_file():
        raise CliError(f"{SANDBOX_ENV} is set, but evals/sandbox.py isn't in this repo.")
    if not os.path.isfile(state_path):
        raise CliError(f"{SANDBOX_ENV} must name an existing sandbox state file.")
    spec = importlib.util.spec_from_file_location("gtm_ga4_sandbox", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SandboxService(state_path, "tagmanager")


def build_service():
    if os.environ.get(SANDBOX_ENV):
        return load_sandbox(os.environ[SANDBOX_ENV])
    credentials = load_credentials()
    from googleapiclient.discovery import build

    return build("tagmanager", "v2", credentials=credentials, cache_discovery=False)


def list_all(method: Callable[..., Any], key: str, **kwargs: Any) -> list[dict]:
    """Calls a list method page by page and returns every item."""
    items: list[dict] = []
    page_token = None
    while True:
        if page_token:
            kwargs["pageToken"] = page_token
        response = method(**kwargs).execute() or {}
        items.extend(response.get(key, []))
        page_token = response.get("nextPageToken")
        if not page_token:
            return items


def pick(item: dict, fields: Iterable[str]) -> dict:
    return {field: item[field] for field in fields if item.get(field) not in (None, "", [], {})}


def http_error_message(error: Exception) -> dict:
    status = getattr(getattr(error, "resp", None), "status", None)
    message = str(error)
    content = getattr(error, "content", None)
    if content:
        try:
            message = json.loads(content)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
    result: dict[str, Any] = {"status": status, "message": message}
    if status in (401, 403):
        result["hint"] = (
            "Check that the service account's email is added as a user in Tag Manager "
            "with access to this container, and that the Tag Manager API is enabled."
        )
    return result


def emit(data: Any) -> None:
    if isinstance(data, str):  # code snippets are printed as they are
        print(data, end="")
    else:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def is_http_error(error: Exception) -> bool:
    # googleapiclient.errors.HttpError, checked by shape so tests need no Google libraries.
    return hasattr(error, "resp") and hasattr(error, "content")


def send(args, method: str, call: Callable[..., Any], **kwargs: Any) -> Any:
    """Every change to GTM goes through here, so --dry-run can't be bypassed."""
    if args.dry_run:
        return {"dryRun": True, "wouldCall": method, **kwargs}
    return call(**kwargs).execute()


# --- IDs and paths -------------------------------------------------------------

DEFAULT_WORKSPACE = "Default Workspace"


def bare_id(value: Any) -> str:
    """Accepts `123` or a resource path like `accounts/1/containers/123`."""
    return str(value).rstrip("/").split("/")[-1]


def config_gtm(args) -> dict:
    if not getattr(args, "config", None):
        return {}
    try:
        with open(args.config, encoding="utf-8") as file:
            return (json.load(file) or {}).get("gtm") or {}
    except FileNotFoundError:
        raise CliError(f"{args.config} not found.") from None
    except ValueError as error:
        raise CliError(f"{args.config} is not valid JSON: {error}") from None


def container_path(args) -> str:
    gtm = config_gtm(args)
    account = getattr(args, "account", None) or gtm.get("accountId")
    container = getattr(args, "container", None) or gtm.get("containerId")
    if not account or not container:
        raise CliError("Give --account and --container, or --config with a tracking.json that has them.")
    if str(container).upper().startswith("GTM-"):
        raise CliError(
            f"{container} is the public container id. Use the numeric containerId from `gtm.py containers`."
        )
    return f"accounts/{bare_id(account)}/containers/{bare_id(container)}"


def workspace_path(args) -> str:
    return f"{container_path(args)}/workspaces/{bare_id(args.workspace)}"


def workspaces_api(service):
    return service.accounts().containers().workspaces()


def guard_workspace(service, args, path: str) -> dict:
    """Changes go to a workspace of their own, never the Default Workspace unless asked."""
    workspace = workspaces_api(service).get(path=path).execute()
    if workspace.get("name") == DEFAULT_WORKSPACE and not args.allow_default_workspace:
        raise CliError(
            "That's the Default Workspace. Create a workspace for these changes with "
            "`gtm.py workspace create`, or pass --allow-default-workspace if the user asked for it."
        )
    return workspace


# --- Output shapes -------------------------------------------------------------


def flatten_parameter(parameter: dict) -> Any:
    kind = parameter.get("type")
    if kind == "list":
        return [flatten_parameter(p) for p in parameter.get("list", [])]
    if kind == "map":
        return {p.get("key"): flatten_parameter(p) for p in parameter.get("map", [])}
    return parameter.get("value")


def flatten_parameters(parameters: list[dict]) -> dict:
    return {p.get("key"): flatten_parameter(p) for p in parameters or []}


def condition_text(condition: dict) -> str:
    params = flatten_parameters(condition.get("parameter", []))
    text = f"{params.get('arg0')} {condition.get('type')} {params.get('arg1')}"
    return f"not {text}" if params.get("negate") == "true" else text


def consent_summary(tag: dict) -> Any:
    settings = tag.get("consentSettings") or {}
    status = settings.get("consentStatus")
    if status == "needed":
        return flatten_parameter(settings.get("consentType", {})) or "needed"
    return status if status == "notNeeded" else None


def short_tag(item: dict, detail: bool = False) -> dict:
    result = {
        "id": item.get("tagId"),
        "name": item.get("name"),
        "type": item.get("type"),
        "firing": item.get("firingTriggerId"),
        "blocking": item.get("blockingTriggerId"),
        "paused": item.get("paused"),
        "consent": consent_summary(item),
    }
    if detail:
        result["params"] = flatten_parameters(item.get("parameter", []))
        result["notes"] = item.get("notes")
    return pick(result, result)


def short_trigger(item: dict, detail: bool = False) -> dict:
    conditions = (
        item.get("customEventFilter", []) + item.get("filter", []) + item.get("autoEventFilter", [])
    )
    result = {
        "id": item.get("triggerId"),
        "name": item.get("name"),
        "type": item.get("type"),
        "conditions": [condition_text(c) for c in conditions],
    }
    if detail:
        result["notes"] = item.get("notes")
    return pick(result, result)


def short_variable(item: dict, detail: bool = False) -> dict:
    result = {"id": item.get("variableId"), "name": item.get("name"), "type": item.get("type")}
    if detail:
        result["params"] = flatten_parameters(item.get("parameter", []))
        result["notes"] = item.get("notes")
    return pick(result, result)


ENTITIES = {
    "tag": {"api": "tags", "key": "tag", "id": "tagId", "shape": short_tag},
    "trigger": {"api": "triggers", "key": "trigger", "id": "triggerId", "shape": short_trigger},
    "variable": {"api": "variables", "key": "variable", "id": "variableId", "shape": short_variable},
}
CHANGE_KINDS = [
    "tag", "trigger", "variable", "builtInVariable", "folder", "customTemplate",
    "gtagConfig", "client", "zone", "transformation",
]


def summarize_status(status: dict) -> dict:
    changes = []
    for change in status.get("workspaceChange", []):
        kind = next((k for k in CHANGE_KINDS if k in change), "unknown")
        entity = change.get(kind, {})
        changes.append(
            {"kind": kind, "name": entity.get("name") or entity.get("type"), "change": change.get("changeStatus")}
        )
    result: dict[str, Any] = {"changes": changes} if changes else {}
    if status.get("mergeConflict"):
        result["conflicts"] = len(status["mergeConflict"])
    return result


def short_version(item: dict) -> dict:
    return pick(
        {
            "id": item.get("containerVersionId"),
            "name": item.get("name"),
            "tags": item.get("numTags") if "numTags" in item else len(item.get("tag", [])) or None,
            "triggers": item.get("numTriggers") if "numTriggers" in item else len(item.get("trigger", [])) or None,
            "variables": item.get("numVariables") if "numVariables" in item else len(item.get("variable", [])) or None,
            "deleted": item.get("deleted"),
        },
        ["id", "name", "tags", "triggers", "variables", "deleted"],
    )


# --- Accounts, containers, workspaces ---------------------------------------------


def cmd_accounts(service, args) -> Any:
    items = list_all(service.accounts().list, "account")
    return items if args.full else [pick(i, FIELDS["account"]) for i in items]


def cmd_containers(service, args) -> Any:
    parent = f"accounts/{bare_id(args.account)}"
    items = list_all(service.accounts().containers().list, "container", parent=parent)
    return items if args.full else [pick(i, FIELDS["container"]) for i in items]


def cmd_workspace_list(service, args) -> Any:
    items = list_all(workspaces_api(service).list, "workspace", parent=container_path(args))
    return items if args.full else [pick(i, FIELDS["workspace"]) for i in items]


def cmd_workspace_create(service, args) -> Any:
    name = args.name or f"claude-{datetime.date.today().isoformat()}"
    parent = container_path(args)
    for item in list_all(workspaces_api(service).list, "workspace", parent=parent):
        if item.get("name") == name:
            return {"existing": True, **(item if args.full else pick(item, FIELDS["workspace"]))}
    body = pick({"name": name, "description": args.description}, ["name", "description"])
    created = send(args, "workspaces.create", workspaces_api(service).create, parent=parent, body=body)
    return created if args.full or args.dry_run else pick(created, FIELDS["workspace"])


def cmd_workspace_status(service, args) -> Any:
    status = workspaces_api(service).getStatus(path=workspace_path(args)).execute()
    return status if args.full else summarize_status(status)


# --- Tags, triggers, variables ---------------------------------------------------


def entity_api(service, kind: str):
    return getattr(workspaces_api(service), ENTITIES[kind]["api"])()


def list_entities(service, kind: str, workspace: str) -> list[dict]:
    return list_all(entity_api(service, kind).list, ENTITIES[kind]["key"], parent=workspace)


def find_entity(service, args, kind: str, workspace: str) -> dict:
    if args.id:
        return entity_api(service, kind).get(path=f"{workspace}/{ENTITIES[kind]['api']}/{bare_id(args.id)}").execute()
    matches = [i for i in list_entities(service, kind, workspace) if i.get("name") == args.name]
    if not matches:
        raise CliError(f"No {kind} named `{args.name}` in this workspace.")
    return matches[0]


def shape(args, kind: str, item: dict, detail: bool = True) -> Any:
    if args.full or item.get("dryRun"):
        return item
    return ENTITIES[kind]["shape"](item, detail)


def parse_json_arg(value: str) -> dict:
    """--json takes inline JSON, @path/to/file.json, or - for stdin."""
    try:
        if value == "-":
            data = json.load(sys.stdin)
        elif value.startswith("@"):
            with open(value[1:], encoding="utf-8") as file:
                data = json.load(file)
        else:
            data = json.loads(value)
    except FileNotFoundError:
        raise CliError(f"{value[1:]} not found.") from None
    except ValueError as error:
        raise CliError(f"--json is not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise CliError("--json must be a JSON object.")
    return data


def cmd_entity_list(service, args) -> Any:
    items = list_entities(service, args.kind, workspace_path(args))
    return items if args.full else [ENTITIES[args.kind]["shape"](i, False) for i in items]


def cmd_entity_get(service, args) -> Any:
    return shape(args, args.kind, find_entity(service, args, args.kind, workspace_path(args)))


def cmd_entity_create(service, args) -> Any:
    body = parse_json_arg(args.json)
    if not body.get("name") or not body.get("type"):
        raise CliError("--json needs at least `name` and `type`.")
    workspace = workspace_path(args)
    guard_workspace(service, args, workspace)
    for item in list_entities(service, args.kind, workspace):
        if item.get("name") == body["name"]:
            raise CliError(f"A {args.kind} named `{body['name']}` exists already (id {item.get(ENTITIES[args.kind]['id'])}). Use update.")
    created = send(args, f"{ENTITIES[args.kind]['api']}.create", entity_api(service, args.kind).create, parent=workspace, body=body)
    return shape(args, args.kind, created)


def cmd_entity_update(service, args) -> Any:
    changes = parse_json_arg(args.json)
    workspace = workspace_path(args)
    guard_workspace(service, args, workspace)
    current = find_entity(service, args, args.kind, workspace)
    # GTM replaces the whole entity, so the changes are applied to what's there.
    # The fingerprint makes GTM refuse the update if someone else changed it meanwhile.
    body = {**current, **changes}
    if args.dry_run:
        return {"dryRun": True, "wouldUpdate": shape(args, args.kind, current), "changes": changes}
    updated = entity_api(service, args.kind).update(
        path=current["path"], fingerprint=current.get("fingerprint"), body=body
    ).execute()
    return shape(args, args.kind, updated)


def cmd_entity_delete(service, args) -> Any:
    workspace = workspace_path(args)
    guard_workspace(service, args, workspace)
    current = find_entity(service, args, args.kind, workspace)
    summary = ENTITIES[args.kind]["shape"](current, False)
    if args.dry_run:
        return {"dryRun": True, "wouldDelete": summary}
    entity_api(service, args.kind).delete(path=current["path"]).execute()
    return {"deleted": summary}


# --- Versions and publishing -----------------------------------------------------


def versions_api(service):
    return service.accounts().containers().versions()


def live_version(service, container: str) -> dict | None:
    try:
        return versions_api(service).live(parent=container).execute()
    except Exception as error:
        # A container that was never published has no live version.
        if is_http_error(error) and getattr(error.resp, "status", None) == 404:
            return None
        raise


def cmd_version_list(service, args) -> Any:
    container = container_path(args)
    items = list_all(
        service.accounts().containers().version_headers().list, "containerVersionHeader", parent=container
    )
    if args.full:
        return items
    live = live_version(service, container)
    live_id = live.get("containerVersionId") if live else None
    result = []
    for item in items:
        if item.get("deleted"):
            continue
        version = short_version(item)
        if version.get("id") == live_id:
            version["live"] = True
        result.append(version)
    return result


def cmd_version_create(service, args) -> Any:
    workspace = workspace_path(args)
    guard_workspace(service, args, workspace)
    summary = summarize_status(workspaces_api(service).getStatus(path=workspace).execute())
    if summary.get("conflicts"):
        raise CliError(
            "The workspace has merge conflicts with the latest version. Resolve them in the GTM web "
            "interface (Workspace → Update) first."
        )
    if not summary.get("changes"):
        raise CliError("The workspace has no changes, so there's nothing to put in a version.")
    if args.dry_run:
        return {"dryRun": True, "wouldCreateVersion": args.name, **summary}

    body = pick({"name": args.name, "notes": args.notes}, ["name", "notes"])
    response = workspaces_api(service).create_version(path=workspace, body=body).execute()
    if response.get("compilerError"):
        raise CliError("GTM couldn't compile the workspace. Check the tags in Preview mode.")
    result: dict[str, Any] = {"version": short_version(response.get("containerVersion", {})), **summary}
    if response.get("newWorkspacePath"):
        # GTM replaces the workspace with a new, empty one after a version is made.
        result["newWorkspaceId"] = bare_id(response["newWorkspacePath"])
    result["published"] = False
    return response if args.full else result


def cmd_publish(service, args) -> Any:
    version_id = bare_id(args.version)
    if bare_id(args.confirm) != version_id:
        raise CliError(
            "Publishing makes the version live on the site. Ask the user first, and only after "
            "they say yes, pass --confirm with the same version id."
        )
    container = container_path(args)
    live = live_version(service, container)
    previous = short_version(live) if live else None
    if previous and previous.get("id") == version_id:
        return {"alreadyLive": previous}

    path = f"{container}/versions/{version_id}"
    version = versions_api(service).get(path=path).execute()
    if version.get("deleted"):
        raise CliError(f"Version {version_id} is deleted.")
    if args.dry_run:
        return pick({"dryRun": True, "wouldPublish": short_version(version), "live": previous}, ["dryRun", "wouldPublish", "live"])

    response = versions_api(service).publish(path=path, fingerprint=version.get("fingerprint")).execute()
    if response.get("compilerError"):
        raise CliError("GTM couldn't compile the version, so it was not published.")
    return pick(
        {"published": short_version(response.get("containerVersion") or version), "previousLive": previous},
        ["published", "previousLive"],
    )


# --- tracking.json -----------------------------------------------------------------

MANAGED_NOTE = "gtm-ga4-setup: made by sync from tracking.json. Changes made here are overwritten."
MEASUREMENT_ID_VARIABLE = "Const - GA4 Measurement ID"
GOOGLE_TAG = "GA4 - Google tag"
INIT_TRIGGER = "Initialization - gtm-ga4-setup"
CONSENT_SETUPS = ("site-gated", "cookiebot", "gtm-banner")
# The dataLayer event that tells GTM the visitor's consent is known or changed.
CONSENT_EVENTS = {"cookiebot": "cookie_consent_update", "gtm-banner": "consent_update"}
PARAM_TYPES = ("string", "number", "items")
EVENT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
MEASUREMENT_ID = re.compile(r"^G-[A-Z0-9]+$")


def load_tracking(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as file:
            config = json.load(file)
    except FileNotFoundError:
        raise CliError(f"{path} not found. See references/tracking-schema.md.") from None
    except ValueError as error:
        raise CliError(f"{path} is not valid JSON: {error}") from None
    if not isinstance(config, dict):
        raise CliError(f"{path} must contain a JSON object.")
    return config


def tracking_errors(config: dict, need_measurement_id: bool = True) -> list[str]:
    errors = []
    consent = config.get("consent") or {}
    setup, mode = consent.get("setup"), consent.get("mode", "basic")
    if setup not in CONSENT_SETUPS:
        errors.append(f"consent.setup must be one of {', '.join(CONSENT_SETUPS)}")
    if mode not in ("basic", "advanced"):
        errors.append("consent.mode must be basic or advanced")
    if setup == "site-gated" and mode == "advanced":
        errors.append("consent.mode can't be advanced with site-gated: GTM isn't loaded before consent")
    measurement_id = (config.get("ga4") or {}).get("measurementId", "")
    if need_measurement_id and not MEASUREMENT_ID.match(measurement_id):
        errors.append("ga4.measurementId is missing or not a G-... id (run the ga4-setup skill first)")

    names = set()
    for event in config.get("events", []):
        name = event.get("name", "")
        if not EVENT_NAME.match(name):
            errors.append(f"event `{name}`: letters, digits and _, starting with a letter, at most 40")
        if name in names:
            errors.append(f"event `{name}` is listed twice")
        if name in CONSENT_EVENTS.values():
            errors.append(f"event `{name}` is the consent event's name")
        names.add(name)
        for param, kind in (event.get("params") or {}).items():
            if kind not in PARAM_TYPES:
                errors.append(f"event `{name}` parameter `{param}`: type must be one of {', '.join(PARAM_TYPES)}")
            if kind == "items" and not event.get("ecommerce"):
                errors.append(f"event `{name}`: an items parameter needs \"ecommerce\": true")
    return errors


# --- What the container should hold ---------------------------------------------


def template(key: str, value: str) -> dict:
    return {"type": "template", "key": key, "value": value}


def boolean(key: str, value: bool) -> dict:
    return {"type": "boolean", "key": key, "value": "true" if value else "false"}


def event_condition(event: str) -> dict:
    return {"type": "equals", "parameter": [template("arg0", "{{_event}}"), template("arg1", event)]}


def consent_settings(mode: str) -> dict:
    if mode == "basic":
        # Basic Consent Mode: the tag waits until analytics_storage is granted.
        return {
            "consentStatus": "needed",
            "consentType": {"type": "list", "list": [{"type": "template", "value": "analytics_storage"}]},
        }
    # Advanced: Google tags read consent themselves and send cookieless pings before it.
    return {"consentStatus": "notNeeded"}


def data_layer_params(event: dict) -> list[str]:
    """Parameters read with a Data Layer Variable. E-commerce data is sent by the tag itself."""
    return [] if event.get("ecommerce") else list((event.get("params") or {}).keys())


def google_tag_trigger(config: dict) -> tuple[str, dict]:
    consent = config["consent"]
    if consent["setup"] == "site-gated" or consent.get("mode", "basic") == "advanced":
        # GTM loads after consent (site-gated), or consent defaults are set before tags (advanced).
        return INIT_TRIGGER, {"name": INIT_TRIGGER, "type": "init"}
    event = CONSENT_EVENTS[consent["setup"]]
    # Basic mode: the Google tag fires once consent is known on each page, as Google and
    # Cookiebot recommend, instead of on page load.
    name = f"Event - {event}"
    return name, {"name": name, "type": "customEvent", "customEventFilter": [event_condition(event)]}


def desired_entities(config: dict) -> dict[str, list[dict]]:
    """Every variable, trigger and tag that sync manages, by name. Tags name their
    triggers in `_triggers`; the ids are filled in when the triggers exist."""
    mode = config["consent"].get("mode", "basic")
    events = config.get("events", [])
    variables = [
        {"name": MEASUREMENT_ID_VARIABLE, "type": "c", "parameter": [template("value", config["ga4"]["measurementId"])]}
    ]
    for param in sorted({p for event in events for p in data_layer_params(event)}):
        variables.append(
            {
                "name": f"DLV - {param}",
                "type": "v",
                "parameter": [
                    {"type": "integer", "key": "dataLayerVersion", "value": "2"},
                    boolean("setDefaultValue", False),
                    template("name", param),
                ],
            }
        )

    google_trigger_name, google_trigger = google_tag_trigger(config)
    triggers = [google_trigger]
    tags = [
        {
            "name": GOOGLE_TAG,
            "type": "googtag",
            "parameter": [template("tagId", "{{%s}}" % MEASUREMENT_ID_VARIABLE)],
            "tagFiringOption": "oncePerLoad",
            "consentSettings": consent_settings(mode),
            "_triggers": [google_trigger_name],
        }
    ]
    for event in events:
        trigger_name = f"Event - {event['name']}"
        triggers.append({"name": trigger_name, "type": "customEvent", "customEventFilter": [event_condition(event["name"])]})
        parameter = [template("eventName", event["name"]), template("measurementIdOverride", "{{%s}}" % MEASUREMENT_ID_VARIABLE)]
        params = data_layer_params(event)
        if params:
            parameter.append(
                {
                    "type": "list",
                    "key": "eventSettingsTable",
                    "list": [
                        {"type": "map", "map": [template("parameter", p), template("parameterValue", "{{DLV - %s}}" % p)]}
                        for p in params
                    ],
                }
            )
        if event.get("ecommerce"):
            parameter += [boolean("sendEcommerceData", True), template("getEcommerceDataFrom", "dataLayer")]
        tags.append(
            {
                "name": f"GA4 - event - {event['name']}",
                "type": "gaawe",
                "parameter": parameter,
                "tagFiringOption": "oncePerEvent",
                "consentSettings": consent_settings(mode),
                "_triggers": [trigger_name],
            }
        )
    return {"variable": variables, "trigger": triggers, "tag": tags}


def comparable(kind: str, item: dict, trigger_names: dict[str, str]) -> dict:
    """The fields sync sets, in a form that doesn't depend on ids or GTM's defaults."""
    result = {
        "type": item.get("type"),
        "params": flatten_parameters(item.get("parameter", [])),
        "notes": item.get("notes"),
    }
    if kind == "trigger":
        result["conditions"] = [condition_text(c) for c in item.get("customEventFilter", [])]
    if kind == "tag":
        triggers = item.get("_triggers") or [trigger_names.get(t, t) for t in item.get("firingTriggerId", [])]
        result["triggers"] = sorted(triggers)
        result["firing"] = item.get("tagFiringOption")
        result["consent"] = consent_summary(item)
    return result


def is_managed(item: dict) -> bool:
    return (item.get("notes") or "").startswith("gtm-ga4-setup:")


def plan_sync(desired: dict, existing: dict) -> dict:
    """Compares the workspace with tracking.json. Reads only."""
    trigger_names = {t.get("triggerId"): t.get("name") for t in existing["trigger"]}
    plan: dict[str, Any] = {"create": [], "update": [], "delete": [], "unchanged": 0, "conflicts": []}
    for kind in ENTITIES:
        current = {item.get("name"): item for item in existing[kind]}
        wanted_names = set()
        for body in desired[kind]:
            body = {**body, "notes": MANAGED_NOTE}
            wanted_names.add(body["name"])
            found = current.get(body["name"])
            if found is None:
                plan["create"].append((kind, body, None))
            elif not is_managed(found):
                plan["conflicts"].append({"kind": kind, "name": body["name"]})
            elif comparable(kind, body, trigger_names) != comparable(kind, found, trigger_names):
                plan["update"].append((kind, body, found))
            else:
                plan["unchanged"] += 1
        for name, item in current.items():
            # Only what sync made itself is removed, e.g. an event taken out of tracking.json.
            if is_managed(item) and name not in wanted_names:
                plan["delete"].append((kind, None, item))
    return plan


def sync_warnings(config: dict, existing: dict) -> list[str]:
    warnings = []
    measurement_id = config["ga4"]["measurementId"]
    for tag in existing["tag"]:
        if tag.get("type") not in ("googtag", "gaawc", "gaawe") or is_managed(tag):
            continue
        params = flatten_parameters(tag.get("parameter", []))
        sends_to = params.get("tagId") or params.get("measurementIdOverride") or params.get("measurementId") or "unknown"
        if sends_to == measurement_id:
            effect = "the same Measurement ID, so its data is counted twice"
        else:
            effect = f"{sends_to}, not {measurement_id}, so it doesn't double count here"
        warnings.append(
            f"The user's own tag `{tag.get('name')}` ({tag.get('type')}) sends to {effect}. "
            "Sync leaves it alone. Ask the user whether to keep, pause or delete it."
        )
    setup = config["consent"]["setup"]
    if setup == "cookiebot" and not any(
        "cookiebot" in (t.get("name", "") + t.get("type", "")).lower() for t in existing["tag"]
    ):
        warnings.append(
            "No Cookiebot tag found. Add the Cookiebot CMP tag from the Template Gallery in the GTM web "
            "interface, on the Consent Initialization - All Pages trigger (see references/consent.md)."
        )
    if setup == "gtm-banner":
        warnings.append(
            "The site's code must set the consent defaults and push `consent_update`: run `gtm.py snippets`."
        )
    return warnings


def cmd_sync(service, args) -> Any:
    """Makes the workspace's GA4 tags, triggers and variables match tracking.json."""
    config = load_tracking(args.config)
    errors = tracking_errors(config)
    if errors:
        raise CliError("tracking.json: " + "; ".join(errors))
    workspace = workspace_path(args)
    guard_workspace(service, args, workspace)

    existing = {kind: list_entities(service, kind, workspace) for kind in ENTITIES}
    plan = plan_sync(desired_entities(config), existing)
    if plan["conflicts"]:
        names = ", ".join(f"{c['kind']} `{c['name']}`" for c in plan["conflicts"])
        raise CliError(
            f"These names are taken by items sync didn't make: {names}. Nothing was changed. "
            "Ask the user whether to rename or delete them."
        )

    trigger_ids = {t.get("name"): t.get("triggerId") for t in existing["trigger"]}

    def apply(kind: str, body: dict, found: dict | None) -> None:
        body = dict(body)
        names = body.pop("_triggers", None)
        if names is not None:
            body["firingTriggerId"] = [trigger_ids.get(n, f"new:{n}") for n in names]
        if found is None:
            created = send(args, f"{ENTITIES[kind]['api']}.create", entity_api(service, kind).create, parent=workspace, body=body)
            if kind == "trigger" and not args.dry_run:
                trigger_ids[created.get("name")] = created.get("triggerId")
        else:
            send(
                args,
                f"{ENTITIES[kind]['api']}.update",
                entity_api(service, kind).update,
                path=found["path"],
                fingerprint=found.get("fingerprint"),
                body={**found, **body},
            )

    # Variables and triggers before the tags that use them; deletes in the opposite order.
    for kind in ("variable", "trigger", "tag"):
        for action in ("create", "update"):
            for item_kind, body, found in plan[action]:
                if item_kind == kind:
                    apply(kind, body, found)
    for kind in ("tag", "trigger", "variable"):
        for item_kind, _body, found in plan["delete"]:
            if item_kind == kind:
                send(args, f"{ENTITIES[kind]['api']}.delete", entity_api(service, kind).delete, path=found["path"])

    def names(action: str) -> list[dict]:
        return [{"kind": k, "name": (b or f)["name"]} for k, b, f in plan[action]]

    result: dict[str, Any] = {"workspace": bare_id(workspace)}
    if args.dry_run:
        result["dryRun"] = True
    result.update(
        pick(
            {
                "create": names("create"),
                "update": names("update"),
                "delete": names("delete"),
                "unchanged": plan["unchanged"],
                "warnings": sync_warnings(config, existing),
            },
            ["create", "update", "delete", "unchanged", "warnings"],
        )
    )
    return result


# --- dataLayer snippets ------------------------------------------------------------

SAMPLE_VALUES = {"currency": '"SEK"', "method": '"email"', "form_name": '"contact"'}
ITEMS_SAMPLE = '[{ item_id: "SKU_123", item_name: "Product name", price: 199, quantity: 1 }]'


def sample_value(param: str, kind: str) -> str:
    if kind == "items":
        return ITEMS_SAMPLE
    if param in SAMPLE_VALUES:
        return SAMPLE_VALUES[param]
    return "0" if kind == "number" else '""'


def js_fields(params: dict, indent: str) -> str:
    return "".join(f"{indent}{p}: {sample_value(p, k)}, // {k}\n" for p, k in params.items())


def js_push(event: dict) -> str:
    params = event.get("params") or {}
    start = "window.dataLayer = window.dataLayer || [];\n"
    if event.get("ecommerce"):
        return (
            start
            + "window.dataLayer.push({ ecommerce: null }); // clear the previous e-commerce data\n"
            + f'window.dataLayer.push({{\n  event: "{event["name"]}",\n  ecommerce: {{\n'
            + js_fields(params, "    ")
            + "  },\n});"
        )
    return start + f'window.dataLayer.push({{\n  event: "{event["name"]}",\n' + js_fields(params, "  ") + "});"


TS_TYPES = {"string": "string", "number": "number", "items": "EcommerceItem[]"}


def ts_module(config: dict) -> str:
    events = config.get("events", [])
    lines = [
        "// Made by gtm-ga4-setup from tracking.json. Regenerate it when tracking.json changes.",
        "",
        "declare global {",
        "  interface Window {",
        "    dataLayer?: unknown[];",
        "  }",
        "}",
        "",
        "export type EcommerceItem = {",
        "  item_id?: string;",
        "  item_name?: string;",
        "  price?: number;",
        "  quantity?: number;",
        "  item_brand?: string;",
        "  item_category?: string;",
        "  item_variant?: string;",
        "  discount?: number;",
        "  coupon?: string;",
        "  index?: number;",
        "};",
        "",
        "export type TrackingEvents = {",
    ]
    for event in events:
        params = event.get("params") or {}
        fields = "; ".join(f"{p}: {TS_TYPES.get(k, 'unknown')}" for p, k in params.items())
        if event.get("description"):
            lines.append(f"  /** {event['description']} */")
        lines.append(f"  {event['name']}: {{ {fields} }};" if fields else f"  {event['name']}: Record<string, never>;")
    ecommerce = sorted(e["name"] for e in events if e.get("ecommerce"))
    lines += [
        "};",
        "",
        "const ECOMMERCE_EVENTS = new Set<string>([" + ", ".join(f'"{n}"' for n in ecommerce) + "]);",
        "",
        "/** Sends an event to GTM. Nothing is sent to Google unless GTM's consent rules allow it. */",
        "export function track<E extends keyof TrackingEvents>(event: E, params: TrackingEvents[E]): void {",
        '  if (typeof window === "undefined") return;',
        "  window.dataLayer = window.dataLayer ?? [];",
        "  if (ECOMMERCE_EVENTS.has(event)) {",
        "    // Clear the previous e-commerce data, so items don't carry over between events.",
        "    window.dataLayer.push({ ecommerce: null });",
        "    window.dataLayer.push({ event, ecommerce: params });",
        "  } else {",
        "    window.dataLayer.push({ event, ...params });",
        "  }",
        "}",
        "",
    ]
    return "\n".join(lines)


CONSENT_DEFAULTS_SNIPPET = """<!-- In <head>, BEFORE the Google Tag Manager snippet -->
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag() { dataLayer.push(arguments); }
  gtag("consent", "default", {
    ad_storage: "denied",
    ad_user_data: "denied",
    ad_personalization: "denied",
    analytics_storage: "denied",
    wait_for_update: 500,
  });
</script>"""

CONSENT_UPDATE_SNIPPET = """// In the cookie banner: when the visitor chooses, AND on every page load
// once a stored choice has been read. GTM's Google tag waits for this event.
function sendConsent(analyticsAccepted) {
  window.dataLayer = window.dataLayer || [];
  // gtag() must push the `arguments` object, not an array: GTM ignores arrays here.
  function gtag() { window.dataLayer.push(arguments); }
  gtag("consent", "update", {
    analytics_storage: analyticsAccepted ? "granted" : "denied",
  });
  window.dataLayer.push({ event: "consent_update" });
}"""


def cmd_snippets(_service, args) -> Any:
    config = load_tracking(args.config)
    errors = tracking_errors(config, need_measurement_id=False)
    if errors:
        raise CliError("tracking.json: " + "; ".join(errors))
    setup = config["consent"]["setup"]
    parts = []
    if setup == "gtm-banner":
        parts += ["# Consent: defaults", CONSENT_DEFAULTS_SNIPPET, "# Consent: the visitor's choice", CONSENT_UPDATE_SNIPPET]
    elif setup == "site-gated":
        parts.append(
            "# Consent\nThe site loads GTM only after consent and sends the consent signals itself. "
            "Keep that code as it is."
        )
    else:
        parts.append("# Consent\nCookiebot handles consent inside GTM. The site needs no consent code.")

    if args.format == "ts":
        parts += ["# tracking.ts", ts_module(config)]
        parts += ["# Calls"] + [
            f"// {e.get('description', e['name'])}\ntrack(\"{e['name']}\", {{ "
            + ", ".join(f"{p}: {sample_value(p, k)}" for p, k in (e.get("params") or {}).items())
            + " });"
            for e in config.get("events", [])
        ]
    else:
        for event in config.get("events", []):
            parts += [f"# {event['name']}" + (f": {event['description']}" if event.get("description") else ""), js_push(event)]
    return "\n\n".join(parts) + "\n"


# --- CLI -------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gtm.py", description="Google Tag Manager API v2, compact output.")
    parser.add_argument("--full", action="store_true", help="print raw API responses")
    parser.add_argument("--dry-run", action="store_true", help="show what would change; reads, but sends no changes")
    parser.add_argument(
        "--allow-default-workspace", action="store_true", help="allow changes in the Default Workspace"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def container_args(sub: argparse.ArgumentParser, workspace: bool = False) -> argparse.ArgumentParser:
        sub.add_argument("--config", help="tracking.json to read gtm.accountId and gtm.containerId from")
        sub.add_argument("--account", help="account id")
        sub.add_argument("--container", help="numeric container id (not GTM-...)")
        if workspace:
            sub.add_argument("--workspace", required=True, help="workspace id")
        return sub

    commands.add_parser("accounts", help="list GTM accounts").set_defaults(run=cmd_accounts)
    sub = commands.add_parser("containers", help="list containers in an account")
    sub.add_argument("--account", required=True, help="account id")
    sub.set_defaults(run=cmd_containers)

    workspace = commands.add_parser("workspace", help="list, create or check workspaces")
    actions = workspace.add_subparsers(dest="action", required=True)
    container_args(actions.add_parser("list", help="list workspaces")).set_defaults(run=cmd_workspace_list)
    sub = container_args(actions.add_parser("create", help="create a workspace (returns the existing one if the name is taken)"))
    sub.add_argument("--name", help="default: claude-<today>")
    sub.add_argument("--description")
    sub.set_defaults(run=cmd_workspace_create)
    container_args(actions.add_parser("status", help="list the workspace's changes"), workspace=True).set_defaults(
        run=cmd_workspace_status
    )

    for kind in ENTITIES:
        entity = commands.add_parser(kind, help=f"list, get, create, update or delete {kind}s")
        actions = entity.add_subparsers(dest="action", required=True)
        container_args(actions.add_parser("list"), workspace=True).set_defaults(run=cmd_entity_list, kind=kind)
        for action, run, help_text in [
            ("get", cmd_entity_get, f"show one {kind} with its parameters"),
            ("update", cmd_entity_update, f"change fields of a {kind}; --json has only the fields to change"),
            ("delete", cmd_entity_delete, f"delete a {kind} from the workspace"),
        ]:
            sub = container_args(actions.add_parser(action, help=help_text), workspace=True)
            which = sub.add_mutually_exclusive_group(required=True)
            which.add_argument("--id")
            which.add_argument("--name")
            if action == "update":
                sub.add_argument("--json", required=True, help="inline JSON, @file.json or - for stdin")
            sub.set_defaults(run=run, kind=kind)
        sub = container_args(actions.add_parser("create", help=f"create a {kind} from the API's JSON"), workspace=True)
        sub.add_argument("--json", required=True, help="inline JSON, @file.json or - for stdin")
        sub.set_defaults(run=cmd_entity_create, kind=kind)

    version = commands.add_parser("version", help="list versions or create one from a workspace")
    actions = version.add_subparsers(dest="action", required=True)
    container_args(actions.add_parser("list", help="versions, with the live one marked")).set_defaults(run=cmd_version_list)
    sub = container_args(actions.add_parser("create", help="create a version from a workspace (doesn't publish)"), workspace=True)
    sub.add_argument("--name", required=True)
    sub.add_argument("--notes")
    sub.set_defaults(run=cmd_version_create)

    sub = container_args(
        commands.add_parser("sync", help="make the workspace's GA4 tags, triggers and variables match tracking.json"),
        workspace=True,
    )
    sub.set_defaults(run=cmd_sync)

    sub = commands.add_parser("snippets", help="print the dataLayer.push code for tracking.json (no API call)")
    sub.add_argument("--config", required=True, help="the site's tracking.json")
    sub.add_argument("--format", choices=["js", "ts"], default="js")
    sub.set_defaults(run=cmd_snippets, offline=True)

    sub = container_args(commands.add_parser("publish", help="publish a version (only after the user said yes)"))
    sub.add_argument("--version", required=True, help="version id")
    sub.add_argument("--confirm", required=True, help="the same version id, passed only after the user said yes")
    sub.set_defaults(run=cmd_publish)
    return parser


def main(argv: list[str] | None = None, service: Any = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        needs_api = not getattr(args, "offline", False)
        emit(args.run(service or (build_service() if needs_api else None), args))
    except CliError as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2
    except Exception as error:
        if not is_http_error(error):
            raise
        print(json.dumps({"error": http_error_message(error)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
