"""Assemble the public Pages site from the shared RepoGlint frontend."""
import argparse
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
ENTRY = '<script defer src="/static/i18n.js"></script>'
CSP = (
    "default-src 'self'; connect-src 'none'; script-src 'self'; "
    "style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"
)


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("Use an empty output directory.")
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    if html.count(ENTRY) != 1:
        raise SystemExit("The shared frontend entry point has changed.")
    includes = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for entry in includes:
        if entry.startswith("!static/") and not entry.endswith("/") and entry not in ("!static/index.html", "!static/auth.js"):
            asset = Path(entry[1:])
            if "secrets" in asset.parts:
                continue
            target = output / asset
            if (ROOT / asset).resolve() != ROOT / asset:
                raise SystemExit(f"Unexpected asset path: {asset}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / asset, target)
    (output / "demo").mkdir()
    for name in ("data.js", "backend.js", "ui.js", "style.css"):
        shutil.copyfile(DEMO / name, output / "demo" / name)
    demo_entry = "\n  ".join((
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">',
        '<link rel="icon" type="image/svg+xml" href="./static/logo.svg">',
        '<link rel="stylesheet" href="./demo/style.css">',
        '<script defer src="./demo/data.js"></script>',
        '<script defer src="./demo/backend.js"></script>',
        ENTRY,
        '<script defer src="./demo/ui.js"></script>',
    ))
    html = html.replace(ENTRY, demo_entry).replace('"/static/', '"./static/')
    html = html.replace('class="brand" href="/"', 'class="brand" href="./"')
    (output / "index.html").write_text(html, encoding="utf-8")
    shutil.copyfile(ROOT / "LICENSE", output / "LICENSE")
    (output / ".nojekyll").touch()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="empty directory for the assembled static site")
    build(parser.parse_args().output)
