import contextlib
import io
import json
import os
import unittest
from unittest import mock

from fakes import FakeHttpError, FakeService, load_script

ga4 = load_script("ga4-setup", "ga4")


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


if __name__ == "__main__":
    unittest.main()
