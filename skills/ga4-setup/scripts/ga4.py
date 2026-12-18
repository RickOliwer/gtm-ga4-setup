#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "google-api-python-client>=2.100",
#   "google-auth>=2.20",
# ]
# ///
"""Google Analytics 4 (Analytics Admin API) from the command line, with compact output.

Credentials come from the service account key file named by the
GOOGLE_APPLICATION_CREDENTIALS environment variable. Nothing about the key is
ever printed.

Every command that changes GA4 takes --dry-run, which reads the current state
but sends no changes. Nothing is ever deleted.

Examples:
  uv run ga4.py accounts
  uv run ga4.py streams --property 987654321
  uv run ga4.py --dry-run sync --config ../site/tracking.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Callable

SCOPES = ["https://www.googleapis.com/auth/analytics.edit"]

CREDENTIALS_HELP = (
    "Set GOOGLE_APPLICATION_CREDENTIALS to the path of your service account "
    "key file (see README.md)."
)


class CliError(Exception):
    """An error the user can fix. Printed as a short JSON message."""


# --- Google API plumbing (the same in gtm.py) ---------------------------------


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
    return module.SandboxService(state_path, "analyticsadmin")


def build_service():
    if os.environ.get(SANDBOX_ENV):
        return load_sandbox(os.environ[SANDBOX_ENV])
    credentials = load_credentials()
    from googleapiclient.discovery import build

    return build("analyticsadmin", "v1beta", credentials=credentials, cache_discovery=False)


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


def compact(item: dict) -> dict:
    """Drops empty values."""
    return {key: value for key, value in item.items() if value not in (None, "", [], {})}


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
            "Check that the service account's email is added as a user (Editor) in "
            "Google Analytics, and that the Google Analytics Admin API is enabled."
        )
    return result


def is_http_error(error: Exception) -> bool:
    # googleapiclient.errors.HttpError, checked by shape so tests need no Google libraries.
    return hasattr(error, "resp") and hasattr(error, "content")


def emit(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))



def send(args, method: str, call: Callable[..., Any], **kwargs: Any) -> Any:
    """Every change to GA4 goes through here, so --dry-run can't be bypassed."""
    if args.dry_run:
        return {"dryRun": True, "wouldCall": method, **kwargs}
    return call(**kwargs).execute()


# --- IDs and names -----------------------------------------------------------

RETENTION = {
    2: "TWO_MONTHS",
    14: "FOURTEEN_MONTHS",
    26: "TWENTY_SIX_MONTHS",
    38: "THIRTY_EIGHT_MONTHS",
    50: "FIFTY_MONTHS",
}
COUNTING = {"once-per-event": "ONCE_PER_EVENT", "once-per-session": "ONCE_PER_SESSION"}
SCOPES_BY_NAME = {"event": "EVENT", "user": "USER", "item": "ITEM"}

# Events GA4 collects itself. A site can't send them.
RESERVED_EVENTS = {
    "ad_activeview", "ad_click", "ad_exposure", "ad_query", "ad_reward", "adunit_exposure",
    "app_background", "app_clear_data", "app_exception", "app_remove", "app_store_refund",
    "app_store_subscription_cancel", "app_store_subscription_convert",
    "app_store_subscription_renew", "app_update", "app_upgrade", "dynamic_link_app_open",
    "dynamic_link_app_update", "dynamic_link_first_open", "error", "first_open", "first_visit",
    "in_app_purchase", "notification_dismiss", "notification_foreground", "notification_open",
    "notification_receive", "os_update", "session_start", "session_start_with_rollout",
    "user_engagement",
}
RESERVED_PREFIXES = ("google_", "ga_", "firebase_")
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
DISPLAY_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_ ]*$")


def bare_id(value: str) -> str:
    """Accepts `123` or a resource path like `properties/123`."""
    return str(value).rstrip("/").split("/")[-1]


def property_path(value: str) -> str:
    if str(value).upper().startswith("G-"):
        raise CliError(
            f"{value} is a Measurement ID. Use the numeric property id from `ga4.py accounts`."
        )
    return f"properties/{bare_id(value)}"


def same_url(a: str, b: str) -> bool:
    return a.strip().rstrip("/").lower() == b.strip().rstrip("/").lower()


def name_errors(kind: str, name: str, max_length: int = 40) -> list[str]:
    errors = []
    if not NAME.match(name):
        errors.append(f"{kind} `{name}`: use letters, digits and _, starting with a letter")
    if len(name) > max_length:
        errors.append(f"{kind} `{name}`: at most {max_length} characters")
    if name.lower().startswith(RESERVED_PREFIXES):
        errors.append(f"{kind} `{name}`: the prefixes google_, ga_ and firebase_ are reserved")
    return errors


