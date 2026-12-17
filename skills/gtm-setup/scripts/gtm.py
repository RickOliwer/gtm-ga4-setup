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
  uv run gtm.py version create --config tracking.json --workspace 12 --name "GA4 events"
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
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


def build_service():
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

    sub = container_args(commands.add_parser("publish", help="publish a version (only after the user said yes)"))
    sub.add_argument("--version", required=True, help="version id")
    sub.add_argument("--confirm", required=True, help="the same version id, passed only after the user said yes")
    sub.set_defaults(run=cmd_publish)
    return parser


def main(argv: list[str] | None = None, service: Any = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        emit(args.run(service or build_service(), args))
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
