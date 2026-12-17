import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeHttpError, FakeService, load_script

ga4 = load_script("ga4-setup", "ga4")
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "tracking.json").read_text())


def run(argv, service):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ga4.main(argv, service=service)
    return code, out.getvalue(), err.getvalue()


class ListCommands(unittest.TestCase):
    def test_accounts_include_their_properties(self):
        service = FakeService(
            {
                "accountSummaries.list": [
                    {
                        "accountSummaries": [
                            {
                                "name": "accountSummaries/111",
                                "account": "accounts/111",
                                "displayName": "Capace",
                                "propertySummaries": [
                                    {
                                        "property": "properties/222",
                                        "displayName": "dinvinguide.se",
                                        "propertyType": "PROPERTY_TYPE_ORDINARY",
                                        "parent": "accounts/111",
                                    }
                                ],
                            },
                            {"account": "accounts/333", "displayName": "Empty account"},
                        ]
                    }
                ]
            }
        )
        code, out, _ = run(["accounts"], service)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            [
                {"id": "111", "name": "Capace", "properties": [{"id": "222", "name": "dinvinguide.se"}]},
                {"id": "333", "name": "Empty account"},
            ],
        )

    def test_properties_filters_by_account(self):
        service = FakeService(
            {
                "properties.list": [
                    {
                        "properties": [
                            {
                                "name": "properties/222",
                                "displayName": "dinvinguide.se",
                                "timeZone": "Europe/Stockholm",
                                "currencyCode": "SEK",
                                "createTime": "2024-01-01T00:00:00Z",
                                "serviceLevel": "GOOGLE_ANALYTICS_STANDARD",
                            }
                        ]
                    }
                ]
            }
        )
        _, out, _ = run(["properties", "--account", "accounts/111"], service)
        self.assertEqual(
            json.loads(out),
            [{"id": "222", "name": "dinvinguide.se", "timeZone": "Europe/Stockholm", "currency": "SEK"}],
        )
        self.assertEqual(service.calls[0][1]["filter"], "parent:accounts/111")

    def test_streams_show_the_measurement_id(self):
        service = FakeService(
            {
                "properties.dataStreams.list": [
                    {
                        "dataStreams": [
                            {
                                "name": "properties/222/dataStreams/444",
                                "type": "WEB_DATA_STREAM",
                                "displayName": "Web",
                                "webStreamData": {
                                    "measurementId": "G-ABC123",
                                    "firebaseAppId": "x",
                                    "defaultUri": "https://dinvinguide.se",
                                },
                            }
                        ],
                        "nextPageToken": "p2",
                    },
                    {"dataStreams": []},
                ]
            }
        )
        _, out, _ = run(["streams", "--property", "222"], service)
        self.assertEqual(
            json.loads(out),
            [
                {
                    "id": "444",
                    "name": "Web",
                    "type": "WEB_DATA_STREAM",
                    "measurementId": "G-ABC123",
                    "url": "https://dinvinguide.se",
                }
            ],
        )
        self.assertEqual(len(service.calls), 2)
        self.assertEqual(service.calls[0][1]["parent"], "properties/222")


class Errors(unittest.TestCase):
    def test_api_error_is_short_and_has_a_hint(self):
        service = FakeService({"accountSummaries.list": [FakeHttpError(403, "The caller does not have permission")]})
        code, out, err = run(["accounts"], service)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Editor", json.loads(err)["error"]["hint"])

    def test_missing_credentials_variable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _, err = run(["accounts"], None)
        self.assertEqual(code, 2)
        self.assertIn("GOOGLE_APPLICATION_CREDENTIALS is not set", json.loads(err)["error"])


def write_paths(service):
    return [path for path, _ in service.calls if path.endswith((".create", ".updateDataRetentionSettings"))]


class CreateProperty(unittest.TestCase):
    def test_creates_with_swedish_defaults(self):
        service = FakeService(
            {
                "properties.list": [{}],
                "properties.create": {
                    "name": "properties/222",
                    "displayName": "example.se",
                    "timeZone": "Europe/Stockholm",
                    "currencyCode": "SEK",
                },
            }
        )
        code, out, _ = run(["create-property", "--account", "111", "--name", "example.se"], service)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["id"], "222")
        body = service.calls[-1][1]["body"]
        self.assertEqual(
            body,
            {"parent": "accounts/111", "displayName": "example.se", "timeZone": "Europe/Stockholm", "currencyCode": "SEK"},
        )

    def test_returns_the_existing_property_with_the_same_name(self):
        service = FakeService(
            {"properties.list": [{"properties": [{"name": "properties/222", "displayName": "example.se"}]}]}
        )
        _, out, _ = run(["create-property", "--account", "111", "--name", "example.se"], service)
        self.assertEqual(json.loads(out), {"existing": True, "id": "222", "name": "example.se"})
        self.assertEqual(write_paths(service), [])

    def test_dry_run_sends_nothing(self):
        service = FakeService({"properties.list": [{}]})
        _, out, _ = run(["--dry-run", "create-property", "--account", "111", "--name", "example.se"], service)
        result = json.loads(out)
        self.assertTrue(result["dryRun"])
        self.assertEqual(result["wouldCall"], "properties.create")
        self.assertEqual(write_paths(service), [])


