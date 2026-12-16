# RepoGlint

![RepoGlint logo](static/logo.svg)

![AI-assisted](https://img.shields.io/badge/AI-assisted-blue)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-blue)](LICENSE)
[![Docker workflow](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml/badge.svg?branch=main)](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml)

RepoGlint turns Git history into a self-hosted dashboard for public and private GitHub repositories. Pick a branch, compare contributors over time, or find the files behind a spike in changed lines. Git mirrors and the SQLite index live on your Docker host.

**[Explore the live demo](https://zambaleta.github.io/RepoGlint/)** with fictional repositories and commits. You can try the filters, charts and file tree without installing anything or connecting GitHub.

## What you can explore

- **Activity:** filter by branch, author, date or file language. Inspect the contribution calendar and activity by day or hour.
- **Files and commits:** rank files by churn (lines added plus lines deleted), browse the tree and follow a change back to GitHub.
- **Contributors:** compare activity across branches and group author aliases. RepoGlint respects a repository’s `.mailmap` when available.
- **Repositories:** organize projects into folders, sync automatically or on demand, and work in English or Spanish.

## Docker quick start (stable v1.0.0)

Use Docker Compose v2 with support for `!reset`, Git, OpenSSL and a POSIX shell. For host-only HTTP access, use Docker Engine 28 or later (or Docker Desktop with an equivalent engine). Start in a new directory as the non-root user who will own the data:

```sh
git clone --branch v1.0.0 --depth 1 https://github.com/zambaleta/RepoGlint.git
cd RepoGlint
(
  set -euC
  umask 077
  mkdir -p data private
  cp config.example.json private/config.json
  openssl rand -hex 24 > private/dashboard-password
  printf 'REPOGLINT_UID=%s\nREPOGLINT_GID=%s\nREPOGLINT_IMAGE_TAG=v1.0.0\n' "$(id -u)" "$(id -g)" > .env
  docker compose -f docker-compose.yaml -f docker-compose.ghcr.yaml up -d
)
```

Open <http://127.0.0.1:8088> on the Docker host. Use the username in `private/config.json` and read the generated password from `private/dashboard-password`. In **Manage**, add a repository as `owner/repository`. After the first sync, select a branch to explore its history.

**Choose the right guide.** Stable `v1.0.0` uses HTTP Basic authentication and stores saved GitHub tokens in the local SQLite registry. Restrict access to the database and its backups. Use a trusted HTTPS reverse proxy before accessing it from another device. See the [versioned stable guide](https://github.com/zambaleta/RepoGlint/blob/v1.0.0/README.md).

The **development image** adds browser sessions and recovery codes, encrypted token storage, and opt-in guest dashboards for selected repositories. The deployment and recovery reference below covers this version. [HTTPS setup](#https-for-lan-and-nas-access) · [Private repositories](#use-repoglint) · [Account recovery](#first-sign-in-and-password-recovery) · [Token key backup and restore](#back-up-or-recover-the-github-token-key)

## Development deployment requirements

- Docker Engine or Docker Desktop and Docker Compose v2. The published image supports Linux on AMD64 and ARM64.
- Storage on the Docker host's local filesystem for Git mirrors and SQLite databases, and outbound HTTPS access to GHCR and GitHub.
- A GitHub token only for repositories that require authentication. Use a fine-grained personal access token limited to the intended repositories, with read access to Contents and Metadata.

## Install the development image

The development image is published to GHCR for AMD64 and ARM64. For access from the Docker host itself, save the following as `compose.yaml` in your project folder. For access from a NAS or another device, use the [HTTPS setup](#https-for-lan-and-nas-access) instead.

```yaml
name: repoglint
services:
  repoglint:
    image: "ghcr.io/zambaleta/repoglint:${REPOGLINT_IMAGE_TAG:-dev}"
    user: "${REPOGLINT_UID:-1000}:${REPOGLINT_GID:-1000}"
    restart: unless-stopped
    environment:
      REPOGLINT_AUTH_MODE: loopback
      REPOGLINT_TRUSTED_HOSTS: "localhost,127.0.0.1"
    ports:
      - "127.0.0.1:${REPOGLINT_PORT:-8088}:8000"
    volumes:
      - type: bind
        source: ./data
        target: /data
        bind:
          create_host_path: false
      - type: bind
        source: ./private
        target: /run/repoglint
        read_only: true
        bind:
          create_host_path: false
      - type: bind
        source: ./secrets
        target: /run/repoglint-secrets
        bind:
          create_host_path: false
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,size=32m
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    logging:
      driver: local
      options:
        max-size: "2m"
        max-file: "2"
```

### Prepare local files

From the project folder, run this block in a POSIX shell. It creates the directories and records the current user's numeric UID and GID in `.env`. You can rerun it without replacing existing files.

```sh
(
  set -euC
  umask 077
  mkdir -p data private secrets
  if [ ! -e private/config.json ]; then
    printf '%s\n' '{"username":"repoglint","timezone":"UTC","sync_interval_seconds":300}' > private/config.json
  fi
  if [ ! -e .env ]; then
    printf 'REPOGLINT_UID=%s\nREPOGLINT_GID=%s\n' "$(id -u)" "$(id -g)" > .env
  fi
)
```

If you use a NAS file manager, create `data/`, `private/` and `secrets/` alongside the Compose project. Save the JSON shown above as `private/config.json`. Give the container user write access to `data/` and ownership of the dedicated `secrets/` directory, plus read access to `private/`. Set `REPOGLINT_UID` and `REPOGLINT_GID` in `.env` or in the NAS Compose manager if that user's numeric IDs differ from `1000:1000`. Keep access to these directories and their backups restricted. Create a separate `secrets/` directory for each installation.

### Start RepoGlint

```sh
docker compose up -d
```

Open <http://127.0.0.1:8088> on the Docker host. For a fresh installation, follow [First sign-in](#first-sign-in-and-password-recovery). This HTTP mode is only for the same machine. Use Docker Engine 28 or later or a Docker Desktop release with an equivalent engine. Older engines can allow other hosts on the same network segment to reach loopback-published ports. On an older engine, use the HTTPS setup. To change the username, timezone, sync interval, or file exclusions, edit `private/config.json` and restart the service. The sync interval must be at least 60 seconds. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

### First sign-in and password recovery

- **New installation.** Open RepoGlint. Read `data/auth-codes/setup-code` in the Docker host's file manager. Paste the code into the setup page and choose a password with at least 12 characters. Spaces and passphrases are accepted. A password manager can fill in or save the password. The code expires after one hour. If it expires before setup is complete, restart the service to issue a fresh code.
- **Forgotten password.** Create an empty file named `auth-recovery-request` in the host's `data/` directory, with no file extension. Restart RepoGlint after creating the file. Open **Forgot your password?** in RepoGlint and paste the code from `data/auth-codes/recovery-code`. Set a new password. The code expires after one hour and can only be used once. Generate another request if it expires. The service removes the request when it issues a code and removes the code file after successful use when the data permissions allow it.
- **Sessions.** Under **Security**, change your password, sign out of the current session or revoke all sessions. The default session expires after 30 minutes of inactivity or 8 hours from sign-in. **Remember me** allows 7 days of inactivity and at most 30 days from sign-in. A password change or recovery revokes all sessions.

Retrieve each code directly from the trusted host or NAS share. Use HTTPS for setup or recovery from another device. Keep `data/auth-codes/` out of shared copies and backups. Only the administrator and the RepoGlint process should have access to the request file or code directory.

Sign-in attempts share a rolling one-minute limit per installation. Rejected attempts during a cooldown do not extend it. Recovery with a valid local code has its own path and remains available if the sign-in quota is exhausted. RepoGlint shares one Argon2id work slot across all workers on its local data volume.

### HTTPS for LAN and NAS access

Caddy issues and renews a certificate for your NAS or Docker host from a private certificate authority. This works offline for TLS issuance and requires no domain or paid service. The project publishes only Caddy's HTTPS port. The backend stays inside the Compose network.

1. Put [docker-compose.https.yaml](docker-compose.https.yaml) beside your `data/`, `private/` and `secrets/` directories. For a new installation, first follow [Prepare local files](#prepare-local-files).
2. Create a sibling directory called `caddy-state/`. Give the configured `REPOGLINT_UID` and `REPOGLINT_GID` write access and restrict other users' access. On Linux, if your user owns the project and runs the containers, use `mkdir -m 700 caddy-state`.
3. Set the variables below in `.env` or the Docker project manager. Replace the example with the host's actual LAN IPv4 address. If you have a LAN DNS name, you can use it for `REPOGLINT_HTTPS_HOST` and keep the IPv4 address in `REPOGLINT_HTTPS_BIND`. Keep the IP stable, for example with a DHCP reservation. The optional `REPOGLINT_HTTPS_PORT` defaults to `8443`. Use a free port and keep the server off Internet port forwarding.

   ```dotenv
   REPOGLINT_IMAGE=ghcr.io/zambaleta/repoglint:dev
   REPOGLINT_HTTPS_HOST=192.0.2.10
   REPOGLINT_HTTPS_BIND=192.0.2.10
   ```

4. Run `docker compose -f docker-compose.https.yaml up -d`. On a NAS, use its Docker project manager instead. Caddy creates `caddy-state/caddy/pki/authorities/local/root.crt` at startup.
5. Trust that root certificate on each device that will access the panel. Then open `https://<your-host>:8443` using exactly the IP or name set in `REPOGLINT_HTTPS_HOST`. Set up the account or sign in after the browser validates the certificate.

For HTTPS only on your own machine, set `REPOGLINT_HTTPS_HOST=127.0.0.1` and keep the default loopback bind.

#### Trust the local certificate

Copy only `root.crt` from the NAS file manager, the Docker host or your administrator through a trusted channel. The `root.key` file and the rest of `caddy-state/` must stay private. Anyone with the CA's private key can issue certificates that its clients would trust. Back up `caddy-state/` securely to preserve trust across updates or restores.

On Windows, import `root.crt` into **Trusted Root Certification Authorities** for your user. On macOS, import it into Keychain Access and set it to be trusted for SSL. On Debian or Ubuntu, an administrator can put the certificate in `/usr/local/share/ca-certificates/` with a `.crt` suffix and run `sudo update-ca-certificates`. In Firefox, if it does not pick up your system's trust store, use **Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import** and enable trust for websites. Follow the platform's root CA import procedure on mobile devices. If a browser still reports a certificate error, check the exact host name, the CA and the device's clock before signing in. [Caddy and local CA trust](https://caddyserver.com/docs/automatic-https#local-https)

For graphical Compose managers, import the HTTPS configuration into the existing project, preserving its data paths, UID and GID. Set the host and bind variables in the project editor if it does not load `.env`. After applying it, verify that only Caddy publishes a port.

#### External reverse proxy

If you already operate a proxy in Docker, use the `repoglint` service from the HTTPS Compose file by itself. Attach it and the proxy to a shared Docker network and route to `http://repoglint:8000`. Keep `ports` absent from the backend, set `REPOGLINT_AUTH_MODE=https` and set `REPOGLINT_TRUSTED_HOSTS` to the external hostname or a comma-separated list of the hostnames served. Preserve the original Host header including its port and terminate TLS at the proxy. Use a private Docker network limited to trusted containers for the HTTP hop. If the proxy runs directly on the same Docker host, publish the backend to loopback only and configure the original hostname in its trusted hosts.

Tailscale is optional. If the Tailscale IP is assigned to the Docker host itself, you can use it with the Caddy setup and the same local CA trust steps. For a browser-trusted `https://…ts.net` URL, use **Tailscale Serve** with MagicDNS and HTTPS enabled. In Compose, a Tailscale userspace container can join the backend's network namespace with `network_mode: "service:repoglint"` and use `TS_SERVE_CONFIG` to proxy to `http://127.0.0.1:8000`. Set the backend's trusted host to the resulting MagicDNS name and keep host port publishing disabled. Restrict access with your tailnet policy and leave Funnel disabled for private use. The certificate name is visible in public Certificate Transparency logs. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) · [Tailscale Docker configuration](https://tailscale.com/docs/features/containers/docker/docker-params) · [HTTPS certificate privacy](https://tailscale.com/docs/how-to/set-up-https-certificates)

### Image tags

| Tag | Use |
| --- | --- |
| `latest` | Follows the newest published stable version (currently `v1.0.0`). |
| `v1.0.0` and other `vX.Y.Z` tags | Select a specific stable version. |
| `dev` | Follows the most recent manually published development build from `main`. Use it for testing. |

Use the Compose files and setup instructions that match the selected version. See the [GHCR package](https://github.com/zambaleta/RepoGlint/pkgs/container/repoglint) for the available tags.

### Update without losing data

Keep the same project folder, `.env`, and bind mounts. If you use a numbered tag, set the desired version in `.env` before pulling. Pull the image first, stop RepoGlint, and back up `data/` and `private/` while the service is stopped.

On the first upgrade from HTTP Basic, leave `private/dashboard-password` in place while starting the updated service. Sign in with the same username and password, then visit **Security** to confirm the migration. Once you have verified the login and backed up `data/auth.sqlite3`, remove `private/dashboard-password` from the host. RepoGlint leaves the read-only configuration mount intact and stops reading the old file after importing it. Keep earlier backups containing the old password private. If you restore an older authentication database, sign in and revoke all sessions to invalidate any session records restored from that backup. Rolling back to a version that uses HTTP Basic requires the old password file or a newly configured password for that version.

On the first upgrade to token encryption, create `secrets/` and update the Compose definition to mount it at `/run/repoglint-secrets`. Keep the existing `data/` and `private/` mounts. After startup, check **Settings → GitHub tokens** and synchronize a repository that uses an existing PAT. RepoGlint generates the key when it first needs to encrypt a PAT. After verifying the migration, back up the key. If your installation still has the legacy `private/github-token` file, remove it from the host after verifying that its repository synchronizes.

```sh
docker compose pull repoglint
docker compose stop repoglint
```

After backing up both directories, apply the update.

```sh
docker compose up -d --pull never repoglint
```

On a NAS, use the project manager to pull the selected image and recreate the service with the same mounts after taking the backup. Git mirrors, SQLite databases, saved tokens, and settings are stored in the mounted directories and survive container replacement. To switch an existing project to HTTPS, replace the old Compose definition as well as updating the image. An older Compose file can still publish the HTTP port. Follow the HTTPS steps using the existing project name and the exact same `data/` and `private/` paths. If your installation uses absolute NAS paths, copy those paths into the new definition. Stop the old project first so that a single instance uses the database. Keep `caddy-state/` on later updates and back it up separately. In the HTTPS Compose file, `REPOGLINT_IMAGE` selects the full image name and tag. From a shell, apply updates with `docker compose -f docker-compose.https.yaml up -d` after pulling the image and taking the backup. Use project logs to inspect startup errors.

## Build from source

Use a checkout of this repository or extract the clean source ZIP from RepoGlint. In the source folder, follow [Prepare local files](#prepare-local-files) and use the included `docker-compose.yaml`. Building requires access to the Python base image, Debian package repositories, and PyPI.

```sh
docker compose -f docker-compose.yaml up --build -d
```

To use HTTPS with a local build, run `docker build --pull --no-cache -t repoglint:local .`, set `REPOGLINT_IMAGE=repoglint:local` and follow the HTTPS setup. The temporary root CA generated for a deployment is kept outside the image and the source ZIP.

To update a source installation, stop the service and back up `data/` and `private/`, update the source files, then run the same build command from the same directory.

### Back up or recover the GitHub token key

**Back up.** Stop RepoGlint. Copy `data/` and `private/` to a restricted backup, omitting temporary authentication codes. Keep any SQLite companion files with their database. From `secrets/`, copy only `github-token.key` to a separate protected location, such as an encrypted backup or removable drive. Record which installation and data backup it belongs to. Keep the key's access limited to the configured container account and your NAS administrator. Older backups and snapshots can still contain plaintext PATs. The migration scrubs SQLite's active registry and retries cleanup on a later startup if disk space or another connection prevents completion. It cannot scrub older copies or guarantee physical erasure on an SSD. Revoke PATs in GitHub if an older copy may have been exposed.

**Restore a matching key.** Stop the project. Remove any `reset-token-key` request from the active `secrets/` directory before restoring an earlier database. Use **Files** to restore the matching data backup to the original `data/` path if needed, and restore the intact `github-token.key` to the mounted `secrets/` directory. Preserve its owner and restrictive permissions. Start the project and verify a sync that uses a PAT. When the key is missing, invalid or belongs to a different installation, the dashboard still shows cached statistics and public repositories without PATs can sync. RepoGlint leaves existing encrypted PATs intact.

**Replace a permanently lost key.** Use this procedure only after checking your backups. With the project stopped, back up its current data and move aside any unusable key. In **Files**, create or upload a text file named `reset-token-key` in `secrets/`. Put one line such as `replace-lost-key:20261211-120000` in it, using a fresh timestamp or other unique ASCII identifier each time. Start the project. RepoGlint consumes that request once and marks the existing token entries **Replacement needed**. Edit each entry and paste its replacement PAT. The token IDs, repository assignments and statistics stay in place. You can remove the request file after verifying the result. If left in place, the same request cannot run again against that database. Keep reset requests out of backups. Restoring a pre-migration registry requires restoring its original SQLite files because older RepoGlint images cannot use encrypted PATs.

## Use RepoGlint

1. Open **Settings** and add a repository as `owner/repository`. For a private repository, save a token in **GitHub tokens**, then select it when adding or editing the repository.
2. Select a repository from the top bar and let the initial sync finish. Larger histories take longer to index.
3. Choose a branch and filter by date, author, or language. Open the file tree or a commit from the dashboard to inspect details on GitHub.
4. Use **Author identities** in **Settings** to group aliases or choose a display name and avatar. Use the sync controls to fetch new activity on demand.

Removing a repository from RepoGlint deletes its local mirror and indexed statistics. The repository on GitHub is kept.

### Sharing and access modes

In **Settings → Sharing**, choose who can use the instance:

- **Sign in for all access** is the default for new and upgraded installations.
- **Shared read-only statistics** gives guests the complete dashboard and filters for each selected repository, **including private ones**. On upgrade from the older sharing summary, review and save a fresh selection. Clearing a repository and saving revokes subsequent guest reads.
- **Statistics and management without sign-in** lets anyone who can reach the instance see private repositories and administer RepoGlint. Enabling it requires a second confirmation. Account security and access settings still require the administrator password.

An authenticating proxy can also limit who reaches the service. The policy persists in the data volume. To restore protected mode from the host, create an empty `data/auth-recovery-request` and restart RepoGlint. This also issues a private [password recovery code](#first-sign-in-and-password-recovery).

## Privacy and data

- `data/` contains Git mirrors, commit metadata, author names and email addresses, SQLite statistics and avatar caches. Saved PATs in the repository registry use authenticated encryption. A copy of the database alone cannot decrypt them. Access to both the key and database, or to the running RepoGlint process, can expose the PATs.
- `private/` contains local settings and may contain a legacy dashboard password awaiting migration. `data/auth.sqlite3` contains the Argon2id password hash and session metadata. Protect both directories and their backups. Keep them out of source control.
- The server connects to GitHub to fetch Git history and query repository creation dates, commit-associated profiles, and avatars. A configured token is used for authorized GitHub requests. Dashboard preferences are stored in the browser's local storage.
- The clean ZIP includes application source, the license, the Compose templates, and an example configuration. It includes empty `data/` and `private/` directories for setup. It excludes the working `secrets/` directory, configuration, tokens, databases, Git mirrors and local CA state. See [Build from source](#build-from-source) to install from the ZIP.

## License

RepoGlint is licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`). See [LICENSE](LICENSE). Third-party packages retain their own licenses. When operating a modified version over a network, offer its corresponding source to the users who interact with it, as required by section 13.
