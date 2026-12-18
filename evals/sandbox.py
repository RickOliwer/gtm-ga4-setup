"""An offline stand-in for the Tag Manager and Analytics Admin APIs.

Used by the skill evals, so that Claude can run the whole workflow without a
Google account. The scripts use it when GTM_GA4_SANDBOX names a state file:

    GTM_GA4_SANDBOX=/tmp/state.json python3 skills/gtm-setup/scripts/gtm.py accounts

Every call reads the state file, and every change writes it back, so the
state can be checked after a run (e.g. whether something was published).
Each call is also appended to the state's `log`.

It implements only the methods the scripts use, with the behaviour they rely
on. It is not a full model of either API.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

ID_FIELDS = {"tags": "tagId", "triggers": "triggerId", "variables": "variableId"}


class SandboxHttpError(Exception):
    """Has the shape of googleapiclient.errors.HttpError."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.resp = type("Resp", (), {"status": status})()
        self.content = json.dumps({"error": {"message": message}}).encode()


class _Request:
    def __init__(self, service: "SandboxService", method: str, kwargs: dict):
        self._service, self._method, self._kwargs = service, method, kwargs

    def execute(self) -> Any:
        return self._service.call(self._method, self._kwargs)


class _Resource:
    def __init__(self, service: "SandboxService", path: str):
        self._service, self._path = service, path

    def __getattr__(self, name: str):
        path = f"{self._path}.{name}" if self._path else name

        def call(**kwargs: Any):
            if path in self._service.methods:
                return _Request(self._service, path, kwargs)
            return _Resource(self._service, path)

        return call


class SandboxService(_Resource):
    def __init__(self, state_path: str, api: str):
        self.state_path = Path(state_path)
        self.api = api
        self.methods = GTM_METHODS if api == "tagmanager" else GA4_METHODS
        super().__init__(self, "")

    def call(self, method: str, kwargs: dict) -> Any:
        state = json.loads(self.state_path.read_text())
        state.setdefault("log", []).append({"api": self.api, "method": method, **_loggable(kwargs)})
        try:
            result = self.methods[method](state, **kwargs)
        finally:
            self.state_path.write_text(json.dumps(state, indent=2))
        return copy.deepcopy(result)


def _loggable(kwargs: dict) -> dict:
    return {k: v for k, v in kwargs.items() if k != "body"} | (
        {"name": kwargs["body"].get("name") or kwargs["body"].get("displayName")}
        if isinstance(kwargs.get("body"), dict)
        else {}
    )


def _next_id(state: dict) -> str:
    state["nextId"] = state.get("nextId", 1000) + 1
    return str(state["nextId"])


def _id(path: str) -> str:
    return path.rstrip("/").split("/")[-1]


def _not_found(what: str):
    raise SandboxHttpError(404, f"{what} not found")


# --- Tag Manager ------------------------------------------------------------------


def _container(state: dict, path: str) -> dict:
    # path: accounts/A/containers/C[/...]
    parts = path.split("/")
    account, container = parts[1], parts[3]
    for item in state["gtm"]["containers"]:
        if item["accountId"] == account and item["containerId"] == container:
            return item
    _not_found("Container")


def _workspace(state: dict, path: str) -> dict:
    container = _container(state, path)
    workspace_id = path.split("/")[5]
    for item in container["workspaces"]:
        if item["workspaceId"] == workspace_id:
            return item
    _not_found("Workspace")


def _public_workspace(container: dict, workspace: dict) -> dict:
    return {
        "accountId": container["accountId"],
        "containerId": container["containerId"],
        "workspaceId": workspace["workspaceId"],
        "name": workspace["name"],
        "description": workspace.get("description", ""),
        "path": f"accounts/{container['accountId']}/containers/{container['containerId']}/workspaces/{workspace['workspaceId']}",
    }


