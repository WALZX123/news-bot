"""Workspace reading marks. The caller owns the connection and transaction."""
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
            WHERE workspace=? AND favorite=1 AND (?=0 OR seen=0)""", (self.workspace, unread))
        return [row[0] for row in rows]

    def seen_ids(self) -> list[int]:
        rows = self.db.execute("SELECT article FROM reading WHERE workspace=? AND seen=1",
                               (self.workspace,))
        return [row[0] for row in rows]
