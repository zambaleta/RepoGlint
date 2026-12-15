"""Encryption and local key storage for the GitHub token registry."""
from dataclasses import dataclass, field
from hashlib import sha256
import errno
import hmac
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from cryptography.fernet import Fernet, InvalidToken


DEFAULT_KEY_PATH = Path("/run/repoglint-secrets/github-token.key")
PREFIX = "fernet-v1:"
RESET_FILE = "reset-token-key"
UNAVAILABLE = "No se puede utilizar la clave de los tokens. Comprueba el montaje o restaura la copia de la clave."
REPLACEMENT_NEEDED = "Este token necesita un PAT nuevo. Edítalo en la gestión de tokens."
SCHEMA = """
CREATE TABLE IF NOT EXISTS token_vault (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    installation TEXT NOT NULL, fingerprint TEXT NOT NULL DEFAULT '',
    cleanup INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS token_key_resets (request TEXT PRIMARY KEY);
"""


class TokenUnavailable(RuntimeError):
    def __init__(self, message=UNAVAILABLE, *, reason='estado incompatible'):
        self.reason = reason
        super().__init__(message)


def io_reason(stage, error):
    code = errno.errorcode.get(error.errno)
    allowed = {"EACCES", "EPERM", "EROFS", "ENOSPC", "ENOENT", "ENOTDIR", "ELOOP", "EIO", "EOPNOTSUPP"}
    return f"{stage} ({code if code in allowed else 'error de almacenamiento'})"


@dataclass(frozen=True)
class KeyRecord:
    installation: str
    key: str = field(repr=False)
    reset: str = ""

    @property
    def fingerprint(self):
        return sha256(self.key.encode("ascii")).hexdigest()


