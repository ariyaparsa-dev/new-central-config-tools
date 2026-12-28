# New Central Config Tools

New Central Config Tools is a Flask-based web application designed to simplify the configuration of RadSec between HPE Aruba Networking CX switches managed by New Central (CNX) and ClearPass Policy Manager.

One of the key challenges is configuring the switch to use its built-in Device Identity certificate as the RadSec client certificate, rather than requiring a custom certificate.

Another challenge arises when the ClearPass RadSec server certificate does not contain a Subject Alternative Name (SAN). Depending on the switch's certificate validation behaviour, this can cause server identity validation to fail. Where the certificate cannot be reissued and CN-based matching is supported, the DNS and Authentication Server tools can be used together to configure a hostname matching the certificate's Common Name (CN) and resolve it to the ClearPass server's IP address.

The application brings these three configuration components together in a single interface, providing visibility across Library, Global, site and device scopes, with a Preview → Apply → Verify workflow for configuration changes.

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11%2B-blue" alt="Python"></a>
  <a href="https://flask.palletsprojects.com/"><img src="https://img.shields.io/badge/Flask-Web_App-green" alt="Flask"></a>
  <a href="https://www.hpe.com/us/en/products/networking/aruba-central.html"><img src=https://img.shields.io/badge/Aruba%20Central-New%20Central-01A982></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-yellow" alt="License"></a>

---

## What you can do

| Feature | Available changes |
| --- | --- |
| Switch certificate usage | Add or remove a certificate usage, create or delete a local override, or clone a Library profile. |
| DNS | Add, edit or remove static hosts and name servers in existing profiles. Clone a Library profile to make changes without editing the original. |
| Authentication servers | Clone a Library profile with a new IP address, hostname or FQDN. Central does not let you change the address in place for CX switches. |
| Library assignments | View direct assignments by scope and device function. Assign or unassign a profile separately from cloning. At compatible scopes, select multiple switch functions in one preview. An individual device uses its own function. |

The dashboard displays Library profiles and local configuration at Global, site and device scope. Assignment scope choices are broader than the profile views. Not every scope and device-function combination has been verified on a live tenant.

## Screenshots

### Configuration dashboard

<p align="center">
  <img src="screenshots/screenshot-3.jpg" alt="Switch certificate usage dashboard with Library, Global, site and device views" width="800">
</p>

### First-run connection setup

<p align="center">
  <img src="screenshots/screenshot-1.jpg" alt="entral connection setup with gateway selection, client credentials and YAML upload" width="800">
</p>


## Install and run

New Central Config Tools supports two independent deployment options:

- **Native Python:** Run directly using a Python virtual environment.
- **Docker:** Run as a self-contained container using Docker Compose.

Both deployment options provide the same dashboard and configuration
functionality.

### Option 1: Native Python

Tested on **Windows with Python 3.14.2**. Direct dependencies are pinned in `requirements.txt`.

From **Windows Command Prompt**, in the project folder:

```cmd
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe app.py
```

Open the [local dashboard](http://127.0.0.1:5001).

- **First run:** Choose your Central API gateway and enter your client ID and secret, or upload an existing PyCentral `token.yaml`. Click **Test and save**. The app checks access with a read-only request before saving `token.yaml` beside `app.py`.
- **Already configured:** If `token.yaml` is beside `app.py`, the app uses it directly. PyCentral handles token generation and refresh when using client credentials; you don't need to paste an access token.
- **Update credentials:** Open **Connection settings**. The existing secret is not shown, and a failed connection test leaves the working file in place.

Keep the app on loopback for local, single-user use. The Flask development server isn't intended for production or shared deployment.

## Preview, apply and verify

1. **Preview:** Review the profile, scope, device function and planned request. Preview sends no configuration write. A preview is single use and expires after 10 minutes.
2. **Apply:** The app re-reads the target before writing. If it changed or the read failed, the app stops without writing. Otherwise, it sends at most one write and doesn't automatically try an alternate request.
3. **Verify:** **Verified** means Central returned the expected configuration on read-back. If verification is unavailable or the result is uncertain, check Central before retrying.

Use **Change history** to review recorded attempts. System-generated profiles are read-only. Clones start unassigned, and cloning an authentication server doesn't update server groups or AAA references.

## Example: ClearPass RadSec using switch Device Identity

1. In **Switch certificate usage**, map `device-identity` to `RADSEC_CLIENT` at the intended scope instead of using a custom client certificate.
2. If the ClearPass RadSec server certificate lacks a Subject Alternative Name (SAN), prefer reissuing it with the correct SAN. If that isn't possible and the target switch supports Common Name (CN) matching, add the certificate's exact CN as a DNS static host pointing to the ClearPass IP. For example, if the CN is `cp1`, use `cp1`, not `cp1.example.com`.
3. Clone the existing **RadSec-enabled** authentication server profile with that name as the address, assign the clone where needed, and update the relevant server group or AAA reference in Central. Keep the original in place until the new configuration is confirmed.
4. Check DNS resolution and RadSec operation on the target switch. Central read-back alone does not confirm that a RadSec session works.

## Credentials and local data

`token.yaml` is not encrypted. Keep it private and out of Git, along with temporary `.cnx-credentials-*/` folders, `audit.jsonl` and API captures. Treat logs as tenant data even when known secret fields are masked. Use disposable profiles for live smoke tests and don't publish real tenant data as examples or fixtures.

## Tests

```cmd
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

The 12 offline tests cover credential-file setup and replacement, blocked writes after failed or stale pre-checks, and uncertain or partial results. They use mocked Central calls. A separate clean-install check confirmed that the setup page opens without `token.yaml`.

## Known limits

- A local profile identical to its Library copy may not be distinguishable in the scoped API response.
- DNS editing targets existing profiles. The dashboard can clone a Library profile but can't create a new local DNS override.
- Assignment options depend on the profile, scope and device function. Check the preview and confirm the resulting configuration before relying on it.
