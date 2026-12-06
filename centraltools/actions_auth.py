"""
Authentication server changes.

Central rejects changing auth-server-address in place for switches
("For CX and PVOS, auth-server-address is a mandatory parameter and can not
be modified"), so the change offered here is CLONE: a new Library profile
copied from an existing one, with a new name and address. Pointing switches
at the new profile (server groups / assignments) is still done in Central.

Request (API reference: createauthserversauthserverbyid):
  POST network-config/v1alpha1/auth-servers/{name}
  The key goes in a nested object (a top-level 'shared-key' is rejected):
    "shared-secret-config": {"secret-type": "PLAIN_TEXT",
                             "plaintext-value": "<key>"}
  CIPHER_TEXT + ciphertext-value is used only if Central returned an
  encrypted key for the source server (not seen on the test tenant).
"""

import ipaddress
import json
import re

from .changes import NAME_RE, PlanError, field, new_plan, store, target
from .changes import require_read
from .core import find, is_secret_key
from .features import addr_key, is_system
from .views import endpoint

FEATURE = "auth"
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9-]{1,63})*\.?$")
SECRET_OBJ = "shared-secret-config"


def valid_address(value):
    """IPv4/IPv6 address, hostname or FQDN."""
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return len(value) <= 253 and bool(HOST_RE.match(value))


def _source_ciphertext(src):
    """Encrypted key from the source, if Central returned a usable one."""
    cfg = src.get(SECRET_OBJ)
    if isinstance(cfg, dict):
        value = cfg.get("ciphertext-value")
        if value and set(str(value)) != {"*"}:
            return str(value)
    return None


def plan_change(client, form):
    action = field(form, "action")
    if action != "clone":
        raise PlanError(f"Unknown action {action!r}.")
    t = target(form)
    if t["level"] != "library":
        raise PlanError("Clone works on Library authentication servers.")
    name = t["name"]
    ep = endpoint(client, FEATURE)
    library = ep.library()
    if library is None:
        raise PlanError("Could not read authentication servers from Central.")
    src = find(library, name)
    if src is None:
        raise PlanError(f"Authentication server '{name}' not found.")
    if is_system(src):
        raise PlanError(f"'{name}' is system-generated and read-only.")

    key = addr_key(src)
    current = str(src.get(key, ""))
    new_addr = field(form, "address")
    if not valid_address(new_addr):
        raise PlanError(f"Not a valid IP address, hostname or FQDN: {new_addr!r}")
    if new_addr == current:
        raise PlanError("That is the current address.")
    new_name = field(form, "new_name", NAME_RE)
    if len(new_name) > 63:
        raise PlanError("The profile name can be at most 63 characters.")
    if find(library, new_name):
        raise PlanError(f"'{new_name}' already exists - choose another name.")

    clone = json.loads(json.dumps(src))
    clone.pop("metadata", None)
    clone["name"] = new_name
    clone[key] = new_addr

    # Drop every secret field copied from the source; set the key only via
    # shared-secret-config.
    cipher = _source_ciphertext(src)
    for k in [k for k in clone if is_secret_key(k) or k == SECRET_OBJ]:
        clone.pop(k)

    entered = form.get("shared_key") or ""
    if entered:
        if entered != (form.get("shared_key2") or ""):
            raise PlanError("The two shared keys don't match.")
        clone[SECRET_OBJ] = {"secret-type": "PLAIN_TEXT",
                             "plaintext-value": entered}
        key_note = "entered (sent as plain text over HTTPS)"
    elif cipher:
        clone[SECRET_OBJ] = {"secret-type": "CIPHER_TEXT",
                             "ciphertext-value": cipher}
        key_note = "encrypted key copied from the original"
    elif str(src.get("type", "")).upper() in ("RADIUS", "TACACS", "RADSEC"):
        raise PlanError("Enter the shared key for the new server - Central "
                        "doesn't return the original key.")
    else:
        key_note = "none"

    t = dict(t, name=new_name)

    def read(c):
        return find(require_read(endpoint(c, FEATURE).library()), new_name)

    plan = new_plan(FEATURE, action,
                    f"Clone {name} as {new_name} with {key} {new_addr}", t,
                    base=None, after=clone, read=read,
                    check=lambda cur: cur is not None
                    and str(cur.get(key)) == new_addr)
    plan["next"] = (f"Use Assign on '{new_name}' in the Library list to give "
                    f"it the scope and device function where '{name}' is "
                    "assigned. Leave the old one in place until the switches "
                    "use the new one.")
    plan["summary"] = [("Source", f"{name} ({key} {current or '-'})"),
                       ("New profile", new_name),
                       ("New address", new_addr),
                       ("Shared key", key_note)]
    plan["steps"].append({"desc": "Create the new profile", "method": "POST",
                          "path": ep.item_path(new_name), "params": None,
                          "payload": clone, "stop_if_ok": True})
    plan["next"] = (f"Point anything that uses '{name}' at '{new_name}' and "
                    f"assign it where '{name}' is assigned. Leave '{name}' in "
                    "place until the switches use the new one.")
    return store(plan)
