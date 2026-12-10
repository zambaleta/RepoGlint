![RepoGlint logo](static/logo.svg)

# RepoGlint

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

- Docker Engine or Docker Desktop, and Docker Compose v2 with support for building from a local directory. For host-only access, use Docker Engine 28 or later, or a Docker Desktop release with an equivalent engine. Older engines can expose loopback-published ports to other hosts on the same network segment. See [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/).
- A terminal with a POSIX shell and OpenSSL for the quick start, or a file manager and Compose project interface for NAS installation.
- Storage for the Git mirrors and SQLite databases, and outbound HTTPS access to GitHub. Building the image also requires access to the Python base image, Debian package repositories, and PyPI.
- A GitHub token only for repositories that require authentication. Use a fine-grained personal access token limited to the intended repositories, with read access to Contents and Metadata.

## Install with Docker

Start in the root of a source checkout or the `repoglint/` directory from the clean ZIP.

### Local access

On Linux, macOS, or WSL with Docker integration, run the following block. It creates any missing local settings, generates a dashboard password, and builds and starts the service. Existing files are kept.

```sh
(
  set -euC
  umask 077
  mkdir -p data private
  if [ ! -e private/config.json ]; then
    cat config.example.json > private/config.json
  fi
  if [ ! -e private/dashboard-password ]; then
    password=$(openssl rand -hex 24)
    printf '%s\n' "$password" > private/dashboard-password
  fi
  if [ ! -e .env ]; then
    printf 'REPOGLINT_UID=%s\nREPOGLINT_GID=%s\n' "$(id -u)" "$(id -g)" > .env
  fi
  docker compose up --build -d
)
```

Open <http://127.0.0.1:8088> on the Docker host. Sign in as `repoglint` with the password stored in `private/dashboard-password`. Open the file locally to retrieve it. To change the dashboard username, timezone, sync interval, or file exclusions, edit `private/config.json` and restart the service. The sync interval is in seconds and accepts values of at least 60.

### LAN and NAS access

Store the complete source tree in a project folder on the Docker host or NAS. With a NAS file manager, create `data/` and `private/` if needed, copy `config.example.json` to `private/config.json`, and create `private/dashboard-password` containing a unique password of at least 12 characters. Use a password manager to generate it. Keep both directories accessible only to the account that needs them, and keep the databases on the host's local filesystem.

Set the following values in the project's `.env` file or in your NAS Compose manager's interpolation settings. Replace the example address with the Docker host's LAN IPv4 address.

```dotenv
REPOGLINT_BIND_ADDRESS=192.0.2.10
REPOGLINT_PORT=8088
```

On Linux and NAS hosts, set `REPOGLINT_UID` and `REPOGLINT_GID` to the numeric user and group that can write `data/` and read `private/`. Both default to `1000`. Keep permissions restrictive and check the container's user mapping if your Docker setup remaps IDs. The container mounts `private/` read-only.

Apply `docker compose up --build -d` again, or import `docker-compose.yaml` in the NAS Docker project manager and build it with the source folder as the build context. From other devices, use the Docker host's LAN address and the configured port. To return to host-only access, set `REPOGLINT_BIND_ADDRESS=127.0.0.1` and reapply the Compose project.

The app uses HTTP Basic authentication. For access from other devices, use an HTTPS reverse proxy and restrict the backend port to the proxy where possible. If you connect directly over HTTP, use a trusted network because HTTP does not encrypt credentials or dashboard data. Keep the port off the public internet.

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
- The clean ZIP includes application source, the license, and an example configuration. It includes empty `data/` and `private/` directories for setup and omits the running installation's configuration, tokens, databases, and Git mirrors. Apply the same setup steps after extracting it.

## Maintenance

Run `docker compose logs --tail=100 repoglint` to inspect startup and synchronization errors. Before upgrading, stop the service and back up `data/` and `private/`. Update the source files, then run `docker compose up --build -d` from the same directory with the same mount paths and user mapping.

## License

RepoGlint is licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`). See [LICENSE](LICENSE). Third-party packages retain their own licenses. When operating a modified version over a network, offer its corresponding source to the users who interact with it, as required by section 13.

RepoGlint was developed with the assistance of AI.
