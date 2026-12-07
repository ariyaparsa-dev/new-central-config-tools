"""Offline dashboard query-state and site-filter regression tests."""
import sys
import types
import unittest
from unittest.mock import Mock, patch
from werkzeug.datastructures import MultiDict

with patch.dict(sys.modules, {'pycentral': types.SimpleNamespace(NewCentralBase=Mock(side_effect=AssertionError('No live Central')))}):
    from centraltools import web


class DashboardStateTests(unittest.TestCase):
    def test_default_device_level_on(self):
        self.assertTrue(web._state(MultiDict())['devices'])

    def test_unchecked_device_level_off(self):
        self.assertFalse(web._state(MultiDict([('devices', '0')]))['devices'])

    def test_checked_device_level_wins_over_hidden_zero(self):
        self.assertTrue(web._state(MultiDict([('devices', '0'), ('devices', '1')]))['devices'])

    def test_query_preserves_feature_scope_and_device_function(self):
        state = dict(feature='dns', persona='ACCESS_SWITCH', scope='123', devices=True, q='Demo')
        query = web.state_query(state)
        parsed = MultiDict(__import__('urllib.parse', fromlist=['parse_qsl']).parse_qsl(query))
        self.assertEqual(parsed['feature'], 'dns')
        self.assertEqual(parsed['scope'], '123')
        self.assertEqual(parsed['persona'], 'ACCESS_SWITCH')
        self.assertEqual(parsed['devices'], '1')

    def test_site_filter_is_case_insensitive(self):
        client = Mock()
        client.sites.return_value = [
            {'name': 'Global', 'scope_id': '1'},
            {'name': 'Demo-Branch', 'scope_id': '2'},
            {'name': 'Other', 'scope_id': '3'},
        ]
        ctx = web.build_page(client, MultiDict([('q', 'demo')]))
        self.assertEqual([x['name'] for x in ctx['sites']], ['Demo-Branch'])
        self.assertEqual(ctx['all_sites'], 3)


if __name__ == '__main__':
    unittest.main()
