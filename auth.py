"""Single-account authentication and server-side sessions."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import time
from urllib.parse import urlsplit

from argon2 import PasswordHasher, profiles
from argon2.exceptions import VerifyMismatchError
from flask import abort, g, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer


MINUTE = 60
DAY = 24 * 60 * MINUTE
SESSION_LIMITS = {False: (30 * MINUTE, 8 * 60 * MINUTE), True: (7 * DAY, 30 * DAY)}
CODE_LIFETIME = 60 * MINUTE
ATTEMPT_LIMIT = 12
PASSWORD_HASHER = PasswordHasher.from_parameters(profiles.RFC_9106_LOW_MEMORY)
HEX_TOKEN = re.compile(r"[0-9a-f]{64}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS access_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shared_dashboard_repositories (id TEXT PRIMARY KEY, slug TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK (id = 1), password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1), csrf_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, created INTEGER NOT NULL, active INTEGER NOT NULL, remembered INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_codes (
    purpose TEXT PRIMARY KEY, digest TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (scope TEXT NOT NULL, at INTEGER NOT NULL);
"""


class AuthBusy(Exception):
    """A bounded amount of authentication work is already queued."""

    def __init__(self, retry_after=1):
        self.retry_after = retry_after


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class AuthStore:
    def __init__(self, data, legacy_file=None, legacy_password=None):
        self.path = data / "auth.sqlite3"
        self.codes = data / "auth-codes"
        self.lock_path = data / "auth.lock"
        self.legacy_file = legacy_file
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
        with self.hash_slot(blocking=True):
            with self.transaction() as db:
                db.execute("INSERT OR IGNORE INTO auth_meta VALUES (1, ?)", (secrets.token_hex(32),))
                self.csrf_key = db.execute("SELECT csrf_key FROM auth_meta WHERE id=1").fetchone()[0]
                if self.account(db) is None:
                    db.execute("DELETE FROM access_policy")
                    db.execute("DELETE FROM shared_dashboard_repositories")
                    password = legacy_password
                    if password is None and legacy_file is not None:
                        try:
                            password = legacy_file.read_text().strip()
                        except FileNotFoundError:
                            pass
                    if password is not None:
                        if not isinstance(password, str) or len(password) < 12:
                            raise ValueError("El archivo dashboard-password no contiene una contraseña válida.")
                        db.execute("INSERT INTO account VALUES (1, ?)", (PASSWORD_HASHER.hash(password),))
                    elif not self.code_valid(db, "setup", self.read_setup_code()):
                        self.issue_code(db, "setup")
                recovery_request = data / "auth-recovery-request"
                issue_recovery = recovery_request.is_file() and self.account(db) is not None
                if issue_recovery:
                    db.execute("DELETE FROM access_policy")
                    self.issue_code(db, "recover")
            if issue_recovery:
                recovery_request.unlink(missing_ok=True)

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @contextmanager
    def hash_slot(self, blocking=False):
        # A local filesystem lock is shared by all Gunicorn workers and is released on exit.
        with os.fdopen(os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600), "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                raise AuthBusy() from None
            yield

    @staticmethod
    def account(db):
        row = db.execute("SELECT password_hash FROM account WHERE id=1").fetchone()
        return row[0] if row else None

    def configured(self):
        with closing(self.connect()) as db:
            return self.account(db) is not None

    def access_mode(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT mode FROM access_policy WHERE id=1 AND EXISTS (SELECT 1 FROM account)").fetchone()
            return row[0] if row and row[0] in ("shared", "open") else "protected"

    def shared_repositories(self):
        with closing(self.connect()) as db:
            return dict(db.execute("SELECT id, slug FROM shared_dashboard_repositories"))

    def set_access(self, mode, shared):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO access_policy VALUES (1, ?)", (mode,))
            db.execute("DELETE FROM shared_dashboard_repositories")
            db.executemany("INSERT INTO shared_dashboard_repositories VALUES (?, ?)", shared.items())

    def reserve_attempt(self, scope):
        now = int(time.time())
        with self.transaction() as db:
            db.execute("DELETE FROM attempts WHERE at <= ?", (now - MINUTE,))
            count, oldest = db.execute("SELECT count(*), min(at) FROM attempts WHERE scope=?", (scope,)).fetchone()
            if count >= ATTEMPT_LIMIT:
                raise AuthBusy(max(1, MINUTE - (now - oldest)))
            db.execute("INSERT INTO attempts VALUES (?, ?)", (scope, now))

    def code_path(self, purpose):
        return self.codes / ("setup-code" if purpose == "setup" else "recovery-code")

    def issue_code(self, db, purpose):
        self.codes.mkdir(mode=0o700, exist_ok=True)
        self.codes.chmod(0o700)
        code = secrets.token_hex(32)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.codes, delete=False) as file:
            try:
                file.write(code + "\n")
                file.flush()
                os.fsync(file.fileno())
                os.replace(file.name, self.code_path(purpose))
            finally:
                Path(file.name).unlink(missing_ok=True)
        db.execute("INSERT OR REPLACE INTO auth_codes VALUES (?, ?, ?)",
                   (purpose, digest(code), int(time.time()) + CODE_LIFETIME))

    def read_setup_code(self):
        try:
            with self.code_path("setup").open() as file:
                return file.read(66).strip()
        except FileNotFoundError:
            return ""

    def code_valid(self, db, purpose, submitted):
        row = db.execute("SELECT digest, expires FROM auth_codes WHERE purpose=?", (purpose,)).fetchone()
        return (
            (self.account(db) is None) == (purpose == "setup")
            and row is not None and time.time() < row[1] and hmac.compare_digest(row[0], digest(submitted))
        )

    def redeem(self, purpose, code, password):
        if not HEX_TOKEN.fullmatch(code):
            return False
        with closing(self.connect()) as db:
            if not self.code_valid(db, purpose, code):
                return False
        with self.hash_slot():
            password_hash = PASSWORD_HASHER.hash(password)
            with self.transaction() as db:
                if not self.code_valid(db, purpose, code):
                    return False
                db.execute("DELETE FROM auth_codes WHERE purpose=?", (purpose,))
                db.execute("INSERT OR REPLACE INTO account VALUES (1, ?)", (password_hash,))
                db.execute("DELETE FROM sessions")
                db.execute("DELETE FROM attempts")
            try:
                self.code_path(purpose).unlink(missing_ok=True)
            except OSError:
                # The committed fingerprint still prevents reuse.
                pass
        return True

    def login(self, password, remembered, username_matches):
        with self.hash_slot():
            self.reserve_attempt("login")
            with closing(self.connect()) as db:
                password_hash = self.account(db)
            if not password_hash or not self.verifies(password_hash, password) or not username_matches:
                return None
            replacement = (
                PASSWORD_HASHER.hash(password) if PASSWORD_HASHER.check_needs_rehash(password_hash) else password_hash
            )
            token = secrets.token_hex(32)
            now = int(time.time())
            with self.transaction() as db:
                if self.account(db) != password_hash:
                    return None
                db.execute("UPDATE account SET password_hash=? WHERE id=1", (replacement,))
                self.prune_sessions(db, now)
                db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (digest(token), now, now, remembered))
                db.execute("DELETE FROM attempts WHERE scope='login'")
            return token

    @staticmethod
    def verifies(password_hash, password):
        try:
            return PASSWORD_HASHER.verify(password_hash, password)
        except VerifyMismatchError:
            return False

    @staticmethod
    def prune_sessions(db, now):
        for remembered, (idle, absolute) in SESSION_LIMITS.items():
            db.execute("DELETE FROM sessions WHERE remembered=? AND (created<=? OR active<=?)",
                       (remembered, now - absolute, now - idle))

    def session(self, token, touch=False):
        if not HEX_TOKEN.fullmatch(token):
            return None
        key = digest(token)
        now = int(time.time())
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT created, active, remembered FROM sessions WHERE id=?", (key,)).fetchone()
            if row is None:
                return None
            created, active, remembered = row
            idle, absolute = SESSION_LIMITS[bool(remembered)]
            if created + absolute <= now or active + idle <= now:
                return None
            if touch and now > active:
                updated = db.execute("""
                    UPDATE sessions SET active=? WHERE id=? AND active>? AND active<?
                """, (now, key, now - idle, now))
                if not updated.rowcount and not db.execute("SELECT 1 FROM sessions WHERE id=?", (key,)).fetchone():
                    return None
        return key

    def revoke(self, key):
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (key,))

    def revoke_all(self):
        with self.hash_slot(), self.transaction() as db:
            db.execute("DELETE FROM sessions")

    def change_password(self, key, current, new):
        with self.hash_slot():
            self.reserve_attempt("security")
            with closing(self.connect()) as db:
                password_hash = self.account(db)
            if not self.verifies(password_hash, current):
                return False
            replacement = PASSWORD_HASHER.hash(new)
            with self.transaction() as db:
                self.prune_sessions(db, int(time.time()))
                if (self.account(db) != password_hash
                        or not db.execute("SELECT 1 FROM sessions WHERE id=?", (key,)).fetchone()):
                    return False
                db.execute("UPDATE account SET password_hash=? WHERE id=1", (replacement,))
                db.execute("DELETE FROM sessions")
                db.execute("DELETE FROM attempts")
        return True


