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

Examples:
  uv run gtm.py accounts
  uv run gtm.py containers --account 6001234567
  uv run gtm.py workspaces --account 6001234567 --container 123456789
"""

from __future__ import annotations

import argparse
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


# --- Commands ----------------------------------------------------------------


def bare_id(value: str) -> str:
    """Accepts `123` or a resource path like `accounts/1/containers/123`."""
    return value.rstrip("/").split("/")[-1]


def cmd_accounts(service, args) -> Any:
    items = list_all(service.accounts().list, "account")
    return items if args.full else [pick(i, FIELDS["account"]) for i in items]


def cmd_containers(service, args) -> Any:
    parent = f"accounts/{bare_id(args.account)}"
    items = list_all(service.accounts().containers().list, "container", parent=parent)
    return items if args.full else [pick(i, FIELDS["container"]) for i in items]


def cmd_workspaces(service, args) -> Any:
    parent = f"accounts/{bare_id(args.account)}/containers/{bare_id(args.container)}"
    items = list_all(
        service.accounts().containers().workspaces().list, "workspace", parent=parent
    )
    return items if args.full else [pick(i, FIELDS["workspace"]) for i in items]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gtm.py", description="Google Tag Manager API v2, compact output."
    )
    parser.add_argument("--full", action="store_true", help="print raw API responses")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("accounts", help="list GTM accounts").set_defaults(run=cmd_accounts)

    containers = commands.add_parser("containers", help="list containers in an account")
    containers.add_argument("--account", required=True, help="account id")
    containers.set_defaults(run=cmd_containers)

    workspaces = commands.add_parser("workspaces", help="list workspaces in a container")
    workspaces.add_argument("--account", required=True, help="account id")
    workspaces.add_argument("--container", required=True, help="container id (not GTM-XXXX)")
    workspaces.set_defaults(run=cmd_workspaces)

    return parser


def is_http_error(error: Exception) -> bool:
    # googleapiclient.errors.HttpError, checked by shape so tests need no Google libraries.
    return hasattr(error, "resp") and hasattr(error, "content")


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
