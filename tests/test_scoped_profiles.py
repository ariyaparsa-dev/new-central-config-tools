"""Offline regressions for scoped profile reads and device-level DNS."""
import sys
import types
import unittest
from unittest.mock import Mock, patch

# Do not allow tests to construct a real PyCentral connection.
with patch.dict(sys.modules, {'pycentral': types.SimpleNamespace(NewCentralBase=Mock(side_effect=AssertionError('No live Central calls')))}):
    from centraltools.core import ProfileEndpoint, READ_STYLES
    from centraltools import views


class ScopedProfileTests(unittest.TestCase):
    def setUp(self):
        views._ENDPOINTS.clear()
        self.client = Mock()
        self.ep = ProfileEndpoint(self.client, 'network-config/v1alpha1/dns', ('profile',), lambda x: x == 'dns')
        self.device_id = 'device-scope-001'
        self.library = [{'name': 'Corp-DNS', 'resolver': []}]
        self.local = {'name': 'profile-DEMO123456', 'resolver': [{'vrf': 'default', 'name-server': [{'ip': '192.0.2.10', 'priority': 1}]}]}

    def test_read_style_priority_is_not_changed_by_previous_success(self):
        self.ep.read_style = 'object-type/scope-id/device-function'
        self.client.call.return_value = (200, {'profile': [self.local], 'metadata': {'count_objects_in_module': {'LOCAL': 1}}})
        result = self.ep.in_effect(self.device_id, 'ACCESS_SWITCH')
        self.assertEqual(result['style'], 'view_type/scope_id/persona')
        self.assertEqual(self.client.call.call_args.kwargs['params'], READ_STYLES[0][1](self.device_id, 'ACCESS_SWITCH'))

    def test_device_local_dns_profile_is_visible(self):
        self.client.call.return_value = (200, {'profile': [self.local], 'metadata': {'count_objects_in_module': {'LOCAL': 1}}})
        result = self.ep.local_only(self.device_id, 'ACCESS_SWITCH', self.library)
        self.assertEqual([p['name'] for p in result], ['profile-DEMO123456'])
        self.assertEqual(result[0]['resolver'][0]['name-server'][0]['ip'], '192.0.2.10')

    def test_local_zero_count_is_not_incorrectly_displayed(self):
        self.client.call.return_value = (200, {'profile': self.library, 'metadata': {'count_objects_in_module': {'LOCAL': 0, 'SHARED': 1}}})
        self.assertEqual(self.ep.local_only(self.device_id, 'ACCESS_SWITCH', self.library), [])

    def test_read_failure_is_not_mistaken_for_empty_local_profiles(self):
        self.client.call.return_value = (503, {'message': 'unavailable'})
        self.assertIsNone(self.ep.local_only(self.device_id, 'ACCESS_SWITCH', self.library))

    def test_malformed_success_is_not_accepted_as_empty(self):
        self.client.call.return_value = (200, {'unexpected': 'response'})
        self.assertIsNone(self.ep.in_effect(self.device_id, 'ACCESS_SWITCH'))

    def test_library_and_device_view_are_distinct(self):
        self.client.global_scope_id.return_value = 'global-id'
        self.client.all_assignments.return_value = ([], 'all assignments')
        self.client.site_devices.return_value = ([{'name': '6200', 'serial': 'DEMO123456', 'scope_id': self.device_id}], {})
        def call(method, path, data=None, params=None):
            if params is None:
                return 200, {'profile': self.library}
            if params.get('scope_id') == self.device_id:
                return 200, {'profile': [self.local], 'metadata': {'count_objects_in_module': {'LOCAL': 1}}}
            return 200, {'profile': [], 'metadata': {'count_objects_in_module': {'LOCAL': 0}}}
        self.client.call.side_effect = call
        result = views.build_scope_view(self.client, 'dns', 'site-id', 'Demo site', 'ACCESS_SWITCH', include_devices=True)
        self.assertEqual(result['devices'][0]['local'][0]['name'], 'profile-DEMO123456')
        self.assertEqual(result['library'][0]['name'], 'Corp-DNS')

if __name__ == '__main__':
    unittest.main()
