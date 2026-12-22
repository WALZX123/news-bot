"""Workspace-scoped topic snapshots and optimistic revision checks."""
from datetime import datetime, timezone
import json


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS research (
            id INTEGER PRIMARY KEY, workspace TEXT NOT NULL, revision INTEGER NOT NULL,
            updated TEXT NOT NULL, payload TEXT NOT NULL)""")


class TopicConflict(Exception):
    pass


class InvalidSnapshot(Exception):
    pass


def validate_snapshot(data):
    def text_fields(record, *fields):
        if not all(isinstance(record[field], str) for field in fields):
            raise ValueError

    text_fields(data, "title", "stage", "keyword", "notes")
    if not isinstance(data["items"], list):
        raise ValueError
    for entry in data["items"]:
        # Older evidence predates attribution fields. Normalize in memory only.
        entry.setdefault("origin", "")
        entry.setdefault("source_type", "未知")
        text_fields(entry, "origin", "source_type", "revision", "claim", "quote", "verdict")
        article = entry["article"]
        text_fields(article, "revision", "title", "summary", "source")
        if type(article["id"]) is not int or article["id"] != entry["news_id"] or article["revision"] != entry["revision"]:
            raise ValueError
        if article["url"] is not None and not isinstance(article["url"], str):
            raise ValueError
        for field in ("published_at", "created_at"):
            if article.get(field) is not None:
                datetime.fromisoformat(article[field])


def decode(row):
    try:
        data = json.loads(row["payload"])
        validate_snapshot(data)
        return data
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise InvalidSnapshot(row["id"]) from None


class TopicStore:
    def __init__(self, connect, workspace):
        self.connect = connect
        self.workspace = workspace

    def list_topics(self):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM research WHERE workspace=? ORDER BY updated DESC,id DESC",
                              (self.workspace,))
            return [dict(decode(row), id=row["id"], revision=row["revision"],
                         updated=row["updated"]) for row in rows]

    def persist_topic(self, identifier, revision, data):
        payload = json.dumps(data, ensure_ascii=False)
        stamp = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            if identifier is None:
                identifier = db.execute("INSERT INTO research(workspace,revision,updated,payload) VALUES(?,1,?,?)",
                                        (self.workspace, stamp, payload)).lastrowid
                version = 1
            else:
                changed = db.execute("""UPDATE research SET revision=revision+1,updated=?,payload=?
                    WHERE workspace=? AND id=? AND revision=?""",
                    (stamp, payload, self.workspace, identifier, revision))
                if not changed.rowcount:
                    raise TopicConflict(identifier)
                version = revision + 1
        return dict(data, id=identifier, revision=version, updated=stamp)

    def saved_research(self, identifier, version):
        # Never trust a snapshot supplied by the browser. Keep original editorial evidence stable.
        with self.connect() as db:
            row = db.execute("SELECT id,payload FROM research WHERE id=? AND workspace=? AND revision=?",
                             (identifier, self.workspace, version)).fetchone()
        if not row:
            raise TopicConflict(identifier)
        return decode(row)
