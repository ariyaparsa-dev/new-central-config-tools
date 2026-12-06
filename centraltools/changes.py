"""
Shared change framework used by every feature (no Flask, no printing).

A feature module builds a *plan* from a submitted form (reading Central but
sending nothing). The web UI shows the plan as a preview. On confirmation,
execute() re-reads the target, aborts if it changed since the preview, sends
one planned write and verifies the target by reading it back.

Plan keys set by feature modules:
  feature, action, title, level ('library'|'local'), name, persona,
  scope_id, kind, label, affects, summary [(k, v)], before, after,
  base        snapshot of the target at preview time (None = must not exist)
  steps       [{desc, method, path, params, payload, stop_if_ok?}]
  read        callable(client) -> current target profile or None
  check       callable(current) -> True when the desired state is reached
  removes     True if the target should disappear (delete)
"""

import re
import time
import uuid

from .core import WRITE_STYLES, ok, same_json

PLAN_TTL = 600            # seconds a preview stays valid
_PLANS = {}

NAME_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}$")
SCOPE_RE = re.compile(r"^[0-9]{1,24}$")
VRF_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


class PlanError(Exception):
    """Invalid request or a state that makes the change unsafe."""


# ---- Form helpers -----------------------------------------------------------
def field(form, key, regex=None, required=True, upper=False):
    value = (form.get(key) or "").strip()
    if upper:
        value = value.upper()
    if not value:
        if required:
            raise PlanError(f"Missing {key}.")
        return ""
    if regex and not regex.match(value):
        raise PlanError(f"Invalid {key}: {value!r}")
    return value


def target(form):
    """Common target fields: level, name, persona, scope_id, kind, label."""
    level = field(form, "level")
    if level not in ("library", "local"):
        raise PlanError(f"Unknown level {level!r}.")
    t = {"level": level, "name": field(form, "name", NAME_RE),
         "persona": field(form, "persona", upper=True),
         "scope_id": None, "kind": None, "label": None}
    if level == "local":
        t["scope_id"] = field(form, "scope_id", SCOPE_RE)
        t["kind"] = field(form, "kind")
        if t["kind"] not in ("global", "site", "device"):
            raise PlanError(f"Unknown scope kind {t['kind']!r}.")
        t["label"] = (form.get("label") or t["scope_id"]).strip()[:120]
    return t


def affects(level, kind, label):
    if level == "library":
        return "EVERY scope this Library profile is assigned to"
    return {"global": "Global and every site/device that inherits from it",
            "site": f"{label} and its devices (unless a device overrides)",
            "device": f"device {label} only"}.get(kind, label)


def local_params(scope_id, persona, style=0):
    return WRITE_STYLES[style][1](scope_id, persona)


def new_plan(feature, action, title, t, **extra):
    plan = {"id": uuid.uuid4().hex, "created": time.time(),
            "feature": feature, "action": action, "title": title,
            "affects": affects(t["level"], t["kind"], t["label"]),
            "summary": [], "steps": [], "before": None, "after": None,
            "base": None, "removes": False, "warning": None}
    plan.update(t)
    plan.update(extra)
    return plan


# ---- Plan store -------------------------------------------------------------
def store(plan):
    # One approved write per preview; never replay alternate payloads.
    plan["steps"] = plan["steps"][:1]
    now = time.time()
    for k in [k for k, p in _PLANS.items() if now - p["created"] > PLAN_TTL]:
        _PLANS.pop(k, None)
    _PLANS[plan["id"]] = plan
    return plan


def take(plan_id, feature):
    """Plans are single use, feature-bound and expire after PLAN_TTL."""
    plan = _PLANS.pop(plan_id or "", None)
    if plan is None or plan["feature"] != feature \
            or time.time() - plan["created"] > PLAN_TTL:
        raise PlanError("This preview has expired or was already used. "
                        "Go back and preview the change again.")
    return plan


# ---- Execution --------------------------------------------------------------
class ReadUnavailable(Exception):
    """The read did not establish whether the target exists."""


def require_read(items):
    if items is None:
        raise ReadUnavailable()
    return items


def execute(client, plan):
    res = {"plan": plan, "steps": [], "verified": False, "message": "",
           "warning": None, "after": None}
    try:
        now = plan["read"](client)
    except Exception:  # SDK exceptions may include sensitive text.
        res["message"] = "Pre-check unavailable. Nothing sent. Preview again."
        return res
    if not same_json(now, plan["base"]):
        res["message"] = "The target changed since preview. Nothing sent. Preview again."
        return res
    if not plan["steps"]:
        res["message"] = "No request was planned. Nothing sent."
        return res

    step = plan["steps"][0]
    entry = {"step": step, "code": None, "ok": False, "body": None}
    res["steps"].append(entry)
    try:
        code, body = client.call(step["method"], step["path"],
                                 data=step["payload"], params=step["params"])
    except Exception:
        res["message"] = "The write was attempted, but its outcome is unknown. Check Central before retrying."
        return res
    entry.update(code=code, ok=ok(code) or code == 202, body=body)
    try:
        current = plan["read"](client)
        res["after"] = current
        matched = plan["check"](current)
    except Exception:
        res["message"] = "Write attempted; verification unavailable. Check Central before retrying."
        return res
    if not entry["ok"]:
        res["message"] = "Central did not confirm the request. Review the read-back before retrying."
    elif not matched:
        res["message"] = "The full change was not observed. Review the read-back before retrying."
    else:
        res["verified"] = True
        res["message"] = "Change verified by reading the target back."
        if plan.get("after_check"):
            try:
                res["warning"] = plan["after_check"](client)
            except Exception:
                res["warning"] = "Additional scope checks were unavailable. Check Central."
    return res
