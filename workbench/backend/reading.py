"""Workspace reading marks. The caller owns the connection and transaction."""
import json
import sqlite3
from typing import Literal


class Reading:
    def __init__(self, db: sqlite3.Connection, workspace: str):
        self.db = db
        self.workspace = workspace

    @staticmethod
    def initialize(db: sqlite3.Connection):
        db.execute("""CREATE TABLE IF NOT EXISTS reading (
            workspace TEXT NOT NULL, article INTEGER NOT NULL, seen INTEGER DEFAULT 0,
            favorite INTEGER DEFAULT 0, PRIMARY KEY(workspace, article))""")

    def mark(self, ids: list[int], field: Literal["seen", "favorite"], value: bool):
        if field not in ("seen", "favorite"):
            raise ValueError("Invalid reading field")
        self.db.executemany(f"""INSERT INTO reading(workspace,article,{field}) VALUES (?,?,?)
            ON CONFLICT(workspace,article) DO UPDATE SET {field}=excluded.{field}""",
                            [(self.workspace, i, value) for i in set(ids)])

    def flags(self, ids: list[int]) -> dict[int, dict[str, bool]]:
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self.db.execute(
            f"SELECT article,seen,favorite FROM reading WHERE workspace=? AND article IN ({marks})",
            (self.workspace, *ids))
        return {i: {"seen": bool(seen), "favorite": bool(fav)} for i, seen, fav in rows}

    def favorites(self, *, unread: bool) -> list[int]:
        rows = self.db.execute("""SELECT article FROM reading
            WHERE workspace=? AND favorite=1 AND (?=0 OR seen=0) ORDER BY article""", (self.workspace, unread))
        return [row[0] for row in rows]

    def seen_ids(self) -> list[int]:
        rows = self.db.execute("SELECT article FROM reading WHERE workspace=? AND seen=1 ORDER BY article",
                               (self.workspace,))
        return [row[0] for row in rows]


def filter_clause(ids, favorites):
    """Build a MySQL 8 predicate with bounded parameters, even for large histories."""
    operator = "IN" if favorites else "NOT IN"
    if not ids:
        return ("FALSE" if favorites else "TRUE"), ()
    if len(ids) <= 256:
        return f"id {operator} (" + ",".join(["%s"] * len(ids)) + ")", tuple(ids)
    # Consecutive read history often compresses to a few inclusive ranges.
    ranges = []
    for value in ids:
        if ranges and ranges[-1][1] + 1 == value:
            ranges[-1][1] = value
        else:
            ranges.append([value, value])
            if len(ranges) > 32:
                table = "JSON_TABLE(%s, '$[*]' COLUMNS(article BIGINT PATH '$')) AS marks"
                return f"id {operator} (SELECT article FROM {table})", (json.dumps(ids, separators=(",", ":")),)
    where = " OR ".join(["id BETWEEN %s AND %s"] * len(ranges))
    return ("" if favorites else "NOT ") + "(" + where + ")", tuple(v for pair in ranges for v in pair)
