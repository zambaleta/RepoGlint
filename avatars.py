"""Resolve and cache small public GitHub avatars for ranked contributors."""
import datetime as dt
import hashlib
import json
import re
import time
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode


MAX_RESPONSE = 128 * 1024
DAY = 86400


def grouped_profiles(db, manual=True):
    """Match verified GitHub accounts across different Git author identities."""
    rows = db.execute("""
        SELECT identity, login, github_id, image IS NOT NULL
        FROM github_avatars WHERE github_id IS NOT NULL OR login IS NOT NULL
        ORDER BY github_id IS NULL, identity
    """).fetchall()
    ids_by_login = {}
    for _, login, github_id, _ in rows:
        if login and github_id is not None:
            ids_by_login.setdefault(login.casefold(), set()).add(github_id)

    aliases = {}
    portraits = {}
    for identity, login, github_id, has_image in rows:
        handle = login.casefold() if login else None
        known_ids = ids_by_login.get(handle, set())
        if github_id is not None:
            account = f"github-id:{github_id}"
        elif len(known_ids) == 1:
            account = f"github-id:{next(iter(known_ids))}"
        elif handle and not known_ids:
            account = f"github-login:{handle}"
        else:
            account = None
        canonical = hashlib.sha256(account.encode()).hexdigest()[:24] if account else identity
        aliases[identity] = canonical
        if has_image:
            portraits.setdefault(canonical, (identity, login))
    if manual:
        auto_aliases = aliases.copy()
        for identity, source in db.execute("SELECT id, avatar_identity FROM managed_authors"):
            portrait = portraits.get(auto_aliases.get(source, source))
            if portrait:
                portraits[identity] = portrait
        aliases.update(db.execute("SELECT identity, group_id FROM managed_members"))
    return aliases, portraits


class AvatarUnavailable(Exception):
    def __init__(self, retry_after=3600):
        self.retry_after = retry_after


class GitHubProfiles:
    def __init__(self, slug, token):
        self.slug = slug
        self.token = token

    @staticmethod
    def get(host, path, headers):
        # A fixed HTTPS connection never follows redirects or forwards credentials.
        with closing(HTTPSConnection(host, timeout=6)) as connection:
            connection.request("GET", path, headers={"User-Agent": "RepoGlint", **headers})
            response = connection.getresponse()
            if response.status == 404:
                return None
            if response.status != 200:
                retry = response.getheader("Retry-After", "")
                reset = response.getheader("X-RateLimit-Reset", "")
                seconds = int(retry) if retry.isdecimal() else 0
                if response.getheader("X-RateLimit-Remaining") == "0" and reset.isdecimal():
                    seconds = max(seconds, int(reset) - int(time.time()))
                raise AvatarUnavailable(max(3600, seconds))
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise AvatarUnavailable()
            return response.headers.get_content_type(), body

    def profile(self, sha, token):
        path = f"/repos/{self.slug}/commits?" + urlencode({"sha": sha, "per_page": 1})
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        result = self.get("api.github.com", path, headers)
        if result is None:
            return None
        commits = json.loads(result[1])
        author = commits[0].get("author") if commits and commits[0].get("sha") == sha else None
        if not author or type(author.get("id")) is not int or author["id"] <= 0:
            return None
        login = author.get("login", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login or ""):
            login = None
        return author["id"], login

    @classmethod
    def public_statistics(cls, slug):
        """Read only current anonymous GitHub data, including explicit visibility."""
        try:
            result = cls.get("api.github.com", f"/repos/{slug}", {"Accept": "application/vnd.github+json"})
            data = json.loads(result[1]) if result else None
            if (not isinstance(data, dict) or data.get("private") is not False or data.get("visibility") != "public"
                    or not isinstance(data.get("full_name"), str) or data["full_name"].casefold() != slug.casefold()):
                return None
            fields = ("stargazers_count", "forks_count", "open_issues_count")
            if not all(type(data.get(field)) is int and data[field] >= 0 for field in fields):
                return None
            row = {"repository": slug, **{field: data[field] for field in fields}}
            activity = cls.get("api.github.com", f"/repos/{slug}/stats/participation",
                               {"Accept": "application/vnd.github+json"})
            if not activity:
                return None
            activity = json.loads(activity[1])
            weeks = activity.get("all") if isinstance(activity, dict) else None
            if isinstance(weeks, list) and len(weeks) == 52 and all(type(n) is int and n >= 0 for n in weeks):
                row["commits_52_weeks"] = sum(weeks)
            return row
        except (AvatarUnavailable, HTTPException, OSError, ValueError):
            pass
        return None

    def repository_created(self):
        token = self.token()
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        result = self.get("api.github.com", f"/repos/{self.slug}", headers)
        if result is None:
            return None
        value = json.loads(result[1]).get("created_at")
        return dt.datetime.fromisoformat(value).isoformat() if isinstance(value, str) else None

    def image(self, user_id):
        result = self.get("avatars.githubusercontent.com", f"/u/{user_id}?s=96", {"Accept": "image/*"})
        if result is None:
            return None
        mime, body = result
        signatures = {
            "image/jpeg": b"\xff\xd8\xff",
            "image/png": b"\x89PNG\r\n\x1a\n",
        }
        if mime in signatures and body.startswith(signatures[mime]):
            return mime, body
        if mime == "image/webp" and body.startswith(b"RIFF") and body[8:12] == b"WEBP":
            return mime, body
        if mime == "image/gif" and body[:6] in (b"GIF87a", b"GIF89a"):
            return mime, body
        return None


