"""
New Central configuration tools - Flask front end.

    pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5001

By default, token.yaml and audit.jsonl are stored in the same folder
as app.py. An alternative runtime data directory can be configured
using CT_DATA_DIR.

The app listens on 127.0.0.1 by default. Central API calls are made
one at a time using a thread lock, so the PyCentral connection and
token refresh are never used in parallel.

Changes: switch certificate usage, DNS entries, authentication server
clones, and assigning / unassigning Library profiles to a scope and
device function.

Every change goes through a preview page, is re-checked before it is
sent, and is verified by reading the profile back. Each applied change
is recorded in audit.jsonl in the runtime data directory.

Environment variables (optional):
  CT_HOST       Listen address (default: 127.0.0.1)
  CT_PORT       Port (default: 5001 - CPV uses 5000)
  CT_READ_ONLY  Set to 1 to disable configuration changes
  CT_DATA_DIR   Runtime data directory (default: app.py folder)
  CT_LOCAL_CLIENTS  Additional trusted local client IPs (comma-separated)
  CT_TRUST_DOCKER_GATEWAY  Set to 1 to trust the Linux default gateway
"""
import os
import threading
import secrets
import socket
import struct
from pathlib import Path
from datetime import datetime

from flask import (
    Flask, Response, abort, jsonify, redirect,
    render_template, request, session, url_for
)

from centraltools import __version__, actions_assign, actions_clone, changes
from centraltools.core import (
    SCOPE_LEVELS, CentralClient, masked, norm_func, pretty
)
from centraltools.web import ACTIONS, audit, build_page, read_audit
from centraltools.credentials import (
    CENTRAL_GATEWAYS, CredentialError, credentials_from_form, install_yaml,
)
from centraltools.views import _ENDPOINTS

APP_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = Path(os.environ.get("CT_DATA_DIR", APP_DIR)).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)


WRITES = os.environ.get("CT_READ_ONLY", "0") != "1"
def _docker_gateway():
    """Discover the default IPv4 gateway from the Linux routing table."""
    try:
        with open("/proc/net/route", encoding="ascii") as routes:
            next(routes, None)

            for line in routes:
                fields = line.split()

                if len(fields) < 8:
                    continue

                destination = fields[1]
                gateway = fields[2]
                flags = int(fields[3], 16)

                if (
                    destination == "00000000"
                    and fields[7] == "00000000"
                    and gateway != "00000000"
                    and (flags & 0x3) == 0x3
                ):
                    return socket.inet_ntoa(
                        struct.pack("<L", int(gateway, 16))
                    )

    except (OSError, ValueError, struct.error):
        pass

    return None


LOCAL_CLIENTS = {"127.0.0.1", "::1"}

LOCAL_CLIENTS.update(
    addr.strip()
    for addr in os.environ.get("CT_LOCAL_CLIENTS", "").split(",")
    if addr.strip()
)

if os.environ.get("CT_TRUST_DOCKER_GATEWAY", "0") == "1":
    gateway = _docker_gateway()

    if gateway:
        LOCAL_CLIENTS.add(gateway)

app = Flask(__name__)
app.config.update(SECRET_KEY=secrets.token_bytes(32),
                  SESSION_COOKIE_NAME="cnx_credentials", SESSION_COOKIE_SAMESITE="Strict",
                  SESSION_COOKIE_HTTPONLY=True)
TOKEN_FILE = DATA_DIR / "token.yaml"
_client = None
_lock = threading.Lock()


@app.context_processor
def _globals():
    return {"writes": WRITES, "version": __version__, "pretty": pretty,
            "masked": masked, "scope_levels": SCOPE_LEVELS}


def get_client():
    global _client
    if _client is None:
        _client = CentralClient(str(TOKEN_FILE))
    return _client


def _error(msg, code=400, back=None):
    return render_template("error.html", error=msg, back=back), code

def _is_local_request():
    """Allow loopback and explicitly configured local gateway addresses."""
    return (
        request.remote_addr in LOCAL_CLIENTS
        and request.host.split(":")[0] in ("127.0.0.1", "localhost")
    )

@app.route("/connection", methods=["GET", "POST"])
def connection_settings():
    global _client
    # Credential management is restricted to trusted local access.
    if not _is_local_request():
        abort(403, "Open Connection settings directly on the local machine.")
    error = None
    status = 200
    with _lock:
        exists = TOKEN_FILE.is_file()
        if request.method == "POST":
            if request.content_length is None or request.content_length > 131072:
                abort(413)
            expected = session.get("credential_form", "")
            supplied = request.form.get("csrf", "")
            if not expected or not supplied.isascii() or not secrets.compare_digest(expected, supplied):
                error, status = "Reload Connection settings and submit the form again.", 403
            else:
                upload = request.files.get("token_yaml")
                try:
                    if upload is not None and upload.filename:
                        raw = upload.stream.read(65537)
                    else:
                        raw = credentials_from_form(request.form)
                    install_yaml(TOKEN_FILE, raw, CentralClient)
                except CredentialError as exc:
                    error, status = str(exc), 400
                else:
                    if _client is not None:
                        for key in tuple(_ENDPOINTS):
                            if key[0] == id(_client):
                                _ENDPOINTS.pop(key, None)
                    _client = None
                    changes._PLANS.clear()
                    session.pop("credential_form", None)
                    return redirect(url_for("index"), code=303)
        token = session.get("credential_form") or secrets.token_urlsafe(32)
        session["credential_form"] = token
        response = app.make_response((render_template("connection_settings.html",
                                     csrf=token, exists=exists, error=error,
                                     gateways=CENTRAL_GATEWAYS), status))
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response


