import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeService, load_script

gtm = load_script("gtm-setup", "gtm")
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "tracking.json").read_text())
WS = "accounts/6001/containers/42/workspaces/7"
API = "accounts.containers.workspaces"
WRITES = (".create", ".update", ".delete")
ID_FIELD = {"tags": "tagId", "triggers": "triggerId", "variables": "variableId"}


def run(argv, service=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gtm.main(argv, service=service)
    return code, out.getvalue(), err.getvalue()


class Workspace:
    """A fake workspace: creates and updates are stored, so a second sync sees them."""

    def __init__(self, tags=(), triggers=(), variables=()):
        self.items = {"tags": list(tags), "triggers": list(triggers), "variables": list(variables)}
        self.next_id = 100
        responses = {f"{API}.get": {"workspaceId": "7", "name": "claude-2026-12-17"}}
        for kind in self.items:
            responses[f"{API}.{kind}.list"] = lambda kwargs, kind=kind: {kind[:-1]: copy.deepcopy(self.items[kind])}
            responses[f"{API}.{kind}.create"] = lambda kwargs, kind=kind: self.create(kind, kwargs)
            responses[f"{API}.{kind}.update"] = lambda kwargs, kind=kind: self.update(kind, kwargs)
            responses[f"{API}.{kind}.delete"] = lambda kwargs, kind=kind: self.delete(kind, kwargs)
        self.service = FakeService(responses)

    def create(self, kind, kwargs):
        self.next_id += 1
        item = {**kwargs["body"], ID_FIELD[kind]: str(self.next_id), "path": f"{WS}/{kind}/{self.next_id}", "fingerprint": "1"}
        self.items[kind].append(item)
        return item

    def update(self, kind, kwargs):
        self.items[kind] = [kwargs["body"] if i["path"] == kwargs["path"] else i for i in self.items[kind]]
        return kwargs["body"]

    def delete(self, kind, kwargs):
        self.items[kind] = [i for i in self.items[kind] if i["path"] != kwargs["path"]]
        return {}

    def named(self, kind, name):
        return next(i for i in self.items[kind] if i["name"] == name)

    def writes(self):
        return [(p, kw) for p, kw in self.service.calls if p.endswith(WRITES)]


class SyncCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def config(self, **changes):
        data = copy.deepcopy(FIXTURE)
        for key, value in changes.items():
            data[key] = value
        path = os.path.join(self.dir.name, "tracking.json")
        with open(path, "w") as file:
            json.dump(data, file)
        return path

    def sync(self, workspace, config_path, *flags):
        return run([*flags, "sync", "--config", config_path, "--workspace", "7"], workspace.service)


class SiteGated(SyncCase):
    def test_builds_everything_in_an_empty_workspace(self):
        ws = Workspace()
        code, out, err = self.sync(ws, self.config())
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(len(result["create"]), 4 + 1 + 6 + 6)  # 4 DLVs + const, 6 triggers, 6 tags
        self.assertNotIn("warnings", result)

        const = ws.named("variables", "Const - GA4 Measurement ID")
        self.assertEqual(const["parameter"], [{"type": "template", "key": "value", "value": "G-ABC123"}])
        self.assertEqual(
            sorted(v["name"] for v in ws.items["variables"] if v["type"] == "v"),
            ["DLV - cta_location", "DLV - cta_name", "DLV - form_name", "DLV - method"],
        )

        init = ws.named("triggers", "Initialization - gtm-ga4-setup")
        self.assertEqual(init["type"], "init")
        google = ws.named("tags", "GA4 - Google tag")
        self.assertEqual(google["type"], "googtag")
        self.assertEqual(google["firingTriggerId"], [init["triggerId"]])
        self.assertEqual(google["tagFiringOption"], "oncePerLoad")
        self.assertEqual(google["consentSettings"]["consentStatus"], "needed")
        self.assertEqual(gtm.consent_summary(google), ["analytics_storage"])
        self.assertTrue(google["notes"].startswith("gtm-ga4-setup:"))

        lead = gtm.short_tag(ws.named("tags", "GA4 - event - generate_lead"), detail=True)
        self.assertEqual(lead["type"], "gaawe")
        self.assertEqual(lead["firing"], [ws.named("triggers", "Event - generate_lead")["triggerId"]])
        self.assertEqual(
            lead["params"],
            {
                "eventName": "generate_lead",
                "measurementIdOverride": "{{Const - GA4 Measurement ID}}",
                "eventSettingsTable": [{"parameter": "form_name", "parameterValue": "{{DLV - form_name}}"}],
            },
        )
        trigger = gtm.short_trigger(ws.named("triggers", "Event - generate_lead"))
        self.assertEqual(trigger["conditions"], ["{{_event}} equals generate_lead"])

    def test_ecommerce_events_send_ecommerce_data_without_variables(self):
        ws = Workspace()
        self.sync(ws, self.config())
        purchase = gtm.short_tag(ws.named("tags", "GA4 - event - purchase"), detail=True)
        self.assertEqual(purchase["params"]["sendEcommerceData"], "true")
        self.assertEqual(purchase["params"]["getEcommerceDataFrom"], "dataLayer")
        self.assertNotIn("eventSettingsTable", purchase["params"])
        self.assertFalse(any(v["name"] == "DLV - transaction_id" for v in ws.items["variables"]))

    def test_second_run_changes_nothing(self):
        ws = Workspace()
        config = self.config()
        self.sync(ws, config)
        before = len(ws.writes())
        _, out, _ = self.sync(ws, config)
        self.assertEqual(json.loads(out), {"workspace": "7", "unchanged": 17})
        self.assertEqual(len(ws.writes()), before)

    def test_dry_run_sends_nothing(self):
        ws = Workspace()
        _, out, _ = self.sync(ws, self.config(), "--dry-run")
        result = json.loads(out)
        self.assertTrue(result["dryRun"])
        self.assertEqual(len(result["create"]), 17)
        self.assertEqual(ws.writes(), [])

    def test_a_removed_event_is_removed_from_gtm(self):
        ws = Workspace()
        self.sync(ws, self.config())
        events = [e for e in FIXTURE["events"] if e["name"] != "cta_click"]
        _, out, _ = self.sync(ws, self.config(events=events))
        self.assertEqual(
            sorted(d["name"] for d in json.loads(out)["delete"]),
            ["DLV - cta_location", "DLV - cta_name", "Event - cta_click", "GA4 - event - cta_click"],
        )
        deletes = [p for p, _ in ws.writes() if p.endswith(".delete")]
        # The tag goes before the trigger and variables it uses.
        self.assertEqual(deletes[0], f"{API}.tags.delete")

    def test_a_new_measurement_id_updates_only_the_constant(self):
        ws = Workspace()
        self.sync(ws, self.config())
        ga4 = {**FIXTURE["ga4"], "measurementId": "G-NEW999"}
        _, out, _ = self.sync(ws, self.config(ga4=ga4))
        self.assertEqual(json.loads(out)["update"], [{"kind": "variable", "name": "Const - GA4 Measurement ID"}])
        self.assertEqual(ws.named("variables", "Const - GA4 Measurement ID")["parameter"][0]["value"], "G-NEW999")

    def test_a_changed_tag_by_hand_is_put_back(self):
        ws = Workspace()
        self.sync(ws, self.config())
        ws.named("tags", "GA4 - Google tag")["tagFiringOption"] = "unlimited"
        _, out, _ = self.sync(ws, self.config())
        self.assertEqual(json.loads(out)["update"], [{"kind": "tag", "name": "GA4 - Google tag"}])

    def test_a_name_taken_by_the_users_own_tag_stops_everything(self):
        ws = Workspace(tags=[{"tagId": "1", "name": "GA4 - Google tag", "type": "googtag", "path": f"{WS}/tags/1"}])
        code, _, err = self.sync(ws, self.config())
        self.assertEqual(code, 2)
        self.assertIn("GA4 - Google tag", json.loads(err)["error"])
        self.assertEqual(ws.writes(), [])

    def test_warns_about_other_google_tags(self):
        same = {"tagId": "1", "name": "Old GA4", "type": "googtag", "path": f"{WS}/tags/1",
                "parameter": [{"type": "template", "key": "tagId", "value": "G-ABC123"}]}
        other = {"tagId": "2", "name": "Agency GA4", "type": "googtag", "path": f"{WS}/tags/2",
                 "parameter": [{"type": "template", "key": "tagId", "value": "G-OTHER1"}]}
        ws = Workspace(tags=[same, other])
        _, out, _ = self.sync(ws, self.config())
        warnings = json.loads(out)["warnings"]
        self.assertIn("Old GA4", warnings[0])
        self.assertIn("counted twice", warnings[0])
        self.assertIn("G-OTHER1", warnings[1])
        self.assertIn("doesn't double count", warnings[1])
        self.assertTrue(any(t["name"] == "Old GA4" for t in ws.items["tags"]))

    def test_default_workspace_is_refused(self):
        ws = Workspace()
        ws.service.responses[f"{API}.get"] = {"workspaceId": "7", "name": "Default Workspace"}
        code, _, _ = self.sync(ws, self.config())
        self.assertEqual(code, 2)
        self.assertEqual(ws.writes(), [])


class OtherConsentSetups(SyncCase):
    def test_cookiebot_fires_the_google_tag_on_its_consent_event(self):
        ws = Workspace()
        _, out, _ = self.sync(ws, self.config(consent={"mode": "basic", "setup": "cookiebot"}))
        trigger = ws.named("triggers", "Event - cookie_consent_update")
        self.assertEqual(ws.named("tags", "GA4 - Google tag")["firingTriggerId"], [trigger["triggerId"]])
        self.assertIn("No Cookiebot tag", json.loads(out)["warnings"][0])

    def test_cookiebot_tag_present_means_no_warning(self):
        cookiebot = {"tagId": "1", "name": "Cookiebot CMP", "type": "cvt_42_7", "path": f"{WS}/tags/1"}
        ws = Workspace(tags=[cookiebot])
        _, out, _ = self.sync(ws, self.config(consent={"mode": "basic", "setup": "cookiebot"}))
        self.assertNotIn("warnings", json.loads(out))

    def test_gtm_banner_uses_consent_update(self):
        ws = Workspace()
        _, out, _ = self.sync(ws, self.config(consent={"mode": "basic", "setup": "gtm-banner"}))
        self.assertTrue(any(t["name"] == "Event - consent_update" for t in ws.items["triggers"]))
        self.assertIn("snippets", json.loads(out)["warnings"][0])

    def test_advanced_mode_needs_no_extra_consent(self):
        ws = Workspace()
        self.sync(ws, self.config(consent={"mode": "advanced", "setup": "cookiebot"}))
        google = ws.named("tags", "GA4 - Google tag")
        self.assertEqual(google["consentSettings"], {"consentStatus": "notNeeded"})
        self.assertEqual(google["firingTriggerId"], [ws.named("triggers", "Initialization - gtm-ga4-setup")["triggerId"]])

    def test_switching_setup_replaces_the_google_tag_trigger(self):
        ws = Workspace()
        self.sync(ws, self.config())
        _, out, _ = self.sync(ws, self.config(consent={"mode": "basic", "setup": "gtm-banner"}))
        result = json.loads(out)
        self.assertIn({"kind": "trigger", "name": "Event - consent_update"}, result["create"])
        self.assertIn({"kind": "trigger", "name": "Initialization - gtm-ga4-setup"}, result["delete"])
        self.assertIn({"kind": "tag", "name": "GA4 - Google tag"}, result["update"])


class Validation(SyncCase):
    def test_site_gated_cannot_be_advanced(self):
        code, _, err = self.sync(Workspace(), self.config(consent={"mode": "advanced", "setup": "site-gated"}))
        self.assertEqual(code, 2)
        self.assertIn("site-gated", json.loads(err)["error"])

    def test_needs_the_measurement_id(self):
        ws = Workspace()
        code, _, err = self.sync(ws, self.config(ga4={"propertyId": "222"}))
        self.assertEqual(code, 2)
        self.assertIn("ga4-setup", json.loads(err)["error"])
        self.assertEqual(ws.service.calls, [])

    def test_items_need_ecommerce(self):
        events = [{"name": "view_cart", "params": {"items": "items"}}]
        code, _, err = self.sync(Workspace(), self.config(events=events))
        self.assertEqual(code, 2)
        self.assertIn("ecommerce", json.loads(err)["error"])


class Snippets(SyncCase):
    def test_needs_no_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, _ = run(["snippets", "--config", self.config()])
        self.assertEqual(code, 0)
        self.assertIn('event: "generate_lead"', out)
        self.assertIn("Keep that code as it is", out)

    def test_ecommerce_clears_the_previous_data(self):
        _, out, _ = run(["snippets", "--config", self.config()])
        purchase = out[out.index("# purchase"):]
        self.assertLess(purchase.index("ecommerce: null"), purchase.index('event: "purchase"'))

    def test_gtm_banner_gets_the_consent_code(self):
        _, out, _ = run(["snippets", "--config", self.config(consent={"mode": "basic", "setup": "gtm-banner"})])
        self.assertIn('gtag("consent", "default"', out)
        self.assertIn('event: "consent_update"', out)
        self.assertLess(out.index("BEFORE the Google Tag Manager snippet"), out.index("# generate_lead"))

    def test_typescript_module(self):
        _, out, _ = run(["snippets", "--config", self.config(), "--format", "ts"])
        self.assertIn("generate_lead: { form_name: string };", out)
        self.assertIn('const ECOMMERCE_EVENTS = new Set<string>(["purchase"]);', out)


if __name__ == "__main__":
    unittest.main()