class FileKeyStore:
    """Keep persistence separate so a desktop key store can replace this provider."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(self.path, flags), "rb") as file:
                details = os.fstat(file.fileno())
                if not stat.S_ISREG(details.st_mode) or details.st_mode & 0o077:
                    raise TokenUnavailable(reason="tipo o permisos de clave no válidos")
                record = KeyRecord(**json.loads(file.read(1024)))
                if not re.fullmatch(r"[a-f0-9]{32}", record.installation):
                    raise TokenUnavailable(reason="clave inválida")
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}=", record.key):
                    raise TokenUnavailable(reason="clave inválida")
                if not re.fullmatch(r"(?:[a-f0-9]{64})?", record.reset):
                    raise TokenUnavailable(reason="clave inválida")
                Fernet(record.key.encode("ascii"))
                return record
        except FileNotFoundError:
            return None
        except OSError as error:
            raise TokenUnavailable(reason=io_reason("acceder o leer la clave", error)) from None
        except (ValueError, TypeError):
            raise TokenUnavailable(reason="clave inválida") from None

    def create(self, installation, reset=""):
        record = KeyRecord(installation, Fernet.generate_key().decode("ascii"), reset)
        try:
            # The directory must be mounted and provisioned by the administrator.
            stage = "acceder al directorio"
            if self.path.parent.stat().st_mode & 0o077:
                stage = "ajustar permisos del directorio"
                self.path.parent.chmod(0o700)
            stage = "crear o escribir la clave temporal"
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as file:
                try:
                    json.dump(vars(record), file)
                    file.flush()
                    os.fsync(file.fileno())
                    # Atomically publish without replacing a key created by another process.
                    stage = "publicar la clave mediante enlace"
                    os.link(file.name, self.path)
                    if os.name == "posix":
                        stage = "sincronizar el directorio"
                        directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(directory)
                        finally:
                            os.close(directory)
                finally:
                    Path(file.name).unlink(missing_ok=True)
            return record
        except FileExistsError:
            record = self.load()
            if record and (record.installation, record.reset) == (installation, reset):
                return record
        except OSError as error:
            raise TokenUnavailable(reason=io_reason(stage, error)) from None
        raise TokenUnavailable(reason="conflicto al publicar la clave")

    def reset_request(self, *, diagnose=False):
        try:
            path = self.path.parent / RESET_FILE
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as file:
                if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    if diagnose:
                        raise TokenUnavailable(reason="reset inválido: tipo de archivo")
                    return None
                content = file.read(128).strip()
        except FileNotFoundError:
            return None
        except OSError as error:
            if diagnose:
                raise TokenUnavailable(reason=io_reason("leer solicitud de reset", error)) from None
            return None
        if re.fullmatch(rb"replace-lost-key:[A-Za-z0-9._-]{8,80}", content):
            return sha256(content).hexdigest()
        if diagnose:
            raise TokenUnavailable(reason="reset inválido: revisar formato documentado")
        return None

    def provisioned(self):
        try:
            return self.path.parent.is_dir() and os.access(self.path.parent, os.W_OK)
        except OSError:
            return False


def encrypt_token(cipher, token_id, secret):
    bound = token_id.encode() + b"\0" + secret.encode()
    return PREFIX + cipher.encrypt(bound).decode("ascii")


class TokenVault:
    def __init__(self, key_store):
        self.keys = key_store

    @staticmethod
    def metadata(db):
        return db.execute("SELECT installation, fingerprint FROM token_vault WHERE id=1").fetchone()

    def prepare(self, db, create=False, allow_reset=False):
        """Run under a registry write transaction. Never expose a legacy PAT to a caller."""
        installation, fingerprint = self.metadata(db)
        record = self.keys.load()
        if record and record.installation != installation:
            raise TokenUnavailable(reason="clave de otra instalación")
        if fingerprint:
            if record and hmac.compare_digest(record.fingerprint, fingerprint):
                if allow_reset and (request := self.keys.reset_request()):
                    # A request seen while the key works must not authorize a later reset.
                    db.execute("INSERT OR IGNORE INTO token_key_resets VALUES (?)", (request,))
                return Fernet(record.key.encode("ascii"))
            if allow_reset:
                return self.replace_lost_key(db, installation, record)
            raise TokenUnavailable()

        rows = db.execute("SELECT id, secret FROM tokens").fetchall()
        if any(secret.startswith(PREFIX) for _, secret in rows):
            raise TokenUnavailable()
        if not rows and not create and not record:
            return None
        record = record or self.keys.create(installation)
        if record.reset:
            raise TokenUnavailable()
        cipher = Fernet(record.key.encode("ascii"))
        for token_id, secret in rows:
            db.execute("UPDATE tokens SET secret=? WHERE id=?", (encrypt_token(cipher, token_id, secret), token_id))
        db.execute("UPDATE token_vault SET fingerprint=?, cleanup=? WHERE id=1",
                   (record.fingerprint, bool(rows)))
        return cipher

    def replace_lost_key(self, db, installation, record):
        request = self.keys.reset_request(diagnose=True)
        if not request:
            reason = "clave incompatible" if record else "registro cifrado sin clave: comprobar montaje o restaurar copia"
            raise TokenUnavailable(reason=reason)
        if ((record and record.reset != request)
                or db.execute("SELECT 1 FROM token_key_resets WHERE request=?", (request,)).fetchone()):
            raise TokenUnavailable(reason="reset ya utilizado o incompatible con la clave presente")
        record = record or self.keys.create(installation, request)
        db.execute("INSERT INTO token_key_resets VALUES (?)", (request,))
        db.execute("UPDATE tokens SET secret=''")
        db.execute("UPDATE token_vault SET fingerprint=? WHERE id=1", (record.fingerprint,))
        return Fernet(record.key.encode("ascii"))

    def active_cipher(self, db):
        installation, fingerprint = self.metadata(db)
        record = self.keys.load()
        if not (record and record.installation == installation and hmac.compare_digest(record.fingerprint, fingerprint)):
            raise TokenUnavailable()
        return Fernet(record.key.encode("ascii"))

    def decrypt(self, db, token_id, ciphertext):
        if not ciphertext:
            raise TokenUnavailable(REPLACEMENT_NEEDED)
        if not ciphertext.startswith(PREFIX):
            raise TokenUnavailable()
        cipher = self.active_cipher(db)
        try:
            value = cipher.decrypt(ciphertext[len(PREFIX):].encode("ascii"))
            identifier, separator, secret = value.partition(b"\0")
            if separator and hmac.compare_digest(identifier, token_id.encode()):
                return secret.decode()
        except (InvalidToken, UnicodeError):
            pass
        raise TokenUnavailable(REPLACEMENT_NEEDED)
