import contextlib
import datetime
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from fakes import FakeHttpError, FakeService, load_script

gtm = load_script("gtm-setup", "gtm")


def run(argv, service):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gtm.main(argv, service=service)
    return code, out.getvalue(), err.getvalue()


class ListCommands(unittest.TestCase):
    def test_accounts_prints_only_id_and_name(self):
        service = FakeService(
            {
                "accounts.list": [
                    {
                        "account": [
                            {
                                "accountId": "6001",
                                "name": "Capace",
                                "path": "accounts/6001",
                                "fingerprint": "1700000000000",
                                "tagManagerUrl": "https://tagmanager.google.com/#/admin/accounts/6001",
                            }
                        ]
                    }
                ]
            }
        )
        code, out, _ = run(["accounts"], service)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [{"accountId": "6001", "name": "Capace"}])

    def test_full_prints_the_raw_response(self):
        raw = {"accountId": "6001", "name": "Capace", "fingerprint": "1"}
        service = FakeService({"accounts.list": [{"account": [raw]}]})
        _, out, _ = run(["--full", "accounts"], service)
        self.assertEqual(json.loads(out), [raw])

    def test_containers_follows_every_page(self):
        service = FakeService(
            {
                "accounts.containers.list": [
                    {
                        "container": [{"containerId": "1", "name": "A", "publicId": "GTM-AAA"}],
                        "nextPageToken": "next",
                    },
                    {"container": [{"containerId": "2", "name": "B", "publicId": "GTM-BBB"}]},
                ]
            }
        )
        code, out, _ = run(["containers", "--account", "accounts/6001"], service)
        self.assertEqual(code, 0)
        self.assertEqual([c["publicId"] for c in json.loads(out)], ["GTM-AAA", "GTM-BBB"])
        self.assertEqual(
            service.calls,
            [
                ("accounts.containers.list", {"parent": "accounts/6001"}),
                ("accounts.containers.list", {"parent": "accounts/6001", "pageToken": "next"}),
            ],
        )

    def test_workspaces_uses_the_container_path(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.list": [
                    {"workspace": [{"workspaceId": "3", "name": "Default Workspace", "description": ""}]}
                ]
            }
        )
        _, out, _ = run(["workspace", "list", "--account", "6001", "--container", "42"], service)
        self.assertEqual(json.loads(out), [{"workspaceId": "3", "name": "Default Workspace"}])
        self.assertEqual(service.calls[0][1], {"parent": "accounts/6001/containers/42"})

    def test_empty_list(self):
        service = FakeService({"accounts.list": [{}]})
        _, out, _ = run(["accounts"], service)
        self.assertEqual(json.loads(out), [])


class Errors(unittest.TestCase):
    def test_api_error_is_short_and_has_a_hint(self):
        service = FakeService({"accounts.list": [FakeHttpError(403, "Insufficient permissions")]})
        code, out, err = run(["accounts"], service)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        error = json.loads(err)["error"]
        self.assertEqual(error["status"], 403)
        self.assertEqual(error["message"], "Insufficient permissions")
        self.assertIn("service account", error["hint"])

    def test_missing_credentials_variable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, err = run(["accounts"], None)
        self.assertEqual(code, 2)
        self.assertIn("GOOGLE_APPLICATION_CREDENTIALS is not set", json.loads(err)["error"])

    def test_credentials_path_is_never_printed(self):
        secret_path = "/home/someone/secret-key-file.json"
        with mock.patch.dict(os.environ, {"GOOGLE_APPLICATION_CREDENTIALS": secret_path}):
            code, out, err = run(["accounts"], None)
        self.assertEqual(code, 2)
        self.assertNotIn(secret_path, out + err)


WS = "accounts/6001/containers/42/workspaces/7"
CONTAINER = ["--account", "6001", "--container", "42"]
IN_WS = CONTAINER + ["--workspace", "7"]
OWN_WORKSPACE = {"workspaceId": "7", "name": "claude-2026-12-17", "path": WS}
WRITES = (".create", ".update", ".delete", ".create_version", ".publish")


def write_paths(service):
    return [path for path, _ in service.calls if path.endswith(WRITES)]


GA4_TAG = {
    "tagId": "10",
    "name": "GA4 - generate_lead",
    "type": "gaawe",
    "path": f"{WS}/tags/10",
    "fingerprint": "111",
    "firingTriggerId": ["20"],
    "parameter": [
        {"type": "template", "key": "eventName", "value": "generate_lead"},
        {"type": "template", "key": "measurementIdOverride", "value": "G-ABC123"},
        {
            "type": "list",
            "key": "eventSettingsTable",
            "list": [
                {
                    "type": "map",
                    "map": [
                        {"type": "template", "key": "parameter", "value": "form_name"},
                        {"type": "template", "key": "parameterValue", "value": "{{DLV - form_name}}"},
                    ],
                }
            ],
        },
    ],
    "consentSettings": {
        "consentStatus": "needed",
        "consentType": {"type": "list", "list": [{"type": "template", "value": "analytics_storage"}]},
    },
}


