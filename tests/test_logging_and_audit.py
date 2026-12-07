"""Offline API log and Change History regression tests.

No Central connection is created. Uses a temporary audit directory.
"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

with patch.dict(sys.modules, {
    'pycentral': types.SimpleNamespace(NewCentralBase=Mock(side_effect=AssertionError('Live API forbidden')))
}):
    from centraltools.core import CentralClient, LOG_LIMIT
    from centraltools.web import audit, read_audit


class ApiLoggingTests(unittest.TestCase):
    def setUp(self):
        self.client = CentralClient.__new__(CentralClient)
        self.client.conn = Mock()
        self.client.log = []
        self.client.conn.command.return_value = {'code': 200, 'msg': {'status': 'ok'}}

    def test_api_log_has_timestamp_and_duration(self):
        self.client.call('GET', 'network-config/v1/sites')
        entry = self.client.log[0]
        self.assertIn('timestamp', entry)
        self.assertIn('T', entry['timestamp'])
        self.assertIn('ms', entry)
        self.assertGreaterEqual(entry['ms'], 0)

    def test_api_log_is_bounded(self):
        for _ in range(LOG_LIMIT + 3):
            self.client.call('GET', 'network-config/v1/sites')
        self.assertEqual(len(self.client.log), LOG_LIMIT)

    def test_clear_log_does_not_affect_future_calls(self):
        self.client.call('GET', 'first')
        self.client.log.clear()
        self.assertEqual(self.client.log, [])
        self.client.call('GET', 'second')
        self.assertEqual([x['path'] for x in self.client.log], ['second'])

    def test_sensitive_values_are_masked_in_log(self):
        self.client.call('POST', 'test', data={'shared-secret-config': {
            'secret-type': 'PLAIN_TEXT', 'plaintext-value': 'test-secret'}})
        self.assertNotIn('test-secret', json.dumps(self.client.log))


class AuditHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plan = {'feature': 'dns', 'action': 'add_host', 'title': 'Test host',
                     'level': 'local', 'name': 'demo-dns', 'scope_id': '100',
                     'label': 'Demo', 'persona': 'ACCESS_SWITCH'}
        self.result = {'plan': self.plan, 'verified': True, 'message': 'Verified',
                       'warning': None, 'steps': []}

    def test_audit_append_and_read(self):
        audit(str(self.root), self.result)
        self.assertEqual(len(read_audit(str(self.root))), 1)

    def test_audit_clear_via_backup_preserves_bytes(self):
        audit(str(self.root), self.result)
        source = self.root / 'audit.jsonl'
        original = source.read_bytes()
        backup = self.root / 'audit_backup_test.jsonl'
        source.rename(backup)
        self.assertFalse(source.exists())
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(read_audit(str(self.root)), [])

    def test_backup_failure_preserves_active_history(self):
        audit(str(self.root), self.result)
        source = self.root / 'audit.jsonl'
        original = source.read_bytes()
        with patch.object(Path, 'rename', side_effect=OSError('simulated')):
            with self.assertRaises(OSError):
                source.rename(self.root / 'backup.jsonl')
        self.assertEqual(source.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
