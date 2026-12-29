# New Central Config Tools

New Central Config Tools is a Flask-based web application designed to simplify the configuration of RadSec between HPE Aruba Networking CX switches managed by New Central (CNX) and ClearPass Policy Manager.

One of the key challenges is configuring the switch to use its built-in Device Identity certificate as the RadSec client certificate, rather than requiring a custom certificate.

Another challenge arises when the ClearPass RadSec server certificate does not contain a Subject Alternative Name (SAN). Depending on the switch's certificate validation behaviour, this can cause server identity validation to fail. Where the certificate cannot be reissued and CN-based matching is supported, the DNS and Authentication Server tools can be used together to configure a hostname matching the certificate's Common Name (CN) and resolve it to the ClearPass server's IP address.

The application brings these three configuration components together in a single interface, providing visibility across Library, Global, site and device scopes, with a Preview → Apply → Verify workflow for configuration changes.

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.14-blue" alt="Python"></a>
  <a href="https://flask.palletsprojects.com/"><img src="https://img.shields.io/badge/Flask-Web_App-green" alt="Flask"></a>
  <a href="https://www.hpe.com/us/en/products/networking/aruba-central.html"><img src="https://img.shields.io/badge/Aruba%20Central-New%20Central-01A982" alt="New Central"></a>
  <a href="https://www.docker.com/"><img src="https://img.shields.io/badge/Docker-Supported-2496ED" alt="Docker"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-yellow" alt="License"></a>
</p>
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
  <img src="screenshots/screenshot-1.jpg" alt="Central connection setup with gateway selection, client credentials and YAML upload" width="800">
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

### Option 2: Docker

New Central Config Tools can also be deployed as a standalone Docker
container, providing an alternative to installing Python and its
dependencies directly on the host.

#### Prerequisites

- Docker Engine or Docker Desktop
- Docker Compose
- Internet connectivity to the New Central API gateway

#### Build and start

From the project directory:

```bash
docker compose up -d --build
```

Open the [local dashboard](http://127.0.0.1:5001).

On first use, choose your Central API gateway and enter your client ID
and secret, or upload an existing PyCentral `token.yaml` file.

If uploading an existing credential file, ensure that the `base_url`
uses HTTPS and does not include an API path.

For example:

    base_url: https://au1.api.central.arubanetworks.com

Click **Test and save**. The application validates Central connectivity
before saving the credentials in the persistent data volume.

#### Persistent storage

The container uses a dedicated Docker named volume,
`cnx-config-tools-data`, mounted at `/data`.

The volume stores:

- Central credentials (`token.yaml`)
- Change History (`audit.jsonl`)
- Change History backup files

Credentials and Change History are retained across container restarts,
image upgrades and container recreation.

The API Log is held in memory and resets when the application restarts.

Credentials are not included in the Docker image.

Native Python and Docker deployments maintain their own runtime data.
Existing native credentials can be imported through Connection settings
when configuring the container for the first time.

#### Container management

Check container status:

```bash
docker compose ps
```

View application logs:

```bash
docker compose logs -f cnx
```

Restart the application:

```bash
docker compose restart cnx
```

Stop and remove the container:

```bash
docker compose down
```

Rebuild and start after updating the source code:

```bash
docker compose up -d --build
```

**Important:** Do not use `docker compose down -v` unless you
intentionally want to delete the persistent volume and its stored
credentials and Change History.

#### Optional environment variables

The following variables can be configured through a local `.env` file
or the host environment.

| Variable | Default | Description |
| --- | --- | --- |
| TZ | UTC | Container time zone |
| CT_READ_ONLY | 0 | Set to 1 to disable Central configuration changes |
| CT_LOCAL_CLIENTS | Empty | Additional explicitly trusted client IP addresses |

Example `.env` file:

```dotenv
TZ=Australia/Sydney
CT_READ_ONLY=0
```

#### Security and network access

- The container runs as a non-root user.
- Port 5001 is published on the host loopback address only.
- Central credentials are stored separately from the application image.
- The application automatically discovers the container's default IPv4
  gateway for local-access validation.
- Existing credential validation and Preview, Apply and Verify
  safeguards remain in place.
- The application does not trust forwarded HTTP headers for local-access
  validation.
- The Docker deployment is intended for local, single-user operation.
  The Flask development server is not intended for production, public
  or shared network hosting.

Automatic gateway discovery has been validated using Docker Desktop
on Windows. Other Docker networking environments may require an
explicit trusted client address.

Both deployment options provide the same application functionality
and operate independently of other applications.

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

`token.yaml` contains sensitive Central credentials and is not encrypted.

Keep credential files, temporary `.cnx-credentials-*/` folders,
`audit.jsonl`, Change History backups and API captures private and out
of Git and public repositories.

For Docker deployments, credentials and Change History are stored in
the dedicated persistent volume and are not included in the
application image.

Treat logs as tenant data even when known secret fields are masked.
Use disposable profiles for live smoke tests and do not publish
real tenant data as examples or fixtures.

## Tests

```cmd
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

The 55 offline regression tests cover:

- Credential setup, validation and replacement
- Dashboard query state and site filtering
- Scoped profile visibility and Library assignments
- API logging, secret masking and Change History
- Configuration write safety and read-back verification
- Local-access restrictions and forwarded-header rejection
- Docker gateway discovery and failure handling

The tests use mocked Central API calls and do not require a live
Central environment.

Docker deployment has also been validated using:

- Windows Docker Desktop 4.77.0
- Docker Engine 29.5.3
- Docker Compose v5.1.4
- Python 3.14.11 on Debian Linux (amd64)

Validation includes image construction, Central connectivity,
non-root execution, automatic gateway discovery, configuration
changes and persistent credential and Change History storage.

## Known limits

- A local profile identical to its Library copy may not be distinguishable in the scoped API response.
- DNS editing targets existing profiles. The dashboard can clone a Library profile but can't create a new local DNS override.
- Assignment options depend on the profile, scope and device function. Check the preview and confirm the resulting configuration before relying on it.