@app.route("/")
def index():
    with _lock:
        if not TOKEN_FILE.is_file():
            return redirect(url_for("connection_settings"))
        try:
            client = get_client()
        except Exception as exc:                # noqa: BLE001
            return _error("Could not open token.yaml. Use Connection settings to replace it.", 500)
        ctx = build_page(client, request.args,
                         refresh_sites=request.args.get("refresh") == "sites",
                         writes=WRITES)
    return render_template("view.html", **ctx)


@app.route("/change/<feature>/preview", methods=["POST"])
def change_preview(feature):
    back = request.form.get("back", "")
    if not WRITES:
        return _error("Changes are disabled (CT_READ_ONLY=1).", 403, back)
    if feature not in ACTIONS:
        return _error(f"Unknown feature {feature!r}.", 404, back)
    with _lock:
        try:
            action = request.form.get("action")
            if action in ("assign", "unassign"):
                plan = actions_assign.plan_change(get_client(), request.form,
                                                  feature)
            elif action == "clone" and feature in actions_clone.CLONEABLE:
                plan = actions_clone.plan_change(get_client(), request.form,
                                                 feature)
            else:
                plan = ACTIONS[feature].plan_change(get_client(), request.form)
        except changes.PlanError as exc:
            return _error(str(exc), 400, back)
    return render_template("preview.html", plan=plan, back=back)


@app.route("/change/<feature>/execute", methods=["POST"])
def change_execute(feature):
    back = request.form.get("back", "")
    if not WRITES:
        return _error("Changes are disabled (CT_READ_ONLY=1).", 403, back)
    with _lock:
        try:
            plan = changes.take(request.form.get("plan_id"), feature)
        except changes.PlanError as exc:
            return _error(str(exc), 400, back)
        result = changes.execute(get_client(), plan)
        get_client().invalidate_assignments()
        audit(DATA_DIR, result)
    return render_template("result.html", res=result, back=back)

@app.route("/audit/download")
def download_audit():
    path = DATA_DIR / "audit.jsonl"

    if not path.is_file():
        return _error("No change history is available to download.", 404)

    with _lock:
        content = path.read_bytes()

    response = Response(content, mimetype="application/x-ndjson")
    response.headers["Content-Disposition"] = (
        'attachment; filename="change_history.jsonl"'
    )
    response.headers["Cache-Control"] = "no-store"

    return response

@app.route("/audit/clear", methods=["POST"])
def clear_audit():
    if not _is_local_request():
        abort(403)

    origin = request.headers.get("Origin")

    if origin != request.host_url.rstrip("/"):
        abort(403)

    path = DATA_DIR / "audit.jsonl"

    with _lock:
        if path.is_file() and path.stat().st_size > 0:
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")

            backup = DATA_DIR / (
                f"audit_backup_{timestamp}.jsonl"
            )

            try:
                path.rename(backup)
            except OSError:
                return _error(
                    "Could not back up change history. Nothing was cleared.",
                    500
                )

    return redirect(url_for("audit_page"), code=303)

@app.route("/audit")
def audit_page():
    return render_template("audit.html", entries=read_audit(DATA_DIR, 100))


@app.route("/api/view")
def api_view():
    """Same data as the page, as JSON (secrets already masked)."""
    with _lock:
        ctx = build_page(get_client(), request.args)
    if ctx["error"]:
        return jsonify({"error": ctx["error"]}), 400
    return jsonify(ctx["view"])

@app.route("/api/scopes")
def api_scopes():
    """Scopes for one level, for the Assign form's Scope dropdown."""
    level = request.args.get("level", "")
    labels = dict(SCOPE_LEVELS)
    if level not in labels:
        return jsonify({"error": "Unknown scope level."}), 400
    with _lock:
        items = get_client().scope_list(level)
    if items is None:
        return jsonify({"error": f"Could not read {labels[level]} from "
                                 "Central - see the API log."}), 502
    wanted = {norm_func(p) for p in request.args.get("persona", "").split(",")
              if p.strip()}
    if level == "device" and wanted:
        items = [i for i in items if i.get("function") in wanted | {""}]
    return jsonify({"items": items})

@app.route("/log/clear", methods=["POST"])
def clear_api_log():
    if not _is_local_request():
        abort(403)

    if request.headers.get("Origin") != request.host_url.rstrip("/"):
        abort(403)

    with _lock:
        get_client().log.clear()

    return redirect(url_for("index"), code=303)

@app.route("/log")
def api_log():
    """Last API calls (secrets masked), newest first."""
    with _lock:
        calls = list(reversed(get_client().log))
    n = request.args.get("n", "100")
    calls = calls[:int(n)] if n.isdigit() else calls
    resp = Response(pretty(calls), mimetype="application/json")
    if request.args.get("download") == "1":
        resp.headers["Content-Disposition"] = "attachment; filename=api_log.json"
    return resp


if __name__ == "__main__":
    app.run(host=os.environ.get("CT_HOST", "127.0.0.1"),
            port=int(os.environ.get("CT_PORT", "5001")),
            debug=False, threaded=True)
