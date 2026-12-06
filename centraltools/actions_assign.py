"""
Assign / unassign a Library profile to a scope and device function(s), the
way the New Central configuration UI does. Works for every feature and every
scope level: Global, Site Collections, Sites, Device Groups, Devices.

Assign can cover several device functions at once (e.g. all three switch
types). They go in ONE request - config-assignment is a list:
  POST network-config/v1alpha1/config-assignments
       {"config-assignment": [{scope-id, device-function, profile-type,
                               profile-instance}, ...]}
If Central rejects the multi-entry request, one request per device function
is sent instead (fallback). Unassign removes one assignment:
  DELETE the same path with a one-entry body.
Confirmed on the live tenant: one entry, site scope. Multi-entry and the
other scope levels use the same request but are not yet confirmed.
"""

import re

from .changes import NAME_RE, SCOPE_RE, PlanError, field, new_plan, store
from .changes import require_read
from .core import ASSIGN_PATH, SCOPE_LEVELS, SWITCH_PERSONAS, find
from .features import FEATURES, is_system
from .views import endpoint

PERSONA_RE = re.compile(r"^[A-Z][A-Z_]{1,40}$")
LEVEL_LABELS = dict(SCOPE_LEVELS)
KIND = {"global": "global", "site_collection": "site collection",
        "site": "site", "device_group": "device group", "device": "device"}


def _affects(kind, label, personas):
    who = ", ".join(personas)
    return {
        "global": f"{who} devices everywhere, unless a lower scope "
                  "overrides it",
        "site collection": f"{who} devices in every site of site "
                           f"collection {label}",
        "site": f"{who} devices at site {label}",
        "device group": f"{who} devices in device group {label}",
        "device": f"device {label} only",
    }.get(kind, f"{who} devices at {label}")


def _personas(form):
    """Ticked device functions (checkboxes named 'persona')."""
    raw = form.getlist("persona") if hasattr(form, "getlist") \
        else [form.get("persona", "")]
    out = []
    for p in raw:
        p = (p or "").strip().upper()
        if not PERSONA_RE.match(p):
            raise PlanError(f"Invalid device function {p!r}.")
        if p not in out:
            out.append(p)
    if not out:
        raise PlanError("Tick at least one device function.")
    return out


def _assign_scope(client, form):
    """(scope_id, kind, label, device_function) for an Assign form."""
    level = (form.get("scope_level") or "").strip()
    if level not in LEVEL_LABELS:
        raise PlanError("Pick a scope level.")
    sid = (form.get("scope_id") or "").strip()
    if not sid:
        raise PlanError(f"Pick a scope from {LEVEL_LABELS[level]}.")
    if not SCOPE_RE.match(sid):
        raise PlanError(f"Invalid scope {sid!r}.")
    items = client.scope_list(level)
    if items is None:
        raise PlanError(f"Could not read {LEVEL_LABELS[level]} from Central.")
    match = next((i for i in items if i["scope_id"] == sid), None)
    if match is None:
        raise PlanError(f"Scope {sid} is not in {LEVEL_LABELS[level]}.")
    return sid, KIND[level], match["name"], match.get("function")


def _unassign_scope(client, sid):
    if not SCOPE_RE.match(sid):
        raise PlanError(f"Invalid scope {sid!r}.")
    index, _ = client.all_assignments(SWITCH_PERSONAS)
    hit = next((a for a in index or [] if a["scope_id"] == sid), None)
    if hit:
        return sid, hit["scope_kind"], hit["scope_name"]
    return sid, "scope", sid


def _entry(sid, persona, ptype, name):
    return {"scope-id": sid, "device-function": persona,
            "profile-type": ptype, "profile-instance": name}


def _library_profile(client, feature, name):
    library = endpoint(client, feature).library()
    if library is None:
        raise PlanError("Could not read Library profiles from Central.")
    prof = find(library, name)
    if prof is None:
        raise PlanError(f"Library profile '{name}' not found.")
    if is_system(prof):
        raise PlanError(f"'{name}' is system-generated and read-only.")
    return prof


