![RepoGlint logo](static/logo.svg)

# RepoGlint

[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-blue)](LICENSE)
[![Docker workflow](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml/badge.svg?branch=main)](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml)
[![Docker stable: v1.0.0](https://img.shields.io/badge/Docker-v1.0.0-2496ED?logo=docker&logoColor=white)](https://github.com/zambaleta/RepoGlint/pkgs/container/repoglint?tag=v1.0.0)

RepoGlint is a self-hosted dashboard for exploring activity across public and private GitHub repositories. It synchronizes branches into local Git mirrors and indexes their history in SQLite.

## Features

- Manage multiple repositories, organize them into folders, and assign saved GitHub tokens to private repositories.
- Filter commits and line changes by branch, author, date range, and file language. Explore daily charts, a contribution calendar, and weekly activity by hour.
- Inspect commit history, browse or search the file tree, and rank files by churn or commit count. Open commits and files on GitHub.
- Compare contributors across branches and combine Git author aliases under a single display identity. RepoGlint uses a repository's `.mailmap` when available and can cache GitHub avatars.
- Synchronize automatically or refresh one or all repositories from the dashboard. The interface is available in English and Spanish.
- Download a clean source ZIP from **Manage** to install a fresh copy or share the application.

Code churn counts added plus deleted lines. It measures the amount of recorded change in Git history.

## Requirements

- Docker Engine or Docker Desktop and Docker Compose v2. The published image supports Linux on AMD64 and ARM64.
- Storage on the Docker host's local filesystem for Git mirrors and SQLite databases, and outbound HTTPS access to GHCR and GitHub.
- A GitHub token only for repositories that require authentication. Use a fine-grained personal access token limited to the intended repositories, with read access to Contents and Metadata.

## Install with Docker Compose

Use the public image `ghcr.io/zambaleta/repoglint:latest` for a stable installation. You can pull it without signing in to GitHub. Create a project folder on your Docker host or NAS and save this configuration as `compose.yaml` in that folder.

```yaml
name: repoglint
services:
  repoglint:
    image: "ghcr.io/zambaleta/repoglint:${REPOGLINT_IMAGE_TAG:-latest}"
    user: "${REPOGLINT_UID:-1000}:${REPOGLINT_GID:-1000}"
    restart: unless-stopped
    ports:
      - "${REPOGLINT_BIND_ADDRESS:-127.0.0.1}:${REPOGLINT_PORT:-8088}:8000"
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

From the project folder, run this block in a POSIX shell with OpenSSL. It creates the directories, generates a dashboard password, and records the current user's numeric UID and GID in `.env`. You can rerun it without replacing existing files.

```sh
(
  set -euC
  umask 077
  mkdir -p data private
  if [ ! -e private/config.json ]; then
    printf '%s\n' '{"username":"repoglint","timezone":"UTC","sync_interval_seconds":300}' > private/config.json
  fi
  if [ ! -e private/dashboard-password ]; then
    password=$(openssl rand -hex 24)
    printf '%s\n' "$password" > private/dashboard-password
  fi
  if [ ! -e .env ]; then
    printf 'REPOGLINT_UID=%s\nREPOGLINT_GID=%s\n' "$(id -u)" "$(id -g)" > .env
  fi
)
```

If you use a NAS file manager, create `data/` and `private/` alongside `compose.yaml`. Save the JSON shown above as `private/config.json` and put a unique password of at least 12 characters in `private/dashboard-password`. Generate the password with a password manager. Give the container user write access to `data/` and read access to `private/`. Set `REPOGLINT_UID` and `REPOGLINT_GID` in `.env` or in the NAS Compose manager if that user's numeric IDs differ from `1000:1000`. Keep access to these directories and their backups restricted.

### Start RepoGlint

```sh
docker compose up -d
```

In a NAS Docker project manager, import the Compose file from the project folder and start the project. Open <http://127.0.0.1:8088> on the Docker host and sign in as `repoglint` with the password in `private/dashboard-password`. To change the username, timezone, sync interval, or file exclusions, edit `private/config.json` and run `docker compose restart repoglint`. The sync interval must be at least 60 seconds.

### LAN and NAS access

For access from other devices, add these settings to the project's `.env` file or set them in the NAS Compose manager. Replace the example address with the Docker host's LAN IPv4 address.

```dotenv
REPOGLINT_BIND_ADDRESS=192.0.2.10
REPOGLINT_PORT=8088
```

Reapply the Compose project and open the host's LAN address and configured port from the other device. For host-only access, use the default bind address `127.0.0.1` with Docker Engine 28 or later, or a Docker Desktop release with an equivalent engine. Earlier engines can allow other hosts on the same network segment to reach loopback-published ports. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

The app uses HTTP Basic authentication. For access from other devices, use an HTTPS reverse proxy and restrict the backend port to the proxy where possible. If you connect directly over HTTP, use a trusted network because HTTP does not encrypt credentials or dashboard data. Keep the port off the public internet.

### Image tags

| Tag | Use |
| --- | --- |
| `latest` | Follows the newest published stable version and is the default in the Compose example. |
| `v1.0.0` and other `vX.Y.Z` tags | Select a specific stable version. |
| `dev` | Follows the most recent manually published development build from `main`. Use it for testing. |

Set `REPOGLINT_IMAGE_TAG=v1.0.0` in `.env` to select that version. See the [GHCR package](https://github.com/zambaleta/RepoGlint/pkgs/container/repoglint) for the available tags.

### Update without losing data

Keep the same project folder, `.env`, and bind mounts. If you use a numbered tag, set the desired version in `.env` before pulling. Pull the image first, stop RepoGlint, and back up `data/` and `private/` while the service is stopped.

```sh
docker compose pull repoglint
docker compose stop repoglint
```

After backing up both directories, apply the update.

```sh
docker compose up -d --pull never repoglint
```

On a NAS, use the project manager to pull the selected image and recreate the service with the same mounts after taking the backup. Git mirrors, SQLite databases, saved tokens, and settings are stored in the mounted directories and survive container replacement. To inspect startup or synchronization errors, run `docker compose logs --tail=100 repoglint`.

## Build from source

Use a checkout of this repository or extract the clean source ZIP from RepoGlint. In the source folder, follow [Prepare local files](#prepare-local-files) and use the included `docker-compose.yaml`. Building requires access to the Python base image, Debian package repositories, and PyPI.

```sh
docker compose -f docker-compose.yaml up --build -d
```

To update a source installation, stop the service and back up `data/` and `private/`, update the source files, then run the same build command from the same directory.

## Use RepoGlint

1. Open **Manage** and add a repository as `owner/repository`. For a private repository, save a token in **GitHub tokens**, then select it when adding or editing the repository.
2. Select a repository from the top bar and let the initial sync finish. Larger histories take longer to index.
3. Choose a branch and filter by date, author, or language. Open the file tree or a commit from the dashboard to inspect details on GitHub.
4. Use **Author identities** in **Manage** to group aliases or choose a display name and avatar. Use the sync controls to fetch new activity on demand.

Removing a repository from RepoGlint deletes its local mirror and indexed statistics. The repository on GitHub is kept.

## Privacy and data

- `data/` contains Git mirrors, commit metadata, author names and email addresses, SQLite statistics and avatar caches. The repository registry also stores saved GitHub tokens in SQLite, where they are readable by anyone with filesystem access to the database.
- `private/` contains the dashboard password and local settings. Protect both directories and their backups. Keep them out of source control.
- The server connects to GitHub to fetch Git history and query repository creation dates, commit-associated profiles, and avatars. A configured token is used for authorized GitHub requests. Dashboard preferences are stored in the browser's local storage.
- The clean ZIP includes application source, the license, and an example configuration. It includes empty `data/` and `private/` directories for setup and omits the running installation's configuration, tokens, databases, and Git mirrors. See [Build from source](#build-from-source) to install from the ZIP.

## License

RepoGlint is licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`). See [LICENSE](LICENSE). Third-party packages retain their own licenses. When operating a modified version over a network, offer its corresponding source to the users who interact with it, as required by section 13.

RepoGlint was developed with the assistance of AI.
