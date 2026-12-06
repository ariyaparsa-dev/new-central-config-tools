"""
Shared New Central API layer used by every feature, the CLI and Flask.

No input() or print() here - functions return data so the CLI and the web
front end can both use them.

Behaviour confirmed on a live tenant:
  - Sites: GET network-config/v1/sites (limit/offset); fallback sites-health
  - Global scope ID: GET network-config/v1/global -> scopeId
  - Devices: GET network-monitoring/v1/device-inventory, filter by siteName
    only (site+function filter returned nothing); function matched locally
  - Library profiles: GET <profile path> with no params
  - In effect at a scope: GET <profile path>
        view_type=LOCAL, scope_id, persona
    This returns Library profiles assigned at the scope as well as real
    local profiles; metadata.count_objects_in_module gives LOCAL/SHARED.
  - Assignments: GET network-config/v1alpha1/config-assignments
        scope-id, device-function  (profile-type: dns, auth-servers,
        switch-certificate-usage)
"""

import json
import os
import re
import time
from datetime import datetime
from urllib.parse import quote

from pycentral import NewCentralBase

SITES_PATH = "network-config/v1/sites"
SITES_HEALTH_PATH = "network-monitoring/v1/sites-health"
GLOBAL_PATH = "network-config/v1/global"
ASSIGN_PATH = "network-config/v1alpha1/config-assignments"
DEVICE_INV_PATH = "network-monitoring/v1/device-inventory"

SITES_PAGE_SIZE = 100
DEVICE_PAGE_SIZE = 1000
MAX_PAGES = 50
LOG_LIMIT = 500          # API calls kept in memory
ASSIGN_TTL = 60          # seconds the all-assignments index is cached

SCOPE_LEVELS = [("global", "Global"), ("site_collection", "Site Collections"),
                ("site", "Sites"), ("device_group", "Device Groups"),
                ("device", "Devices")]
# List APIs for these levels are not confirmed yet - the first path that
# returns HTTP 200 is used.
SCOPE_LIST_PATHS = {
    "site_collection": ("network-config/v1/site-collections",
                        "network-config/v1alpha1/site-collections"),
    "device_group": ("network-config/v1/device-groups",
                     "network-config/v1alpha1/device-groups"),
}

SWITCH_PERSONAS = ["ACCESS_SWITCH", "CORE_SWITCH", "AGG_SWITCH"]

# Query-parameter styles for reading what is in effect at a scope.
# Style 1 is confirmed (cert usage, DNS). Style 2 matches the API reference.
READ_STYLES = [
    ("view_type/scope_id/persona",
     lambda sid, p: {"view_type": "LOCAL", "scope_id": sid, "persona": p}),
    ("object-type/scope-id/device-function",
     lambda sid, p: {"object-type": "LOCAL", "scope-id": sid,
                     "device-function": p}),
]

# Query-parameter styles for writing a LOCAL profile. Style 1 is confirmed.
WRITE_STYLES = [
    ("object_type/scope_id/persona",
     lambda sid, p: {"object_type": "LOCAL", "scope_id": sid, "persona": p}),
    ("object-type/scope-id/device-function",
     lambda sid, p: {"object-type": "LOCAL", "scope-id": sid,
                     "device-function": p}),
]


# ---- Small helpers ----------------------------------------------------------
def pretty(obj):
    return json.dumps(obj, indent=2, default=str)


def ok(code):
    return code in (200, 201, 202, 204)


def norm_func(value):
    """'Access Switch' / 'access-switch' / 'ACCESS_SWITCH' -> 'ACCESS_SWITCH'."""
    return str(value or "").strip().upper().replace(" ", "_").replace("-", "_")


def list_items(body):
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in ("items", "sites", "data", "result"):
            if isinstance(body.get(key), list):
                return body[key]
    return []


SECRET_HINTS = ("shared-key", "secret", "password", "passphrase", "psk",
                "plaintext", "ciphertext")


def is_secret_key(key):
    k = str(key).lower()
    if k.endswith("-type"):            # e.g. secret-type: PLAIN_TEXT
        return False
    return k.endswith("key") or any(h in k for h in SECRET_HINTS)


