import sys
import types
import unittest
from unittest.mock import Mock

# These tests deliberately prevent use of the live SDK.
sdk = types.ModuleType("pycentral")
sdk.NewCentralBase = Mock(side_effect=AssertionError("Live SDK disabled"))
sys.modules["pycentral"] = sdk

from centraltools import actions_assign, changes
from centraltools.core import CentralClient, ProfileEndpoint


class WriteSafetyTests(unittest.TestCase):
    def run_plan(self, reads, base=None, want=None, status=(200, {})):
        client = Mock()
        if isinstance(status, Exception):
            client.call.side_effect = status
        else:
            client.call.return_value = status
        def read(_client):
            value = next(reads)
            if isinstance(value, Exception):
                raise value
            return value
        step = dict(method="POST", path="test", payload={}, params=None)
        plan = dict(base=base, steps=[step, step.copy()], read=read,
                    check=lambda value: value == want)
        return client, changes.execute(client, plan)

    def test_failed_precheck_blocks_create(self):
        client, result = self.run_plan(iter([changes.ReadUnavailable()]))
        client.call.assert_not_called()
        self.assertIn("Nothing sent", result["message"])

    def test_stale_preview_blocks_write(self):
        client, result = self.run_plan(iter([{"name": "existing"}]))
        client.call.assert_not_called()
        self.assertFalse(result["verified"])

    def test_unassign_failed_read_is_not_verified(self):
        client, result = self.run_plan(iter(["test", changes.ReadUnavailable()]), base="test")
        client.call.assert_called_once()
        self.assertFalse(result["verified"])
        self.assertIn("verification unavailable", result["message"])

    def test_confirmed_absence_verifies_unassign(self):
        client, result = self.run_plan(iter(["test", None]), base="test")
        client.call.assert_called_once()
        self.assertTrue(result["verified"])

    def test_partial_bulk_assignment_does_not_replay(self):
        client, result = self.run_plan(iter([None, ("ACCESS_SWITCH",)]),
                                       want=("ACCESS_SWITCH", "CORE_SWITCH"))
        client.call.assert_called_once()
        self.assertFalse(result["verified"])
        self.assertEqual(result["after"], ("ACCESS_SWITCH",))

    def test_timeout_does_not_replay(self):
        client, result = self.run_plan(iter([None]), status=TimeoutError())
        client.call.assert_called_once()
        self.assertFalse(result["verified"])

    def test_malformed_list_is_not_empty(self):
        client = CentralClient.__new__(CentralClient)
        client.call = Mock(return_value=(200, {}))
        self.assertIsNone(client.assigned("42", "ACCESS_SWITCH", lambda _: True))
        ep = ProfileEndpoint(client, "test", ("profile",), lambda _: True)
        self.assertIsNone(ep.library())
        client.call.return_value = (200, {"config-assignment": []})
        self.assertEqual(client.assigned("42", "ACCESS_SWITCH", lambda _: True), [])
        client.call.return_value = (200, {"profile": []})
        self.assertEqual(ep.library(), [])

    def test_stored_preview_has_one_write(self):
        import time
        plan = {"id": "unit-test", "created": time.time(), "steps": [{}, {}]}
        self.assertEqual(len(changes.store(plan)["steps"]), 1)


if __name__ == "__main__":
    unittest.main()
