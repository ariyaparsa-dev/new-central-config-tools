from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
import yaml
from centraltools.credentials import CredentialError, credentials_from_form, install_yaml


class CredentialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "token.yaml"
        self.raw = credentials_from_form(dict(base_url="https://us5.api.central.arubanetworks.com", client_id="fake-id", client_secret="fake-secret"))

    def test_creates_yaml_via_path_client(self):
        def make_client(path):
            self.assertFalse(self.dest.exists())
            staged = Path(path)
            self.assertEqual(staged.name, "token.yaml")
            config = yaml.safe_load(staged.read_bytes())
            self.assertEqual(config["new_central"]["client_id"], "fake-id")
            config["new_central"]["access_token"] = "mock-refreshed-token"
            staged.write_text(yaml.safe_dump(config), encoding="utf-8")
            client = Mock()
            client.global_scope_id.return_value = "123"
            return client
        install_yaml(self.dest, self.raw, make_client)
        self.assertEqual(yaml.safe_load(self.dest.read_bytes())["new_central"]["access_token"], "mock-refreshed-token")

    def test_failed_probe_preserves_existing_file(self):
        self.dest.write_bytes(b"original")
        factory = Mock()
        factory.return_value.global_scope_id.return_value = None
        with self.assertRaises(CredentialError):
            install_yaml(self.dest, self.raw, factory)
        self.assertEqual(self.dest.read_bytes(), b"original")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_rejects_unapproved_destination_before_sdk(self):
        factory = Mock()
        with self.assertRaises(CredentialError):
            install_yaml(self.dest, self.raw.replace(b"us5.api.central.arubanetworks.com", b"example.com"), factory)
        factory.assert_not_called()

    def test_valid_upload_replaces_existing_file(self):
        self.dest.write_bytes(b"original")
        factory = Mock()
        factory.return_value.global_scope_id.return_value = "123"
        install_yaml(self.dest, self.raw, factory)
        self.assertEqual(yaml.safe_load(self.dest.read_bytes()), yaml.safe_load(self.raw))