def configure_auth(app, store, username, mode):
    if mode not in ("https", "loopback"):
        raise ValueError("REPOGLINT_AUTH_MODE debe ser https o loopback.")
    secure = mode == "https"
    prefix = "__Host-" if secure else "local-"
    cookie = prefix + "repoglint-session"
    challenge_cookie = prefix + "repoglint-challenge"
    cookie_options = dict(secure=secure, httponly=True, samesite="Lax", path="/")
    signer = URLSafeTimedSerializer(store.csrf_key, salt="repoglint-auth-challenge")

    def csrf_token(token):
        return hmac.digest(bytes.fromhex(store.csrf_key), token.encode(), "sha256").hex()

    def same_origin():
        origin = request.headers.get("Origin")
        if origin is None:
            return request.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site")
        scheme = "https" if secure else "http"
        port = 443 if secure else 80
        try:
            target = urlsplit(f"{scheme}://{request.host}")
            source = urlsplit(origin)
            return (source.scheme == scheme and source.hostname == target.hostname
                    and (source.port or port) == (target.port or port)
                    and source.username is None and not (source.path or source.query or source.fragment))
        except ValueError:
            return False

    def csrf_matches(supplied, expected):
        return bool(HEX_TOKEN.fullmatch(supplied)) and hmac.compare_digest(supplied, expected)

    @app.before_request
    def authenticate():
        try:
            host = urlsplit("//" + request.host).hostname
        except ValueError:
            abort(400)
        if not secure and host not in ("localhost", "127.0.0.1", "::1"):
            abort(400)
        endpoint = request.endpoint
        if endpoint in ("login", "setup", "recover") or (
            endpoint == "static" and request.view_args["filename"] in
            {"style.css", "logo.svg", "i18n.js", "auth.js"}
        ):
            return None
        unsafe = request.method not in ("GET", "HEAD", "OPTIONS")
        token = request.cookies.get(cookie, "")
        key = store.session(token)
        if key is None:
            access = store.access_mode()
            if access == "shared":
                public_read = endpoint in {"index", "repositories", "dashboard", "status", "ranking",
                                           "history", "tree", "avatar"} and request.method in ("GET", "HEAD")
                asset = endpoint == "static" and request.view_args["filename"] in {
                    "dashboard.js", "repositories.js", "authorship.js", "repo_details.js"}
                query = (endpoint == "file_ranking" and request.method == "POST" and same_origin()
                         and request.is_json and request.headers.get("X-RepoGlint-Action") == "query")
                if public_read or asset or query:
                    g.shared_view = True
                    return None
            if access == "open" and endpoint not in ("access_settings", "security", "logout", "revoke_sessions"):
                # Bind anonymous writes to a per-browser cookie and the usual origin/action checks.
                guest_cookie = prefix + "repoglint-visitor"
                visitor = request.cookies.get(guest_cookie, "")
                if not HEX_TOKEN.fullmatch(visitor):
                    visitor = secrets.token_hex(32)
                    g.new_visitor = visitor
                g.csrf = csrf_token("visitor:" + visitor)
            elif request.path.startswith("/api/"):
                return jsonify(error="La sesión ha caducado. Vuelve a iniciar sesión."), 401
            else:
                return redirect(url_for("login", **({"next": "access"} if endpoint == "access_settings" else {})))
        else:
            g.session_key, g.csrf = key, csrf_token(token)
        if unsafe:
            if request.path.startswith("/api/"):
                supplied = request.headers.get("X-RepoGlint-CSRF")
            else:
                request.max_content_length = 32768
                supplied = request.form.get("csrf")
            if not same_origin() or not csrf_matches(supplied or "", g.csrf):
                return jsonify(error="Solicitud no válida."), 403
            if request.path.startswith("/api/") and endpoint != "session_activity":
                expected = {"refresh": "sync", "refresh_all": "sync", "file_ranking": "query"}.get(endpoint, "manage")
                if request.headers.get("X-RepoGlint-Action") != expected:
                    return jsonify(error="Solicitud no válida."), 403
        if key is not None and (endpoint in ("index", "security", "session_activity") or unsafe):
            if store.session(token, touch=True) is None:
                return jsonify(error="La sesión ha caducado. Vuelve a iniciar sesión."), 401
        return None

    @app.after_request
    def visitor_cookie(response):
        if getattr(g, "new_visitor", None):
            response.set_cookie(prefix + "repoglint-visitor", g.new_visitor, **cookie_options)
        return response

    def form_page(page, error="", status=200, retry=None):
        g.auth_form = True
        challenge = signer.dumps(secrets.token_hex(32))
        token = g.csrf if page == "security" else digest(challenge)
        response = app.make_response((render_template(
            "auth.html", page=page, username=username, csrf=token, error=error,
            legacy_present=page == "security" and store.legacy_file and store.legacy_file.is_file(),
        ), status))
        if page != "security":
            response.set_cookie(challenge_cookie, challenge, max_age=15 * MINUTE, **cookie_options)
        if retry:
            response.headers["Retry-After"] = str(retry)
        return response

    def check_challenge():
        saved = request.cookies.get(challenge_cookie, "")
        try:
            signer.loads(saved, max_age=15 * MINUTE)
        except BadData:
            return False
        return same_origin() and csrf_matches(request.form.get("csrf", ""), digest(saved))

    def retry_page(page, error):
        return form_page(page, "Demasiados intentos. Espera un momento y vuelve a intentarlo.", 429, error.retry_after)

    def signed_out():
        response = redirect(url_for("login"), 303)
        response.delete_cookie(cookie, **cookie_options)
        return response

    def submitted_password():
        value = request.form.get("new_password", "")
        return value if 12 <= len(value) and len(value.encode()) <= 4096 and value == request.form.get("confirm") else None

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if not store.configured():
            return redirect(url_for("setup"), 303)
        if request.method == "GET":
            if store.session(request.cookies.get(cookie, "")):
                return redirect(url_for("index"))
            return form_page("login")
        request.max_content_length = 32768
        if not check_challenge():
            return form_page("login", "Solicitud no válida.", 403)
        password = request.form.get("password", "")
        remembered = request.form.get("remember") == "1"
        try:
            token = store.login(password, remembered, request.form.get("username") == username)
        except AuthBusy as error:
            return retry_page("login", error)
        if token is None:
            return form_page("login", "Usuario o contraseña incorrectos.", 401)
        response = redirect(url_for("access_settings" if request.args.get("next") == "access" else "index"), 303)
        response.set_cookie(cookie, token, max_age=30 * DAY if remembered else None, **cookie_options)
        response.delete_cookie(challenge_cookie, **cookie_options)
        return response

    @app.route("/setup", methods=("GET", "POST"))
    @app.route("/recover", methods=("GET", "POST"), endpoint="recover")
    def setup():
        page = request.endpoint
        if store.configured() == (page == "setup"):
            return redirect(url_for("login"), 303)
        if request.method == "GET":
            return form_page(page)
        request.max_content_length = 32768
        if not check_challenge():
            return form_page(page, "Solicitud no válida.", 403)
        password = submitted_password()
        if password is None:
            return form_page(page, "Usa al menos 12 caracteres y confirma la nueva contraseña.", 400)
        try:
            if store.redeem(page, request.form.get("code", "").strip(), password):
                response = signed_out()
                response.delete_cookie(challenge_cookie, **cookie_options)
                return response
        except AuthBusy as error:
            return retry_page(page, error)
        return form_page(page, "El código no es válido, ha caducado o ya se ha utilizado.", 400)

    @app.route("/security", methods=("GET", "POST"))
    def security():
        if request.method == "GET":
            return form_page("security")
        password = submitted_password()
        if password is None:
            return form_page("security", "Usa al menos 12 caracteres y confirma la nueva contraseña.", 400)
        try:
            if store.change_password(g.session_key, request.form.get("password", ""), password):
                return signed_out()
        except AuthBusy as error:
            return retry_page("security", error)
        return form_page("security", "La contraseña actual es incorrecta.", 400)

    @app.post("/logout")
    def logout():
        store.revoke(g.session_key)
        return signed_out()

    @app.post("/security/revoke")
    def revoke_sessions():
        try:
            store.revoke_all()
        except AuthBusy as error:
            return retry_page("security", error)
        return signed_out()

    @app.get("/api/session")
    def session_info():
        return jsonify(csrf=g.csrf, authenticated=hasattr(g, "session_key"))

    @app.post("/api/session/activity")
    def session_activity():
        return "", 204
