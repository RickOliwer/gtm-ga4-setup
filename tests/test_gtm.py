import contextlib
import io
import json
import os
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
        _, out, _ = run(["workspaces", "--account", "6001", "--container", "42"], service)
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


if __name__ == "__main__":
    unittest.main()
