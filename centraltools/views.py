"""
Build the "scope view" for a feature: everything a page or CLI needs to show
Library, Global, site and device levels. Pure data - no printing.
"""

from .core import SWITCH_PERSONAS, ProfileEndpoint
from .features import FEATURES, display

_ENDPOINTS = {}


def endpoint(client, feature_key):
    """One ProfileEndpoint per (client, feature) so the read style is kept."""
    key = (id(client), feature_key)
    if key not in _ENDPOINTS:
        f = FEATURES[feature_key]
        _ENDPOINTS[key] = ProfileEndpoint(client, f["path"], f["list_keys"],
                                          f["type_match"])
    return _ENDPOINTS[key]


def _profiles_out(feature_key, profiles):
    f = FEATURES[feature_key]
    if profiles is None:
        return None
    return [{"name": p.get("name"),
             "read_only": bool(f["read_only"](p)),
             "summary": f["summary"](p),
             "entries": f["entries"](p) if f["entries"] else [],
             "raw": display(feature_key, p)} for p in profiles]


def _level(ep, feature_key, label, scope_id, persona, library, kind):
    """kind: 'global', 'site' or 'device'."""
    assigned = ep.assigned(scope_id, persona)
    local = ep.local_only(scope_id, persona, library)
    return {"label": label, "kind": kind, "scope_id": scope_id,
            "assigned": assigned,
            "local": _profiles_out(feature_key, local),
            "read_style": ep.read_style}


def build_scope_view(client, feature_key, scope_id, site_name, persona,
                     include_devices=False):
    ep = endpoint(client, feature_key)
    library = ep.library()
    gid = client.global_scope_id()
    is_global = scope_id == gid

    view = {"feature": feature_key, "title": FEATURES[feature_key]["title"],
            "scope_id": scope_id, "site_name": site_name, "persona": persona,
            "is_global": is_global,
            "library": _profiles_out(feature_key, library),
            "levels": [], "devices": None, "other_devices": {},
            "devices_error": False, "include_devices": include_devices}

    if gid and not is_global:
        view["levels"].append(_level(ep, feature_key, "Global", gid, persona,
                                     library or [], "global"))
    view["levels"].append(_level(ep, feature_key, site_name, scope_id, persona,
                                 library or [], "global" if is_global else "site"))

    if include_devices and not is_global:
        devices, others = client.site_devices(site_name, scope_id, persona)
        view["other_devices"] = others
        view["devices_error"] = devices is None
        if devices is not None:
            view["devices"] = [
                dict(_level(ep, feature_key, f"{d['name']} [{d['serial']}]",
                            d["scope_id"], persona, library or [], "device"),
                     device=d)
                for d in devices]

    # Where each Library profile is assigned (scope + device function),
    # like the Library list in the New Central configuration UI.
    index, how = client.all_assignments(SWITCH_PERSONAS)
    view["assign_how"] = how
    ptype = FEATURES[feature_key]["assign_type"]
    for p in view["library"] or []:
        p["assigned_to"] = None if index is None else sorted(
            ({"scope_id": a["scope_id"], "scope_name": a["scope_name"],
              "scope_kind": a["scope_kind"], "persona": a["persona"]}
             for a in index if a["type"] == ptype and a["name"] == p["name"]),
            key=lambda a: (a["scope_kind"] != "global", a["scope_name"].lower(),
                           a["persona"]))
    return view