def masked(obj):
    """Deep copy with secret values replaced - safe to show or save."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                out[k] = masked(v)
            elif is_secret_key(k) and v not in (None, ""):
                out[k] = "********"
            else:
                out[k] = v
        return out
    if isinstance(obj, list):
        return [masked(i) for i in obj]
    return obj


def same_json(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def find(profiles, name):
    return next((p for p in profiles or [] if p.get("name") == name), None)


# ---- Client -----------------------------------------------------------------
class CentralClient:
    """Thin wrapper around pycentral's NewCentralBase.

    Every call is recorded in self.log (secrets masked, duration in ms, last
    LOG_LIMIT calls) so the CLI can save it and the web UI can show it.
    """

    def __init__(self, token_file):
        if not os.path.exists(token_file):
            raise FileNotFoundError(
                f"Token file '{token_file}' not found. Please provide a valid "
                "token file.")
        self.conn = NewCentralBase(token_info=token_file)
        self.log = []
        self._global_id = None
        self._sites = None
        self._assign = None
        self._scope_cache = {}

    @classmethod
    def from_script_dir(cls, script_file, name="token.yaml"):
        """token.yaml next to the calling script (same rule as the old tools)."""
        folder = os.path.dirname(os.path.abspath(script_file))
        return cls(os.path.join(folder, name))

    def call(self, method, path, data=None, params=None):
        kwargs = {"api_method": method, "api_path": path}
        if data is not None:
            kwargs["api_data"] = data
        if params is not None:
            kwargs["api_params"] = params
        start = time.monotonic()
        resp = self.conn.command(**kwargs)
        ms = int((time.monotonic() - start) * 1000)
        code, body = resp.get("code"), resp.get("msg")
        self.log.append({
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "method": method,
            "path": path,
            "params": params,
            "data": masked(data),
            "code": code,
            "ms": ms,
            "body": masked(body)
        })
        del self.log[:-LOG_LIMIT]
        return code, body

    # -- Scopes ---------------------------------------------------------------
    def global_scope_id(self):
        if self._global_id is None:
            code, body = self.call("GET", GLOBAL_PATH)
            if ok(code) and isinstance(body, dict):
                for key in ("scopeId", "scope-id", "id"):
                    if body.get(key):
                        self._global_id = str(body[key])
                        break
        return self._global_id

    def sites(self, refresh=False):
        """Sorted [{'name', 'scope_id'}], Global first if available."""
        if self._sites is not None and not refresh:
            return self._sites
        found = []
        for path in (SITES_PATH, SITES_HEALTH_PATH):
            seen, offset = set(), 0
            for _ in range(MAX_PAGES):
                code, body = self.call("GET", path, params={
                    "limit": SITES_PAGE_SIZE, "offset": offset})
                if not ok(code):
                    break
                items, new = list_items(body), 0
                for item in items:
                    name = next((item.get(k) for k in
                                 ("scopeName", "siteName", "name", "scope-name")
                                 if item.get(k)), None)
                    sid = next((item.get(k) for k in
                                ("scopeId", "siteId", "id", "scope-id")
                                if item.get(k)), None)
                    if name and sid and str(sid) not in seen:
                        seen.add(str(sid))
                        found.append({"name": str(name), "scope_id": str(sid),
                                      "device_count": item.get("deviceCount")})
                        new += 1
                if len(items) < SITES_PAGE_SIZE or new == 0:
                    break
                offset += SITES_PAGE_SIZE
            if found:
                break
        found.sort(key=lambda s: s["name"].lower())
        gid = self.global_scope_id()
        if gid:
            found.insert(0, {"name": "Global", "scope_id": gid,
                             "is_global": True})
        self._sites = found
        return found

    # -- Devices --------------------------------------------------------------
    def _device_pages(self, filter_str):
        items, cursor = [], None
        for _ in range(MAX_PAGES):
            params = {"limit": DEVICE_PAGE_SIZE}
            if filter_str:
                params["filter"] = filter_str
            if cursor:
                params["next"] = cursor
            code, body = self.call("GET", DEVICE_INV_PATH, params=params)
            if not ok(code):
                return None
            items += list_items(body)
            cursor = body.get("next") if isinstance(body, dict) else None
            if not cursor:
                break
        return items

    def site_devices(self, site_name, site_id, persona=None):
        """(matching, others): matching is a list of {'name', 'serial',
        'scope_id', 'function'} for the persona (all devices if None), others
        maps function -> names. matching is None if inventory can't be read."""
        items = None
        for flt in (f"siteName eq '{site_name}'", f"siteId eq '{site_id}'"):
            items = self._device_pages(flt)
            if items:
                break
        if items is None:
            return None, {}
        matching, others = [], {}
        for d in items:
            func = norm_func(d.get("deviceFunction") or d.get("device-function")
                             or d.get("persona"))
            sid = d.get("scopeId") or d.get("scope-id") or d.get("scopeID")
            name = d.get("deviceName") or d.get("serialNumber") or "?"
            if not sid:
                continue
            if persona is None or func == persona:
                matching.append({"name": str(name),
                                 "serial": d.get("serialNumber", "?"),
                                 "scope_id": str(sid), "function": func})
            else:
                others.setdefault(func or "(blank)", []).append(str(name))
        matching.sort(key=lambda x: x["name"].lower())
        return matching, others

    # -- Assignments ----------------------------------------------------------
    def assigned(self, scope_id, persona, type_match):
        """Profile names assigned directly at a scope. type_match(str)->bool
        decides which profile-type values count. None if the call fails."""
        code, body = self.call("GET", ASSIGN_PATH, params={
            "scope-id": scope_id, "device-function": persona})
        if not ok(code):
            return None
        items = body.get("config-assignment") if isinstance(body, dict) else None

        if not isinstance(items, list):
            return None

        relevant = [
            a for a in items
            if isinstance(a, dict)
            and type_match(str(a.get("profile-type", "")).lower())
            and str(a.get("scope-id", scope_id)) == str(scope_id)
        ]

        if any(not a.get("profile-instance") for a in relevant):
            return None
        return sorted({
            str(a["profile-instance"])
            for a in relevant
        })

    def all_assignments(self, personas, refresh=False):
        """Every assignment as dicts {scope_id, scope_name, scope_kind,
        persona, type, name}; returns (list, how) or (None, how).
        Tries one unfiltered query first, then Global + each site x persona.
        Cached for ASSIGN_TTL seconds; cleared after every applied change."""
        if self._assign and not refresh and \
                time.monotonic() - self._assign[0] < ASSIGN_TTL:
            return self._assign[1], self._assign[2]
        scopes = self.sites()
        code, body = self.call("GET", ASSIGN_PATH)
        items = body.get("config-assignment") \
            if ok(code) and isinstance(body, dict) else None
        how = "all assignments (one query)"
        if not isinstance(items, list):
            items, failed = [], 0
            for s in scopes:
                for p in personas:
                    c, b = self.call("GET", ASSIGN_PATH, params={
                        "scope-id": s["scope_id"], "device-function": p})
                    if ok(c) and isinstance(b, dict):
                        items += b.get("config-assignment", []) or []
                    else:
                        failed += 1
            how = (f"Global + {len(scopes) - 1} sites x "
                   f"{', '.join(personas)}")
            if failed == len(scopes) * len(personas):
                return None, how
        names = {s["scope_id"]: s["name"] for s in scopes}
        gid = self.global_scope_id()
        out = []
        for a in items:
            sid = str(a.get("scope-id", ""))
            stype = str(a.get("scope-type") or "").upper()
            kind = ("global" if sid == gid else "site" if sid in names
                    else stype.lower().replace("_", " ") or "other")
            label = names.get(sid) or a.get("scope-name") or sid
            if kind == "global" or re.fullmatch(r"[0-9a-f]{32}", str(label)):
                label, kind = "Global", "global"
            out.append({"scope_id": sid,
                        "scope_name": label,
                        "scope_kind": kind,
                        "persona": str(a.get("device-function", "")),
                        "type": str(a.get("profile-type", "")).lower(),
                        "name": str(a.get("profile-instance", ""))})
        self._assign = (time.monotonic(), out, how)
        return out, how

    def invalidate_assignments(self):
        self._assign = None
    def scope_list(self, level, refresh=False):
        """[{name, scope_id, function?}] for a scope level, or None."""
        if level in self._scope_cache and not refresh:
            return self._scope_cache[level]
        out = None
        if level == "global":
            gid = self.global_scope_id()
            out = [{"name": "Global", "scope_id": gid}] if gid else None
        elif level == "site":
            out = [{"name": s["name"], "scope_id": s["scope_id"]}
                   for s in self.sites() if not s.get("is_global")]
        elif level == "device":
            items = self._device_pages(None)
            if items is not None:
                out = []
                for d in items:
                    sid = d.get("scopeId") or d.get("scope-id") or d.get("scopeID")
                    if not sid:
                        continue        # not onboarded - can't be assigned
                    name = d.get("deviceName") or d.get("serialNumber") or "?"
                    site = d.get("siteName") or "no site"
                    out.append({"name": f"{name} [{d.get('serialNumber', '?')}]"
                                        f" - {site}",
                                "scope_id": str(sid),
                                "function": norm_func(d.get("deviceFunction"))})
        elif level in SCOPE_LIST_PATHS:
            for path in SCOPE_LIST_PATHS[level]:
                code, body = self.call("GET", path,
                                       params={"limit": 100, "offset": 0})
                if not ok(code):
                    continue
                out = []
                for item in list_items(body):
                    name = next((item.get(k) for k in
                                 ("scopeName", "name", "groupName",
                                  "collectionName", "scope-name")
                                 if item.get(k)), None)
                    sid = next((item.get(k) for k in
                                ("scopeId", "id", "scope-id", "groupId",
                                 "collectionId") if item.get(k)), None)
                    if name and sid:
                        out.append({"name": str(name), "scope_id": str(sid)})
                break
        if out is not None:
            out.sort(key=lambda i: i["name"].lower())
            self._scope_cache[level] = out
        return out

