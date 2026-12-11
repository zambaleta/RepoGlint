"""Authentication integration tests with isolated installation state."""
from contextlib import contextmanager, closing
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from app import create_app
from auth import AuthStore, DAY, MINUTE, digest
from repositories import RepositoryRegistry


OLD = "fixtured prior password"
NEW = "long enough lower case"
CSRF = re.compile(rb'name="csrf" value="([a-f0-9]{64})"')
LOCAL_COOKIE = "local-repoglint-session"


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.data = Path(work.name) / "data"
        self.data.mkdir()
        self.legacy = Path(work.name) / "private" / "dashboard-password"
        self.legacy.parent.mkdir()
        self.key_path = Path(work.name) / "secrets" / "github-token.key"
        self.key_path.parent.mkdir(mode=0o700)
        self.origin = "http://localhost"

    def app(self, mode="loopback"):
        with patch.dict(os.environ, {"REPOGLINT_AUTH_MODE": mode, "REPOGLINT_TRUSTED_HOSTS": "localhost"}):
            app = create_app({"legacy_password_file": self.legacy, "token_key_file": self.key_path}, self.data)
        app.testing = True
        return app

    def legacy_app(self):
        self.legacy.write_text("  " + OLD + "\n")
        return self.app()

    def form(self, client, path, **fields):
        response = client.get(path, base_url=self.origin)
        csrf = CSRF.search(response.data)[1].decode()
        return client.post(path, base_url=self.origin, headers={"Origin": self.origin}, data={"csrf": csrf, **fields})

    def sign_in(self, client, password=OLD, remember=False):
        return self.form(client, "/login", username="repoglint", password=password, remember="1" if remember else "")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.data / "auth.sqlite3")) as db, db:
            yield db

    def session_status(self, client):
        return client.get("/api/session", base_url=self.origin).status_code

    def test_interrupted_migration_preserves_data_and_can_retry(self):
        self.legacy.write_text(OLD + "\n")
        registry = RepositoryRegistry(self.data, key_path=self.key_path)
        token = registry.save_token("Fixture", "synthetic_fixture_token")
        repo = registry.assign("example/project", token)
        existing = registry.path.read_bytes()
        original_transaction = AuthStore.transaction

        @contextmanager
        def interrupted(store):
            with original_transaction(store) as db:
                yield db
                raise RuntimeError("interrupted before commit")

        with patch.object(AuthStore, "transaction", interrupted), self.assertRaises(RuntimeError):
            self.app()
        with self.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM account").fetchone()[0], 0)
        self.assertEqual(registry.path.read_bytes(), existing)
        self.assertEqual(self.legacy.read_text(), OLD + "\n")

        client = self.app().test_client()
        self.assertEqual(self.sign_in(client).status_code, 303)
        with self.db() as db:
            self.assertTrue(db.execute("SELECT password_hash FROM account").fetchone()[0].startswith("$argon2id$"))
        self.assertEqual(registry.repository(repo)["token_id"], token)
        self.assertEqual(registry.token_for(repo), "synthetic_fixture_token")
        self.assertEqual(self.legacy.read_text(), OLD + "\n")
        self.legacy.write_text("a different legacy value")
        self.assertEqual(self.sign_in(self.app().test_client()).status_code, 303)
        self.legacy.unlink()
        self.assertEqual(self.sign_in(self.app().test_client()).status_code, 303)

    def test_fresh_setup_code_is_private_expires_and_is_single_use(self):
        client = self.app().test_client()
        path = self.data / "auth-codes" / "setup-code"
        code = path.read_text().strip()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertRegex(code, r"^[0-9a-f]{64}$")
        self.assertFalse(code.encode() in client.get("/setup").data, "Setup code appeared in a page")
        with self.db() as db:
            db.execute("UPDATE auth_codes SET expires=0 WHERE purpose='setup'")
        self.assertEqual(self.form(client, "/setup", code=code, new_password=NEW, confirm=NEW).status_code, 400)
        client = self.app().test_client()
        renewed = path.read_text().strip()
        self.assertNotEqual(renewed, code)
        self.assertEqual(self.form(client, "/setup", code=renewed, new_password=NEW, confirm=NEW).status_code, 303)
        self.assertFalse(path.exists())
        self.assertEqual(client.get("/setup").location, "/login")
        self.assertEqual(self.sign_in(client, NEW).status_code, 303)

    def test_session_persistence_fixation_logout_and_revoke_all(self):
        app = self.legacy_app()
        first, second = app.test_client(), app.test_client()
        first.set_cookie(LOCAL_COOKIE, "1" * 64)
        self.assertEqual(self.sign_in(first, remember=True).status_code, 303)
        saved = first.get_cookie(LOCAL_COOKIE)
        self.assertNotEqual(saved.value, "1" * 64)
        self.assertEqual(saved.max_age, 30 * DAY)
        self.assertEqual(self.sign_in(second).status_code, 303)
        self.assertIsNone(second.get_cookie(LOCAL_COOKIE).max_age)
        restarted = self.app().test_client()
        restarted.set_cookie(LOCAL_COOKIE, saved.value)
        self.assertEqual(self.session_status(restarted), 200)
        with self.db() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM sessions")]
        self.assertIn(digest(saved.value), ids)
        self.assertNotIn(saved.value, ids)
        csrf = CSRF.search(restarted.get("/security").data)[1].decode()
        self.assertEqual(restarted.post("/logout", data={"csrf": csrf}).status_code, 303)
        self.assertEqual(self.session_status(first), 401)
        self.assertEqual(self.session_status(second), 200)
        self.sign_in(first)
        csrf = CSRF.search(first.get("/security").data)[1].decode()
        self.assertEqual(first.post("/security/revoke", data={"csrf": csrf}).status_code, 303)
        self.assertEqual(self.session_status(first), 401)
        self.assertEqual(self.session_status(second), 401)

    def test_idle_and_absolute_deadlines_in_both_modes(self):
        app = self.legacy_app()
        now = int(time.time())
        clock = patch("auth.time.time", return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        for remember, idle, absolute in ((False, 30 * MINUTE, 8 * 60 * MINUTE), (True, 7 * DAY, 30 * DAY)):
            with self.subTest(remember=remember):
                client = app.test_client()
                self.sign_in(client, remember=remember)
                key = digest(client.get_cookie(LOCAL_COOKIE).value)
                with self.db() as db:
                    db.execute("UPDATE sessions SET created=?, active=? WHERE id=?", (now - idle + 2, now - idle + 2, key))
                self.assertEqual(self.session_status(client), 200)
                with self.db() as db:
                    self.assertEqual(db.execute("SELECT active FROM sessions WHERE id=?", (key,)).fetchone()[0], now - idle + 2)
                    db.execute("UPDATE sessions SET active=? WHERE id=?", (now - idle, key))
                self.assertEqual(self.session_status(client), 401)
                with self.db() as db:
                    db.execute("UPDATE sessions SET created=?, active=? WHERE id=?", (now - absolute, now, key))
                self.assertEqual(self.session_status(client), 401)

    def test_https_cookie_csrf_and_no_basic(self):
        self.legacy.write_text(OLD)
        self.origin = "https://localhost"
        client = self.app("https").test_client()
        response = client.get("/api/export", base_url=self.origin, headers={"Authorization": "Basic ZmljdGlvbmFs"})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("WWW-Authenticate", response.headers)
        self.assertEqual(client.post("/login", base_url=self.origin, data={"password": OLD}).status_code, 403)
        csrf = CSRF.search(client.get("/login", base_url=self.origin).data)[1].decode()
        self.assertEqual(client.post("/login", base_url=self.origin, headers={"Origin": "https://bad.invalid"},
                                     data={"csrf": csrf, "username": "repoglint", "password": OLD}).status_code, 403)
        response = self.sign_in(client, remember=True)
        cookie = client.get_cookie("__Host-repoglint-session")
        self.assertEqual(response.status_code, 303)
        self.assertTrue(cookie.secure and cookie.http_only and cookie.origin_only)
        self.assertEqual((cookie.path, cookie.same_site, cookie.max_age), ("/", "Lax", 30 * DAY))
        headers = {"X-RepoGlint-Action": "manage", "Origin": self.origin}
        self.assertEqual(client.post("/api/folders", base_url=self.origin, headers=headers,
                                     json={"name": "Fixture"}).status_code, 403)
        headers["X-RepoGlint-CSRF"] = client.get("/api/session", base_url=self.origin).json["csrf"]
        self.assertEqual(client.post("/api/folders", base_url=self.origin,
                                     headers={**headers, "Origin": "https://bad.invalid"},
                                     json={"name": "Fixture"}).status_code, 403)
        self.assertEqual(client.post("/api/folders", base_url=self.origin, headers=headers,
                                     json={"name": "Fixture"}).status_code, 201)

    def test_password_change_and_local_recovery_revokes_other_clients(self):
        app = self.legacy_app()
        registry = app.extensions["repoglint_manager"].registry
        token = registry.save_token("Private repository", "synthetic_phase_three_token")
        repo = registry.assign("example/project", token)
        key_before = digest(self.key_path.read_text())
        first, second = app.test_client(), app.test_client()
        self.sign_in(first)
        self.sign_in(second)
        self.assertEqual(self.form(first, "/security", password="wrong", new_password=NEW, confirm=NEW).status_code, 400)
        self.assertEqual(self.form(first, "/security", password=OLD, new_password=NEW, confirm=NEW).status_code, 303)
        self.assertEqual(self.session_status(second), 401)
        self.assertEqual(self.sign_in(first).status_code, 401)
        self.assertEqual(self.sign_in(first, NEW).status_code, 303)
        self.assertTrue(registry.token_for(repo) == "synthetic_phase_three_token")
        request_file = self.data / "auth-recovery-request"
        request_file.touch()
        recovered = self.app().test_client()
        path = self.data / "auth-codes" / "recovery-code"
        code = path.read_text().strip()
        self.assertRegex(code, r"^[0-9a-f]{64}$")
        self.assertFalse(request_file.exists())
        self.assertFalse(code.encode() in recovered.get("/recover").data, "Recovery code appeared in a page")
        path.write_text("0" * 64)
        self.assertEqual(self.form(recovered, "/recover", code="0" * 64, new_password=OLD, confirm=OLD).status_code, 400)
        self.assertEqual(self.form(recovered, "/recover", code=code, new_password=OLD, confirm=OLD).status_code, 303)
        self.assertFalse(path.exists())
        self.assertEqual(self.session_status(first), 401)
        path.write_text(code)
        self.assertEqual(self.form(recovered, "/recover", code=code, new_password=NEW, confirm=NEW).status_code, 400)
        self.assertEqual(self.sign_in(recovered).status_code, 303)
        self.assertTrue(registry.token_for(repo) == "synthetic_phase_three_token")
        self.assertTrue(digest(self.key_path.read_text()) == key_before)

    def test_attempt_limit_expires_across_restart_and_does_not_extend(self):
        client = self.legacy_app().test_client()
        with patch("auth.ATTEMPT_LIMIT", 2):
            for _ in range(2):
                self.assertEqual(self.sign_in(client, "wrong").status_code, 401)
            client = self.app().test_client()
            response = self.sign_in(client)
            self.assertEqual(response.status_code, 429)
            self.assertGreater(int(response.headers["Retry-After"]), 0)
            with self.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 2)
                db.execute("UPDATE attempts SET at=?", (int(time.time()) - MINUTE,))
            self.assertEqual(self.sign_in(client).status_code, 303)

    def test_interrupted_recovery_issuance_can_be_retried_without_login_quota(self):
        client = self.legacy_app().test_client()
        with patch("auth.ATTEMPT_LIMIT", 1):
            self.assertEqual(self.sign_in(client, "wrong").status_code, 401)
            self.assertEqual(self.sign_in(client).status_code, 429)
            marker = self.data / "auth-recovery-request"
            marker.touch()
            issue = AuthStore.issue_code

            def interrupted(store, db, purpose):
                issue(store, db, purpose)
                raise RuntimeError("interrupted during recovery issuance")

            with patch.object(AuthStore, "issue_code", interrupted), self.assertRaises(RuntimeError):
                self.app()
            self.assertTrue(marker.exists())
            output = self.data / "auth-codes" / "recovery-code"
            stale = output.read_text().strip()
            client = self.app().test_client()
            self.assertFalse(marker.exists())
            self.assertEqual(self.form(client, "/recover", code=stale, new_password=NEW, confirm=NEW).status_code, 400)
            code = output.read_text().strip()
            self.assertEqual(self.form(client, "/recover", code=code, new_password=NEW, confirm=NEW).status_code, 303)
            self.assertEqual(self.sign_in(client, NEW).status_code, 303)

    def test_hash_limit_is_shared_across_processes(self):
        client = self.legacy_app().test_client()
        hold_lock = """
import sys
from pathlib import Path
from auth import AuthStore
with AuthStore(Path(sys.argv[1])).hash_slot():
    print('ready', flush=True)
    sys.stdin.readline()
"""
        with subprocess.Popen([sys.executable, "-B", "-c", hold_lock, str(self.data)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as worker:
            try:
                self.assertEqual(worker.stdout.readline().strip(), "ready")
                self.assertEqual(self.sign_in(client).status_code, 429)
            finally:
                worker.stdin.close()
        self.assertEqual(self.sign_in(client).status_code, 303)


if __name__ == "__main__":
    unittest.main()
