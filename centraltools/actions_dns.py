"""
DNS profile changes: add / modify / delete static hosts and name servers.

Requests (from central_dns_tool_v4.py; add was confirmed on a live tenant):
  Add entry        PATCH <path>/{name}  body = only the new entry
                   (PATCH merges lists). Fallback: PUT with the whole profile.
  Modify / delete  PUT   <path>/{name}  body = whole updated profile
  Library profile  no query params
  Local profile    object_type=LOCAL, scope_id, persona; the hyphenated
                   style is tried next only if no Library profile has the
                   same name (otherwise ignored params could hit the Library)
"""

import ipaddress
import json
import re

from .changes import (VRF_RE, PlanError, field, local_params, new_plan,
                      store, target)
from .changes import require_read
from .core import find
from .features import FEATURES, dns_hosts, dns_servers, is_system
from .views import endpoint

FEATURE = "dns"
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9-]{1,63})*\.?$")


def clean(profile):
    p = json.loads(json.dumps(profile))
    p.pop("metadata", None)
    return p


def set_host(profile, vrf, hostname, ips):
    """Add or replace a static host. ips=None deletes it."""
    groups = profile.setdefault("static-host", [])
    for g in groups:
        if g.get("vrf", "default") == vrf:
            g["host-ip"] = [h for h in g.get("host-ip", [])
                            if h.get("hostname") != hostname]
    if ips is not None:
        grp = next((g for g in groups if g.get("vrf", "default") == vrf), None)
        if grp is None:
            grp = {"vrf": vrf, "host-ip": []}
            groups.append(grp)
        grp["host-ip"].append({"hostname": hostname, "host-ip": list(ips)})
    profile["static-host"] = [g for g in groups if g.get("host-ip")]
    if not profile["static-host"]:
        profile.pop("static-host")


def set_server(profile, vrf, ip, priority):
    """Add or replace a name server. priority=None deletes it."""
    resolvers = profile.setdefault("resolver", [])
    old = {}
    for r in resolvers:
        if r.get("vrf", "default") == vrf:
            for n in r.get("name-server", []):
                if n.get("ip") == ip:
                    old = n
            r["name-server"] = [n for n in r.get("name-server", [])
                                if n.get("ip") != ip]
    if priority is not None:
        r = next((x for x in resolvers if x.get("vrf", "default") == vrf), None)
        if r is None:
            r = {"vrf": vrf, "name-server": []}
            resolvers.append(r)
        new = dict(old)                       # keep vlan / management-interface
        new.update({"ip": ip, "priority": priority})
        r["name-server"].append(new)
        r["name-server"].sort(key=lambda n: n.get("priority", 0))
    profile["resolver"] = [x for x in resolvers if x.get("name-server")]
    if not profile["resolver"]:
        profile.pop("resolver")


def _ip(value, what="IP address"):
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise PlanError(f"Invalid {what}: {value!r}") from None


def _ips(raw):
    ips = [_ip(i) for i in (raw or "").split(",") if i.strip()]
    if not ips:
        raise PlanError("Enter at least one IP address.")
    return ips


def _priority(raw, taken):
    if not (raw or "").strip().isdigit() or int(raw) < 1:
        raise PlanError("Priority must be a positive number.")
    if int(raw) in taken:
        raise PlanError(f"Priority {raw} is already used in this VRF.")
    return int(raw)


