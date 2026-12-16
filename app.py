"""RepoGlint dashboard and authenticated repository management."""
import datetime as dt
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo
import os

from flask import Flask, Response, g, jsonify, request, redirect, render_template, url_for, send_file, send_from_directory

from auth import AuthStore, configure_auth
from authorship import AuthorshipStore
from export_package import build_export
from gitstats import LANGUAGES, SyncError
from repositories import RegistryError, RepositoryManager
from token_vault import TokenUnavailable


DEFAULT_EXCLUDES = [
    "**/node_modules/**", "**/vendor/**", "**/dist/**", "**/build/**", "**/target/**",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
]


def settings():
    override = os.environ.get("REPOGLINT_CONFIG") or os.environ.get("GITPULSE_CONFIG")
    path = Path(override or "/run/repoglint/config.json")
    if not override and not path.is_file() and Path("/run/gitpulse/config.json").is_file():
        path = Path("/run/gitpulse/config.json")
    try:
        config = json.loads(path.read_text())
        config["legacy_password_file"] = path.with_name("dashboard-password")
        if config.get("repository"):
            config["token_file"] = path.with_name("github-token")
        return config
    except (OSError, ValueError, TypeError):
        raise SystemExit("Completa y protege config.json.") from None


def create_app(config=None, data=None, remote_url=None):
    config = settings() if config is None else dict(config)
    user = config.get("username", "repoglint")
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):
        raise ValueError("Configura un nombre de usuario válido.")
    interval = config.get("sync_interval_seconds", 300)
    if type(interval) is not int or interval < 60:
        raise ValueError("sync_interval_seconds debe ser un entero de al menos 60 segundos.")
    excludes = config.get("exclude", DEFAULT_EXCLUDES)
    if not isinstance(excludes, list) or not all(isinstance(item, str) and item for item in excludes):
        raise ValueError("exclude debe ser una lista de patrones de archivo.")
    zone = ZoneInfo(config.get("timezone", "Europe/Madrid"))
    data = data if data is not None else Path("/data")

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096
    trusted_hosts = os.environ.get("REPOGLINT_TRUSTED_HOSTS")
    if trusted_hosts is not None:
        app.config["TRUSTED_HOSTS"] = [host.strip() for host in trusted_hosts.split(",") if host.strip()]
    store = AuthStore(data, config.pop("legacy_password_file", None), config.pop("password", None))
    configure_auth(app, store, user, os.environ.get("REPOGLINT_AUTH_MODE", "https"))
    manager = RepositoryManager(data, config, interval, remote_url)
    registry = manager.registry
    app.extensions["repoglint_manager"] = manager

    @app.errorhandler(RegistryError)
    def registry_error(error):
        return jsonify(error=str(error)), error.status

    @app.errorhandler(TokenUnavailable)
    def unavailable_token(error):
        return jsonify(error=str(error)), 503

    @app.after_request
    def protect(response):
        auth_form = getattr(g, "auth_form", False)
        form_action = "'self'" if auth_form else "'none'"
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "same-origin" if auth_form else "no-referrer",
            "Content-Security-Policy": f"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action {form_action}",
        })
        return response

    def selected():
        with manager.lock:
            repo_id = request.args.get("repo")
            if getattr(g, "shared_view", False):
                allowed = store.shared_repositories()
                if repo_id not in allowed:
                    raise RegistryError("Repositorio no disponible.", 404)
                repo = registry.repository(repo_id)
                if repo["slug"] != allowed[repo_id]:
                    raise RegistryError("Repositorio no disponible.", 404)
            else:
                repo = registry.repository(repo_id)
            return repo, manager.job(repo)

    def json_body():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise RegistryError("La configuración debe enviarse como JSON.")
        return payload

    def selected_language():
        language = request.args.get("language", "all")
        if language not in LANGUAGES:
            raise RegistryError("Lenguaje de archivos no disponible.")
        return language

    def english_interface():
        return request.accept_languages.best_match(("es", "en")) == "en"

    def author_label():
        return "Author" if english_interface() else "Autor"

    @app.route("/access", methods=("GET", "POST"))
    def access_settings():
        if request.method in ("GET", "HEAD") and request.headers.get("X-RepoGlint-Panel") != "sharing":
            return redirect(url_for("index", _anchor="sharing"))
        g.auth_form = True
        en = request.args.get("lang") == "en"
        repos = registry.repositories()
        if request.method == "POST":
            mode = request.form.get("mode")
            shared = set(request.form.getlist("shared"))
            if shared and request.form.get("sharing_version") != "dashboard-v1":
                return "", 400
            if mode not in ("protected", "shared", "open") or not shared <= {repo["id"] for repo in repos}:
                return "", 400
            if mode == "open" and request.form.get("confirm_open") != "yes":
                return render_template("access.html", en=en, mode=mode, shared=shared, repos=repos,
                                       csrf=g.csrf, confirm=True), 200
            store.set_access(mode, {repo["id"]: repo["slug"] for repo in repos if repo["id"] in shared})
            return redirect(url_for("access_settings", lang="en" if en else "es", saved=1), 303)
        return render_template("access.html", en=en, mode=store.access_mode(), shared=store.shared_repositories(),
                               repos=repos, csrf=g.csrf)

    @app.get("/")
    def index():
        if getattr(g, "shared_view", False):
            if "repo" in request.args:
                selected()
            html = (Path(app.static_folder) / "index.html").read_text()
            return Response(html.replace("<html ", "<html data-guest ", 1), mimetype="text/html")
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/export")
    def export():
        english = request.args.get("ui") == "en"
        try:
            package = build_export()
        except (OSError, ValueError, KeyError):
            return jsonify(error="The clean RepoGlint ZIP could not be created." if english else
                           "No se pudo preparar el ZIP limpio de RepoGlint."), 500
        return send_file(package, mimetype="application/zip", as_attachment=True,
                         download_name="RepoGlint-clean.zip" if english else "RepoGlint-para-compartir.zip")

    @app.get("/api/repositories")
    def repositories():
        if getattr(g, "shared_view", False):
            allowed = store.shared_repositories()
            return jsonify(repositories=[{"id": repo["id"], "slug": repo["slug"]}
                           for repo in registry.repositories() if allowed.get(repo["id"]) == repo["slug"]])
        return jsonify(registry.listing())

    @app.post("/api/folders")
    def add_folder():
        name = registry.create_folder(json_body().get("name"))
        return jsonify(name=name), 201

    @app.post("/api/repositories")
    def add_repository():
        payload = json_body()
        repo_id = manager.assign(payload.get("slug"), payload.get("token_id"), folder=payload.get("folder"))
        return jsonify(id=repo_id), 201

    @app.patch("/api/repositories/<repo_id>")
    def edit_repository(repo_id):
        payload = json_body()
        manager.assign(None, payload.get("token_id"), repo_id, payload.get("folder"))
        return jsonify(ok=True)

    @app.delete("/api/repositories/<repo_id>")
    def remove_repository(repo_id):
        try:
            manager.delete(repo_id)
        except OSError:
            raise RegistryError("No se pudieron eliminar todos los datos locales de ese repositorio.", 500) from None
        return jsonify(ok=True)

    @app.post("/api/tokens")
    def add_token():
        payload = json_body()
        token_id = registry.save_token(payload.get("label"), payload.get("token"))
        return jsonify(id=token_id), 201

    @app.patch("/api/tokens/<token_id>")
    def edit_token(token_id):
        payload = json_body()
        secret = payload.get("token")
        registry.save_token(payload.get("label"), secret, token_id)
        if secret:
            with manager.lock:
                for repo in registry.repositories():
                    if repo["token_id"] == token_id:
                        manager.queue(repo)
        return jsonify(ok=True)

    @app.delete("/api/tokens/<token_id>")
    def remove_token(token_id):
        registry.delete_token(token_id)
        return jsonify(ok=True)

    @app.get("/api/status")
    def status():
        _, job = selected()
        state = job.status(manager.interval)
        if getattr(g, "shared_view", False) and state["error"]:
            state["error"] = "Error de sincronización"
        return jsonify(state | {"today": dt.datetime.now(zone).date().isoformat()})

    @app.get("/api/data")
    def dashboard():
        _, job = selected()
        language = selected_language()
        payload = job.stats.snapshot(request.args.get("branch"), zone, excludes, language,
                                     compact=request.args.get("compact") == "1", author_label=author_label())
        if payload is None:
            return jsonify(error="Esa rama ya no está disponible."), 404
        size_branch = payload["branch"] or payload["default"]
        try:
            lines = job.stats.project_lines(size_branch, excludes, language)
        except SyncError:
            lines = None
        payload.update(timezone=str(zone), today=dt.datetime.now(zone).date().isoformat(),
                       project_lines=lines, project_branch=size_branch)
        return jsonify(payload)

    @app.get("/api/history")
    def history():
        _, job = selected()
        hashes = request.args.getlist("sha")
        if not 1 <= len(hashes) <= 25 or any(not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha) for sha in hashes):
            raise RegistryError("Selecciona entre uno y 25 commits válidos.")
        payload = job.stats.snapshot(request.args.get("branch"), zone, excludes, selected_language(),
                                     hashes=hashes, author_label=author_label())
        if payload is None:
            return jsonify(error="Esa rama ya no está disponible."), 404
        by_hash = {row["hash"]: row for row in payload["commits"]}
        return jsonify(commits=[by_hash[sha] for sha in hashes if sha in by_hash])

    @app.post("/api/files")
    def file_ranking():
        _, job = selected()
        request.max_content_length = 262144
        authors = json_body().get("authors")
        if authors is not None and (not isinstance(authors, list) or
                any(not isinstance(item, str) or not re.fullmatch(r"[a-f0-9]{24}", item) for item in authors)):
            raise RegistryError("El filtro de autores no es válido.")
        try:
            start = dt.date.fromisoformat(request.args.get("from", ""))
            end = dt.date.fromisoformat(request.args.get("to", ""))
        except ValueError:
            raise RegistryError("Elige un rango de fechas válido.") from None
        if start > end:
            raise RegistryError("Elige un rango de fechas válido.")
        ranks = job.stats.top_files(request.args.get("branch"), zone, excludes, selected_language(), start, end,
                                   set(authors) if authors is not None else None)
        if ranks is None:
            return jsonify(error="Esa rama ya no está disponible."), 404
        return jsonify(ranks)

    @app.get("/api/ranking")
    def ranking():
        _, job = selected()
        return jsonify(job.stats.ranking(zone, excludes, selected_language(), author_label=author_label()))

    @app.get("/api/tree")
    def tree():
        _, job = selected()
        try:
            data = job.stats.browse_tree(request.args.get("branch"), request.args.get("directory", ""),
                                         request.args.get("q", "").strip()[:100], request.args.get("page", 0, type=int),
                                         request.args.get("directory_hex"))
        except SyncError:
            return jsonify(error="No se pudo abrir esa carpeta en la rama seleccionada."), 404
        return jsonify(data)

    @app.get("/api/authorship")
    def authorship():
        _, job = selected()
        return jsonify(AuthorshipStore(job.stats, english=english_interface()).listing())

    @app.post("/api/authorship")
    @app.patch("/api/authorship/<group>")
    @app.delete("/api/authorship/<group>")
    def edit_authorship(group=None):
        _, job = selected()
        store = AuthorshipStore(job.stats, english=english_interface())
        if request.method == "DELETE":
            store.remove(group)
        else:
            store.save(json_body(), group)
        with job.lock:
            job.avatar_revision = job.stats.latest_update("avatar_revision")
        return jsonify(store.listing())

    @app.get("/api/avatars/<identity>")
    def avatar(identity):
        _, job = selected()
        picture = job.avatars.cached(identity) if re.fullmatch(r"[0-9a-f]{24}", identity) else None
        if picture is None:
            return "", 404
        mime, image = picture
        return Response(image, mimetype=mime)

    @app.post("/api/refresh")
    def refresh():
        with manager.lock:
            repo = registry.repository(request.args.get("repo"))
            return jsonify(manager.queue(repo)), 202

    @app.post("/api/refresh/all")
    def refresh_all():
        return jsonify(count=manager.queue_all()), 202

    return app
