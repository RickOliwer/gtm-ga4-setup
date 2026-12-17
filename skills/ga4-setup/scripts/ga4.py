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

Examples:
  uv run ga4.py accounts
  uv run ga4.py properties --account 123456789
  uv run ga4.py streams --property 987654321
"""

from __future__ import annotations

import argparse
import json
import os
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


def build_service():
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


# --- Commands ----------------------------------------------------------------


def bare_id(value: str) -> str:
    """Accepts `123` or a resource path like `properties/123`."""
    return value.rstrip("/").split("/")[-1]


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
    items = list_all(
        service.properties().dataStreams().list,
        "dataStreams",
        parent=f"properties/{bare_id(args.property)}",
        pageSize=200,
    )
    return items if args.full else [short_stream(i) for i in items]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ga4.py", description="Google Analytics Admin API, compact output."
    )
    parser.add_argument("--full", action="store_true", help="print raw API responses")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser(
        "accounts", help="list GA4 accounts with their properties"
    ).set_defaults(run=cmd_accounts)

    properties = commands.add_parser("properties", help="list properties in an account")
    properties.add_argument("--account", required=True, help="account id")
    properties.set_defaults(run=cmd_properties)

    streams = commands.add_parser("streams", help="list data streams in a property")
    streams.add_argument("--property", required=True, help="property id")
    streams.set_defaults(run=cmd_streams)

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
