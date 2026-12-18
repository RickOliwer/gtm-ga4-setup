"""The eval sandbox runs the real scripts end to end, so it's tested like them."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import ROOT, load_script

ga4 = load_script("ga4-setup", "ga4")
gtm = load_script("gtm-setup", "gtm")
FIXTURES = ROOT / "evals" / "fixtures"


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.state = self.dir / "state.json"
        shutil.copy(FIXTURES / "sandbox-base.json", self.state)
        self.tracking = self.dir / "tracking.json"
        shutil.copy(FIXTURES / "sites" / "vinbutik" / "tracking.json", self.tracking)
        patcher = mock.patch.dict(os.environ, {"GTM_GA4_SANDBOX": str(self.state)}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_script(self, module, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = module.main(list(argv))
        self.assertEqual(code, 0, argv)
        return json.loads(out.getvalue())

    def test_ga4_property_to_measurement_id(self):
        prop = self.run_script(ga4, "create-property", "--account", "111", "--name", "example-vin.se")
        stream = self.run_script(ga4, "create-stream", "--property", prop["id"], "--url", "https://www.example-vin.se")
        self.assertTrue(stream["measurementId"].startswith("G-"))
        retention = self.run_script(ga4, "set-retention", "--property", prop["id"])
        self.assertEqual(retention["event"], "FOURTEEN_MONTHS")

    def test_gtm_sync_version_and_publish(self):
        config = str(self.tracking)
        workspace = self.run_script(gtm, "workspace", "create", "--config", config)["workspaceId"]
        self.run_script(gtm, "sync", "--config", config, "--workspace", workspace)
        self.assertEqual(self.run_script(gtm, "sync", "--config", config, "--workspace", workspace)["unchanged"], 9)
        version = self.run_script(gtm, "version", "create", "--config", config, "--workspace", workspace, "--name", "v")
        version_id = version["version"]["id"]
        self.assertEqual(json.loads(self.state.read_text()).get("published"), None)
        self.run_script(gtm, "publish", "--config", config, "--version", version_id, "--confirm", version_id)
        self.assertEqual(json.loads(self.state.read_text())["published"], [version_id])

    def test_free_containers_have_three_workspaces(self):
        config = str(self.tracking)
        self.run_script(gtm, "workspace", "create", "--config", config, "--name", "a")
        self.run_script(gtm, "workspace", "create", "--config", config, "--name", "b")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = gtm.main(["workspace", "create", "--config", config, "--name", "c"])
        self.assertEqual(code, 1)
        self.assertIn("3 workspaces", json.loads(err.getvalue())["error"]["message"])


if __name__ == "__main__":
    unittest.main()