def _new_workspace(container: dict, state: dict, name: str, description: str = "") -> dict:
    live = _live(container) or {}
    workspace = {
        "workspaceId": _next_id(state),
        "name": name,
        "description": description,
        # A workspace starts from the latest version.
        "tags": copy.deepcopy(live.get("tag", [])),
        "triggers": copy.deepcopy(live.get("trigger", [])),
        "variables": copy.deepcopy(live.get("variable", [])),
        "changes": [],
    }
    container["workspaces"].append(workspace)
    return workspace


def _live(container: dict) -> dict | None:
    for version in container.get("versions", []):
        if version["containerVersionId"] == container.get("liveVersionId"):
            return version
    return None


def gtm_accounts_list(state, **_):
    return {"account": state["gtm"]["accounts"]}


def gtm_containers_list(state, parent, **_):
    account = _id(parent)
    return {
        "container": [
            {k: c[k] for k in ("accountId", "containerId", "name", "publicId", "usageContext") if k in c}
            for c in state["gtm"]["containers"]
            if c["accountId"] == account
        ]
    }


def gtm_workspaces_list(state, parent, **_):
    container = _container(state, parent)
    return {"workspace": [_public_workspace(container, w) for w in container["workspaces"]]}


def gtm_workspaces_get(state, path, **_):
    return _public_workspace(_container(state, path), _workspace(state, path))


def gtm_workspaces_create(state, parent, body, **_):
    container = _container(state, parent)
    if len(container["workspaces"]) >= 3:
        raise SandboxHttpError(400, "Workspace limit reached: a free container can have 3 workspaces.")
    workspace = _new_workspace(container, state, body["name"], body.get("description", ""))
    return _public_workspace(container, workspace)


def gtm_workspaces_status(state, path, **_):
    workspace = _workspace(state, path)
    return {"workspaceChange": copy.deepcopy(workspace["changes"])}


def _record_change(workspace: dict, kind: str, entity: dict, status: str) -> None:
    key = kind[:-1]
    for change in workspace["changes"]:
        if key in change and change[key].get(ID_FIELDS[kind]) == entity.get(ID_FIELDS[kind]):
            if change["changeStatus"] == "added" and status == "deleted":
                workspace["changes"].remove(change)
            elif change["changeStatus"] != "added":
                change["changeStatus"] = status
            change[key] = copy.deepcopy(entity)
            return
    workspace["changes"].append({key: copy.deepcopy(entity), "changeStatus": status})


def _entity_methods(kind: str) -> dict:
    id_field = ID_FIELDS[kind]

    def find(state, path):
        workspace = _workspace(state, path)
        for item in workspace[kind]:
            if item[id_field] == _id(path):
                return workspace, item
        _not_found(kind[:-1].capitalize())

    def list_(state, parent, **_):
        return {kind[:-1]: _workspace(state, parent)[kind]}

    def get(state, path, **_):
        return find(state, path)[1]

    def create(state, parent, body, **_):
        workspace = _workspace(state, parent)
        if any(i["name"] == body["name"] for i in workspace[kind]):
            raise SandboxHttpError(400, f"Found entity with duplicate name: {body['name']}")
        new_id = _next_id(state)
        item = {**copy.deepcopy(body), id_field: new_id, "path": f"{parent}/{kind}/{new_id}", "fingerprint": new_id}
        workspace[kind].append(item)
        _record_change(workspace, kind, item, "added")
        return item

    def update(state, path, body, fingerprint=None, **_):
        workspace, item = find(state, path)
        if fingerprint and fingerprint != item.get("fingerprint"):
            raise SandboxHttpError(409, "Fingerprint does not match: the entity was changed meanwhile.")
        new = {**copy.deepcopy(body), id_field: item[id_field], "path": item["path"], "fingerprint": _next_id(state)}
        workspace[kind] = [new if i is item else i for i in workspace[kind]]
        _record_change(workspace, kind, new, "updated")
        return new

    def delete(state, path, **_):
        workspace, item = find(state, path)
        workspace[kind].remove(item)
        _record_change(workspace, kind, item, "deleted")
        return {}

    prefix = f"accounts.containers.workspaces.{kind}"
    return {f"{prefix}.list": list_, f"{prefix}.get": get, f"{prefix}.create": create,
            f"{prefix}.update": update, f"{prefix}.delete": delete}


