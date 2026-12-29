"""Exercise A-207 proposal lifecycle at the local socket response boundary."""
import json
import unittest

from engraving.document import WorkbenchError
from engraving.geometry import Circle
import test_a1_privacy as transport


class RepairTransportTests(unittest.TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def trial(self):
        self.c.select_entities([self.a])
        doc = self.c.document
        return self.c.preview_design_repair([self.a], {
            "operation": "offset", "distance_mm": 1,
            "side": "outside", "join": "round"},
            doc.selection_epoch, **self.c.guard())

    def test_unsent_response_revokes_only_its_proposal_and_keeps_drawing(self):
        c = self.c
        for reason in ("encoding", "oversize", "short", "socket", "invalid_envelope"):
            with self.subTest(reason=reason):
                report = self.trial()
                original = transport.state(c)
                response = {"ok": True, "result": report}
                if reason == "encoding":
                    response["result"] = report | {"non_json": object()}
                elif reason == "oversize":
                    response["result"] = report | {"large": "x" * 4096}
                elif reason == "invalid_envelope":
                    response["invalid_key"] = True
                fake, events, activities = self.dispatch(
                    response, short=reason == "short", fail=reason == "socket",
                    limit=256 if reason == "oversize" else None)
                with self.assertRaises(WorkbenchError):
                    c._confirm_design_repair(report["repair_preview_id"])
                self.assertIsNone(c._repair_proposal)
                self.assertEqual(transport.state(c), original)
                if reason in ("encoding", "oversize", "invalid_envelope"):
                    self.assertFalse(json.loads(fake.raw)["ok"])
                    self.assertIn("RESULT_TOO_LARGE" if reason == "oversize" else "INVALID_RESPONSE", activities)
                else:
                    self.assertIn("RESPONSE_UNSENT", activities)
                    self.assertIn("REQUEST_INTERRUPTED", events)

    def test_old_failed_response_does_not_withdraw_new_ticket_successful_delivery_retains_it(self):
        old = self.trial()
        new = self.trial()
        ticket = self.c._repair_proposal
        before = transport.state(self.c)
        self.dispatch({"ok": True, "result": old}, short=True)
        self.assertIs(self.c._repair_proposal, ticket)
        self.assertEqual(transport.state(self.c), before)
        fake, _, activities = self.dispatch({"ok": True, "result": new})
        self.assertTrue(json.loads(fake.raw)["ok"])
        self.assertIn("OK", activities)
        self.assertIs(self.c._repair_proposal, ticket)
        self.c._confirm_design_repair(new["repair_preview_id"])
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Circle((0, 4), 3))