class Workspaces(unittest.TestCase):
    def test_create_uses_a_dated_name(self):
        service = FakeService({"accounts.containers.workspaces.list": [{}], "accounts.containers.workspaces.create": OWN_WORKSPACE})
        code, out, _ = run(["workspace", "create"] + CONTAINER, service)
        self.assertEqual(code, 0)
        body = service.calls[-1][1]["body"]
        self.assertEqual(body, {"name": f"claude-{datetime.date.today().isoformat()}"})
        self.assertEqual(json.loads(out)["workspaceId"], "7")

    def test_create_returns_an_existing_workspace_with_the_same_name(self):
        service = FakeService({"accounts.containers.workspaces.list": [{"workspace": [OWN_WORKSPACE]}]})
        _, out, _ = run(["workspace", "create", "--name", "claude-2026-12-17"] + CONTAINER, service)
        self.assertTrue(json.loads(out)["existing"])
        self.assertEqual(write_paths(service), [])

    def test_status_lists_changes_by_name(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.getStatus": {
                    "workspaceChange": [
                        {"tag": {"name": "GA4 - generate_lead"}, "changeStatus": "added"},
                        {"builtInVariable": {"type": "event"}, "changeStatus": "added"},
                        {"trigger": {"name": "Old"}, "changeStatus": "deleted"},
                    ]
                }
            }
        )
        _, out, _ = run(["workspace", "status"] + IN_WS, service)
        self.assertEqual(
            json.loads(out),
            {
                "changes": [
                    {"kind": "tag", "name": "GA4 - generate_lead", "change": "added"},
                    {"kind": "builtInVariable", "name": "event", "change": "added"},
                    {"kind": "trigger", "name": "Old", "change": "deleted"},
                ]
            },
        )

    def test_ids_can_come_from_tracking_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
            json.dump({"gtm": {"accountId": "6001", "containerId": "42"}}, file)
        self.addCleanup(os.unlink, file.name)
        service = FakeService({"accounts.containers.workspaces.list": [{}]})
        run(["workspace", "list", "--config", file.name], service)
        self.assertEqual(service.calls[0][1], {"parent": "accounts/6001/containers/42"})

    def test_public_container_id_is_refused(self):
        code, _, err = run(["workspace", "list", "--account", "6001", "--container", "GTM-ABC123"], FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("numeric containerId", json.loads(err)["error"])


class Entities(unittest.TestCase):
    def test_list_is_compact_and_shows_consent(self):
        service = FakeService({"accounts.containers.workspaces.tags.list": [{"tag": [GA4_TAG]}]})
        _, out, _ = run(["tag", "list"] + IN_WS, service)
        self.assertEqual(
            json.loads(out),
            [{"id": "10", "name": "GA4 - generate_lead", "type": "gaawe", "firing": ["20"], "consent": ["analytics_storage"]}],
        )

    def test_get_by_name_flattens_parameters(self):
        service = FakeService({"accounts.containers.workspaces.tags.list": [{"tag": [GA4_TAG]}]})
        _, out, _ = run(["tag", "get", "--name", "GA4 - generate_lead"] + IN_WS, service)
        self.assertEqual(
            json.loads(out)["params"],
            {
                "eventName": "generate_lead",
                "measurementIdOverride": "G-ABC123",
                "eventSettingsTable": [{"parameter": "form_name", "parameterValue": "{{DLV - form_name}}"}],
            },
        )

    def test_trigger_conditions_are_readable(self):
        trigger = {
            "triggerId": "20",
            "name": "Event - generate_lead",
            "type": "customEvent",
            "customEventFilter": [
                {
                    "type": "equals",
                    "parameter": [
                        {"type": "template", "key": "arg0", "value": "{{_event}}"},
                        {"type": "template", "key": "arg1", "value": "generate_lead"},
                    ],
                }
            ],
        }
        service = FakeService({"accounts.containers.workspaces.triggers.list": [{"trigger": [trigger]}]})
        _, out, _ = run(["trigger", "list"] + IN_WS, service)
        self.assertEqual(json.loads(out)[0]["conditions"], ["{{_event}} equals generate_lead"])

    def test_create_in_own_workspace(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.get": OWN_WORKSPACE,
                "accounts.containers.workspaces.variables.list": [{}],
                "accounts.containers.workspaces.variables.create": {"variableId": "30", "name": "DLV - form_name", "type": "v"},
            }
        )
        body = {"name": "DLV - form_name", "type": "v", "parameter": [{"type": "template", "key": "name", "value": "form_name"}]}
        code, out, _ = run(["variable", "create", "--json", json.dumps(body)] + IN_WS, service)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["id"], "30")
        self.assertEqual(service.calls[-1], ("accounts.containers.workspaces.variables.create", {"parent": WS, "body": body}))

    def test_default_workspace_is_refused(self):
        service = FakeService({"accounts.containers.workspaces.get": {"workspaceId": "7", "name": "Default Workspace"}})
        code, _, err = run(["tag", "create", "--json", '{"name": "x", "type": "html"}'] + IN_WS, service)
        self.assertEqual(code, 2)
        self.assertIn("Default Workspace", json.loads(err)["error"])
        self.assertEqual(write_paths(service), [])

    def test_default_workspace_allowed_when_asked(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.get": {"workspaceId": "7", "name": "Default Workspace"},
                "accounts.containers.workspaces.tags.list": [{}],
                "accounts.containers.workspaces.tags.create": {"tagId": "1", "name": "x", "type": "html"},
            }
        )
        code, _, _ = run(["--allow-default-workspace", "tag", "create", "--json", '{"name": "x", "type": "html"}'] + IN_WS, service)
        self.assertEqual(code, 0)

    def test_create_refuses_a_duplicate_name(self):
        service = FakeService(
            {"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.tags.list": [{"tag": [GA4_TAG]}]}
        )
        code, _, err = run(["tag", "create", "--json", json.dumps({"name": GA4_TAG["name"], "type": "gaawe"})] + IN_WS, service)
        self.assertEqual(code, 2)
        self.assertIn("Use update", json.loads(err)["error"])

    def test_create_dry_run_sends_nothing(self):
        service = FakeService({"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.tags.list": [{}]})
        _, out, _ = run(["--dry-run", "tag", "create", "--json", '{"name": "x", "type": "html"}'] + IN_WS, service)
        self.assertTrue(json.loads(out)["dryRun"])
        self.assertEqual(write_paths(service), [])

    def test_update_changes_only_the_given_fields(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.get": OWN_WORKSPACE,
                "accounts.containers.workspaces.tags.get": GA4_TAG,
                "accounts.containers.workspaces.tags.update": {**GA4_TAG, "paused": True},
            }
        )
        code, out, _ = run(["tag", "update", "--id", "10", "--json", '{"paused": true}'] + IN_WS, service)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["paused"])
        method, kwargs = service.calls[-1]
        self.assertEqual(method, "accounts.containers.workspaces.tags.update")
        self.assertEqual(kwargs["fingerprint"], "111")
        self.assertEqual(kwargs["body"], {**GA4_TAG, "paused": True})

    def test_update_dry_run(self):
        service = FakeService({"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.tags.get": GA4_TAG})
        _, out, _ = run(["--dry-run", "tag", "update", "--id", "10", "--json", '{"paused": true}'] + IN_WS, service)
        self.assertEqual(json.loads(out)["changes"], {"paused": True})
        self.assertEqual(write_paths(service), [])

    def test_delete_by_name(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.get": OWN_WORKSPACE,
                "accounts.containers.workspaces.tags.list": [{"tag": [GA4_TAG]}],
                "accounts.containers.workspaces.tags.delete": {},
            }
        )
        _, out, _ = run(["tag", "delete", "--name", "GA4 - generate_lead"] + IN_WS, service)
        self.assertEqual(json.loads(out)["deleted"]["id"], "10")
        self.assertEqual(service.calls[-1], ("accounts.containers.workspaces.tags.delete", {"path": f"{WS}/tags/10"}))

    def test_bad_json(self):
        code, _, err = run(["tag", "create", "--json", "{nope"] + IN_WS, FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", json.loads(err)["error"])


STATUS_WITH_CHANGES = {"workspaceChange": [{"tag": {"name": "GA4 - generate_lead"}, "changeStatus": "added"}]}


class Versions(unittest.TestCase):
    def test_create_shows_the_changes_and_does_not_publish(self):
        service = FakeService(
            {
                "accounts.containers.workspaces.get": OWN_WORKSPACE,
                "accounts.containers.workspaces.getStatus": STATUS_WITH_CHANGES,
                "accounts.containers.workspaces.create_version": {
                    "containerVersion": {"containerVersionId": "5", "name": "GA4 events", "tag": [GA4_TAG]},
                    "newWorkspacePath": "accounts/6001/containers/42/workspaces/8",
                },
            }
        )
        code, out, _ = run(["version", "create", "--name", "GA4 events", "--notes", "First events"] + IN_WS, service)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            {
                "version": {"id": "5", "name": "GA4 events", "tags": 1},
                "changes": [{"kind": "tag", "name": "GA4 - generate_lead", "change": "added"}],
                "newWorkspaceId": "8",
                "published": False,
            },
        )
        self.assertNotIn("accounts.containers.versions.publish", [p for p, _ in service.calls])
        self.assertEqual(service.calls[-1][1]["body"], {"name": "GA4 events", "notes": "First events"})

    def test_create_refuses_an_empty_workspace(self):
        service = FakeService({"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.getStatus": {}})
        code, _, err = run(["version", "create", "--name", "x"] + IN_WS, service)
        self.assertEqual(code, 2)
        self.assertIn("no changes", json.loads(err)["error"])

    def test_create_refuses_merge_conflicts(self):
        status = {**STATUS_WITH_CHANGES, "mergeConflict": [{}]}
        service = FakeService({"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.getStatus": status})
        code, _, err = run(["version", "create", "--name", "x"] + IN_WS, service)
        self.assertEqual(code, 2)
        self.assertIn("merge conflicts", json.loads(err)["error"])
        self.assertEqual(write_paths(service), [])

    def test_create_dry_run_shows_the_summary(self):
        service = FakeService({"accounts.containers.workspaces.get": OWN_WORKSPACE, "accounts.containers.workspaces.getStatus": STATUS_WITH_CHANGES})
        _, out, _ = run(["--dry-run", "version", "create", "--name", "x"] + IN_WS, service)
        self.assertEqual(json.loads(out)["changes"][0]["name"], "GA4 - generate_lead")
        self.assertEqual(write_paths(service), [])

    def test_list_marks_the_live_version_and_hides_deleted(self):
        service = FakeService(
            {
                "accounts.containers.version_headers.list": [
                    {
                        "containerVersionHeader": [
                            {"containerVersionId": "4", "name": "Old", "numTags": "2"},
                            {"containerVersionId": "3", "name": "Gone", "deleted": True},
                            {"containerVersionId": "5", "name": "GA4 events", "numTags": "3"},
                        ]
                    }
                ],
                "accounts.containers.versions.live": {"containerVersionId": "4"},
            }
        )
        _, out, _ = run(["version", "list"] + CONTAINER, service)
        self.assertEqual(
            json.loads(out),
            [{"id": "4", "name": "Old", "tags": "2", "live": True}, {"id": "5", "name": "GA4 events", "tags": "3"}],
        )


