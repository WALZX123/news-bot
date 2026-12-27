"""Feed excerpts and opt-in local reading text. Never requests an article page."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3

LIMIT = 60000


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "div", "li", "blockquote", "h1", "h2", "h3", "article"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.cdata_elem:
            self.parts.append(data)


def feed_excerpt(entry):
    """Only explicit feed summaries may enter the news and analysis pipeline."""
    # feedparser copies content into summary without creating summary_detail.
    detail = entry.get("summary_detail") or {}
    if entry.get("content") and "value" not in detail:
        return ""
    value = detail.get("value", entry.get("summary") or entry.get("description") or "")
    if detail.get("type") == "text/markdown":
        detail = {"type": "text/plain"}
    result = extract({"summary": value, "summary_detail": detail})
    return " ".join(result[1].split())[:500] if result else ""


def extract(entry):
    choices = []
    for kind, part in [("content", item) for item in entry.get("content", [])] + [
        ("summary", {"value": entry.get("summary") or entry.get("description", ""),
                     "type": entry.get("summary_detail", {}).get("type", "text/html")})
    ]:
        mime = part.get("type", "text/html")
        if mime not in {"text/plain", "text/html", "application/xhtml+xml"}:
            continue
        text = part.get("value", "")
        if mime != "text/plain":
            parser = _Text()
            try:
                parser.feed(text)
                parser.close()
            except (AssertionError, ValueError):
                continue
            text = "".join(parser.parts)
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if text:
            choices.append((kind, text[:LIMIT], len(text) > LIMIT))
    return max(choices, key=lambda x: len(x[1]), default=None)


def _path(cfg):
    return Path(cfg.config_path).parent / "runtime" / "article-content.sqlite3"


def _key(cfg, feed, url, title):
    db = cfg.mysql
    fields = [db.host, db.port, db.database, feed.name, feed.url, url, title[:512]]
    return sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def supplement(cfg, storage, candidates):
    """Match by indexed URL hash, then exact URL, title and source. Never insert news."""
    if not candidates:
        return 0
    indexed = {}
    for feed, url, title, body in candidates:
        if feed.local_body and feed in cfg.rss_sources and body:
            indexed.setdefault(sha256(url.encode()).hexdigest(), []).append((feed,url,title,body))
    if not indexed:
        return 0
    matches = []
    keys = list(indexed)
    with storage.cursor(dictionary=True) as cur:
        for start in range(0, len(keys), 250):
            batch = keys[start:start+250]
            slots = ",".join(["%s"] * len(batch))
            cur.execute(f"SELECT url_hash,url,title,source,summary FROM news_items WHERE url_hash IN ({slots})",
                        tuple(batch))
            for row in cur.fetchall():
                for feed,url,title,(kind,text,cut) in indexed[row["url_hash"]]:
                    if (url,title[:512],feed.name) != (row["url"],row["title"],row["source"]):
                        continue
                    if len(text) > len(row["summary"] or ""):
                        matches.append((_key(cfg,feed,url,title),kind,text,cut,datetime.now(timezone.utc).isoformat()))
    if not matches:
        return 0
    path = _path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS contents (
            key TEXT PRIMARY KEY, kind TEXT, body TEXT, truncated INTEGER, saved TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS expired (key TEXT PRIMARY KEY)")
        db.executemany("""INSERT INTO contents SELECT ?,?,?,?,? WHERE NOT EXISTS
            (SELECT 1 FROM expired WHERE key=?)
            ON CONFLICT(key) DO UPDATE SET kind=excluded.kind,body=excluded.body,
            truncated=excluded.truncated,saved=excluded.saved
            WHERE length(excluded.body)>length(contents.body)""", [(*m,m[0]) for m in matches])
        return db.total_changes


def _snapshot(db, key, row):
    result = db.execute("SELECT kind,body,truncated,saved FROM contents WHERE key=?", (key,)).fetchone()
    if not result or len(result[1]) <= len(row["summary"] or ""):
        return None
    version = sha256(json.dumps([key, *result], ensure_ascii=False).encode()).hexdigest()
    return dict(kind=result[0], text=result[1], truncated=bool(result[2]), saved=result[3], version=version)


def lookup(cfg, row):
    feed = next((s for s in cfg.rss_sources if s.name == row["source"] and s.local_body), None)
    path = _path(cfg)
    if not feed or not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        return _snapshot(db, _key(cfg, feed, row["url"], row["title"]), row)


def expire(cfg, row, version):
    """Remove the cached copy and prevent the same item being imported again."""
    path = _path(cfg)
    feed = next((s for s in cfg.rss_sources if s.name == row["source"] and s.local_body), None)
    if not feed or not path.exists():
        return False
    key = _key(cfg, feed, row["url"], row["title"])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = _snapshot(db, key, row)
        if not current or current["version"] != version:
            return False
        db.execute("CREATE TABLE IF NOT EXISTS expired (key TEXT PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO expired VALUES (?)", (key,))
        return bool(db.execute("DELETE FROM contents WHERE key=?", (key,)).rowcount)