# ---- Profile endpoint -------------------------------------------------------
class ProfileEndpoint:
    """One configuration profile type (cert usage, DNS, auth servers...)."""

    def __init__(self, client, path, list_keys, type_match):
        self.client = client
        self.path = path
        self.list_keys = list_keys
        self.type_match = type_match
        self.read_style = None        # remembered once one works

    def item_path(self, name, *rest):
        parts = [self.path, quote(name, safe="")]
        parts += [quote(str(r), safe="") for r in rest]
        return "/".join(parts)

    def _extract(self, body):
        items = None
        if isinstance(body, list):
            items = body
        elif isinstance(body, dict):
            for key in self.list_keys + ("profile", "items", "data", "result"):
                if isinstance(body.get(key), list):
                    items = body[key]
                    break
            if items is None and body.get("name"):
                items = [body]
        if items is None or any(not isinstance(p, dict) or not p.get("name")
                                for p in items):
            return None
        return items

    @staticmethod
    def _meta(body):
        if not isinstance(body, dict):
            return {}
        return (body.get("metadata") or {}).get("count_objects_in_module") or {}

    def library(self):
        """Library (shared) profiles, or None if the call fails."""
        code, body = self.client.call("GET", self.path)
        return self._extract(body) if ok(code) else None

    def in_effect(self, scope_id, persona):
        """Everything in effect at a scope: {'profiles', 'meta', 'style'}."""
        styles = READ_STYLES

        for style, make in styles:
            code, body = self.client.call("GET", self.path,
                                          params=make(scope_id, persona))
            if ok(code):
                profiles = self._extract(body)
                if profiles is None:
                    continue
                self.read_style = style
                return {"profiles": profiles,
                        "meta": self._meta(body), "style": style}
        return None

    def local_only(self, scope_id, persona, library=None):
        """Profiles actually created at the scope (not assigned Library ones).

        Uses the LOCAL count from the metadata; if that is missing or mixed,
        drops profiles identical to their Library copy.
        """
        res = self.in_effect(scope_id, persona)
        if res is None:
            return None
        profiles, n_local = res["profiles"], res["meta"].get("LOCAL")
        if n_local is not None:
            n_local = int(n_local)
            if n_local == 0:
                return []
            if n_local >= len(profiles):
                return profiles
        if library is None:
            library = self.library() or []
        lib = {p.get("name"): p for p in library}
        return [p for p in profiles
                if not (p.get("name") in lib and same_json(lib[p["name"]], p))]

    def assigned(self, scope_id, persona):
        return self.client.assigned(scope_id, persona, self.type_match)