# --- Output shapes -----------------------------------------------------------


def short_account_summary(item: dict) -> dict:
    return compact(
        {
            "id": bare_id(item.get("account", "")),
            "name": item.get("displayName"),
            "properties": [
                compact({"id": bare_id(p.get("property", "")), "name": p.get("displayName")})
                for p in item.get("propertySummaries", [])
            ],
        }
    )


def short_property(item: dict) -> dict:
    return compact(
        {
            "id": bare_id(item.get("name", "")),
            "name": item.get("displayName"),
            "timeZone": item.get("timeZone"),
            "currency": item.get("currencyCode"),
        }
    )


def short_stream(item: dict) -> dict:
    web = item.get("webStreamData", {})
    return compact(
        {
            "id": bare_id(item.get("name", "")),
            "name": item.get("displayName"),
            "type": item.get("type"),
            "measurementId": web.get("measurementId"),
            "url": web.get("defaultUri"),
        }
    )


def short_retention(item: dict) -> dict:
    return compact({"event": item.get("eventDataRetention"), "user": item.get("userDataRetention")})


def short_key_event(item: dict) -> dict:
    return compact({"event": item.get("eventName"), "counting": item.get("countingMethod")})


def short_dimension(item: dict) -> dict:
    return compact(
        {
            "parameter": item.get("parameterName"),
            "name": item.get("displayName"),
            "scope": item.get("scope"),
        }
    )


def shaped(args, item: Any, shape: Callable[[dict], dict]) -> Any:
    if args.full or (isinstance(item, dict) and item.get("dryRun")):
        return item
    return shape(item)


# --- Reads -------------------------------------------------------------------


def list_streams(service, prop: str) -> list[dict]:
    return list_all(service.properties().dataStreams().list, "dataStreams", parent=prop, pageSize=200)


def list_key_events(service, prop: str) -> list[dict]:
    return list_all(service.properties().keyEvents().list, "keyEvents", parent=prop, pageSize=200)


def list_dimensions(service, prop: str) -> list[dict]:
    return list_all(
        service.properties().customDimensions().list, "customDimensions", parent=prop, pageSize=200
    )


def get_retention(service, prop: str) -> dict:
    return service.properties().getDataRetentionSettings(name=f"{prop}/dataRetentionSettings").execute()


def cmd_accounts(service, args) -> Any:
    # One call returns every account with its properties.
    items = list_all(service.accountSummaries().list, "accountSummaries", pageSize=200)
    return items if args.full else [short_account_summary(i) for i in items]


def cmd_properties(service, args) -> Any:
    items = list_all(
        service.properties().list,
        "properties",
        filter=f"parent:accounts/{bare_id(args.account)}",
        pageSize=200,
    )
    return items if args.full else [short_property(i) for i in items]


def cmd_streams(service, args) -> Any:
    items = list_streams(service, property_path(args.property))
    return items if args.full else [short_stream(i) for i in items]


def cmd_retention(service, args) -> Any:
    return shaped(args, get_retention(service, property_path(args.property)), short_retention)


def cmd_key_events(service, args) -> Any:
    items = list_key_events(service, property_path(args.property))
    return items if args.full else [short_key_event(i) for i in items]


def cmd_dimensions(service, args) -> Any:
    items = list_dimensions(service, property_path(args.property))
    return items if args.full else [short_dimension(i) for i in items]


# --- Writes ------------------------------------------------------------------


def cmd_create_property(service, args) -> Any:
    account = f"accounts/{bare_id(args.account)}"
    existing = list_all(service.properties().list, "properties", filter=f"parent:{account}", pageSize=200)
    for item in existing:
        if item.get("displayName") == args.name:
            return {"existing": True, **shaped(args, item, short_property)}

    body = {
        "parent": account,
        "displayName": args.name,
        "timeZone": args.timezone,
        "currencyCode": args.currency,
    }
    if args.industry:
        body["industryCategory"] = args.industry
    return shaped(
        args, send(args, "properties.create", service.properties().create, body=body), short_property
    )


def cmd_create_stream(service, args) -> Any:
    if not args.url.startswith(("https://", "http://")):
        raise CliError("--url must start with https:// (for example https://www.example.se)")
    prop = property_path(args.property)
    for item in list_streams(service, prop):
        if same_url(item.get("webStreamData", {}).get("defaultUri", ""), args.url):
            return {"existing": True, **shaped(args, item, short_stream)}

    body = {
        "type": "WEB_DATA_STREAM",
        "displayName": args.name or args.url.split("://", 1)[1].rstrip("/"),
        "webStreamData": {"defaultUri": args.url},
    }
    created = send(
        args, "properties.dataStreams.create", service.properties().dataStreams().create, parent=prop, body=body
    )
    return shaped(args, created, short_stream)


