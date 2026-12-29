"""Offline Flask route regressions. No Central connection or writes."""
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, mock_open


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

    def test_connection_allows_local_client(self):
        response = self.client.get(
            '/connection',
            headers={'Host': 'localhost:5001'},
            environ_overrides={'REMOTE_ADDR': '127.0.0.1'}
        )
        self.assertEqual(response.status_code, 200)

    def test_connection_blocks_remote_client(self):
        response = self.client.get(
            '/connection',
            headers={'Host': 'localhost:5001'},
            environ_overrides={'REMOTE_ADDR': '192.0.2.10'}
        )
        self.assertEqual(response.status_code, 403)

    def test_connection_allows_trusted_gateway(self):
        with patch.object(
            self.module, 'LOCAL_CLIENTS',
            {'127.0.0.1', '::1', '172.30.50.1'}
        ):
            response = self.client.get(
                '/connection',
                headers={'Host': 'localhost:5001'},
                environ_overrides={'REMOTE_ADDR': '172.30.50.1'}
            )
        self.assertEqual(response.status_code, 200)

    def test_connection_blocks_external_hostname(self):
        response = self.client.get(
            '/connection',
            headers={'Host': 'example.com'},
            environ_overrides={'REMOTE_ADDR': '127.0.0.1'}
        )
        self.assertEqual(response.status_code, 403)

    def test_forwarded_header_does_not_bypass_security(self):
        response = self.client.get(
            '/connection',
            headers={
                'Host': 'localhost:5001',
                'X-Forwarded-For': '127.0.0.1'
            },
            environ_overrides={'REMOTE_ADDR': '192.0.2.10'}
        )
        self.assertEqual(response.status_code, 403)

    def test_audit_clear_blocks_remote_client(self):
        response = self.client.post(
            '/audit/clear',
            headers={
                'Host': 'localhost:5001',
                'Origin': 'http://localhost:5001'
            },
            environ_overrides={'REMOTE_ADDR': '192.0.2.10'}
        )
        self.assertEqual(response.status_code, 403)

    def test_api_log_clear_blocks_invalid_origin(self):
        response = self.client.post(
            '/log/clear',
            headers={
                'Host': 'localhost:5001',
                'Origin': 'http://example.com'
            },
            environ_overrides={'REMOTE_ADDR': '127.0.0.1'}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(self.fake.log), 1)

    def test_docker_gateway_discovery(self):
        routes = (
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010016AC 0003 0 0 0 00000000\n"
        )

        with patch("builtins.open", mock_open(read_data=routes)):
            self.assertEqual(
                self.module._docker_gateway(),
                "172.22.0.1"
            )

    def test_docker_gateway_missing_route(self):
        routes = (
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 000016AC 00000000 0001 0 0 0 0000FFFF\n"
        )

        with patch("builtins.open", mock_open(read_data=routes)):
            self.assertIsNone(self.module._docker_gateway())

    def test_docker_gateway_missing_route_file(self):
        with patch("builtins.open", side_effect=FileNotFoundError):
            self.assertIsNone(self.module._docker_gateway())

    def test_docker_gateway_invalid_route(self):
        routes = (
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 INVALID 0003 0 0 0 00000000\n"
        )

        with patch("builtins.open", mock_open(read_data=routes)):
            self.assertIsNone(self.module._docker_gateway())

    def test_docker_gateway_inactive_route(self):
        routes = (
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010016AC 0002 0 0 0 00000000\n"
        )

        with patch("builtins.open", mock_open(read_data=routes)):
            self.assertIsNone(self.module._docker_gateway())

if __name__ == '__main__':
    unittest.main()

