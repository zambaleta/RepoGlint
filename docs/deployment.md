# Deploy RepoGlint

For a first installation on the Docker host, use the [stable quick start](../README.md#docker-quick-start-stable-v110). For access from another device, use [HTTPS](#https-for-lan-and-nas-access).

## Deployment requirements

- Docker Engine or Docker Desktop and Docker Compose v2. The published image supports Linux on AMD64 and ARM64.
- Storage on the Docker host's local filesystem for Git mirrors and SQLite databases, and outbound HTTPS access to GHCR and GitHub.
- A GitHub token only for repositories that require authentication. Use a fine-grained personal access token limited to the intended repositories, with read access to Contents and Metadata.

## Install the stable image

The stable image is published to GHCR for AMD64 and ARM64. For access from the Docker host itself, save the following as `compose.yaml` in your project folder. For access from a NAS or another device, use the [HTTPS setup](#https-for-lan-and-nas-access) instead.

```yaml
name: repoglint
services:
  repoglint:
    image: "ghcr.io/zambaleta/repoglint:${REPOGLINT_IMAGE_TAG:-v1.1.0}"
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

Open <http://127.0.0.1:8088> on the Docker host. For a fresh installation, follow [First sign-in](administration.md#first-sign-in-and-password-recovery). This HTTP mode is only for the same machine. Use Docker Engine 28 or later or a Docker Desktop release with an equivalent engine. Older engines can allow other hosts on the same network segment to reach loopback-published ports. On an older engine, use the HTTPS setup. To change the username, timezone, sync interval, or file exclusions, edit `private/config.json` and restart the service. The sync interval must be at least 60 seconds. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

### HTTPS for LAN and NAS access

Caddy issues and renews a certificate for your NAS or Docker host from a private certificate authority. This works offline for TLS issuance and requires no domain or paid service. The project publishes only Caddy's HTTPS port. The backend stays inside the Compose network.

1. Put [docker-compose.https.yaml](../docker-compose.https.yaml) beside your `data/`, `private/` and `secrets/` directories. For a new installation, first follow [Prepare local files](#prepare-local-files).
2. Create a sibling directory called `caddy-state/`. Give the configured `REPOGLINT_UID` and `REPOGLINT_GID` write access and restrict other users' access. On Linux, if your user owns the project and runs the containers, use `mkdir -m 700 caddy-state`.
3. Set the variables below in `.env` or the Docker project manager. Replace the example with the host's actual LAN IPv4 address. If you have a LAN DNS name, you can use it for `REPOGLINT_HTTPS_HOST` and keep the IPv4 address in `REPOGLINT_HTTPS_BIND`. Keep the IP stable, for example with a DHCP reservation. The optional `REPOGLINT_HTTPS_PORT` defaults to `8443`. Use a free port and keep the server off Internet port forwarding.

   ```dotenv
   REPOGLINT_IMAGE=ghcr.io/zambaleta/repoglint:v1.1.0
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
| `latest` | Follows the newest published stable version (currently `v1.1.0`). |
| `v1.1.0` and other `vX.Y.Z` tags | Select a specific stable version. |
| `dev` | Follows the most recent manually published development build from `main`. Use it for testing. |

Use the Compose files and setup instructions that match the selected version. See the [GHCR package](https://github.com/zambaleta/RepoGlint/pkgs/container/repoglint) for the available tags.

## Build from source

Use a checkout of this repository or extract the clean source ZIP from RepoGlint. In the source folder, follow [Prepare local files](#prepare-local-files) and use the included `docker-compose.yaml`. Building requires access to the Python base image, Debian package repositories, and PyPI.

```sh
docker compose -f docker-compose.yaml up --build -d
```

To use HTTPS with a local build, run `docker build --pull --no-cache -t repoglint:local .`, set `REPOGLINT_IMAGE=repoglint:local` and follow the HTTPS setup. The temporary root CA generated for a deployment is kept outside the image and the source ZIP.

To update a source installation, stop the service and [back up its state and token key](administration.md#back-up-or-recover-the-github-token-key), update the source files, then run the same build command from the same directory.
