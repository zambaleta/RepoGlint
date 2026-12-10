"""Per-repository author assignments, backed by the local statistics database."""
from contextlib import closing
import time
import uuid

from avatars import grouped_profiles
from repositories import RegistryError


def mask(email, missing_email="Correo no disponible"):
    name, separator, domain = email.partition("@")
    if not name or not separator:
        return missing_email
    return name[:2] + "•••@" + domain


class AuthorshipStore:
    def __init__(self, stats, english=False):
        self.stats = stats
        self.author_label = "Git author" if english else "Autor Git"
        self.missing_email = "Email unavailable" if english else "Correo no disponible"

    def contacts(self, db):
        aliases, portraits = grouped_profiles(db, manual=False)
        contacts = {}
        entries = db.execute("""
            SELECT a.identity, a.display, a.email, COUNT(c.sha)
            FROM authors a JOIN commits c ON c.name=a.name AND c.email=a.email
            WHERE EXISTS (SELECT 1 FROM reachable r WHERE r.sha=c.sha)
            GROUP BY a.identity, a.display, a.email
            ORDER BY a.display COLLATE NOCASE, a.identity
        """)
        for identity, name, email, count in entries:
            portrait = portraits.get(aliases.get(identity, identity))
            safe_name = "" if "@" in name else name
            item = contacts.setdefault(identity, {"id": identity, "name": safe_name or (portrait[1] if portrait else None) or self.author_label,
                                                  "aliases": [], "commits": 0, "avatar": portrait[0] if portrait else None,
                                                  "login": portrait[1] if portrait else None})
            masked = mask(email, self.missing_email)
            if masked not in item["aliases"]:
                item["aliases"].append(masked)
            item["commits"] += count
        return contacts

    def listing(self):
        with closing(self.stats.connect()) as db:
            db.execute("BEGIN")
            people = self.contacts(db)
            groups = {
                identity: {"id": identity, "name": name, "avatar": avatar, "members": []}
                for identity, name, avatar in db.execute("SELECT id, name, avatar_identity FROM managed_authors ORDER BY name")
            }
            for identity, group in db.execute("SELECT identity, group_id FROM managed_members ORDER BY identity"):
                if group in groups:
                    groups[group]["members"].append(identity)
            return {"identities": list(people.values()), "groups": list(groups.values())}

    def save(self, payload, group=None):
        name = payload.get("name")
        members = payload.get("members")
        avatar = payload.get("avatar")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or "@" in name:
            raise RegistryError("Escribe un nombre visible de hasta 80 caracteres, sin dirección de correo.")
        if (not isinstance(members, list) or not 2 <= len(members) <= 80
                or not all(isinstance(item, str) for item in members)
                or len(set(members)) != len(members)):
            raise RegistryError("Selecciona entre dos y ochenta identidades distintas.")
        if avatar is not None and (not isinstance(avatar, str) or avatar not in members):
            raise RegistryError("Elige como foto una de las identidades seleccionadas.")
        with closing(self.stats.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            contacts = self.contacts(db)
            if set(members) - contacts.keys() or avatar and not contacts[avatar]["avatar"]:
                raise RegistryError("Alguna identidad o foto seleccionada ya no está disponible.")
            existing = dict(db.execute("SELECT identity, group_id FROM managed_members"))
            if any(identity in existing and existing[identity] != group for identity in members):
                raise RegistryError("Alguna identidad pertenece a otro grupo. Edítalo o deshazlo primero.", 409)
            if group:
                if not db.execute("UPDATE managed_authors SET name=?,avatar_identity=? WHERE id=?",
                                  (name.strip(), avatar, group)).rowcount:
                    raise RegistryError("Esa agrupación ya no existe.", 404)
                db.execute("DELETE FROM managed_members WHERE group_id=?", (group,))
            else:
                group = uuid.uuid4().hex[:24]
                db.execute("INSERT INTO managed_authors VALUES (?, ?, ?)", (group, name.strip(), avatar))
            db.executemany("INSERT INTO managed_members VALUES (?, ?)", [(identity, group) for identity in members])
            self.bump(db)
            return group

    @staticmethod
    def bump(db):
        revision = str(time.time_ns())
        db.execute("INSERT OR REPLACE INTO meta VALUES ('avatar_revision', ?)", (revision,))

    def remove(self, group):
        with closing(self.stats.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM managed_authors WHERE id=?", (group,)).rowcount:
                raise RegistryError("Esa agrupación ya no existe.", 404)
            db.execute("DELETE FROM managed_members WHERE group_id=?", (group,))
            self.bump(db)
