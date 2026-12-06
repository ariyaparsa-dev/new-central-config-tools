"""
Feature definitions: what is specific to each profile type.

API logic lives in core.py, page data in views.py / web.py, and changes in
actions_<feature>.py.
"""

from .core import masked


def is_system(p):
    return (str(p.get("name", "")).startswith("sys_")
            or "system generated" in str(p.get("description", "")).lower())


# ---- Switch certificate usage ----------------------------------------------
def cert_summary(p):
    tas = ", ".join(t.get("trusted-certificate", "?")
                    for t in p.get("ta-profiles", []) or []) or "-"
    certs = "; ".join(
        f"{d.get('certificate-name')} ({', '.join(d.get('app-usages', []))})"
        for d in p.get("device-certificates", []) or []) or "-"
    return [("trusted CA", tas), ("device certs", certs)]


# ---- DNS ---------------------------------------------------------------------
def _vrf(d):
    return f"  (vrf {d['vrf']})" if d.get("vrf") else ""


def dns_hosts(p):
    """[(vrf, hostname, (ips...))] sorted."""
    out = []
    for grp in p.get("static-host", []) or []:
        for h in grp.get("host-ip", []) or []:
            ips = h.get("host-ip") or []
            out.append((grp.get("vrf", "default"), h.get("hostname"),
                        tuple(sorted(ips if isinstance(ips, list) else [ips]))))
    return sorted(out)


def dns_servers(p):
    """[(vrf, ip, priority)] sorted by vrf, priority."""
    out = []
    for r in p.get("resolver", []) or []:
        for ns in r.get("name-server", []) or []:
            out.append((r.get("vrf", "default"), ns.get("ip"), ns.get("priority")))
    return sorted(out, key=lambda x: (x[0], x[2] or 0))


def dns_summary(p):
    rows = []
    if p.get("description"):
        rows.append(("description", p["description"]))
    for d in p.get("domain", []) or []:
        rows.append(("domain", f"{d.get('name')}{_vrf(d)}"))
    for d in p.get("domain-list", []) or []:
        names = d.get("name")
        names = ", ".join(names) if isinstance(names, list) else names
        rows.append(("domain-list", f"{names}{_vrf(d)}"))
    for r in p.get("resolver", []) or []:
        for ns in sorted(r.get("name-server", []) or [],
                         key=lambda n: n.get("priority", 0)):
            extra = [f"vlan {ns['vlan']}"] if ns.get("vlan") is not None else []
            if str(ns.get("management-interface")).lower() == "true":
                extra.append("mgmt")
            rows.append(("name-server",
                         f"{ns.get('ip')}  (priority {ns.get('priority', '-')}"
                         f"{', ' + ', '.join(extra) if extra else ''}){_vrf(r)}"))
    for v, h, ips in dns_hosts(p):
        rows.append(("static-host", f"{h} -> {', '.join(ips)}  (vrf {v})"))
    split = (p.get("split-dns") or {}).get("enterprise-domain")
    if split:
        rows.append(("split-dns", ", ".join(split)))
    return rows or [("", "(no entries)")]


def dns_entries(p):
    """Existing entries a user can modify or delete (value -> label)."""
    out = [{"value": f"host|{v}|{h}", "label": f"static host {h} -> "
            f"{', '.join(ips)} (vrf {v})", "current": ", ".join(ips)}
           for v, h, ips in dns_hosts(p)]
    out += [{"value": f"ns|{v}|{ip}", "label": f"name server {ip} "
             f"(priority {pr}, vrf {v})", "current": str(pr)}
            for v, ip, pr in dns_servers(p)]
    return out


# ---- Authentication servers -------------------------------------------------
ADDR_KEYS = ("auth-server-address", "ip-address", "address", "fqdn", "host")


def addr_key(p):
    return next((k for k in ADDR_KEYS if k in p), "auth-server-address")


def auth_summary(p):
    rows = [("type", p.get("type", "-")), ("address", p.get(addr_key(p), "-"))]
    ports = [f"{k} {p[k]}" for k in ("auth-port", "acct-port", "radsec-port")
             if k in p]
    if ports:
        rows.append(("ports", ", ".join(ports)))
    if p.get("enable-radsec") or p.get("radsec"):
        rows.append(("radsec", "enabled"))
    if p.get("description"):
        rows.append(("description", p["description"]))
    return rows


FEATURES = {
    "cert": {
        "title": "Switch certificate usage",
        "path": "network-config/v1alpha1/switch-certificate-usage",
        "list_keys": ("profile",),
        "type_match": lambda t: "switch-certificate-usage" in t,
        "assign_type": "switch-certificate-usage",
        "summary": cert_summary,
        "entries": None,
        "read_only": is_system,
        "mask": False,
    },
    "dns": {
        "title": "DNS",
        "path": "network-config/v1alpha1/dns",
        "list_keys": ("profile", "dns"),
        "type_match": lambda t: t == "dns",
        "assign_type": "dns",
        "summary": dns_summary,
        "entries": dns_entries,
        "read_only": is_system,
        "mask": False,
    },
    "auth": {
        "title": "Authentication servers",
        "path": "network-config/v1alpha1/auth-servers",
        "list_keys": ("auth-server", "profile"),
        "type_match": lambda t: t.rstrip("s") == "auth-server",
        "assign_type": "auth-servers",
        "summary": auth_summary,
        "entries": None,
        "read_only": is_system,
        "mask": True,        # never show shared keys
    },
}


def display(feature_key, profile):
    """Profile as it may be shown to a user (secrets masked if needed)."""
    return masked(profile) if FEATURES[feature_key]["mask"] else profile
