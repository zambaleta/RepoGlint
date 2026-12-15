"""Run an authenticated RepoGlint instance with temporary fictional settings."""
from pathlib import Path
import os
import sys
import subprocess

from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import create_app

data = Path(sys.argv[1])
data.mkdir()
secrets = data.with_name("secrets")
secrets.mkdir(mode=0o700)
os.environ["REPOGLINT_AUTH_MODE"] = "loopback"
remote = None
if "--header" in sys.argv:
    remote = data.with_name("fixture-repository")
    subprocess.run(["git", "init", "-q", "-b", "main", str(remote)], check=True)
    (remote / "example.py").write_text("print(42)\n")
    subprocess.run(["git", "-C", str(remote), "add", "example.py"], check=True)
    subprocess.run(["git", "-C", str(remote), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "-q", "--allow-empty", "-m", "Fixture"], check=True)
app = create_app({"password": "synthetic-browser-test-password", "timezone": "UTC",
                  "token_key_file": secrets / "github-token.key"}, data, remote_url=str(remote) if remote else None)
if remote:
    manager = app.extensions["repoglint_manager"]
    for slug in ("owner-name/RepositoryAnalytics", "team/private-fixture"):
        repo_id = manager.registry.assign(slug, None)
        manager.job(manager.registry.repository(repo_id)).run_once()
server = make_server("127.0.0.1", 0, app)
print(server.server_port, flush=True)
server.serve_forever()