def ensure_retention(service, args, prop: str, months: int) -> dict:
    wanted = RETENTION[months]
    current = get_retention(service, prop)
    result = {"event": current.get("eventDataRetention"), "user": current.get("userDataRetention")}
    if current.get("eventDataRetention") == wanted:
        return compact({**result, "changed": False})
    sent = send(
        args,
        "properties.updateDataRetentionSettings",
        service.properties().updateDataRetentionSettings,
        name=f"{prop}/dataRetentionSettings",
        updateMask="eventDataRetention",
        body={"eventDataRetention": wanted},
    )
    if args.dry_run:
        return compact({**result, "changed": True, "wouldSet": wanted})
    return compact({**short_retention(sent), "changed": True})


def cmd_set_retention(service, args) -> Any:
    return ensure_retention(service, args, property_path(args.property), args.months)


def cmd_add_key_event(service, args) -> Any:
    errors = name_errors("event", args.event)
    if errors:
        raise CliError("; ".join(errors))
    prop = property_path(args.property)
    for item in list_key_events(service, prop):
        if item.get("eventName") == args.event:
            return {"existing": True, **shaped(args, item, short_key_event)}
    body = {"eventName": args.event, "countingMethod": COUNTING[args.counting]}
    created = send(args, "properties.keyEvents.create", service.properties().keyEvents().create, parent=prop, body=body)
    return shaped(args, created, short_key_event)


def dimension_body(parameter: str, name: str, scope: str, description: str | None) -> dict:
    return compact(
        {
            "parameterName": parameter,
            "displayName": name,
            "scope": SCOPES_BY_NAME[scope],
            "description": description,
        }
    )


def dimension_errors(parameter: str, name: str, scope: str) -> list[str]:
    errors = name_errors("dimension parameter", parameter, 24 if scope == "user" else 40)
    if not DISPLAY_NAME.match(name) or len(name) > 82:
        errors.append(
            f"dimension name `{name}`: at most 82 letters, digits, spaces and _, starting with a letter"
        )
    return errors


def cmd_add_dimension(service, args) -> Any:
    errors = dimension_errors(args.parameter, args.name, args.scope)
    if errors:
        raise CliError("; ".join(errors))
    prop = property_path(args.property)
    for item in list_dimensions(service, prop):
        if item.get("parameterName") == args.parameter and item.get("scope") == SCOPES_BY_NAME[args.scope]:
            return {"existing": True, **shaped(args, item, short_dimension)}
    body = dimension_body(args.parameter, args.name, args.scope, args.description)
    created = send(
        args, "properties.customDimensions.create", service.properties().customDimensions().create, parent=prop, body=body
    )
    return shaped(args, created, short_dimension)


# --- tracking.json -------------------------------------------------------------


def load_config(path: str) -> dict:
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


def ga4_config_errors(config: dict) -> list[str]:
    errors = []
    ga4 = config.get("ga4") or {}
    if not ga4.get("propertyId"):
        errors.append("ga4.propertyId is missing")
    months = ga4.get("dataRetentionMonths", 14)
    if months not in RETENTION:
        errors.append(f"ga4.dataRetentionMonths must be one of {sorted(RETENTION)}")

    for event in config.get("events", []):
        name = event.get("name", "")
        errors += name_errors("event", name)
        if name in RESERVED_EVENTS:
            errors.append(f"event `{name}` is collected by GA4 itself and can't be sent")
        if event.get("keyEventCounting", "once-per-event") not in COUNTING:
            errors.append(f"event `{name}`: keyEventCounting must be one of {sorted(COUNTING)}")
        if len(event.get("params", {})) > 25:
            errors.append(f"event `{name}`: at most 25 parameters")
        for param in event.get("params", {}):
            errors += name_errors(f"parameter of `{name}`", param)

    for dim in config.get("customDimensions", []):
        scope = dim.get("scope", "event")
        if scope not in SCOPES_BY_NAME:
            errors.append(f"dimension `{dim.get('parameter')}`: scope must be event, user or item")
            continue
        errors += dimension_errors(dim.get("parameter", ""), dim.get("name", ""), scope)
    return errors