def plan_change(client, form):
    action = field(form, "action")
    if action not in ("add_host", "add_ns", "modify", "delete"):
        raise PlanError(f"Unknown action {action!r}.")
    t = target(form)
    name = t["name"]
    ep = endpoint(client, FEATURE)
    library = ep.library()
    if library is None:
        raise PlanError("Could not read Library DNS profiles from Central.")
    if t["level"] == "library":
        base = find(library, name)
    else:
        local = ep.local_only(t["scope_id"], t["persona"], library)
        if local is None:
            raise PlanError("Could not read local DNS profiles for this scope.")
        base = find(local, name)
    if base is None:
        raise PlanError(f"DNS profile '{name}' not found at this level.")
    if is_system(base):
        raise PlanError(f"'{name}' is system-generated and read-only.")

    desired = clean(base)
    hosts, servers = dns_hosts(base), dns_servers(base)

    if action == "add_host":
        vrf = field(form, "vrf", VRF_RE, required=False) or "default"
        host = field(form, "hostname", HOST_RE)
        if any(v == vrf and h == host for v, h, _ in hosts):
            raise PlanError(f"{host} already exists in vrf {vrf} - use "
                            "Modify instead.")
        ips = _ips(form.get("ips"))
        set_host(desired, vrf, host, ips)
        title = f"Add static host {host} -> {', '.join(ips)} (vrf {vrf})"
        kind, extract = "host", dns_hosts
    elif action == "add_ns":
        vrf = field(form, "vrf", VRF_RE, required=False) or "default"
        ip = _ip(field(form, "ns_ip"), "name server IP")
        if any(v == vrf and i == ip for v, i, _ in servers):
            raise PlanError(f"{ip} already exists in vrf {vrf} - use Modify "
                            "instead.")
        used = {p for v, _, p in servers if v == vrf}
        pr = _priority(form.get("priority") or str(max(used, default=0) + 1),
                       used)
        set_server(desired, vrf, ip, pr)
        title = f"Add name server {ip} priority {pr} (vrf {vrf})"
        kind, extract = "ns", dns_servers
    else:
        entry = field(form, "entry")
        parts = entry.split("|", 2)
        if len(parts) != 3 or parts[0] not in ("host", "ns"):
            raise PlanError("Pick an existing entry.")
        kind, vrf, key = parts
        if kind == "host":
            cur = next((e for e in hosts if e[0] == vrf and e[1] == key), None)
            if cur is None:
                raise PlanError(f"Static host {key} (vrf {vrf}) not found.")
            extract = dns_hosts
            if action == "delete":
                set_host(desired, vrf, key, None)
                title = f"Delete static host {key} (vrf {vrf})"
            else:
                ips = _ips(form.get("value"))
                set_host(desired, vrf, key, ips)
                title = (f"Modify static host {key} (vrf {vrf}): "
                         f"{', '.join(cur[2])} -> {', '.join(ips)}")
        else:
            cur = next((e for e in servers if e[0] == vrf and e[1] == key), None)
            if cur is None:
                raise PlanError(f"Name server {key} (vrf {vrf}) not found.")
            extract = dns_servers
            if action == "delete":
                set_server(desired, vrf, key, None)
                title = f"Delete name server {key} (vrf {vrf})"
            else:
                used = {p for v, i, p in servers if v == vrf and i != key}
                pr = _priority(form.get("value"), used)
                set_server(desired, vrf, key, pr)
                title = (f"Modify name server {key} (vrf {vrf}): priority "
                         f"{cur[2]} -> {pr}")

    want = extract(desired)
    if want == extract(base):
        raise PlanError("Nothing to change.")

    def read(c):
        e = endpoint(c, FEATURE)
        if t["level"] == "library":
            return find(require_read(e.library()), name)
        library_now = require_read(e.library())
        local_now = require_read(e.local_only(t["scope_id"], t["persona"], library_now))
        return find(local_now, name)

    plan = new_plan(FEATURE, action, title, t, base=base, before=base,
                    after=desired, read=read,
                    check=lambda cur: cur is not None and extract(cur) == want)

    path = ep.item_path(name)
    if t["level"] == "library":
        styles = [None]
    else:
        styles = [local_params(t["scope_id"], t["persona"], 0)]
        if find(library, name) is None:
            styles.append(local_params(t["scope_id"], t["persona"], 1))

    if action in ("add_host", "add_ns"):
        delta = {"name": name}
        new_entries = [e for e in want if e not in extract(base)]
        for e in new_entries:
            if kind == "host":
                set_host(delta, e[0], e[1], list(e[2]))
            else:
                set_server(delta, e[0], e[1], e[2])
        for params in styles:
            plan["steps"].append({"desc": "Add entry (PATCH merges lists)",
                                  "method": "PATCH", "path": path,
                                  "params": params, "payload": delta})
    else:
        for params in styles:
            plan["steps"].append({"desc": "Replace the whole profile",
                                  "method": "PUT", "path": path,
                                  "params": params, "payload": desired})
    return store(plan)
