"""Build a shareable installation from public application files only."""
from io import BytesIO
from pathlib import Path
import json
import re
from zipfile import ZIP_DEFLATED, ZipFile


PACKAGE_FILES = (
    "Dockerfile", ".dockerignore", ".gitignore", "docker-compose.yaml", "docker-compose.https.yaml",
    "requirements.txt", "app.py", "auth.py", "gitstats.py", "avatars.py", "authorship.py", "repositories.py", "token_vault.py",
    "export_package.py", "gunicorn.conf.py", "askpass.sh", "config.example.json",
    "README.md", "LICENSE", "static/index.html", "static/style.css", "static/logo.svg",
    "static/i18n.js", "static/dashboard.js",
    "static/repositories.js", "static/repo_details.js", "static/authorship.js", "static/auth.js",
    "templates/auth.html", "templates/access.html", "templates/shared.html",
)

PORTS_BLOCK = re.compile(rb'(?m)^(    ports:\r?\n)((?:      [^\r\n]+\r?\n)+)')
DEFAULT_PORT = b'      - "127.0.0.1:${REPOGLINT_PORT:-8088}:8000"'
PUBLISHED_PORT = re.compile(rb'      - "[0-9.]+:[0-9]+:8000"')


def build_export():
    root = Path(__file__).parent
    example = json.loads((root / "config.example.json").read_text())
    empty_config = {key: example[key] for key in ("username", "timezone", "sync_interval_seconds", "exclude")}
    contents = BytesIO()
    with ZipFile(contents, "w", compression=ZIP_DEFLATED) as archive:
        for name in PACKAGE_FILES:
            path = root / name
            if path.resolve() != root.resolve() / name:
                raise ValueError("El paquete contiene una ruta no válida.")
            content = path.read_bytes()
            if name == "docker-compose.yaml":
                blocks = list(PORTS_BLOCK.finditer(content))
                if len(blocks) != 1:
                    raise ValueError("No se pudo preparar el puerto privado del paquete.")
                block = blocks[0]
                if not all(line == DEFAULT_PORT or PUBLISHED_PORT.fullmatch(line)
                           for line in block[2].splitlines()):
                    raise ValueError("No se pudo preparar el puerto privado del paquete.")
                newline = b"\r\n" if block[1].endswith(b"\r\n") else b"\n"
                content = (content[:block.start(2)] + DEFAULT_PORT +
                           newline + content[block.end(2):])
            elif name == "config.example.json":
                content = (json.dumps(empty_config, ensure_ascii=False, indent=2) + "\n").encode()
            archive.writestr("repoglint/" + name, content)
        archive.mkdir("repoglint/data")
        archive.mkdir("repoglint/private")
    contents.seek(0)
    return contents