class AvatarCache:
    def __init__(self, stats, github):
        self.stats = stats
        self.github = github
        self.pause_until = 0
        self.creation_retry = 0

    def candidates(self, now):
        with closing(self.stats.connect()) as db:
            return db.execute("""
                WITH candidates AS (
                    SELECT a.identity, c.sha, g.retry_at,
                           ROW_NUMBER() OVER (PARTITION BY a.identity ORDER BY c.timestamp DESC, c.sha) AS rank
                    FROM commits c
                    JOIN authors a ON a.name=c.name AND a.email=c.email
                    LEFT JOIN github_avatars g ON g.identity=a.identity
                    WHERE COALESCE(g.retry_at, 0)<=?
                      AND EXISTS (SELECT 1 FROM reachable r WHERE r.sha=c.sha)
                )
                SELECT c.identity, c.sha, g.login, g.mime, g.image, g.github_id
                FROM candidates c LEFT JOIN github_avatars g ON g.identity=c.identity
                WHERE c.rank=1
                ORDER BY COALESCE(c.retry_at, 0), c.identity
                LIMIT 8
            """, (now,)).fetchall()

    def cached(self, identity):
        with closing(self.stats.connect()) as db:
            _, portraits = grouped_profiles(db)
            source, _ = portraits.get(identity, (identity, None))
            return db.execute(
                "SELECT mime, image FROM github_avatars WHERE identity=? AND image IS NOT NULL",
                (source,),
            ).fetchone()

    def refresh_creation(self, now):
        method = getattr(self.github, "repository_created", None)
        if not method or now < self.creation_retry or self.stats.latest_update("github_created"):
            return
        self.creation_retry = now + 3600
        try:
            created = method()
        except (AvatarUnavailable, OSError, HTTPException, ValueError, TypeError):
            return
        if created:
            with closing(self.stats.connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('github_created', ?)", (created,))
                db.execute("INSERT OR REPLACE INTO meta VALUES ('avatar_revision', ?)", (str(time.time_ns()),))

    def refresh(self):
        now = int(time.time())
        if self.github is None or now < self.pause_until:
            return
        self.refresh_creation(now)
        candidates = self.candidates(now)
        if not candidates:
            return
        try:
            token = self.github.token()
            for identity, sha, old_login, old_mime, old_image, old_id in candidates:
                profile = self.github.profile(sha, token)
                login, mime, body, github_id = old_login, old_mime, old_image, old_id
                retry_at = now + DAY
                if profile:
                    github_id, login = profile
                    if (old_id is not None and old_id != github_id
                            or old_id is None and old_login and login and old_login.casefold() != login.casefold()):
                        mime, body = None, None
                    try:
                        image = self.github.image(github_id)
                        if image is not None:
                            mime, body = image
                            retry_at = now + 7 * DAY
                    except (AvatarUnavailable, OSError, HTTPException) as exc:
                        self.pause_until = now + getattr(exc, "retry_after", 3600)
                        retry_at = self.pause_until
                elif body:
                    retry_at = now + 7 * DAY
                with closing(self.stats.connect()) as db, db:
                    db.execute("""
                        INSERT OR REPLACE INTO github_avatars (identity, login, mime, image, retry_at, github_id)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (identity, login, mime, body, retry_at, github_id))
                    if (login, mime, body, github_id) != (old_login, old_mime, old_image, old_id):
                        db.execute("INSERT OR REPLACE INTO meta VALUES ('avatar_revision', ?)",
                                   (str(time.time_ns()),))
                if self.pause_until > now:
                    return
        except AvatarUnavailable as exc:
            self.pause_until = now + exc.retry_after
        except (OSError, HTTPException, ValueError, TypeError, AttributeError):
            self.pause_until = now + 3600
