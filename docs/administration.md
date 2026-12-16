# Administer RepoGlint

## Upgrade and rollback

Keep the same project folder, `.env`, and bind mounts. If you use a numbered tag, set the desired version in `.env` before pulling. Pull the image first, stop RepoGlint, and [back up the data, configuration and any existing token key](#back-up-or-recover-the-github-token-key) while the service is stopped. Keep the previous Compose definition and image tag with this backup.

On the first upgrade from HTTP Basic, leave `private/dashboard-password` in place while starting the updated service. Sign in with the same username and password, then visit **Settings → Security** to confirm the migration. Once you have verified the login and backed up `data/auth.sqlite3`, remove `private/dashboard-password` from the host. RepoGlint leaves the read-only configuration mount intact and stops reading the old file after importing it. Keep earlier backups containing the old password private. If you restore an older authentication database, sign in and revoke all sessions to invalidate any session records restored from that backup. Rolling back to a version that uses HTTP Basic requires the old password file or a newly configured password for that version.

On the first upgrade to token encryption, create `secrets/` and update the Compose definition to mount it at `/run/repoglint-secrets`. Keep the existing `data/` and `private/` mounts. After startup, check **Settings → GitHub tokens** and synchronize a repository that uses an existing PAT. RepoGlint generates the key when it first needs to encrypt a PAT. After verifying the migration, back up the key. If your installation still has the legacy `private/github-token` file, remove it from the host after verifying that its repository synchronizes.

```sh
docker compose pull repoglint
docker compose stop repoglint
```

After completing the backup, apply the update.

```sh
docker compose up -d --pull never repoglint
```

On a NAS, use the project manager to pull the selected image and recreate the service with the same mounts after taking the backup. Git mirrors, SQLite databases, saved tokens, and settings are stored in the mounted directories and survive container replacement. To switch an existing project to HTTPS, replace the old Compose definition as well as updating the image. An older Compose file can still publish the HTTP port. Follow the [HTTPS steps](deployment.md#https-for-lan-and-nas-access) using the existing project name and the exact same `data/` and `private/` paths. If your installation uses absolute NAS paths, copy those paths into the new definition. Stop the old project first so that a single instance uses the database. Keep `caddy-state/` on later updates and back it up separately. In the HTTPS Compose file, `REPOGLINT_IMAGE` selects the full image name and tag. From a shell, apply updates with `docker compose -f docker-compose.https.yaml up -d` after pulling the image and taking the backup. Use project logs to inspect startup errors.

**Roll back to v1.0.0.** Stop RepoGlint. Restore the matching pre-upgrade copies of `data/` and `private/`, including the old password file. Restore the previous Compose definition, image tag and mounts, then start that version and verify sign-in and sync. The older release needs the original SQLite registry to use its saved tokens. Keep backups restricted because that registry stores tokens in plaintext. See the [v1.0.0 setup instructions](https://github.com/zambaleta/RepoGlint/blob/v1.0.0/README.md).

## First sign-in and password recovery

- **New installation.** Open RepoGlint. Read `data/auth-codes/setup-code` in the Docker host's file manager. Paste the code into the setup page and choose a password with at least 12 characters. Spaces and passphrases are accepted. A password manager can fill in or save the password. The code expires after one hour. If it expires before setup is complete, restart the service to issue a fresh code.
- **Forgotten password.** Create an empty file named `auth-recovery-request` in the host's `data/` directory, with no file extension. Restart RepoGlint after creating the file. Open **Forgot your password?** in RepoGlint and paste the code from `data/auth-codes/recovery-code`. Set a new password. The code expires after one hour and can only be used once. Generate another request if it expires. The service removes the request when it issues a code and removes the code file after successful use when the data permissions allow it.
- **Sessions.** Under **Settings → Security**, change your password, sign out of the current session or revoke all sessions. The default session expires after 30 minutes of inactivity or 8 hours from sign-in. **Remember me** allows 7 days of inactivity and at most 30 days from sign-in. A password change or recovery revokes all sessions.

Retrieve each code directly from the trusted host or NAS share. Use HTTPS for setup or recovery from another device. Keep `data/auth-codes/` out of shared copies and backups. Only the administrator and the RepoGlint process should have access to the request file or code directory.

Sign-in attempts share a rolling one-minute limit per installation. Rejected attempts during a cooldown do not extend it. Recovery with a valid local code has its own path and remains available if the sign-in quota is exhausted. RepoGlint shares one Argon2id work slot across all workers on its local data volume.

## Back up or recover the GitHub token key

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
- The clean ZIP includes application source, the license, the Compose templates, and an example configuration. It includes empty `data/` and `private/` directories for setup. It excludes the working `secrets/` directory, configuration, tokens, databases, Git mirrors and local CA state. See [Build from source](deployment.md#build-from-source) to install from the ZIP.
