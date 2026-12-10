"""Read Git objects and publish a consistent SQLite snapshot."""
import datetime as dt
import fnmatch
import hashlib
import heapq
import json
import re
import sqlite3
import subprocess
import threading
from contextlib import closing
from pathlib import PurePosixPath
from urllib.parse import quote_from_bytes

from avatars import grouped_profiles


class SyncError(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS commits (
    sha TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
    date TEXT NOT NULL, timestamp INTEGER NOT NULL, subject TEXT NOT NULL,
    merge INTEGER NOT NULL, files TEXT NOT NULL, merge_files TEXT
);
CREATE TABLE IF NOT EXISTS branches (name TEXT PRIMARY KEY, tip TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reachable (
    branch TEXT NOT NULL, sha TEXT NOT NULL, PRIMARY KEY (branch, sha)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS reachable_sha ON reachable (sha);
CREATE TABLE IF NOT EXISTS authors (
    name TEXT NOT NULL, email TEXT NOT NULL, display TEXT NOT NULL, identity TEXT NOT NULL,
    PRIMARY KEY (name, email)
);
CREATE TABLE IF NOT EXISTS blob_lines (object TEXT PRIMARY KEY, lines INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tree_lines (
    tree TEXT NOT NULL, excludes TEXT NOT NULL, counts TEXT NOT NULL, PRIMARY KEY (tree, excludes)
);
CREATE TABLE IF NOT EXISTS github_avatars (
    identity TEXT PRIMARY KEY, login TEXT, mime TEXT, image BLOB, retry_at INTEGER NOT NULL, github_id INTEGER
);
CREATE TABLE IF NOT EXISTS managed_authors (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, avatar_identity TEXT
);
CREATE TABLE IF NOT EXISTS managed_members (identity TEXT PRIMARY KEY, group_id TEXT NOT NULL);
"""

REMOTE_PREFIX = "refs/remotes/origin/"
BRANCH_PREFIX = "refs/heads/"
STATS_DATABASES = ("repoglint.sqlite3", "gitpulse.sqlite3")


def decode(raw):
    return raw.decode("utf-8", errors="backslashreplace")


def excluded(path, patterns):
    return any(fnmatch.fnmatchcase(path, pattern) or
               (pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])) or
               fnmatch.fnmatchcase(PurePosixPath(path).name, pattern)
               for pattern in patterns)


LANGUAGES = {
    "all": ("Todos los archivos", ()),
    "java": ("Java", (".java",)),
    "python": ("Python", (".py", ".pyw", ".pyi")),
    "javascript": ("JavaScript", (".js", ".jsx", ".mjs", ".cjs")),
    "typescript": ("TypeScript", (".ts", ".tsx", ".mts", ".cts")),
    "kotlin": ("Kotlin", (".kt", ".kts")),
    "c": ("C", (".c", ".h")),
    "cpp": ("C++", (".cpp", ".cxx", ".cc", ".hpp", ".hxx", ".hh")),
    "csharp": ("C#", (".cs",)),
    "go": ("Go", (".go",)),
    "rust": ("Rust", (".rs",)),
    "r": ("R", (".r",)),
    "ruby": ("Ruby", (".rb",)),
    "php": ("PHP", (".php",)),
    "swift": ("Swift", (".swift",)),
    "shell": ("Shell", (".sh", ".bash", ".zsh", ".fish")),
    "sql": ("SQL", (".sql",)),
    "html": ("HTML", (".html", ".htm")),
    "css": ("CSS", (".css",)),
    "markdown": ("Markdown", (".md", ".markdown")),
    "text": ("Texto (.txt)", (".txt",)),
}


def included_files(changes, excludes, language):
    suffixes = LANGUAGES[language][1]
    return [
        item for item in json.loads(changes)
        if (not suffixes or item[0].lower().endswith(suffixes)) and not excluded(item[0], excludes)
    ]


def public_author(name, identity, author_label="Autor"):
    if not name or re.fullmatch(r"[^\s<>@]+@[^\s<>@]+", name):
        return f"{author_label} {identity[:6]}"
    return name


def parse_files(output):
    """Parse NUL-delimited numstat, including the two paths of a rename."""
    fields = iter(output.rstrip(b"\0").split(b"\0")) if output else iter(())
    files = []
    for field in fields:
        added, deleted, path = field.split(b"\t", 2)
        if not path:
            next(fields)  # old path
            path = next(fields)
        binary = added == b"-"
        files.append([decode(path), 0 if binary else int(added), 0 if binary else int(deleted)])
    return files


class GitStats:
    def __init__(self, data, slug, git_env, remote_url=None):
        self.data = data
        self.slug = slug
        self.url = remote_url or f"https://github.com/{slug}.git"
        self.git_env = git_env
        self.repo = data / "repo.git"
        self.database = next((data / name for name in STATS_DATABASES if (data / name).is_file()),
                             data / STATS_DATABASES[0])
        self.size_lock = threading.Lock()
        self.ranking_lock = threading.Lock()
        self.ranking_revision = None
        self.rankings = {}

    def connect(self):
        return sqlite3.connect(self.database, timeout=10)

    def initialize(self):
        if not self.data.is_dir():
            raise SyncError("La carpeta de datos debe existir y permitir escritura.")
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)
            commit_columns = {row[1] for row in db.execute("PRAGMA table_info(commits)")}
            if "merge_files" not in commit_columns:
                db.execute("ALTER TABLE commits ADD COLUMN merge_files TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS unclassified_merges ON commits (sha) "
                       "WHERE merge=1 AND merge_files IS NULL")
            columns = {row[1] for row in db.execute("PRAGMA table_info(github_avatars)")}
            if "github_id" not in columns:
                db.execute("BEGIN IMMEDIATE")
                db.execute("ALTER TABLE github_avatars ADD COLUMN github_id INTEGER")
                db.execute("UPDATE github_avatars SET retry_at=0 WHERE login IS NOT NULL")
            existing = self.meta(db).get("repo")
            if existing and existing != self.slug:
                raise SyncError("La carpeta de datos corresponde a otro repositorio.")
            if not existing:
                db.execute("INSERT INTO meta VALUES ('repo', ?)", (self.slug,))

    def git(self, *args, cwd=None, input_data=None, remote=False, allowed=(0,)):
        env = self.git_env(remote)
        try:
            result = subprocess.run(
                ["git", "-c", "credential.helper=", "-c", "http.followRedirects=false", "-c", "gc.auto=0",
                 "-c", "maintenance.auto=false", *args],
                cwd=cwd or self.repo, env=env, input=input_data,
                stdin=subprocess.DEVNULL if input_data is None else None,
                capture_output=True, timeout=180, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SyncError("Se agotó el tiempo de una operación Git.") from exc
        if result.returncode not in allowed:
            if remote:
                raise SyncError("GitHub no respondió correctamente. Revisa el PAT, los permisos y la conexión.")
            raise SyncError("Git no pudo leer o actualizar la copia local.")
        return result

    @staticmethod
    def meta(db):
        return dict(db.execute("SELECT key, value FROM meta"))

    def latest_update(self, key="updated"):
        with closing(self.connect()) as db:
            return self.meta(db).get(key)

    def ensure_repo(self):
        if not (self.repo / "HEAD").is_file():
            self.git("init", "--bare", str(self.repo), cwd=self.data)
        config = self.git("config", "--local", "--get", "remote.origin.url", allowed=(0, 1))
        if config.returncode:
            self.git("config", "--local", "remote.origin.url", self.url)
        elif decode(config.stdout).strip() != self.url:
            raise SyncError("El origen de la copia local corresponde a otro repositorio.")

    def remote_refs(self):
        output = self.git("ls-remote", "--symref", "origin", "HEAD", "refs/heads/*", remote=True)
        branches = {}
        default = ""
        for line in decode(output.stdout).rstrip("\n").split("\n") if output.stdout else []:
            value, ref = line.split("\t", 1)
            if ref == "HEAD" and value.startswith("ref: " + BRANCH_PREFIX):
                default = value.removeprefix("ref: " + BRANCH_PREFIX)
            elif ref.startswith(BRANCH_PREFIX):
                branches[ref.removeprefix(BRANCH_PREFIX)] = value
        return branches, default

    def local_refs(self):
        refs = self.git("for-each-ref", "--format=%(objectname)%09%(refname)", REMOTE_PREFIX)
        return {ref.removeprefix(REMOTE_PREFIX): sha
                for sha, ref in (line.split("\t", 1) for line in decode(refs.stdout).strip("\n").split("\n") if line)}

    def read_commit(self, sha):
        data = self.git("show", "-s", "--format=%an%x00%ae%x00%aI%x00%at%x00%P%x00%s", sha).stdout
        name, email, date, timestamp, parents, subject = decode(data.rstrip(b"\n")).split("\0", 5)
        parents = parents.split()
        merge = len(parents) > 1
        files = []
        if not merge:
            output = self.git("diff-tree", "--root", "--no-commit-id", "--numstat", "-z",
                              "-r", "--find-renames", "--no-ext-diff", sha).stdout
            files = parse_files(output)
        merge_files = self.read_merge_files(sha, parents[0]) if merge else None
        return sha, name, email, date, int(timestamp), subject, int(merge), json.dumps(files), merge_files

    def read_merge_files(self, sha, first_parent=None):
        output = self.git("diff-tree", "--no-commit-id", "--numstat", "-z", "-r",
                          "--find-renames", "--no-ext-diff", first_parent or f"{sha}^1", sha).stdout
        return json.dumps([[path, 0, 0] for path, _, _ in parse_files(output)])

    def update_branch(self, db, branch, tip, previous):
        fast_forward = previous and not self.git(
            "merge-base", "--is-ancestor", previous, tip, allowed=(0, 1, 128)
        ).returncode
        if fast_forward:
            revision = self.git("rev-list", tip, f"^{previous}")
        else:
            db.execute("DELETE FROM reachable WHERE branch=?", (branch,))
            revision = self.git("rev-list", tip)
        for sha in decode(revision.stdout).splitlines():
            if db.execute("SELECT 1 FROM commits WHERE sha=?", (sha,)).fetchone() is None:
                db.execute("INSERT INTO commits VALUES (?,?,?,?,?,?,?,?,?)", self.read_commit(sha))
            db.execute("INSERT OR IGNORE INTO reachable VALUES (?,?)", (branch, sha))
        db.execute("INSERT OR REPLACE INTO branches VALUES (?,?)", (branch, tip))

    def update_authors(self, db, tip, previous_blob):
        blob = ""
        if tip:
            result = self.git("rev-parse", "--verify", f"{tip}:.mailmap", allowed=(0, 128))
            if result.returncode == 0:
                blob = decode(result.stdout).strip()
        if blob != previous_blob:
            db.execute("DELETE FROM authors")
        contacts = db.execute("""
            SELECT DISTINCT c.name, c.email FROM commits c
            JOIN reachable r ON r.sha = c.sha
            LEFT JOIN authors a ON a.name = c.name AND a.email = c.email
            WHERE a.identity IS NULL
        """).fetchall()
        canonical = [f"{name} <{email}>" for name, email in contacts]
        if blob and canonical:
            source = ("\n".join(canonical) + "\n").encode()
            result = self.git("-c", f"mailmap.blob={blob}", "check-mailmap", "--stdin", input_data=source)
            canonical = decode(result.stdout).splitlines()
            if len(canonical) != len(contacts):
                raise SyncError("Git no pudo normalizar los autores con .mailmap.")
        for (name, email), contact in zip(contacts, canonical):
            display, address = contact.rsplit(" <", 1)
            key = address.rstrip(">").strip().casefold() or display.casefold()
            identity = hashlib.sha256(key.encode()).hexdigest()[:24]
            db.execute("INSERT INTO authors VALUES (?,?,?,?)", (name, email, display, identity))
        return blob

    def sync(self):
        self.ensure_repo()
        advertised, default = self.remote_refs()
        with closing(self.connect()) as db, db:
            old = dict(db.execute("SELECT name, tip FROM branches"))
            meta = self.meta(db)
            local = self.local_refs()
            if local != advertised:
                self.git("fetch", "--no-tags", "--no-recurse-submodules", "--prune", "origin",
                         f"+{BRANCH_PREFIX}*:{REMOTE_PREFIX}*", remote=True)
                local = self.local_refs()
            default = default if default in local else next(iter(sorted(local)), "")
            changed = old != local or meta.get("default") != default
            for branch in old.keys() - local.keys():
                db.execute("DELETE FROM reachable WHERE branch=?", (branch,))
                db.execute("DELETE FROM branches WHERE name=?", (branch,))
            for branch, tip in local.items():
                if old.get(branch) != tip:
                    self.update_branch(db, branch, tip, old.get(branch))
            unclassified = db.execute("""
                SELECT sha FROM commits c WHERE merge=1 AND merge_files IS NULL
                AND EXISTS (SELECT 1 FROM reachable r WHERE r.sha=c.sha)
            """).fetchall()
            if not changed and not unclassified:
                return False
            for (sha,) in unclassified:
                db.execute("UPDATE commits SET merge_files=? WHERE sha=?", (self.read_merge_files(sha), sha))
            blob = self.update_authors(db, local.get(default), meta.get("mailmap", ""))
            updated = dt.datetime.now(dt.timezone.utc).isoformat()
            db.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                           [("default", default), ("updated", updated), ("mailmap", blob)])
            return True

    @staticmethod
    def branch_commits(db, branch, hashes=None, timestamps=None):
        conditions = []
        params = [branch] if branch else []
        reachable = "SELECT sha FROM reachable WHERE branch=?" if branch else "SELECT DISTINCT sha FROM reachable"
        if hashes is None:
            source = f"({reachable}) r JOIN commits c ON c.sha=r.sha"
        else:
            source = "commits c"
            scope = "r.branch=? AND " if branch else ""
            conditions.append(f"EXISTS (SELECT 1 FROM reachable r WHERE {scope}r.sha=c.sha)")
            conditions.append("c.sha IN (" + ",".join("?" for _ in hashes) + ")")
            params.extend(hashes)
        if timestamps is not None:
            conditions.append("c.timestamp BETWEEN ? AND ?")
            params.extend(timestamps)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        order = "" if timestamps is not None else "ORDER BY c.timestamp DESC, c.sha"
        return db.execute(f"""
            SELECT c.sha, a.display, a.identity, c.date, c.timestamp, c.subject, c.merge, c.files, c.merge_files
            FROM {source}
            JOIN authors a ON a.name=c.name AND a.email=c.email
            {where}
            {order}
        """, params)

    def snapshot(self, branch, zone, excludes, language="all", compact=False, hashes=None, author_label="Autor"):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            meta = self.meta(db)
            branches = [row[0] for row in db.execute("SELECT name FROM branches ORDER BY name")]
            selected = meta.get("default", "") if branch is None else branch
            if selected and selected not in branches:
                return None
            rows = self.branch_commits(db, selected, hashes)
            aliases, _ = grouped_profiles(db)
            manual_names = dict(db.execute("SELECT id, name FROM managed_authors"))
            names = {}
            commits = []
            for sha, name, identity, date, timestamp, subject, merge, changes, merge_files in rows:
                when = dt.datetime.fromisoformat(date).astimezone(zone)
                files = included_files(changes, excludes, language)
                if language != "all" and not files and not (merge_files and included_files(merge_files, excludes, language)):
                    continue
                added = sum(a for _, a, _ in files)
                deleted = sum(d for _, _, d in files)
                modified = sum(min(a, d) for _, a, d in files)
                identity = aliases.get(identity, identity)
                author = names.setdefault(identity, manual_names.get(identity) or public_author(name, identity, author_label))
                item = dict(hash=sha, author=author, identity=identity, day=when.date().isoformat(),
                            hour=when.hour, weekday=when.weekday(), added=added, deleted=deleted,
                            modified=modified, net=added-deleted)
                if not compact:
                    item.update(date=when.isoformat(), timestamp=timestamp, subject=subject,
                                merge=bool(merge), files=files)
                commits.append(item)
            return dict(repo=self.slug, branches=branches, default=meta.get("default", ""),
                        branch=selected, updated=meta.get("updated"), commits=commits,
                        language=language, languages={key: item[0] for key, item in LANGUAGES.items()},
                        avatar_revision=meta.get("avatar_revision"))

    def top_files(self, branch, zone, excludes, language, start, end, authors):
        epoch = dt.date(1970, 1, 1)
        # Allow any local UTC offset, then apply the exact local date to each candidate.
        timestamps = ((start - epoch).days * 86400 - 86400, (end - epoch).days * 86400 + 172800)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            branch = self.meta(db).get("default", "") if branch is None else branch
            if branch and not db.execute("SELECT 1 FROM branches WHERE name=?", (branch,)).fetchone():
                return None
            aliases, _ = grouped_profiles(db)
            files = {}
            for _, _, identity, date, _, _, _, changes, _ in self.branch_commits(db, branch, timestamps=timestamps):
                if authors is not None and aliases.get(identity, identity) not in authors:
                    continue
                if not start <= dt.datetime.fromisoformat(date).astimezone(zone).date() <= end:
                    continue
                for path, added, deleted in included_files(changes, excludes, language):
                    item = files.setdefault(path, dict(path=path, added=0, deleted=0, commits=0, churn=0))
                    item["added"] += added
                    item["deleted"] += deleted
                    item["commits"] += 1
                    item["churn"] += added + deleted
            return {key: heapq.nsmallest(10, files.values(),
                                        key=lambda item: (-item[key], item["path"].casefold(), item["path"]))
                    for key in ("churn", "commits")}

    def count_blobs(self, objects):
        if not objects:
            return {}
        counts = {}
        with subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.repo, env=self.git_env(False),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as git:
            try:
                for oid in objects:
                    git.stdin.write(oid.encode("ascii") + b"\n")
                    git.stdin.flush()
                    header = git.stdout.readline().split()
                    if len(header) != 3 or header[:2] != [oid.encode("ascii"), b"blob"]:
                        raise SyncError("Git no pudo leer un archivo del árbol del proyecto.")
                    remaining = int(header[2])
                    first = git.stdout.read(min(8000, remaining))
                    remaining -= len(first)
                    text = b"\0" not in first and not first.startswith(b"version https://git-lfs.github.com/spec/v1\n")
                    last = first[-1:]
                    lines = first.count(b"\n")
                    while remaining:
                        chunk = git.stdout.read(min(65536, remaining))
                        if not chunk:
                            raise SyncError("Git devolvió un archivo incompleto.")
                        remaining -= len(chunk)
                        if text:
                            lines += chunk.count(b"\n")
                            last = chunk[-1:]
                    if git.stdout.read(1) != b"\n":
                        raise SyncError("Git devolvió un archivo incompleto.")
                    counts[oid] = lines + int(bool(last) and last != b"\n") if text else 0
                git.stdin.close()
                if git.wait(timeout=10):
                    raise SyncError("Git no pudo contar las líneas del proyecto.")
            finally:
                if git.poll() is None:
                    git.kill()
        return counts

    def project_lines(self, branch, excludes, language):
        if not branch:
            return None
        key = json.dumps(excludes, ensure_ascii=False)
        with self.size_lock:
            with closing(self.connect()) as db, db:
                row = db.execute("SELECT tip FROM branches WHERE name=?", (branch,)).fetchone()
                if row is None:
                    return None
                tree = row[0]
                previous = db.execute("SELECT counts FROM tree_lines WHERE tree=? AND excludes=?",
                                      (tree, key)).fetchone()
                if previous:
                    cached = json.loads(previous[0])
                    if language in cached:
                        return cached[language]
                paths = []
                for item in self.git("ls-tree", "-r", "-z", tree).stdout.rstrip(b"\0").split(b"\0"):
                    if not item:
                        continue
                    header, raw_path = item.split(b"\t", 1)
                    mode, kind, oid = header.split()
                    path = decode(raw_path)
                    if kind == b"blob" and mode != b"120000" and not excluded(path, excludes):
                        paths.append((path.lower(), oid.decode("ascii")))
                objects = {oid for _, oid in paths}
                known = dict(db.execute("SELECT object, lines FROM blob_lines"))
                fresh = self.count_blobs(sorted(objects - known.keys()))
                counts = {code: 0 for code in LANGUAGES}
                known.update(fresh)
                for path, oid in paths:
                    for code, (_, suffixes) in LANGUAGES.items():
                        if not suffixes or path.endswith(suffixes):
                            counts[code] += known[oid]
                db.executemany("INSERT OR IGNORE INTO blob_lines VALUES (?, ?)", fresh.items())
                db.execute("INSERT OR REPLACE INTO tree_lines VALUES (?, ?, ?)", (tree, key, json.dumps(counts)))
                return counts[language]

    def browse_tree(self, branch, directory, query, page, directory_hex=None):
        if directory_hex is None:
            if len(directory) > 1024:
                raise SyncError("La carpeta no es válida.")
            raw_directory = directory.encode()
        else:
            if not re.fullmatch(r"[a-f0-9]{2,2048}", directory_hex) or len(directory_hex) % 2:
                raise SyncError("La carpeta no es válida.")
            raw_directory = bytes.fromhex(directory_hex)
        if (b"\0" in raw_directory or raw_directory
                and any(part in (b"", b".", b"..") for part in raw_directory.split(b"/"))):
            raise SyncError("La carpeta no es válida.")
        directory = decode(raw_directory)
        with closing(self.connect()) as db:
            branch = branch or self.meta(db).get("default", "")
            row = db.execute("SELECT tip FROM branches WHERE name=?", (branch,)).fetchone()
        if row is None:
            return dict(branch=branch, ref=None, directory="", entries=[], total=0, page=0, pages=0)
        ref = row[0]
        if query:
            output = self.git("ls-tree", "-r", "-z", "-l", ref).stdout
        else:
            tree = ref.encode() + b":" + raw_directory if raw_directory else ref
            output = self.git("ls-tree", "-z", "-l", tree).stdout
        entries = []
        needle = query.casefold()
        for item in output.rstrip(b"\0").split(b"\0"):
            if not item:
                continue
            info, raw = item.split(b"\t", 1)
            _, kind, _, size = info.split()
            name = decode(raw)
            raw_path = raw if query or not raw_directory else raw_directory + b"/" + raw
            path = decode(raw_path)
            if needle and needle not in path.casefold():
                continue
            entry = dict(path=path, name=name.rsplit("/", 1)[-1],
                         folder=kind == b"tree", size=int(size) if size.isdigit() else None)
            if path.encode() != raw_path:
                if entry["folder"]:
                    entry["directory_hex"] = raw_path.hex()
                else:
                    entry["encoded_path"] = quote_from_bytes(raw_path)
            entries.append(entry)
        entries.sort(key=lambda entry: (not entry["folder"], entry["path"].casefold(), entry["path"]))
        width = 12
        pages = (len(entries) + width - 1) // width
        page = max(0, min(page, pages - 1))
        return dict(branch=branch, ref=ref, directory=directory, entries=entries[page * width:(page + 1) * width],
                    total=len(entries), page=page, pages=pages)

    def ranking(self, zone, excludes, language, author_label="Autor"):
        """Aggregate reachable commits once across all remote branches."""
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            meta = self.meta(db)
            today = dt.datetime.now(zone).date()
            revision = (meta.get("updated"), meta.get("avatar_revision"), str(zone), tuple(excludes), today)
            cache_key = (language, author_label)
            with self.ranking_lock:
                if revision != self.ranking_revision:
                    self.rankings.clear()
                    self.ranking_revision = revision
                if cache_key in self.rankings:
                    return self.rankings[cache_key]
            overview = dict(created=meta.get("github_created"), first=None, last=None, commits=0,
                            branches=db.execute("SELECT count(*) FROM branches").fetchone()[0])
            rows = db.execute("""
                SELECT a.identity, a.display, c.date, c.files, c.merge_files
                FROM commits c
                JOIN authors a ON a.name=c.name AND a.email=c.email
                WHERE EXISTS (SELECT 1 FROM reachable r WHERE r.sha=c.sha)
                ORDER BY c.timestamp DESC, c.sha
            """)
            aliases, portraits = grouped_profiles(db)
            manual_names = dict(db.execute("SELECT id, name FROM managed_authors"))
            people = {}
            files_by_person = {}
            before = (today - dt.timedelta(days=30)).isoformat()
            for identity, name, date, changes, merge_files in rows:
                when = dt.datetime.fromisoformat(date).astimezone(zone)
                stamp = when.isoformat()
                overview["commits"] += 1
                if overview["last"] is None:
                    overview["last"] = stamp
                overview["first"] = stamp
                files = included_files(changes, excludes, language)
                if language != "all" and not files and not (merge_files and included_files(merge_files, excludes, language)):
                    continue
                added = sum(a for _, a, _ in files)
                deleted = sum(d for _, _, d in files)
                day = when.date().isoformat()
                identity = aliases.get(identity, identity)
                person = people.setdefault(identity, dict(
                    identity=identity, name=manual_names.get(identity) or public_author(name, identity, author_label),
                    added=0, deleted=0, modified=0, commits=0, prior_churn=0, prior_commits=0, last=stamp,
                ))
                person["first"] = stamp
                person["added"] += added
                person["deleted"] += deleted
                person["modified"] += sum(min(a, d) for _, a, d in files)
                person["commits"] += 1
                files_by_person.setdefault(identity, set()).update(path for path, _, _ in files)
                if day <= before:
                    person["prior_churn"] += added + deleted
                    person["prior_commits"] += 1
            total = 0
            for identity, person in people.items():
                person["churn"] = person["added"] + person["deleted"]
                person["files"] = len(files_by_person[identity])
                total += person["churn"]
            profiles = {identity: login for identity, (_, login) in portraits.items()
                        if identity in people}
            result = dict(members=list(people.values()), total=total, profiles=profiles, before=before,
                          language=language, overview=overview)
            with self.ranking_lock:
                if revision == self.ranking_revision:
                    self.rankings[cache_key] = result
            return result
