"""
Switch certificate usage changes.

Requests confirmed on a live tenant:
  Add to Library profile   PATCH <path>            {"profile": [profile]}
  Add to local override    PATCH <path> + LOCAL    {"profile": [profile]}
  New local override       POST  <path> + LOCAL    {"profile": [profile]}
  Delete local override    DELETE <path>/{name} + LOCAL
  Remove a usage           PATCH merges lists, so it can't remove. Tried in
                           order, stops at the first verified result:
                             DELETE <path>/{name}/device-certificates/{cert}
                             PUT    <path>/{name}  {"profile": [profile]}
                             PUT    <path>/{name}  profile
"""

import json
import re

from .changes import (PlanError, field, local_params, new_plan, store,
                      target)
from .changes import require_read
from .core import find
from .features import FEATURES, is_system
from .views import endpoint

FEATURE = "cert"
PATH = FEATURES[FEATURE]["path"]
CERT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
USAGE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")


def has_usage(profile, cert, usages):
    return bool(profile) and any(
        d.get("certificate-name") == cert
        and set(usages) <= set(d.get("app-usages", []))
        for d in profile.get("device-certificates", []) or [])


def has_any_usage(profile, cert, usages):
    return bool(profile) and any(
        d.get("certificate-name") == cert
        and set(usages) & set(d.get("app-usages", []))
        for d in profile.get("device-certificates", []) or [])


def add_usage(existing, cert, usages):
    profile = json.loads(json.dumps(existing))
    profile.pop("metadata", None)
    certs = profile.setdefault("device-certificates", [])
    entry = next((c for c in certs if c.get("certificate-name") == cert), None)
    if entry:
        merged = list(entry.get("app-usages", []))
        merged += [u for u in usages if u not in merged]
        entry["app-usages"] = merged
    else:
        certs.append({"certificate-name": cert, "app-usages": list(usages)})
    return profile


def remove_usage(existing, cert, usages):
    profile = json.loads(json.dumps(existing))
    profile.pop("metadata", None)
    kept, fully_removed = [], False
    for d in profile.get("device-certificates", []) or []:
        if d.get("certificate-name") == cert:
            left = [u for u in d.get("app-usages", []) if u not in usages]
            if not left:
                fully_removed = True
                continue
            d["app-usages"] = left
        kept.append(d)
    profile["device-certificates"] = kept
    return profile, fully_removed


def _usages(form):
    raw = (form.get("usages") or "").upper().replace(" ", "")
    usages = [u for u in raw.split(",") if u]
    if not usages:
        raise PlanError("Enter at least one app usage, e.g. RADSEC_CLIENT.")
    bad = [u for u in usages if not USAGE_RE.match(u)]
    if bad:
        raise PlanError(f"Invalid app usage: {', '.join(bad)}")
    return list(dict.fromkeys(usages))


def plan_change(client, form):
    action = field(form, "action")
    if action not in ("add", "remove", "delete"):
        raise PlanError(f"Unknown action {action!r}.")
    t = target(form)
    ep = endpoint(client, FEATURE)
    library = ep.library()
    if library is None:
        raise PlanError("Could not read Library profiles from Central.")
    lib_p = find(library, t["name"])
    loc_p = None
    if t["level"] == "local":
        local = ep.local_only(t["scope_id"], t["persona"], library)
        if local is None:
            raise PlanError("Could not read local profiles for this scope.")
        loc_p = find(local, t["name"])
    base = lib_p if t["level"] == "library" else loc_p
    if (base or lib_p) is not None and is_system(base or lib_p):
        raise PlanError(f"'{t['name']}' is system-generated and read-only.")
    if t["level"] == "library" and base is None:
        raise PlanError(f"Library profile '{t['name']}' not found.")

    params = local_params(t["scope_id"], t["persona"]) \
        if t["level"] == "local" else None
    name = t["name"]

    def read(c):
        e = endpoint(c, FEATURE)
        if t["level"] == "library":
            return find(require_read(e.library()), name)
        library_now = require_read(e.library())
        local_now = require_read(e.local_only(t["scope_id"], t["persona"], library_now))
        return find(local_now, name)

    if action == "delete":
        if t["level"] != "local" or base is None:
            raise PlanError("Only an existing local override can be deleted.")
        plan = new_plan(FEATURE, action, f"Delete local override {name}", t,
                        base=base, before=base, removes=True, read=read,
                        check=lambda cur: cur is None)
        plan["summary"].append(("Result", "This scope falls back to the "
                                f"Library profile '{name}'." if lib_p else
                                "The profile is removed from this scope."))
        plan["steps"].append({"desc": "Delete local override",
                              "method": "DELETE", "path": ep.item_path(name),
                              "params": params, "payload": None})
        if lib_p:
            plan["after_check"] = lambda c: (
                None if find(require_read(endpoint(c, FEATURE).library()), name) else
                f"Library profile '{name}' is no longer listed - check the "
                "Library in the Central UI.")
        return store(plan)

    cert = field(form, "cert", CERT_RE)
    usages = _usages(form)
    change = f"{cert} -> {', '.join(usages)}"

    if action == "add":
        if base is None:
            seed = lib_p if lib_p is not None else {"name": name}
            after = add_usage(seed, cert, usages)
            plan = new_plan(FEATURE, action,
                            f"New local override {name} with {change}", t,
                            base=None, after=after, read=read,
                            check=lambda cur: has_usage(cur, cert, usages))
            plan["steps"].append({"desc": "Create local override",
                                  "method": "POST", "path": PATH,
                                  "params": params,
                                  "payload": {"profile": [after]},
                                  "stop_if_ok": True})
            return store(plan)
        if has_usage(base, cert, usages):
            raise PlanError(f"'{name}' already has {change}. Nothing to change.")
        after = add_usage(base, cert, usages)
        plan = new_plan(FEATURE, action, f"Add {change} to {name}", t,
                        base=base, before=base, after=after, read=read,
                        check=lambda cur: has_usage(cur, cert, usages))
        plan["steps"].append({"desc": "Add usage", "method": "PATCH",
                              "path": PATH, "params": params,
                              "payload": {"profile": [after]}})
        return store(plan)

    # remove
    if base is None:
        raise PlanError(f"No local override '{name}' at this scope.")
    if not has_any_usage(base, cert, usages):
        raise PlanError(f"'{name}' does not have {change}.")
    after, cert_gone = remove_usage(base, cert, usages)
    plan = new_plan(FEATURE, action, f"Remove {change} from {name}", t,
                    base=base, before=base, after=after, read=read,
                    check=lambda cur: cur is not None
                    and not has_any_usage(cur, cert, usages))
    if cert_gone:
        plan["steps"].append({
            "desc": "Delete the certificate entry", "method": "DELETE",
            "path": ep.item_path(name, "device-certificates", cert),
            "params": params, "payload": None})
    plan["steps"].append({"desc": "Replace the profile (wrapped body)",
                          "method": "PUT", "path": ep.item_path(name),
                          "params": params, "payload": {"profile": [after]}})
    plan["steps"].append({"desc": "Replace the profile (bare body)",
                          "method": "PUT", "path": ep.item_path(name),
                          "params": params, "payload": after})
    return store(plan)
