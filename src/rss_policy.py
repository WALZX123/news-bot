"""Cross-process courtesy limits for RSS. No feed URLs or credentials stored."""
from contextlib import closing, contextmanager
from email.utils import parsedate_to_datetime
from hashlib import sha256
import sqlite3
import time
from urllib.parse import unquote

GAP = 3
FEED_INTERVAL = 1800


class Deferred(Exception):
    pass


def retry_seconds(value):
    if not value:
        return 0
    try:
        if value.strip().isdigit():
            return min(int(value.strip()), 10**12)
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, AttributeError):
        return 3600


def check_rules(text, target):
    # Conservative union of generic and NewsBot restrictions. Never let a
    # permissive group override a matched prohibition. Wildcards use prefix.
    agents = []
    directives = False
    gap = GAP
    for raw in text.splitlines():
        line = raw.partition("#")[0].strip()
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if directives:
                agents.clear()
            agents.append(value.lower())
            directives = False
            continue
        if key not in ("allow", "disallow", "crawl-delay", "request-rate"):
            continue
        directives = True
        if not any(a == "*" or a.startswith("newsbot") for a in agents):
            continue
        if key == "disallow" and value:
            prefix = unquote(value.partition("*")[0].rstrip("$"))
            if unquote(target).startswith(prefix):
                raise Deferred("robots_denied")
        if key in ("crawl-delay", "request-rate"):
            try:
                delay = float(value if key == "crawl-delay" else value.split("/")[1])
                if not 0 <= delay < 10**10:
                    raise ValueError()
                gap = max(gap, delay)
            except (IndexError, ValueError):
                raise Deferred("robots_unavailable") from None
    return gap


@contextmanager
def permit(path, parsed, target, deadline, robots):
    host = parsed.hostname.rstrip(".").lower()
    origin = parsed.scheme + "://" + parsed.netloc.lower()
    key = sha256((origin + target).encode()).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=2, isolation_level=None)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS sites(host TEXT PRIMARY KEY, until REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS feeds(id TEXT PRIMARY KEY, until REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS rules(origin TEXT PRIMARY KEY, until REAL, body TEXT)")
        while True:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            if db.execute("SELECT 1 FROM feeds WHERE id=? AND until>?", (key, now)).fetchone():
                raise Deferred("feed_cooldown")
            row = db.execute("SELECT until FROM sites WHERE host=?", (host,)).fetchone()
            wait = row[0] - now if row else 0
            if wait <= 0:
                # A worker killed mid-request leaves a conservative lease.
                db.execute("INSERT OR REPLACE INTO sites VALUES (?,?)",
                           (host, now + max(0, deadline-time.monotonic()) + GAP))
                db.commit()
                break
            db.rollback()
            if wait > 700 or time.monotonic() + min(wait, GAP) >= deadline:
                raise Deferred("site_cooldown")
            time.sleep(min(wait, 1))
        pause = [GAP]
        try:
            row = db.execute("SELECT body FROM rules WHERE origin=? AND until>?", (origin,time.time())).fetchone()
            if not row:
                pause[0] = 3600
                body = robots(pause)
                db.execute("INSERT OR REPLACE INTO rules VALUES (?,?,?)", (origin,time.time()+86400,body))
                pause[0] = GAP
            gap = check_rules(row[0] if row else body, target)
            pause[0] = gap
            if not row:
                if time.monotonic()+gap >= deadline:
                    raise Deferred("site_cooldown")
                time.sleep(gap)
            if time.monotonic() >= deadline:
                raise Deferred("site_cooldown")
            db.execute("DELETE FROM feeds WHERE until<=?", (time.time(),))
            db.execute("INSERT OR REPLACE INTO feeds VALUES (?,?)", (key,time.time()+FEED_INTERVAL))
            db.execute("UPDATE sites SET until=MAX(until,?) WHERE host=?",
                       (time.time()+gap+max(0, deadline-time.monotonic()), host))
            yield pause
        finally:
            db.execute("UPDATE sites SET until=? WHERE host=?", (time.time()+pause[0],host))
