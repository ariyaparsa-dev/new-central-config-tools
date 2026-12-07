"""Offline regressions for filtered assignment validation and scope labels."""
import sys
import types
import unittest
from unittest.mock import Mock, patch

with patch.dict(sys.modules, {'pycentral': types.SimpleNamespace(NewCentralBase=Mock(side_effect=AssertionError('No live Central calls')))}):
    from centraltools.core import CentralClient


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.client = CentralClient.__new__(CentralClient)
        self.client.call = Mock()
        self.match = lambda t: t == 'dns'
        self.sid = 'global-scope-001'

    def test_unrelated_incomplete_records_do_not_hide_valid_assignment(self):
        self.client.call.return_value = (200, {'config-assignment': [
            {'scope-id': self.sid, 'profile-type': 'roles'},
            {'scope-id': self.sid, 'profile-type': 'dns', 'profile-instance': 'Corp-DNS'}]})
        self.assertEqual(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match), ['Corp-DNS'])

    def test_incomplete_relevant_record_is_unknown_not_empty(self):
        self.client.call.return_value = (200, {'config-assignment': [
            {'scope-id': self.sid, 'profile-type': 'dns'}]})
        self.assertIsNone(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match))

    def test_missing_assignment_envelope_is_unknown(self):
        self.client.call.return_value = (200, {})
        self.assertIsNone(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match))

    def test_valid_empty_list_is_empty(self):
        self.client.call.return_value = (200, {'config-assignment': []})
        self.assertEqual(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match), [])

    def test_failed_http_read_is_unknown(self):
        self.client.call.return_value = (503, {})
        self.assertIsNone(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match))

    def test_other_scope_and_type_are_excluded(self):
        self.client.call.return_value = (200, {'config-assignment': [
            {'scope-id': 'other', 'profile-type': 'dns', 'profile-instance': 'Wrong'},
            {'scope-id': self.sid, 'profile-type': 'auth-servers', 'profile-instance': 'Wrong2'},
            {'scope-id': self.sid, 'profile-type': 'dns', 'profile-instance': 'Correct'}]})
        self.assertEqual(self.client.assigned(self.sid, 'ACCESS_SWITCH', self.match), ['Correct'])

if __name__ == '__main__':
    unittest.main()
