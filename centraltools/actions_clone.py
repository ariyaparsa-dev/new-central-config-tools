"""
Clone a Library profile to a new Library profile (switch certificate usage
and DNS). Authentication servers keep their own clone in actions_auth.py
because of the shared key and the new address.

The clone is an exact copy with a new name. It isn't used anywhere until it
is assigned (Assign on the new tile). Change it afterwards with the normal
actions (Add usage, Add static host, ...).

Requests (tried in order, stops at the first one verified):
  cert  POST <path>          {"profile": [profile]}   (no params = Library)
        POST <path>/{name}   profile
  dns   POST <path>/{name}   profile                  (documented create)
        POST <path>          {"profile": [profile]}
Neither is confirmed on a live tenant for Library profiles yet.
"""

import json

from .changes import NAME_RE, PlanError, field, new_plan, store
from .changes import require_read
from .core import find
from .features import FEATURES, is_system
from .views import endpoint

CLONEABLE = ("cert", "dns")


def plan_change(client, form, feature):
    if feature not in CLONEABLE:
        raise PlanError(f"Clone isn't available for {feature!r} here.")
    if field(form, "action") != "clone":
        raise PlanError("Unknown action.")
    name = field(form, "name", NAME_RE)
    new_name = field(form, "new_name", NAME_RE)
    if len(new_name) > 63:
        raise PlanError("The profile name can be at most 63 characters.")
    if new_name == name:
        raise PlanError("Choose a different name for the clone.")

    ep = endpoint(client, feature)
    library = ep.library()
    if library is None:
        raise PlanError("Could not read Library profiles from Central.")
    src = find(library, name)
    if src is None:
        raise PlanError(f"Library profile '{name}' not found.")
    if is_system(src):
        raise PlanError(f"'{name}' is system-generated and read-only.")
    if find(library, new_name):
        raise PlanError(f"'{new_name}' already exists - choose another name.")

    clone = json.loads(json.dumps(src))
    clone.pop("metadata", None)
    clone["name"] = new_name

    def read(c):
        return find(require_read(endpoint(c, feature).library()), new_name)

    def check(cur):
        if cur is None:
            return False
        a = {k: v for k, v in cur.items() if k not in ("name", "metadata")}
        b = {k: v for k, v in clone.items() if k != "name"}
        return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)

    t = {"level": "library", "name": new_name, "persona": "",
         "scope_id": None, "kind": None, "label": None}
    title = FEATURES[feature]["title"]
    plan = new_plan(feature, "clone", f"Clone {name} as {new_name}", t,
                    base=None, after=clone, read=read, check=check)
    plan["tag"] = "[new Library profile]"
    plan["affects"] = ("Creates a NEW Library profile. Nothing uses it until "
                       "it is assigned to a scope and device function.")
    plan["summary"] = [("Source", name), ("New profile", new_name),
                       ("Type", title)]

    path = FEATURES[feature]["path"]
    wrapped = {"profile": [clone]}
    if feature == "cert":
        steps = [("Create (collection URL)", path, wrapped),
                 ("Create (profile URL)", ep.item_path(new_name), clone)]
    else:
        steps = [("Create (profile URL)", ep.item_path(new_name), clone),
                 ("Create (collection URL)", path, wrapped)]
    for desc, p, body in steps:
        plan["steps"].append({"desc": desc, "method": "POST", "path": p,
                              "params": None, "payload": body})
    plan["next"] = (f"Use Assign on '{new_name}' to give it a scope and "
                    "device function, then change it with the normal actions. "
                    f"'{name}' is unchanged.")
    return store(plan)