class Publish(unittest.TestCase):
    def service(self, live=None):
        return FakeService(
            {
                "accounts.containers.versions.live": live or {"containerVersionId": "4", "name": "Old"},
                "accounts.containers.versions.get": {"containerVersionId": "5", "name": "GA4 events", "fingerprint": "999"},
                "accounts.containers.versions.publish": {"containerVersion": {"containerVersionId": "5", "name": "GA4 events"}},
            }
        )

    def test_refuses_without_a_matching_confirm(self):
        service = self.service()
        code, out, err = run(["publish", "--version", "5", "--confirm", "4"] + CONTAINER, service)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("Ask the user first", json.loads(err)["error"])
        self.assertEqual(service.calls, [])

    def test_confirm_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                gtm.main(["publish", "--version", "5"] + CONTAINER, service=self.service())

    def test_publishes_and_names_the_previous_live_version(self):
        service = self.service()
        code, out, _ = run(["publish", "--version", "5", "--confirm", "5"] + CONTAINER, service)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            {"published": {"id": "5", "name": "GA4 events"}, "previousLive": {"id": "4", "name": "Old"}},
        )
        self.assertEqual(
            service.calls[-1],
            ("accounts.containers.versions.publish", {"path": "accounts/6001/containers/42/versions/5", "fingerprint": "999"}),
        )

    def test_dry_run_does_not_publish(self):
        service = self.service()
        _, out, _ = run(["--dry-run", "publish", "--version", "5", "--confirm", "5"] + CONTAINER, service)
        self.assertEqual(json.loads(out)["wouldPublish"]["id"], "5")
        self.assertEqual(write_paths(service), [])

    def test_already_live(self):
        service = self.service(live={"containerVersionId": "5", "name": "GA4 events"})
        _, out, _ = run(["publish", "--version", "5", "--confirm", "5"] + CONTAINER, service)
        self.assertIn("alreadyLive", json.loads(out))
        self.assertEqual(write_paths(service), [])

    def test_first_publish_of_a_container(self):
        service = self.service()
        service.responses["accounts.containers.versions.live"] = FakeHttpError(404, "Not found")
        _, out, _ = run(["publish", "--version", "5", "--confirm", "5"] + CONTAINER, service)
        self.assertEqual(json.loads(out), {"published": {"id": "5", "name": "GA4 events"}})


if __name__ == "__main__":
    unittest.main()
