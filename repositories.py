"""Repository registry, Git credentials and the shared synchronization worker."""
import datetime as dt
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from avatars import AvatarCache, GitHubProfiles
from gitstats import STATS_DATABASES, GitStats, SyncError
from token_vault import (
    DEFAULT_KEY_PATH, SCHEMA as VAULT_SCHEMA, UNAVAILABLE, FileKeyStore, TokenUnavailable, TokenVault, encrypt_token,
)


LOG = logging.getLogger("gunicorn.error")
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS tokens (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, secret TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS repositories (
    id TEXT PRIMARY KEY, slug TEXT COLLATE NOCASE UNIQUE NOT NULL,
    token_id TEXT REFERENCES tokens(id) ON DELETE RESTRICT, folder TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS repository_folders (name TEXT COLLATE NOCASE PRIMARY KEY NOT NULL);
CREATE TABLE IF NOT EXISTS setup (key TEXT PRIMARY KEY);
"""


class RegistryError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def validate_slug(slug):
    if (not isinstance(slug, str) or not SLUG.fullmatch(slug.strip())
            or slug.strip().split("/")[1] in (".", "..") or slug.strip().endswith(".git")):
        raise RegistryError("Escribe el repositorio como propietario/repositorio, sin URL ni extensión .git.")
    return slug.strip()


def repository_token(db, vault, repo_id):
    row = db.execute("""
        SELECT t.id, t.secret FROM repositories r JOIN tokens t ON t.id=r.token_id WHERE r.id=?
    """, (repo_id,)).fetchone()
    return vault.decrypt(db, *row) if row else ""


class RepositoryRegistry:
    def __init__(self, data, legacy_slug=None, legacy_secret=lambda: "", key_path=DEFAULT_KEY_PATH):
        self.path = data / "repositories.sqlite3"
        self.vault = TokenVault(FileKeyStore(key_path))
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA + VAULT_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO token_vault (id, installation) VALUES (1, ?)", (uuid.uuid4().hex,))
            columns = {row[1] for row in db.execute("PRAGMA table_info(repositories)")}
            if "folder" not in columns:
                db.execute("ALTER TABLE repositories ADD COLUMN folder TEXT NOT NULL DEFAULT ''")
            if db.execute("INSERT OR IGNORE INTO setup VALUES ('repository-folders')").rowcount:
                db.execute("""
                    INSERT OR IGNORE INTO repository_folders (name)
                    SELECT folder FROM repositories WHERE folder <> '' ORDER BY folder COLLATE BINARY
                """)
                db.execute("""
                    UPDATE repositories SET folder=(
                        SELECT name FROM repository_folders WHERE name=repositories.folder
                    ) WHERE folder <> ''
                """)
        try:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                initialized = db.execute("INSERT OR IGNORE INTO setup VALUES ('initialized')").rowcount
                secret = legacy_secret() if initialized and legacy_slug else ""
                cipher = self.vault.prepare(db, create=bool(secret), allow_reset=True)
                if initialized and legacy_slug:
                    token_id = uuid.uuid4().hex if secret else None
                    if token_id:
                        db.execute("INSERT INTO tokens VALUES (?, ?, ?)",
                                   (token_id, "GitHub existente", encrypt_token(cipher, token_id, secret)))
                    db.execute("INSERT INTO repositories (id, slug, token_id) VALUES ('legacy', ?, ?)",
                               (validate_slug(legacy_slug), token_id))
        except TokenUnavailable as error:
            LOG.warning("Almacén de tokens al arrancar: %s.", error.reason)
            # Keep the existing registry readable. No plaintext fallback is allowed.
            pass
        self.clean_legacy_pages()

    def clean_legacy_pages(self):
        try:
            with closing(self.connect()) as db, db:
                if not db.execute("SELECT cleanup FROM token_vault WHERE id=1").fetchone()[0]:
                    return
                wal = db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
                if wal and db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    return
                db.execute("VACUUM")
                if wal and db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    return
                db.execute("UPDATE token_vault SET cleanup=0 WHERE id=1")
        except sqlite3.OperationalError:
            # A busy registry or low disk space must not undo the committed migration.
            pass

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    def listing(self):
        with closing(self.connect()) as db:
            repos = db.execute("SELECT id, slug, token_id, folder FROM repositories ORDER BY folder COLLATE NOCASE, slug").fetchall()
            token_rows = db.execute("""
                SELECT t.id, t.label, COUNT(r.id) AS uses, t.secret='' AS missing
                FROM tokens t LEFT JOIN repositories r ON r.token_id=t.id
                GROUP BY t.id ORDER BY t.label COLLATE NOCASE, t.id
            """).fetchall()
            tokens = []
            for row in token_rows:
                token = dict(row)
                if token.pop("missing"):
                    token["needs_replacement"] = True
                tokens.append(token)
            folders = [row[0] for row in db.execute("SELECT name FROM repository_folders ORDER BY name")]
            result = dict(repositories=[dict(row) for row in repos], tokens=tokens, folders=folders)
            try:
                if tokens or self.vault.metadata(db)[1] or self.vault.keys.load():
                    self.vault.active_cipher(db)
                elif not self.vault.keys.provisioned():
                    raise TokenUnavailable()
            except TokenUnavailable:
                result["token_warning"] = UNAVAILABLE
            if db.execute("SELECT cleanup FROM token_vault WHERE id=1").fetchone()[0]:
                result["token_cleanup_pending"] = True
            return result

    def create_folder(self, name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not name.strip().isprintable():
            raise RegistryError("Escribe un nombre de carpeta de entre 1 y 60 caracteres.")
        name = name.strip()
        with closing(self.connect()) as db, db:
            if not db.execute("INSERT OR IGNORE INTO repository_folders VALUES (?)", (name,)).rowcount:
                raise RegistryError("Ya existe una carpeta con ese nombre.", 409)
        return name

    def repository(self, repo_id=None):
        with closing(self.connect()) as db:
            if repo_id is None:
                row = db.execute("SELECT * FROM repositories ORDER BY slug LIMIT 1").fetchone()
            else:
                row = db.execute("SELECT * FROM repositories WHERE id=?", (repo_id,)).fetchone()
        if row is None:
            raise RegistryError("No hay ningún repositorio seleccionado.", 404)
        return dict(row)

    def repositories(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM repositories ORDER BY slug")]

    def assign(self, slug, token_id, repo_id=None, folder=None):
        if folder is not None and (not isinstance(folder, str) or len(folder.strip()) > 60):
            raise RegistryError("El nombre de carpeta admite hasta 60 caracteres.")
        folder = folder.strip() if folder is not None else None
        token_id = token_id or None
        with closing(self.connect()) as db, db:
            if token_id and (not isinstance(token_id, str)
                             or db.execute("SELECT 1 FROM tokens WHERE id=?", (token_id,)).fetchone() is None):
                raise RegistryError("El token seleccionado ya no existe.")
            if folder:
                saved = db.execute("SELECT name FROM repository_folders WHERE name=?", (folder,)).fetchone()
                if saved is None:
                    raise RegistryError("Selecciona una carpeta existente.")
                folder = saved[0]
            if repo_id:
                if not db.execute("UPDATE repositories SET token_id=?, folder=COALESCE(?, folder) WHERE id=?", (token_id, folder, repo_id)).rowcount:
                    raise RegistryError("El repositorio ya no existe.", 404)
            else:
                repo_id = uuid.uuid4().hex
                try:
                    db.execute("INSERT INTO repositories VALUES (?, ?, ?, ?)", (repo_id, validate_slug(slug), token_id, folder or ""))
                except sqlite3.IntegrityError:
                    raise RegistryError("Ese repositorio ya está en RepoGlint.", 409) from None
        return repo_id

    def save_token(self, label, secret, token_id=None):
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
            raise RegistryError("Escribe un nombre de entre 1 y 80 caracteres para el token.")
        if secret is not None and (not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_]{10,512}", secret.strip())):
            raise RegistryError("El formato del token no es válido.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not token_id and not secret:
                raise RegistryError("Introduce el token de GitHub.")
            if token_id and not db.execute("SELECT 1 FROM tokens WHERE id=?", (token_id,)).fetchone():
                raise RegistryError("El token ya no existe.", 404)
            new_id = token_id or uuid.uuid4().hex
            encrypted = None
            if secret is not None:
                cipher = self.vault.prepare(db, create=True)
                encrypted = encrypt_token(cipher, new_id, secret.strip())
            if token_id:
                db.execute("UPDATE tokens SET label=?, secret=COALESCE(?, secret) WHERE id=?",
                           (label.strip(), encrypted, token_id))
            else:
                db.execute("INSERT INTO tokens VALUES (?, ?, ?)", (new_id, label.strip(), encrypted))
        if encrypted:
            self.clean_legacy_pages()
        return new_id

    def delete_token(self, token_id):
        with closing(self.connect()) as db, db:
            try:
                if not db.execute("DELETE FROM tokens WHERE id=?", (token_id,)).rowcount:
                    raise RegistryError("El token ya no existe.", 404)
            except sqlite3.IntegrityError:
                raise RegistryError("Cambia primero el token en los repositorios que lo usan.", 409) from None

    def token_for(self, repo_id):
        with closing(self.connect()) as db:
            return repository_token(db, self.vault, repo_id)

    def delete_repository(self, repo_id):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM repositories WHERE id=?", (repo_id,))


class SyncJob:
    def __init__(self, stats, avatars, credential):
        self.stats = stats
        self.avatars = avatars
        self.credential = credential
        self.lock = threading.Lock()
        self.pending = False
        self.running = False
        self.checked = self.error = None
        stats.initialize()
        self.updated = stats.latest_update()
        self.avatar_revision = stats.latest_update("avatar_revision")

    def run_once(self):
        with self.lock:
            self.pending = False
            self.running = True
        error = None
        updated, avatar_revision = self.updated, self.avatar_revision
        try:
            self.credential()
            if self.stats.sync():
                updated = self.stats.latest_update()
            self.avatars.refresh()
            avatar_revision = self.stats.latest_update("avatar_revision")
        except (SyncError, TokenUnavailable) as exc:
            error = str(exc)
        except Exception as exc:
            LOG.error("Error interno de sincronización (%s).", type(exc).__name__)
            error = "Error interno de sincronización. Revisa los permisos y el espacio en el SSD."
        with self.lock:
            self.checked = dt.datetime.now(dt.timezone.utc).isoformat()
            if error and self.error != error:
                LOG.warning("%s", error)
            self.error = error
            self.updated = updated
            self.avatar_revision = avatar_revision
            self.running = False

    def status(self, interval=300):
        with self.lock:
            return dict(running=self.running or self.pending, checked=self.checked, error=self.error,
                        interval=interval, updated=self.updated, avatar_revision=self.avatar_revision)


class RepositoryManager:
    def __init__(self, data, config, interval, remote_url=None):
        self.data = data
        self.interval = interval
        def legacy_token():
            token_file = config.get("token_file")
            if not token_file:
                return ""
            try:
                return Path(token_file).read_text().strip()
            except FileNotFoundError:
                return ""
            except (OSError, UnicodeError):
                raise TokenUnavailable() from None
        key_path = config.get("token_key_file") or os.environ.get("REPOGLINT_TOKEN_KEY_FILE") or DEFAULT_KEY_PATH
        self.registry = RepositoryRegistry(data, config.get("repository"), legacy_token, key_path)
        self.remote_url = remote_url
        self.lock = threading.RLock()
        self.event = threading.Event()
        self.pending = {}
        self.jobs = {}
        self.active = None

    def directory(self, repo_id):
        return self.data if repo_id == "legacy" else self.data / "repos" / repo_id

    def job(self, repo):
        repo_id = repo["id"]
        with self.lock:
            if repo_id not in self.jobs:
                directory = self.directory(repo_id)
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
                def git_env(remote):
                    env = {
                        "PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
                    }
                    if remote:
                        source = Path(__file__).resolve()
                        env.update(GIT_ASKPASS=str(source.with_name("askpass.sh")),
                                   REPOGLINT_PYTHON=sys.executable, REPOGLINT_HELPER=str(source),
                                   REPOGLINT_REGISTRY=str(self.registry.path), REPOGLINT_REPO_ID=repo_id,
                                   REPOGLINT_TOKEN_KEY_FILE=str(self.registry.vault.keys.path))
                    return env
                stats = GitStats(directory, repo["slug"], git_env, remote_url=self.remote_url)
                def credential():
                    return self.registry.token_for(repo_id)

                github = GitHubProfiles(repo["slug"], credential) if not self.remote_url else None
                self.jobs[repo_id] = SyncJob(stats, AvatarCache(stats, github), credential)
            return self.jobs[repo_id]

    def start(self):
        threading.Thread(target=self.run, name="repoglint-sync", daemon=True).start()

    def queue(self, repo):
        with self.lock:
            job = self.job(repo)
            with job.lock:
                job.pending = True
            self.pending[repo["id"]] = job
            self.event.set()
        return job.status(self.interval)

    def queue_all(self):
        with self.lock:
            repositories = self.registry.repositories()
            for repo in repositories:
                if repo["id"] != self.active and repo["id"] not in self.pending:
                    self.queue(repo)
            return len(repositories)

    def run(self):
        due = 0
        while True:
            with self.lock:
                now = time.monotonic()
                if now >= due:
                    self.queue_all()
                    due = now + self.interval
                if self.pending:
                    repo_id = next(iter(self.pending))
                    job = self.pending.pop(repo_id)
                    self.active = repo_id
                else:
                    job = None
                    self.event.clear()
            if job is None:
                self.event.wait(timeout=max(0, due - time.monotonic()))
            else:
                try:
                    job.run_once()
                finally:
                    with self.lock:
                        self.active = None

    def assign(self, slug, token_id, repo_id=None, folder=None):
        with self.lock:
            previous = self.registry.repository(repo_id) if repo_id else None
            repo_id = self.registry.assign(slug, token_id, repo_id, folder)
            repo = self.registry.repository(repo_id)
            if previous is None or previous["token_id"] != repo["token_id"]:
                self.queue(repo)
            return repo_id

    def delete(self, repo_id):
        with self.lock:
            repo = self.registry.repository(repo_id)
            if self.active == repo_id:
                raise RegistryError("Espera a que termine la sincronización para quitar el repositorio.", 409)
            directory = self.directory(repo_id)
            if repo["id"] == "legacy":
                paths = [directory / "repo.git"]
                paths.extend(directory / (name + suffix) for name in STATS_DATABASES
                             for suffix in ("", "-journal", "-wal", "-shm"))
            else:
                paths = [directory]
            for path in paths:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            self.pending.pop(repo_id, None)
            self.jobs.pop(repo_id, None)
            self.registry.delete_repository(repo_id)


def askpass():
    path = Path(os.environ["REPOGLINT_REGISTRY"])
    repo_id = os.environ["REPOGLINT_REPO_ID"]
    vault = TokenVault(FileKeyStore(os.environ["REPOGLINT_TOKEN_KEY_FILE"]))
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        secret = repository_token(db, vault, repo_id)
    if not secret:
        raise SystemExit(1)
    sys.stdout.write(secret + "\n")


if __name__ == "__main__":
    try:
        askpass()
    except (OSError, sqlite3.Error, KeyError, TokenUnavailable):
        raise SystemExit(1) from None
