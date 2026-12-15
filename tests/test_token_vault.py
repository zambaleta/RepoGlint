"""Use fictional credentials and a local Git HTTP server for vault regression tests."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from repositories import RepositoryManager, RepositoryRegistry, SCHEMA
from token_vault import PREFIX, FileKeyStore, TokenUnavailable, encrypt_token


PAT = "synthetic_vault_pat_one"
SECOND_PAT = "synthetic_vault_pat_two"
MARKER = "replace-lost-key:test-request-1"


class FixtureGitHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        authorization = "Basic " + base64.b64encode(("x-access-token:" + PAT).encode()).decode()
        if self.path.startswith("/private.git/") and self.headers.get("Authorization") != authorization:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="fixture"')
            self.end_headers()
            return
        return super().do_GET()

    def log_message(self, *_):
        pass


class TokenVaultTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.key = self.root / "secrets" / "github-token.key"
        self.key.parent.mkdir(mode=0o700)
        self.database = self.data / "repositories.sqlite3"

    def registry(self):
        return RepositoryRegistry(self.data, key_path=self.key)

    def rows(self):
        with closing(sqlite3.connect(self.database)) as db:
            return db.execute("SELECT id, label, secret FROM tokens ORDER BY id").fetchall()

    def seed_plaintext(self, wal=False):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript(SCHEMA)
            if wal:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO setup VALUES ('initialized')")
            db.execute("INSERT INTO repository_folders VALUES ('Fixture folder')")
            db.executemany("INSERT INTO tokens VALUES (?, ?, ?)",
                           [("keep-id", "Existing", PAT), ("keep-other-id", "Other", SECOND_PAT)])
            db.execute("INSERT INTO repositories VALUES ('keep-repo', 'example/private', 'keep-id', 'Fixture folder')")

    def assert_no_plaintext(self):
        for path in self.data.glob("repositories.sqlite3*"):
            self.assertFalse(any(value.encode() in path.read_bytes() for value in (PAT, SECOND_PAT)),
                             f"Legacy plaintext still present in {path.suffix}")

    def test_failed_key_publication_preserves_legacy_registry(self):
        self.seed_plaintext()
        original = self.rows()

        def reject_link(temporary, destination):
            self.assertGreater(Path(temporary).stat().st_size, 0)
            self.assertEqual(destination, self.key)
            raise PermissionError(13, PAT, str(destination))

        with patch("token_vault.os.link", side_effect=reject_link), self.assertLogs("gunicorn.error") as log:
            self.registry()
        self.assertEqual(log.records[0].getMessage(),
                         "Almacén de tokens al arrancar: publicar la clave mediante enlace (EACCES).")
        self.assertEqual(len(log.records), 1)
        self.assertEqual(list(self.key.parent.iterdir()), [])
        self.assertEqual(self.rows(), original)

    def test_startup_diagnostics_are_specific_and_redacted(self):
        self.seed_plaintext()
        with patch("tempfile.NamedTemporaryFile", side_effect=PermissionError(13, PAT, str(self.key))):
            with self.assertLogs("gunicorn.error", "WARNING") as blocked:
                self.registry()
        self.assertIn("crear o escribir la clave temporal (EACCES)", blocked.output[0])
        with self.assertNoLogs("gunicorn.error", "WARNING"):
            self.registry()
        original = self.key.read_bytes()
        self.key.unlink()
        with self.assertLogs("gunicorn.error", "WARNING") as missing:
            self.registry()
        self.assertIn("registro cifrado sin clave", missing.output[0])
        self.key.write_bytes(original.replace(b'"installation": "', b'"installation": "x'))
        self.key.chmod(0o600)
        with self.assertLogs("gunicorn.error", "WARNING") as invalid:
            self.registry()
        self.assertIn("clave inválida", invalid.output[0])
        self.key.unlink()
        FileKeyStore(self.key).create("0" * 32)
        with self.assertLogs("gunicorn.error", "WARNING") as incompatible:
            self.registry()
        self.assertIn("otra instalación", incompatible.output[0])
        self.key.unlink()
        marker = self.key.parent / "reset-token-key"
        marker.write_text(PAT)
        with self.assertLogs("gunicorn.error", "WARNING") as reset:
            self.registry()
        self.assertIn("reset inválido", reset.output[0])
        marker.write_text(MARKER)
        with self.assertNoLogs("gunicorn.error", "WARNING"):
            self.registry()
        self.assertTrue(all(not secret for _, _, secret in self.rows()))
        for capture in (blocked, missing, invalid, incompatible, reset):
            self.assertEqual(len(capture.output), 1)
            for sensitive in (PAT, SECOND_PAT, MARKER, str(self.key), "Existing", "keep-id"):
                self.assertNotIn(sensitive, capture.output[0])

    def test_independent_installations_and_authenticated_record_binding(self):
        first = self.registry()
        first_id = first.save_token("One", PAT)
        other_id = first.save_token("Two", PAT)
        repo = first.assign("example/project", first_id)
        self.assertTrue(first.token_for(repo) == PAT)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        other = self.root / "other"
        other.mkdir()
        other_key = self.root / "other-secrets" / self.key.name
        other_key.parent.mkdir(mode=0o700)
        RepositoryRegistry(other, key_path=other_key).save_token("One", PAT)
        self.assertTrue(FileKeyStore(self.key).load().fingerprint != FileKeyStore(other_key).load().fingerprint)
        with self.assertRaises(TokenUnavailable):
            RepositoryRegistry(other, key_path=self.key).save_token("No sharing", PAT)
        with closing(first.connect()) as db, db:
            db.execute("UPDATE tokens SET secret=(SELECT secret FROM tokens WHERE id=?) WHERE id=?",
                       (other_id, first_id))
        with self.assertRaises(TokenUnavailable):
            first.token_for(repo)
        self.assert_no_plaintext()

    def test_all_processes_share_the_first_key(self):
        self.registry()
        command = (
            "from pathlib import Path; import sys; from repositories import RepositoryRegistry; "
            "r=RepositoryRegistry(Path(sys.argv[1]), key_path=Path(sys.argv[2])); "
            "r.save_token('Process fixture', 'synthetic_process_token')"
        )
        def save(_):
            return subprocess.run([sys.executable, "-B", "-c", command, str(self.data), str(self.key)],
                                  capture_output=True, timeout=30).returncode

        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(list(executor.map(save, range(4))), [0] * 4)
        self.assertEqual(len(self.rows()), 4)
        registry = self.registry()
        with closing(registry.connect()) as db:
            self.assertTrue(all(
                registry.vault.decrypt(db, identity, encrypted) == "synthetic_process_token"
                for identity, _, encrypted in self.rows()
            ))

    def test_migration_rolls_back_after_writing_a_row_and_reuses_key(self):
        self.seed_plaintext()
        before = self.rows()

        def interrupted(cipher, token_id, secret):
            if token_id == "keep-other-id":
                raise RuntimeError("interrupted during migration")
            return encrypt_token(cipher, token_id, secret)

        with patch("token_vault.encrypt_token", interrupted), self.assertRaises(RuntimeError):
            self.registry()
        self.assertTrue(self.rows() == before)
        fingerprint = FileKeyStore(self.key).load().fingerprint
        registry = self.registry()
        self.assertTrue(fingerprint == FileKeyStore(self.key).load().fingerprint)
        self.assertEqual(registry.repository("keep-repo")["token_id"], "keep-id")
        self.assertTrue(registry.token_for("keep-repo") == PAT)
        self.assertTrue(all(row[2].startswith(PREFIX) for row in self.rows()))
        self.assert_no_plaintext()

    def test_wal_migration_preserves_data_and_cleans_when_reader_releases(self):
        self.seed_plaintext(wal=True)
        with closing(sqlite3.connect(self.database)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM tokens").fetchone()
            connect = RepositoryRegistry.connect

            def short_wait(registry):
                db = connect(registry)
                db.execute("PRAGMA busy_timeout=1")
                return db

            with patch.object(RepositoryRegistry, "connect", short_wait):
                registry = self.registry()
            self.assertTrue(registry.listing()["token_cleanup_pending"])
            self.assertTrue(registry.token_for("keep-repo") == PAT)
        registry = self.registry()
        self.assertNotIn("token_cleanup_pending", registry.listing())
        self.assert_no_plaintext()
        with closing(registry.connect()) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_legacy_import_encrypts_before_first_database_write(self):
        registry = RepositoryRegistry(self.data, "example/legacy", lambda: PAT, self.key)
        repo = registry.repository("legacy")
        self.assertTrue(registry.token_for(repo["id"]) == PAT)
        self.assert_no_plaintext()
        again = RepositoryRegistry(self.data, "example/legacy", lambda: SECOND_PAT, self.key)
        self.assertTrue(again.token_for("legacy") == PAT)

    def test_missing_corrupt_wrong_and_restored_key_preserve_tokens(self):
        self.seed_plaintext()
        registry = self.registry()
        original = self.key.read_bytes()
        installation = FileKeyStore(self.key).load().installation
        encrypted = self.rows()
        self.key.unlink()
        self.assertIn("token_warning", self.registry().listing())
        self.assertFalse(self.key.exists())
        other_file = self.key.with_name("wrong.key")
        FileKeyStore(other_file).create("0" * 32)
        same_installation_wrong_key = self.key.with_name("mismatch.key")
        FileKeyStore(same_installation_wrong_key).create(installation)
        marker = self.key.with_name("reset-token-key")
        marker.write_text(MARKER)
        for value in (b"corrupt", other_file.read_bytes(), same_installation_wrong_key.read_bytes()):
            self.key.write_bytes(value)
            self.key.chmod(0o600)
            locked = self.registry()
            self.assertIn("token_warning", locked.listing())
            with self.assertRaises(TokenUnavailable):
                locked.token_for("keep-repo")
            with self.assertRaises(TokenUnavailable):
                locked.save_token("Existing", SECOND_PAT, "keep-id")
            self.assertTrue(self.rows() == encrypted and self.key.read_bytes() == value)
        self.key.write_bytes(original)
        self.assertTrue(self.registry().token_for("keep-repo") == PAT)
        self.assertTrue(self.rows() == encrypted)
        self.key.unlink()
        self.assertIn("token_warning", self.registry().listing())
        self.assertFalse(self.key.exists())

    def test_explicit_reset_resumes_after_key_write_and_marker_cannot_replay(self):
        self.seed_plaintext()
        registry = self.registry()
        encrypted = self.rows()
        self.key.unlink()
        marker = self.key.with_name("reset-token-key")
        marker.write_text(MARKER)
        create = FileKeyStore.create

        def interrupted(store, installation, reset=""):
            create(store, installation, reset)
            raise RuntimeError("interrupted after publishing replacement key")

        with patch.object(FileKeyStore, "create", interrupted), self.assertRaises(RuntimeError):
            self.registry()
        self.assertTrue(self.rows() == encrypted)
        new_fingerprint = FileKeyStore(self.key).load().fingerprint
        registry = self.registry()
        self.assertTrue(FileKeyStore(self.key).load().fingerprint == new_fingerprint)
        self.assertEqual(registry.repository("keep-repo")["token_id"], "keep-id")
        self.assertTrue(all(token["needs_replacement"] for token in registry.listing()["tokens"]))
        registry.save_token("Existing", SECOND_PAT, "keep-id")
        self.assertTrue(self.registry().token_for("keep-repo") == SECOND_PAT)
        after = self.rows()
        self.key.unlink()
        self.assertTrue(marker.exists())
        self.assertIn("token_warning", self.registry().listing())
        self.assertFalse(self.key.exists())
        self.assertTrue(self.rows() == after)

    def test_real_git_sync_uses_migrated_pat_and_public_sync_survives_key_loss(self):
        self.seed_plaintext()
        upstream = self.root / "upstream"
        upstream.mkdir()
        private = upstream / "private.git"
        subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(private)],
                       check=True, capture_output=True)
        fixture = (
            b"blob\nmark :1\ndata 14\nfictional data\n"
            b"commit refs/heads/main\ncommitter Fixture <fixture@example.invalid> 1700000000 +0000\n"
            b"data 7\nFixture\nM 100644 :1 fixture.txt\n\ndone\n"
        )
        subprocess.run(["git", "fast-import", "--quiet"], cwd=private, input=fixture, check=True, capture_output=True)
        subprocess.run(["git", "update-server-info"], cwd=private, check=True, capture_output=True)
        shutil.copytree(private, upstream / "public.git")
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(FixtureGitHandler, directory=upstream))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        config = {"token_key_file": self.key}
        manager = RepositoryManager(self.data, config, 300, remote_url=base + "/private.git")
        job = manager.job(manager.registry.repository("keep-repo"))
        with self.assertLogs("gunicorn.error", level="WARNING") as logs:
            job.run_once()
            self.assertIsNone(job.error)
            before = job.stats.database.read_bytes()
            self.assertIsNotNone(job.updated)
            self.key.unlink()
            job.run_once()
        self.assertTrue(job.stats.database.read_bytes() == before)
        self.assertFalse(any(PAT in entry for entry in logs.output), "PAT appeared in sync logs")
        self.assertIn("clave", job.error)
        public = RepositoryManager(self.data, config, 300, remote_url=base + "/public.git")
        repo = public.registry.assign("example/public", None)
        job = public.job(public.registry.repository(repo))
        job.run_once()
        self.assertIsNone(job.error)
        self.assertIsNotNone(job.updated)
