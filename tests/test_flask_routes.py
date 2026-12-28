"""Offline Flask route regressions. No Central connection or writes."""
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class FlaskRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing app must not initialise a real PyCentral connection.
        with patch.dict(sys.modules, {
            'pycentral': types.SimpleNamespace(NewCentralBase=Mock(side_effect=AssertionError('Live API forbidden')))
        }):
            cls.module = importlib.import_module('app')
        cls.module.app.config.update(TESTING=True)

    def setUp(self):
        self.client = self.module.app.test_client()
        self.fake = Mock()
        self.fake.log = [{'timestamp': '2026-12-07T10:00:00+11:00',
                          'method': 'GET', 'path': 'test', 'code': 200, 'ms': 4}]
        self.getter = patch.object(self.module, 'get_client', return_value=self.fake)
        self.getter.start()
        self.addCleanup(self.getter.stop)

    def test_api_log_returns_json_with_timestamp(self):
        response = self.client.get('/log')
        self.assertEqual(response.status_code, 200)
        self.assertIn('timestamp', json.loads(response.data)[0])

    def test_api_log_download_attachment(self):
        response = self.client.get('/log?download=1&n=all')
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response.headers.get('Content-Disposition', ''))

    def test_api_log_clear_rejects_get(self):
        response = self.client.get('/log/clear')
        self.assertEqual(response.status_code, 405)
        self.assertEqual(len(self.fake.log), 1)

    def test_api_log_clear_with_same_origin(self):
        response = self.client.post('/log/clear', headers={
            'Origin': 'http://localhost', 'Host': 'localhost'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.fake.log, [])

    def test_audit_download_returns_file(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'audit.jsonl').write_text('{"action":"test"}\n', encoding='utf-8')
            with patch.object(self.module, 'DATA_DIR', Path(d)):
                response = self.client.get('/audit/download')
            self.assertEqual(response.status_code, 200)
            self.assertIn('attachment', response.headers.get('Content-Disposition', ''))
            self.assertIn(b'"action"', response.data)

    def test_audit_clear_creates_backup(self):
        with tempfile.TemporaryDirectory() as d:
            active = Path(d, 'audit.jsonl')
            active.write_text('{"action":"test"}\n', encoding='utf-8')
            with patch.object(self.module, 'DATA_DIR', Path(d)):
                response = self.client.post('/audit/clear', headers={
                    'Origin': 'http://localhost', 'Host': 'localhost'})
            self.assertEqual(response.status_code, 303)
            self.assertFalse(active.exists())
            backups = list(Path(d).glob('audit_backup_*.jsonl'))
            self.assertEqual(len(backups), 1)
            self.assertIn('test', backups[0].read_text(encoding='utf-8'))

    def test_audit_clear_rejects_get(self):
        response = self.client.get('/audit/clear')
        self.assertEqual(response.status_code, 405)


if __name__ == '__main__':
    unittest.main()
