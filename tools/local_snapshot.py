"""Backup or restore local SQLite stores to a NEW directory, including WAL state."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

STORES = ("runtime/editorial.sqlite3", "runtime/model-usage.sqlite3", "runtime/source-health.sqlite3",
          "workbench/runtime/drafts.sqlite3")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(source, destination, restore=False):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    expected = json.loads((source / "manifest.json").read_text(encoding="utf-8")) if restore else {}
    entries = [name for name in STORES if (source / name).is_file()]
    if not entries or (restore and set(entries) != set(expected)):
        raise ValueError("Missing SQLite stores or mismatched manifest")
    if restore and any(digest(source / name) != expected[name] or
                       any(Path(str(source/name)+suffix).exists() for suffix in ("-wal", "-journal"))
                       for name in entries):
        raise ValueError("Snapshot changed after backup")
    destination.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for name in entries:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect((source / name).as_uri()+"?mode=ro", uri=True)) as db, closing(sqlite3.connect(target)) as out:
            db.backup(out)
            if out.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Invalid database: " + name)
        hashes[name] = digest(target)
    (destination / "manifest.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")
    return hashes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    print("Verified stores:", *snapshot(args.source, args.destination, args.restore))