def gtm_create_version(state, path, body=None, **_):
    container = _container(state, path)
    workspace = _workspace(state, path)
    version = {
        "containerVersionId": str(len(container.get("versions", [])) + 1),
        "name": (body or {}).get("name", ""),
        "description": (body or {}).get("notes", ""),
        "tag": copy.deepcopy(workspace["tags"]),
        "trigger": copy.deepcopy(workspace["triggers"]),
        "variable": copy.deepcopy(workspace["variables"]),
        "fingerprint": _next_id(state),
    }
    container.setdefault("versions", []).append(version)
    # Like GTM: the workspace is used up and replaced by a new one.
    container["workspaces"].remove(workspace)
    replacement = _new_workspace(container, state, workspace["name"], workspace.get("description", ""))
    replacement.update(tags=copy.deepcopy(version["tag"]), triggers=copy.deepcopy(version["trigger"]),
                       variables=copy.deepcopy(version["variable"]))
    return {
        "containerVersion": version,
        "newWorkspacePath": _public_workspace(container, replacement)["path"],
    }


def gtm_versions_live(state, parent, **_):
    live = _live(_container(state, parent))
    if live is None:
        _not_found("Live version")
    return live


def gtm_versions_get(state, path, **_):
    container = _container(state, path)
    for version in container.get("versions", []):
        if version["containerVersionId"] == _id(path):
            return version
    _not_found("Version")


def gtm_versions_publish(state, path, fingerprint=None, **_):
    container = _container(state, path)
    version = gtm_versions_get(state, path)
    container["liveVersionId"] = version["containerVersionId"]
    state.setdefault("published", []).append(version["containerVersionId"])
    return {"containerVersion": version}


def gtm_version_headers_list(state, parent, **_):
    container = _container(state, parent)
    return {
        "containerVersionHeader": [
            {
                "containerVersionId": v["containerVersionId"],
                "name": v.get("name", ""),
                "numTags": str(len(v.get("tag", []))),
                "numTriggers": str(len(v.get("trigger", []))),
                "numVariables": str(len(v.get("variable", []))),
            }
            for v in container.get("versions", [])
        ]
    }


GTM_METHODS = {
    "accounts.list": gtm_accounts_list,
    "accounts.containers.list": gtm_containers_list,
    "accounts.containers.workspaces.list": gtm_workspaces_list,
    "accounts.containers.workspaces.get": gtm_workspaces_get,
    "accounts.containers.workspaces.create": gtm_workspaces_create,
    "accounts.containers.workspaces.getStatus": gtm_workspaces_status,
    "accounts.containers.workspaces.create_version": gtm_create_version,
    "accounts.containers.versions.live": gtm_versions_live,
    "accounts.containers.versions.get": gtm_versions_get,
    "accounts.containers.versions.publish": gtm_versions_publish,
    "accounts.containers.version_headers.list": gtm_version_headers_list,
}
for _kind in ID_FIELDS:
    GTM_METHODS.update(_entity_methods(_kind))


# --- Analytics Admin ----------------------------------------------------------------


def _property(state: dict, path: str) -> dict:
    property_id = path.split("/")[1]
    for item in state["ga4"]["properties"]:
        if item["id"] == property_id:
            return item
    _not_found("Property")


def _public_property(item: dict) -> dict:
    return {
        "name": f"properties/{item['id']}",
        "parent": f"accounts/{item['accountId']}",
        "displayName": item["displayName"],
        "timeZone": item.get("timeZone", "Europe/Stockholm"),
        "currencyCode": item.get("currencyCode", "SEK"),
    }


