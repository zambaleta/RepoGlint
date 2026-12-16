# RepoGlint

![RepoGlint logo](static/logo.svg)

![AI-assisted](https://img.shields.io/badge/AI-assisted-blue)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-blue)](LICENSE)
[![Docker workflow](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml/badge.svg?branch=main)](https://github.com/zambaleta/RepoGlint/actions/workflows/docker.yaml)

RepoGlint turns Git history into a self-hosted dashboard for public and private GitHub repositories. Pick a branch, compare contributors over time, or find the files behind a spike in changed lines. Git mirrors and the SQLite index live on your Docker host.

**[Explore the live demo](https://zambaleta.github.io/RepoGlint/)** with fictional repositories and commits. You can try the filters, charts and file tree without installing anything or connecting GitHub.

[![Repository activity in the fictional Atlas Planner demo, showing branch and author filters, code churn over time and commit totals](docs/dashboard.png)](https://zambaleta.github.io/RepoGlint/)

## What you can explore

- **Activity:** filter by branch, author, date or file language. Inspect the contribution calendar and activity by day or hour.
- **Files and commits:** rank files by churn (lines added plus lines deleted), browse the tree and follow a change back to GitHub.
- **Contributors:** compare activity across branches and group author aliases. RepoGlint respects a repository’s `.mailmap` when available.

## Docker quick start (stable v1.1.0)

Use Docker Compose v2 with support for `!reset`, Git and a POSIX shell. For host-only HTTP access, use Docker Engine 28 or later (or Docker Desktop with an equivalent engine). Start in a new directory as the non-root user who will own the data:

```sh
git clone --branch v1.1.0 --depth 1 https://github.com/zambaleta/RepoGlint.git
cd RepoGlint
(
  set -euC
  umask 077
  mkdir -p data private secrets
  cp config.example.json private/config.json
  printf 'REPOGLINT_UID=%s\nREPOGLINT_GID=%s\nREPOGLINT_IMAGE_TAG=v1.1.0\n' "$(id -u)" "$(id -g)" > .env
  docker compose -f docker-compose.yaml -f docker-compose.ghcr.yaml up -d
)
```

Open <http://127.0.0.1:8088> on the Docker host. Read the one-time code in `data/auth-codes/setup-code` and set your password. In **Settings**, add a repository as `owner/repository`. After the first sync, select a branch to explore its history.

Installing on a LAN or NAS? [Set up HTTPS](docs/deployment.md#https-for-lan-and-nas-access) before signing in from another device. For an existing installation, follow the [upgrade and rollback guide](docs/administration.md#upgrade-and-rollback).

## Guides

<a name="https-for-lan-and-nas-access"></a><a name="build-from-source"></a>

- [Deployment](docs/deployment.md) — install or build the image, choose a tag, and configure HTTPS with Caddy, an existing proxy or Tailscale.
<a name="first-sign-in-and-password-recovery"></a><a name="back-up-or-recover-the-github-token-key"></a><a name="use-repoglint"></a>

- [Administration](docs/administration.md) — upgrade or roll back, recover an account or token key, manage private repositories, and choose what guests can see.

## License

RepoGlint is licensed under the GNU Affero General Public License v3.0 only (`AGPL-3.0-only`). See [LICENSE](LICENSE). Third-party packages retain their own licenses. When operating a modified version over a network, offer its corresponding source to the users who interact with it, as required by section 13.