class CreateStream(unittest.TestCase):
    def test_returns_the_measurement_id(self):
        service = FakeService(
            {
                "properties.dataStreams.list": [{}],
                "properties.dataStreams.create": {
                    "name": "properties/222/dataStreams/444",
                    "type": "WEB_DATA_STREAM",
                    "displayName": "www.example.se",
                    "webStreamData": {"measurementId": "G-ABC123", "defaultUri": "https://www.example.se"},
                },
            }
        )
        _, out, _ = run(["create-stream", "--property", "222", "--url", "https://www.example.se/"], service)
        self.assertEqual(json.loads(out)["measurementId"], "G-ABC123")
        body = service.calls[-1][1]["body"]
        self.assertEqual(body["displayName"], "www.example.se")
        self.assertEqual(body["type"], "WEB_DATA_STREAM")

    def test_returns_the_existing_stream_for_the_same_url(self):
        stream = {
            "name": "properties/222/dataStreams/444",
            "type": "WEB_DATA_STREAM",
            "webStreamData": {"measurementId": "G-ABC123", "defaultUri": "https://www.example.se"},
        }
        service = FakeService({"properties.dataStreams.list": [{"dataStreams": [stream]}]})
        _, out, _ = run(["create-stream", "--property", "222", "--url", "https://WWW.example.se/"], service)
        self.assertTrue(json.loads(out)["existing"])
        self.assertEqual(write_paths(service), [])

    def test_url_needs_a_scheme(self):
        code, _, err = run(["create-stream", "--property", "222", "--url", "example.se"], FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("https://", json.loads(err)["error"])

    def test_a_measurement_id_is_not_a_property_id(self):
        code, _, err = run(["streams", "--property", "G-ABC123"], FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("Measurement ID", json.loads(err)["error"])


class Retention(unittest.TestCase):
    def test_already_fourteen_months_changes_nothing(self):
        service = FakeService(
            {"properties.getDataRetentionSettings": {"eventDataRetention": "FOURTEEN_MONTHS", "userDataRetention": "FOURTEEN_MONTHS"}}
        )
        _, out, _ = run(["set-retention", "--property", "222"], service)
        self.assertFalse(json.loads(out)["changed"])
        self.assertEqual(write_paths(service), [])

    def test_sets_only_event_retention(self):
        service = FakeService(
            {
                "properties.getDataRetentionSettings": {"eventDataRetention": "TWO_MONTHS", "userDataRetention": "FOURTEEN_MONTHS"},
                "properties.updateDataRetentionSettings": {
                    "eventDataRetention": "FOURTEEN_MONTHS",
                    "userDataRetention": "FOURTEEN_MONTHS",
                },
            }
        )
        _, out, _ = run(["set-retention", "--property", "222"], service)
        self.assertEqual(json.loads(out), {"event": "FOURTEEN_MONTHS", "user": "FOURTEEN_MONTHS", "changed": True})
        kwargs = service.calls[-1][1]
        self.assertEqual(kwargs["name"], "properties/222/dataRetentionSettings")
        self.assertEqual(kwargs["updateMask"], "eventDataRetention")
        self.assertEqual(kwargs["body"], {"eventDataRetention": "FOURTEEN_MONTHS"})

    def test_dry_run_reads_but_does_not_write(self):
        service = FakeService({"properties.getDataRetentionSettings": {"eventDataRetention": "TWO_MONTHS"}})
        _, out, _ = run(["--dry-run", "set-retention", "--property", "222"], service)
        self.assertEqual(json.loads(out), {"event": "TWO_MONTHS", "changed": True, "wouldSet": "FOURTEEN_MONTHS"})
        self.assertEqual(write_paths(service), [])


class KeyEventsAndDimensions(unittest.TestCase):
    def test_existing_key_event_is_not_created_again(self):
        service = FakeService({"properties.keyEvents.list": [{"keyEvents": [{"eventName": "purchase", "countingMethod": "ONCE_PER_EVENT"}]}]})
        _, out, _ = run(["add-key-event", "--property", "222", "--event", "purchase"], service)
        self.assertTrue(json.loads(out)["existing"])
        self.assertEqual(write_paths(service), [])

    def test_key_event_name_is_checked(self):
        code, _, err = run(["add-key-event", "--property", "222", "--event", "ga_lead"], FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("reserved", json.loads(err)["error"])

    def test_creates_a_dimension(self):
        service = FakeService(
            {
                "properties.customDimensions.list": [{}],
                "properties.customDimensions.create": {"parameterName": "form_name", "displayName": "Form name", "scope": "EVENT"},
            }
        )
        _, out, _ = run(["add-dimension", "--property", "222", "--parameter", "form_name", "--name", "Form name"], service)
        self.assertEqual(json.loads(out), {"parameter": "form_name", "name": "Form name", "scope": "EVENT"})
        self.assertEqual(service.calls[-1][1]["body"], {"parameterName": "form_name", "displayName": "Form name", "scope": "EVENT"})

    def test_user_dimension_parameter_is_at_most_24_characters(self):
        argv = ["add-dimension", "--property", "222", "--parameter", "a" * 25, "--name", "Long", "--scope", "user"]
        code, _, err = run(argv, FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("24", json.loads(err)["error"])


class Sync(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def config(self, data):
        path = os.path.join(self.dir.name, "tracking.json")
        with open(path, "w") as file:
            json.dump(data, file)
        return path

    def service(self):
        return FakeService(
            {
                "properties.getDataRetentionSettings": {"eventDataRetention": "TWO_MONTHS"},
                "properties.updateDataRetentionSettings": {"eventDataRetention": "FOURTEEN_MONTHS"},
                "properties.keyEvents.list": [
                    {"keyEvents": [{"eventName": "purchase"}, {"eventName": "close_convert_lead"}]}
                ],
                "properties.keyEvents.create": {},
                "properties.customDimensions.list": [
                    {"customDimensions": [
                        {"parameterName": "cta_name", "displayName": "Button", "scope": "EVENT"},
                        {"parameterName": "old_param", "displayName": "Old", "scope": "EVENT"},
                    ]}
                ],
                "properties.customDimensions.create": {},
            }
        )

    def test_adds_what_is_missing_and_reports_the_rest(self):
        service = self.service()
        code, out, _ = run(["sync", "--config", self.config(FIXTURE)], service)
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual(result["property"], "222")
        self.assertTrue(result["dataRetention"]["changed"])
        self.assertEqual(
            result["keyEvents"],
            {"create": ["generate_lead", "sign_up"], "exists": ["purchase"], "notInConfig": ["close_convert_lead"]},
        )
        self.assertEqual(
            result["customDimensions"],
            {
                "create": ["form_name"],
                "differs": [{"parameter": "cta_name", "ga4Name": "Button", "configName": "CTA name"}],
                "notInConfig": ["old_param"],
            },
        )
        key_event_bodies = [kw["body"] for path, kw in service.calls if path == "properties.keyEvents.create"]
        self.assertEqual(
            key_event_bodies,
            [
                {"eventName": "generate_lead", "countingMethod": "ONCE_PER_EVENT"},
                {"eventName": "sign_up", "countingMethod": "ONCE_PER_SESSION"},
            ],
        )
        # Nothing is ever deleted or archived.
        self.assertFalse([p for p, _ in service.calls if p.endswith((".delete", ".archive", ".patch"))])

    def test_dry_run_shows_the_same_plan_but_sends_nothing(self):
        service = self.service()
        _, out, _ = run(["--dry-run", "sync", "--config", self.config(FIXTURE)], service)
        result = json.loads(out)
        self.assertTrue(result["dryRun"])
        self.assertEqual(result["keyEvents"]["create"], ["generate_lead", "sign_up"])
        self.assertEqual(write_paths(service), [])

    def test_second_run_changes_nothing(self):
        service = FakeService(
            {
                "properties.getDataRetentionSettings": {"eventDataRetention": "FOURTEEN_MONTHS"},
                "properties.keyEvents.list": [
                    {"keyEvents": [{"eventName": n} for n in ("generate_lead", "sign_up", "purchase")]}
                ],
                "properties.customDimensions.list": [
                    {"customDimensions": [
                        {"parameterName": "form_name", "displayName": "Form name", "scope": "EVENT"},
                        {"parameterName": "cta_name", "displayName": "CTA name", "scope": "EVENT"},
                    ]}
                ],
            }
        )
        _, out, _ = run(["sync", "--config", self.config(FIXTURE)], service)
        result = json.loads(out)
        self.assertFalse(result["dataRetention"]["changed"])
        self.assertNotIn("create", result["keyEvents"])
        self.assertNotIn("create", result["customDimensions"])
        self.assertEqual(write_paths(service), [])

    def test_invalid_config_is_rejected_before_any_call(self):
        config = copy.deepcopy(FIXTURE)
        del config["ga4"]["propertyId"]
        config["events"].append({"name": "session_start"})
        service = FakeService({})
        code, _, err = run(["sync", "--config", self.config(config)], service)
        self.assertEqual(code, 2)
        message = json.loads(err)["error"]
        self.assertIn("ga4.propertyId is missing", message)
        self.assertIn("session_start", message)
        self.assertEqual(service.calls, [])

    def test_missing_config_file(self):
        code, _, err = run(["sync", "--config", "/nonexistent/tracking.json"], FakeService({}))
        self.assertEqual(code, 2)
        self.assertIn("not found", json.loads(err)["error"])


if __name__ == "__main__":
    unittest.main()