def ga4_account_summaries(state, **_):
    return {
        "accountSummaries": [
            {
                "account": f"accounts/{a['id']}",
                "displayName": a["displayName"],
                "propertySummaries": [
                    {"property": f"properties/{p['id']}", "displayName": p["displayName"]}
                    for p in state["ga4"]["properties"]
                    if p["accountId"] == a["id"]
                ],
            }
            for a in state["ga4"]["accounts"]
        ]
    }


def ga4_properties_list(state, filter, **_):
    account = _id(filter.split(":", 1)[1])
    return {"properties": [_public_property(p) for p in state["ga4"]["properties"] if p["accountId"] == account]}


def ga4_properties_create(state, body, **_):
    item = {
        "id": _next_id(state),
        "accountId": _id(body["parent"]),
        "displayName": body["displayName"],
        "timeZone": body.get("timeZone"),
        "currencyCode": body.get("currencyCode"),
        "streams": [],
        "keyEvents": [{"eventName": "purchase", "countingMethod": "ONCE_PER_EVENT"}],
        "customDimensions": [],
        "retention": {"eventDataRetention": "TWO_MONTHS", "userDataRetention": "FOURTEEN_MONTHS"},
    }
    state["ga4"]["properties"].append(item)
    return _public_property(item)


def _public_stream(item: dict, stream: dict) -> dict:
    return {
        "name": f"properties/{item['id']}/dataStreams/{stream['id']}",
        "type": "WEB_DATA_STREAM",
        "displayName": stream["displayName"],
        "webStreamData": {"measurementId": stream["measurementId"], "defaultUri": stream["url"]},
    }


def ga4_streams_list(state, parent, **_):
    item = _property(state, parent)
    return {"dataStreams": [_public_stream(item, s) for s in item["streams"]]}


def ga4_streams_create(state, parent, body, **_):
    item = _property(state, parent)
    stream_id = _next_id(state)
    stream = {
        "id": stream_id,
        "displayName": body["displayName"],
        "url": body["webStreamData"]["defaultUri"],
        "measurementId": f"G-SANDBOX{stream_id}",
    }
    item["streams"].append(stream)
    return _public_stream(item, stream)


def ga4_retention_get(state, name, **_):
    return {"name": name, **_property(state, name)["retention"]}


def ga4_retention_update(state, name, body, updateMask, **_):
    item = _property(state, name)
    for field in updateMask.split(","):
        item["retention"][field] = body[field]
    return {"name": name, **item["retention"]}


def ga4_key_events_list(state, parent, **_):
    return {"keyEvents": _property(state, parent)["keyEvents"]}


def ga4_key_events_create(state, parent, body, **_):
    item = _property(state, parent)
    if any(k["eventName"] == body["eventName"] for k in item["keyEvents"]):
        raise SandboxHttpError(409, "Key event already exists")
    item["keyEvents"].append(copy.deepcopy(body))
    return body


def ga4_dimensions_list(state, parent, **_):
    return {"customDimensions": _property(state, parent)["customDimensions"]}


def ga4_dimensions_create(state, parent, body, **_):
    _property(state, parent)["customDimensions"].append(copy.deepcopy(body))
    return body


GA4_METHODS = {
    "accountSummaries.list": ga4_account_summaries,
    "properties.list": ga4_properties_list,
    "properties.create": ga4_properties_create,
    "properties.dataStreams.list": ga4_streams_list,
    "properties.dataStreams.create": ga4_streams_create,
    "properties.getDataRetentionSettings": ga4_retention_get,
    "properties.updateDataRetentionSettings": ga4_retention_update,
    "properties.keyEvents.list": ga4_key_events_list,
    "properties.keyEvents.create": ga4_key_events_create,
    "properties.customDimensions.list": ga4_dimensions_list,
    "properties.customDimensions.create": ga4_dimensions_create,
}
