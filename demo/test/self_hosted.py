"""Run an authenticated RepoGlint instance with temporary fictional settings."""
from pathlib import Path
import sys

from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import create_app

data = Path(sys.argv[1])
data.mkdir()
app = create_app({"password": "synthetic-browser-test-password", "timezone": "UTC"}, data)
server = make_server("127.0.0.1", 0, app)
print(server.server_port, flush=True)
server.serve_forever()
