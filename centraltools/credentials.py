"""Validate and install a local credential file without changing PyCentral auth."""
import os
import re
import tempfile
from pathlib import Path

import yaml

CENTRAL_GATEWAYS = {
    "APAC-SOUTH1": "https://au1.api.central.arubanetworks.com",
    "APAC-1": "https://in1.api.central.arubanetworks.com",
    "APAC-EAST1": "https://jp1.api.central.arubanetworks.com",
    "Canada-1": "https://ca1.api.central.arubanetworks.com",
    "China": "https://cn1.api.central.arubanetworks.com.cn",
    "EU-1": "https://de1.api.central.arubanetworks.com",
    "EU-Central2": "https://de2.api.central.arubanetworks.com",
    "EU-Central3": "https://de3.api.central.arubanetworks.com",
    "UK": "https://gb1.api.central.arubanetworks.com",
    "UAE": "https://ae1.api.central.arubanetworks.com",
    "US-1": "https://us1.api.central.arubanetworks.com",
    "US-2": "https://us2.api.central.arubanetworks.com",
    "US-WEST-4": "https://us4.api.central.arubanetworks.com",
    "US-WEST-5": "https://us5.api.central.arubanetworks.com",
    "US-East1": "https://us6.api.central.arubanetworks.com",
}

class CredentialError(Exception):
    """Safe, user-facing error that does not include credential contents."""


def credentials_from_form(form):
    base_url = (form.get("base_url") or "").strip()
    client_id = (form.get("client_id") or "").strip()
    client_secret = form.get("client_secret") or ""
    if not base_url or not client_id or not client_secret.strip():
        raise CredentialError("Enter the API base URL, client ID and secret, or choose a YAML file.")
    if base_url not in CENTRAL_GATEWAYS.values():
        raise CredentialError("Choose a Central API gateway from the list.")
    return yaml.safe_dump({"new_central": {"base_url": base_url,
                          "client_id": client_id, "client_secret": client_secret}},
                          sort_keys=False).encode("utf-8")


def install_yaml(destination, raw, client_factory):
    if not raw or len(raw) > 65536:
        raise CredentialError("Choose a non-empty YAML file of at most 64 KB.")
    try:
        config = yaml.safe_load(raw)
    except (yaml.YAMLError, UnicodeError, RecursionError):
        raise CredentialError("The uploaded file is not valid YAML.") from None
    central = config.get("new_central") if isinstance(config, dict) else None
    if not isinstance(central, dict) or not central:
        raise CredentialError("The YAML file must contain a new_central section.")
    if set(config) != {"new_central"}:
        raise CredentialError("Upload a Central-only YAML file containing just new_central.")
    if any(not isinstance(key, str) or not isinstance(value, (str, int, float, bool, type(None)))
           or ("url" in key.lower() and key != "base_url")
           for key, value in central.items()):
        raise CredentialError("The new_central section must contain simple credential values.")
    base_url = central.get("base_url")
    cluster = central.get("cluster_name")
    if base_url and cluster:
        raise CredentialError("Use a Central API base URL or cluster name, not both.")
    if base_url:
        host_re = r"https://(?:[a-z0-9-]+\.api|apigw-[a-z0-9-]+)\.central\.arubanetworks\.com/?"
        if not isinstance(base_url, str) or (
            base_url.rstrip("/") not in CENTRAL_GATEWAYS.values()
            and not re.fullmatch(host_re, base_url, re.I)
        ):
            raise CredentialError("Use the HTTPS Central API base URL without an API path.")
    elif not isinstance(cluster, str) or not re.fullmatch(r"[A-Za-z0-9-]{2,40}", cluster):
        raise CredentialError("The new_central section needs a Central API base URL or cluster name.")
    try:
        # Keep any SDK-refreshed token in the candidate file until the probe passes.
        with tempfile.TemporaryDirectory(prefix=".cnx-credentials-", dir=destination.parent) as tmp:
            candidate = Path(tmp) / "token.yaml"
            with os.fdopen(os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(yaml.safe_dump(config, sort_keys=False).encode("utf-8"))
            try:
                client = client_factory(str(candidate))
                if not client.global_scope_id():
                    raise CredentialError("Central did not return a Global scope. Check the credentials and read permissions.")
            except CredentialError:
                raise
            except Exception:
                raise CredentialError("Could not connect to Central using that file. Check credentials and network access.") from None
            os.replace(candidate, destination)
    except OSError:
        raise CredentialError("Could not save token.yaml. Check the project folder permissions.") from None
