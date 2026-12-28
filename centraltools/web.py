"""
Page logic for the Flask front end, kept free of Flask so it can be tested
on its own. app.py only wires these functions to routes.
"""

import json
import os
import time
from urllib.parse import urlencode

from . import actions_auth, actions_cert, actions_dns
from .core import SWITCH_PERSONAS, masked, norm_func, pretty
from .features import FEATURES
from .views import build_scope_view

ACTIONS = {"cert": actions_cert, "dns": actions_dns, "auth": actions_auth}
DEFAULT_FEATURE = "cert"
DEFAULT_PERSONA = "ACCESS_SWITCH"
STATE_KEYS = ("feature", "persona", "scope", "devices", "q")

def _devices_on(args):
    """Device level on/off. The form sends devices=0 (hidden) and, when the
    box is ticked, devices=1 as well - so 'on' wins if any value is 1.
    No value at all (first load) means on."""
    vals = args.getlist("devices") if hasattr(args, "getlist") \
        else [args.get("devices")]
    vals = [v for v in vals if v]
    return "1" in vals if vals else True

def _state(args):
    feature = args.get("feature") or DEFAULT_FEATURE
    if feature not in FEATURES:
        feature = DEFAULT_FEATURE
    return {
        "feature": feature,
        "persona": norm_func(args.get("persona") or DEFAULT_PERSONA),
        "scope": args.get("scope") or "",
        "devices": _devices_on(args),
        "q": (args.get("q") or "").strip(),
    }


def state_query(st, **changes):
    new = dict(st, **changes)
    new["devices"] = "1" if new["devices"] else "0"
    return urlencode({k: v for k, v in new.items()
                      if k in STATE_KEYS and v != ""})


def build_page(client, args, refresh_sites=False, writes=False):
    """Everything view.html needs. Errors are returned, not raised."""
    st = _state(args)
    ctx = {"state": st, "features": FEATURES, "personas": SWITCH_PERSONAS,
           "pretty": pretty, "error": None, "view": None, "site": None,
           "sites": [], "all_sites": 0, "writes": writes, "lib_names": [],
           "back": state_query(st)}
    ctx["link"] = lambda **ch: "/?" + state_query(st, **ch)

    try:
        sites = client.sites(refresh=refresh_sites)
    except Exception as exc:                    # noqa: BLE001
        ctx["error"] = f"Could not load sites: {exc}"
        return ctx
    ctx["all_sites"] = len(sites)
    ctx["scopes"] = sites
    q = st["q"].lower()
    ctx["sites"] = [s for s in sites if not q or q in s["name"].lower()]
    ctx["site"] = next((s for s in sites if s["scope_id"] == st["scope"]), None)
    if st["scope"] and ctx["site"] is None:
        ctx["error"] = f"Scope {st['scope']} is not in the site list."
    if ctx["site"] is None:
        return ctx

    try:
        ctx["view"] = build_scope_view(
            client, st["feature"], ctx["site"]["scope_id"],
            ctx["site"]["name"], st["persona"], include_devices=st["devices"])
    except Exception as exc:                    # noqa: BLE001
        ctx["error"] = f"Could not read {FEATURES[st['feature']]['title']}: {exc}"
        return ctx
    ctx["lib_names"] = [p["name"] for p in ctx["view"]["library"] or []
                        if not p["read_only"]]
    return ctx


# ---- Audit log --------------------------------------------------------------
def audit(folder, result):
    """Append one change (secrets masked) to audit.jsonl in the runtime data directory."""
    plan = result["plan"]
    entry = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "feature": plan["feature"], "action": plan["action"],
        "title": plan["title"], "level": plan["level"], "name": plan["name"],
        "scope_id": plan["scope_id"], "scope": plan["label"],
        "persona": plan["persona"], "verified": result["verified"],
        "message": result["message"], "warning": result["warning"],
        "requests": [{"method": s["step"]["method"], "path": s["step"]["path"],
                      "params": s["step"]["params"],
                      "payload": masked(s["step"]["payload"]),
                      "code": s["code"], "body": masked(s["body"])}
                     for s in result["steps"]],
    }
    with open(os.path.join(folder, "audit.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")
    return entry


def read_audit(folder, n=100):
    path = os.path.join(folder, "audit.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()[-n:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out