def cmd_sync(service, args) -> Any:
    """Makes GA4 match tracking.json. Only adds: nothing is ever deleted or archived."""
    config = load_config(args.config)
    errors = ga4_config_errors(config)
    if errors:
        raise CliError("tracking.json: " + "; ".join(errors))

    ga4 = config["ga4"]
    prop = property_path(ga4["propertyId"])
    result: dict[str, Any] = {"property": bare_id(prop)}
    if args.dry_run:
        result["dryRun"] = True

    result["dataRetention"] = ensure_retention(service, args, prop, ga4.get("dataRetentionMonths", 14))

    # Key events
    existing = {item.get("eventName") for item in list_key_events(service, prop)}
    wanted = [e for e in config.get("events", []) if e.get("keyEvent")]
    key_events = {"create": [], "exists": []}
    for event in wanted:
        if event["name"] in existing:
            key_events["exists"].append(event["name"])
            continue
        body = {
            "eventName": event["name"],
            "countingMethod": COUNTING[event.get("keyEventCounting", "once-per-event")],
        }
        send(args, "properties.keyEvents.create", service.properties().keyEvents().create, parent=prop, body=body)
        key_events["create"].append(event["name"])
    # Key events in GA4 that tracking.json doesn't mark: reported, never removed.
    key_events["notInConfig"] = sorted(existing - {e["name"] for e in wanted} - {None})
    result["keyEvents"] = compact(key_events)

    # Custom dimensions, matched by parameter and scope
    current = {
        (item.get("parameterName"), item.get("scope")): item for item in list_dimensions(service, prop)
    }
    dimensions: dict[str, list] = {"create": [], "exists": [], "differs": []}
    for dim in config.get("customDimensions", []):
        scope = dim.get("scope", "event")
        key = (dim["parameter"], SCOPES_BY_NAME[scope])
        found = current.pop(key, None)
        if found is None:
            body = dimension_body(dim["parameter"], dim["name"], scope, dim.get("description"))
            send(
                args,
                "properties.customDimensions.create",
                service.properties().customDimensions().create,
                parent=prop,
                body=body,
            )
            dimensions["create"].append(dim["parameter"])
        elif found.get("displayName") != dim["name"]:
            # Only the display name differs. Left as it is: renaming changes reports.
            dimensions["differs"].append(
                {"parameter": dim["parameter"], "ga4Name": found.get("displayName"), "configName": dim["name"]}
            )
        else:
            dimensions["exists"].append(dim["parameter"])
    dimensions["notInConfig"] = sorted(p for p, _scope in current)
    result["customDimensions"] = compact(dimensions)
    return result


# --- CLI -------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ga4.py", description="Google Analytics Admin API, compact output."
    )
    parser.add_argument("--full", action="store_true", help="print raw API responses")
    parser.add_argument(
        "--dry-run", action="store_true", help="show what would change; reads, but sends no changes"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, run: Callable, help: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help)
        sub.set_defaults(run=run)
        return sub

    def with_property(sub: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sub.add_argument("--property", required=True, help="numeric property id (not G-...)")
        return sub

    command("accounts", cmd_accounts, "list accounts with their properties")
    command("properties", cmd_properties, "list properties in an account").add_argument(
        "--account", required=True, help="account id"
    )
    with_property(command("streams", cmd_streams, "list data streams (shows Measurement IDs)"))
    with_property(command("retention", cmd_retention, "show data retention"))
    with_property(command("key-events", cmd_key_events, "list key events"))
    with_property(command("dimensions", cmd_dimensions, "list custom dimensions"))

    sub = command("create-property", cmd_create_property, "create a property (returns the existing one if the name is taken)")
    sub.add_argument("--account", required=True, help="account id")
    sub.add_argument("--name", required=True, help="display name, e.g. the domain")
    sub.add_argument("--timezone", default="Europe/Stockholm")
    sub.add_argument("--currency", default="SEK")
    sub.add_argument("--industry", help="industry category, e.g. FOOD_AND_DRINK")

    sub = with_property(command("create-stream", cmd_create_stream, "create a web data stream (returns the existing one for the same URL)"))
    sub.add_argument("--url", required=True, help="site URL, e.g. https://www.example.se")
    sub.add_argument("--name", help="stream name (default: the URL's host)")

    sub = with_property(command("set-retention", cmd_set_retention, "set event data retention"))
    sub.add_argument("--months", type=int, choices=sorted(RETENTION), default=14)

    sub = with_property(command("add-key-event", cmd_add_key_event, "mark an event as a key event"))
    sub.add_argument("--event", required=True)
    sub.add_argument("--counting", choices=sorted(COUNTING), default="once-per-event")

    sub = with_property(command("add-dimension", cmd_add_dimension, "create a custom dimension"))
    sub.add_argument("--parameter", required=True, help="event parameter name, e.g. form_name")
    sub.add_argument("--name", required=True, help="display name in reports, e.g. Form name")
    sub.add_argument("--scope", choices=sorted(SCOPES_BY_NAME), default="event")
    sub.add_argument("--description")

    command("sync", cmd_sync, "make retention, key events and dimensions match tracking.json").add_argument(
        "--config", required=True, help="path to the site's tracking.json"
    )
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
