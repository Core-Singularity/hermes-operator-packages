"""Unit tests for hermes-operator-bridge SQLite store and grant security (unittest + pytest compatible)."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge  # noqa: E402

TOKEN = "op_tok_" + ("a1b2c3d4" * 5)


class TestOperatorBridge(unittest.TestCase):
    def test_register_claim_and_complete_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.open_store(Path(tmp))
            reg = store.register_device(
                device_id="fold8_main",
                device_name="Galaxy Z Fold",
                token=TOKEN,
                grants=["status", "contacts", "telephony"],
                app_version="0.9.32",
            )
            self.assertEqual(reg["grants"], ["contacts", "status", "telephony"])

            queued = store.enqueue_request("sms.draft", {"to": "+14155550142", "message": "On my way"})
            self.assertEqual(queued["status"], "pending")

            claimed = store.claim_pending("fold8_main", TOKEN)
            self.assertEqual(len(claimed), 1)
            self.assertEqual(claimed[0]["operation"], "sms.draft")
            self.assertEqual(claimed[0]["args"]["to"], "+14155550142")

            store.submit_result("fold8_main", TOKEN, queued["request_id"], ok=True, result={"opened_messages": True})
            final = store.get_request(queued["request_id"])
            self.assertIsNotNone(final)
            self.assertEqual(final["status"], "succeeded")
            self.assertTrue(final["result"]["opened_messages"])

    def test_ungranted_capability_rejected_and_revocation_cancels_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.open_store(Path(tmp))
            store.register_device("pixel9", "Pixel 9", TOKEN, grants=["status", "calendar"])

            with self.assertRaises(bridge.GrantDeniedError):
                store.enqueue_request("contacts.search", {"query": "Alice"})

            req = store.enqueue_request("calendar.events", {"days_ahead": 3})
            # Revoke calendar grant before phone claims it
            store.register_device("pixel9", "Pixel 9", TOKEN, grants=["status"])
            self.assertEqual(store.claim_pending("pixel9", TOKEN), [])
            state = store.get_request(req["request_id"])
            self.assertIsNotNone(state)
            self.assertEqual(state["status"], "cancelled")

    def test_wrong_token_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.open_store(Path(tmp))
            store.register_device("fold8", "Fold 8", TOKEN, grants=["status"])
            with self.assertRaises(bridge.DeviceUnauthorized):
                store.claim_pending("fold8", "wrong_" + ("01234567" * 5))

    def test_assistant_grants_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.open_store(Path(tmp))
            assistant_grants = ["hardware", "media", "navigation", "clipboard", "voice"]
            reg = store.register_device("fold8", "Fold 8", TOKEN, grants=assistant_grants)
            self.assertEqual(reg["grants"], sorted(assistant_grants))
            for op in ("hardware.flashlight", "hardware.volume", "media.transport", "nav.directions", "clipboard.copy", "voice.speak"):
                q = store.enqueue_request(op, {"enabled": True})
                self.assertEqual(q["status"], "pending")
            claimed = store.claim_pending("fold8", TOKEN, limit=8)
            self.assertEqual(len(claimed), 6)

    def test_short_claim_lease_recovers_dropped_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.open_store(Path(tmp))
            store.register_device("fold8", "Fold 8", TOKEN, grants=["clipboard"])
            req = store.enqueue_request("clipboard.copy", {"text": "HERMES_ASSISTANT_READY"})
            claimed = store.claim_pending("fold8", TOKEN, lease_seconds=0.01)
            self.assertEqual(len(claimed), 1)
            import time
            time.sleep(0.03)
            reclaimed = store.claim_pending("fold8", TOKEN, lease_seconds=12.0)
            self.assertEqual(len(reclaimed), 1)
            self.assertEqual(reclaimed[0]["request_id"], req["request_id"])


if __name__ == "__main__":
    unittest.main()