def _plan_assign(client, form, feature, name):
    personas = _personas(form)
    sid, kind, label, dev_func = _assign_scope(client, form)
    note = None
    if kind == "device" and dev_func:
        # A device has one function - only that one can apply to it.
        if dev_func not in personas:
            raise PlanError(f"{label} is a {dev_func}; tick {dev_func} to "
                            "assign to it.")
        if len(personas) > 1:
            note = f"Only {dev_func} applies to this device; others skipped."
        personas = [dev_func]
    _library_profile(client, feature, name)

    ep = endpoint(client, feature)
    todo, already = [], []
    for p in personas:
        assigned = ep.assigned(sid, p)
        if assigned is None:
            raise PlanError(f"Could not read assignments for {label} ({p}).")
        (already if name in assigned else todo).append(p)
    if not todo:
        raise PlanError(f"'{name}' is already assigned to {label} for "
                        f"{', '.join(already)}.")
    want = tuple(sorted(todo))

    def read(c):
        e = endpoint(c, feature)
        got = tuple(sorted(p for p in todo if name in require_read(e.assigned(sid, p))))
        return got or None

    t = {"level": "library", "name": name, "persona": ", ".join(todo),
         "scope_id": sid, "kind": kind, "label": label}
    plan = new_plan(feature, "assign",
                    f"Assign {name} to {label} ({', '.join(todo)})", t,
                    base=None, read=read, check=lambda cur: cur == want)
    plan["tag"] = "[Library]"
    plan["affects"] = _affects(kind, label, todo)
    plan["summary"] = [("Scope level", kind.title()),
                       ("Scope", label),
                       ("Device functions", ", ".join(todo)),
                       ("Profile type", FEATURES[feature]["assign_type"])]
    if already:
        plan["summary"].append(("Already assigned (skipped)",
                                ", ".join(already)))
    if note:
        plan["summary"].append(("Note", note))

    ptype = FEATURES[feature]["assign_type"]
    plan["steps"].append({
        "desc": "Assign" if len(todo) == 1 else
                f"Assign ({len(todo)} device functions, one request)",
        "method": "POST", "path": ASSIGN_PATH, "params": None,
        "payload": {"config-assignment": [_entry(sid, p, ptype, name)
                                          for p in todo]}})
    if len(todo) > 1:                       # fallback: one request each
        for p in todo:
            plan["steps"].append({
                "desc": f"Assign {p} only", "method": "POST",
                "path": ASSIGN_PATH, "params": None,
                "payload": {"config-assignment": [_entry(sid, p, ptype, name)]}})
    else:
        plan["steps"][0]["stop_if_ok"] = True
    return store(plan)


def _plan_unassign(client, form, feature, name):
    sid, _, persona = (form.get("target") or "").partition("|")
    persona = persona.strip().upper()
    if not PERSONA_RE.match(persona):
        raise PlanError(f"Invalid device function {persona!r}.")
    sid, kind, label = _unassign_scope(client, sid.strip())
    _library_profile(client, feature, name)
    ep = endpoint(client, feature)
    assigned = ep.assigned(sid, persona)
    if assigned is None:
        raise PlanError("Could not read assignments for this scope.")
    if name not in assigned:
        raise PlanError(f"'{name}' is not assigned to {label} ({persona}).")

    def read(c):
        names = require_read(endpoint(c, feature).assigned(sid, persona))
        return name if name in names else None

    t = {"level": "library", "name": name, "persona": persona,
         "scope_id": sid, "kind": kind, "label": label}
    plan = new_plan(feature, "unassign",
                    f"Unassign {name} from {label} ({persona})", t,
                    base=name, removes=True, read=read,
                    check=lambda cur: cur is None)
    plan["tag"] = "[Library]"
    plan["affects"] = (f"{_affects(kind, label, [persona])} stop using "
                       f"'{name}' and fall back to whatever is assigned "
                       "above, if anything")
    ptype = FEATURES[feature]["assign_type"]
    plan["summary"] = [("Scope level", kind.title()),
                       ("Assignment", f"{label} \u00b7 {persona}"),
                       ("Profile type", ptype)]
    plan["steps"].append({
        "desc": "Unassign", "method": "DELETE", "path": ASSIGN_PATH,
        "params": None, "stop_if_ok": True,
        "payload": {"config-assignment": [_entry(sid, persona, ptype, name)]}})
    return store(plan)


def plan_change(client, form, feature):
    action = field(form, "action")
    name = field(form, "name", NAME_RE)
    if action == "assign":
        return _plan_assign(client, form, feature, name)
    if action == "unassign":
        return _plan_unassign(client, form, feature, name)
    raise PlanError(f"Unknown action {action!r}.")
