"""Bounded RSS collection with pinned addresses and durable source health.

Each source runs in a killable child including DNS, headers, streaming and XML
parsing. The parent enforces a shared deadline. RSS connects directly rather
than using environment proxies that could re-resolve a checked hostname.
"""
import calendar
from contextlib import closing
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import html
import http.client
import logging
import multiprocessing
import os
from pathlib import Path
import re
import socket
import sqlite3
import time
from urllib.parse import urljoin, urlsplit

import feedparser
from .config import RSSSource
from .url_safety import UnsafeURLError, normalize_http_url, resolve_network_addresses

logger = logging.getLogger('news_bot.fetcher')
from .rss_policy import Deferred, permit, retry_seconds

USER_AGENT = 'NewsBot/1.1 (RSS-only; Personal-Learning)'
_rounds = 0


class FetchError(RuntimeError):
    """Safe category-only failure, without a URL or credential."""

    def __init__(self, message, *, code="rss_failed"):
        super().__init__(message)
        self.code = code


class FetchBatch(list):
    """A compatible article list with the observed source failure count."""
    def __init__(self, items=(), *, failures=0, failed_sources=()):
        super().__init__(items)
        self.failures = failures
        self.failed_sources = list(failed_sources)
        self.bodies = []


def _health_path(path=None):
    if path or os.environ.get('NEWS_BOT_HEALTH_DB'):
        return Path(path or os.environ['NEWS_BOT_HEALTH_DB']).resolve()
    configured = os.environ.get('NEWS_BOT_CONFIG')
    root = Path(configured).resolve().parent if configured else Path(__file__).resolve().parents[1]
    return root / 'runtime' / 'source-health.sqlite3'


def get_source_health(health_path=None):
    path = _health_path(health_path)
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_health'").fetchone():
            return {}
        result = {row['name']: dict(row) for row in conn.execute('SELECT * FROM source_health')}
        for data in result.values():
            data.pop('name')
            # Earlier versions overwrote the last observation with a local wait.
            if data["last_error"] in COOLDOWNS:
                data.update(last_error="", last_attempt=None, returned=None, entries=None)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='source_filters'").fetchone():
            for row in conn.execute("SELECT * FROM source_filters"):
                data = result.get(row["name"])
                if data and data["last_attempt"] == row["observed"]:
                    data["filters"] = {k: row[k] for k in FILTER_KEYS if row[k]}
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='source_daily'").fetchone():
            return result
        today = datetime.now(BEIJING).date()
        for row in conn.execute('SELECT * FROM source_daily WHERE day BETWEEN ? AND ?',
                                ((today-timedelta(days=29)).isoformat(), today.isoformat())):
            data = result.get(row['name'])
            if data is None:
                continue
            age = (today - datetime.fromisoformat(row['day']).date()).days
            for days in (1, 7, 30):
                if age < days:
                    period = data.setdefault('periods', {}).setdefault(str(days), dict(attempts=0, ok=0, ms=0, empty=0, returned=0))
                    for key in period:
                        period[key] += row[key]
            if row['last_ok']:
                data['last_ok'] = max(data.get('last_ok', ''), row['last_ok'])
        return result


BEIJING = timezone(timedelta(hours=8))


FILTER_KEYS = ("expired", "future", "invalid_url", "untitled", "duplicate", "unscanned")
COOLDOWNS = {"feed_cooldown", "site_cooldown"}


def _write_health(records, health_path):
    path = _health_path(health_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    totals, daily, filters = [], [], []
    for source, metrics, now in records:
        if metrics["error"] in COOLDOWNS:
            continue
        counts = metrics.get("filters", {})
        filters.append((source.name, now.isoformat(), *(counts.get(k, 0) for k in FILTER_KEYS)))
        success = int(not metrics['error'])
        empty = int(success and metrics['parsed'] and not metrics['entries'])
        count = len(metrics['items'])
        totals.append((source.name, success, 1-success, empty, int(metrics['requested']),
                       int(metrics['parsed']), metrics['error'], now.isoformat(), count, metrics['entries']))
        daily.append((source.name, now.astimezone(BEIJING).date().isoformat(), 1, success,
                      metrics['elapsed_ms'], empty, count, now.isoformat() if success else ''))
    with closing(sqlite3.connect(path, timeout=2)) as conn, conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS source_health (
            name TEXT PRIMARY KEY, success INTEGER NOT NULL, fail INTEGER NOT NULL,
            empty INTEGER NOT NULL, request_success INTEGER NOT NULL, parse_success INTEGER NOT NULL,
            last_error TEXT NOT NULL, last_attempt TEXT NOT NULL, returned INTEGER NOT NULL,
            entries INTEGER NOT NULL)''')
        conn.executemany('''INSERT INTO source_health VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET success=success+excluded.success,
            fail=fail+excluded.fail, empty=empty+excluded.empty,
            request_success=request_success+excluded.request_success,
            parse_success=parse_success+excluded.parse_success,
            last_error=excluded.last_error, last_attempt=excluded.last_attempt,
            returned=excluded.returned, entries=excluded.entries''',
            totals)
        conn.execute("""CREATE TABLE IF NOT EXISTS source_filters (
            name TEXT PRIMARY KEY, observed TEXT, expired INTEGER, future INTEGER,
            invalid_url INTEGER, untitled INTEGER, duplicate INTEGER, unscanned INTEGER)""")
        conn.executemany("INSERT OR REPLACE INTO source_filters VALUES (?,?,?,?,?,?,?,?)", filters)
        conn.execute('''CREATE TABLE IF NOT EXISTS source_daily (
            name TEXT, day TEXT, attempts INTEGER, ok INTEGER, ms INTEGER, empty INTEGER,
            returned INTEGER, last_ok TEXT, PRIMARY KEY(day,name))''')
        conn.executemany('''INSERT INTO source_daily VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(day,name) DO UPDATE SET attempts=attempts+1, ok=ok+excluded.ok,
            ms=ms+excluded.ms, empty=empty+excluded.empty, returned=returned+excluded.returned,
            last_ok=MAX(last_ok,excluded.last_ok)''', daily)
        conn.execute('DELETE FROM source_daily WHERE day < ?',
                     ((datetime.now(BEIJING).date()-timedelta(days=89)).isoformat(),))


@dataclass
class NewsItem:
    title: str
    url: str
    summary: str
    source: str
    published_at: datetime | None = None
    source_count: int = 1
    source_weight: int = 1
    interest_score: int = 5

    def to_dict(self):
        return {'title': self.title, 'url': self.url, 'summary': self.summary, 'source': self.source,
                'published_at': self.published_at.isoformat() if self.published_at else '',
                'source_count': self.source_count}


def _parse_date(struct_time):
    try:
        return datetime.fromtimestamp(calendar.timegm(struct_time), timezone.utc) if struct_time else None
    except (TypeError, ValueError, OverflowError):
        return None


def _utc(now):
    value = now or datetime.now(timezone.utc)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _read_feed(source, timeout, allow_private_hosts, max_response_bytes, deadline, metrics, policy_path):
    url = source.url
    for hop in range(6):
        if time.monotonic() >= deadline:
            raise TimeoutError()
        url, addresses = resolve_network_addresses(url, allow_private_hosts)
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        remaining = max(.01, min(timeout, deadline - time.monotonic()))
        connection_type = http.client.HTTPSConnection if parsed.scheme == 'https' else http.client.HTTPConnection
        connection = connection_type(parsed.hostname, port, timeout=remaining)
        # HTTPSConnection wraps this socket with the original server_hostname,
        # preserving SNI and certificate checks without resolving it again.
        def pinned_connection(address, timeout=remaining, source_address=None, **kwargs):
            for ip in addresses:
                try:
                    return socket.create_connection((ip, port), timeout, source_address)
                except OSError:
                    if ip == addresses[-1]:
                        raise
        connection._create_connection = pinned_connection
        target = parsed.path + ('?' + parsed.query if parsed.query else '')
        headers = {'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'}

        def check_status(response, pause):
            retry = retry_seconds(response.getheader('Retry-After'))
            if response.status in (401, 403, 429, 503) or retry:
                pause[0] = max(pause[0], retry, 86400 if response.status in (401,403) else 3600)
                raise Deferred('server_backoff')

        def robots(pause):
            with closing(connection_type(parsed.hostname, port, timeout=remaining)) as probe:
                probe._create_connection = pinned_connection
                probe.request('GET', '/robots.txt', headers=headers)
                reply = probe.getresponse()
                check_status(reply, pause)
                if reply.status in (404, 410):
                    return ""
                if reply.status != 200 or reply.getheader("Content-Encoding","identity") != "identity":
                    raise Deferred("robots_unavailable")
                data = reply.read(524289)
                if len(data) > 524288 or b"<html" in data.lower():
                    raise Deferred("robots_unavailable")
                try:
                    rules = data.decode("utf-8-sig")
                except UnicodeError:
                    raise Deferred("robots_unavailable") from None
                if rules.strip() and not any(line.strip().lower().startswith("user-agent")
                                             for line in rules.splitlines()) and any(
                        line.partition("#")[0].strip() for line in rules.splitlines()):
                    raise Deferred("robots_unavailable")
                return rules

        with permit(policy_path, parsed, target, deadline, robots) as pause, closing(connection):
            connection.request('GET', target, headers=headers)
            response = connection.getresponse()
            check_status(response, pause)
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader('Location')
                if not location or hop == 5:
                    raise FetchError('redirect')
                destination = urljoin(url, location)
                if destination == url:
                    raise FetchError('redirect')
                url = destination
                continue
            if response.status != 200:
                raise FetchError('http_status')
            metrics['requested'] = True
            content_type = response.getheader('Content-Type', '').split(';', 1)[0].strip().lower()
            if content_type and content_type not in {'application/rss+xml', 'application/atom+xml', 'text/xml',
                    'application/xml', 'application/rdf+xml', 'text/plain', 'application/octet-stream'}:
                raise FetchError('content_type')
            if response.getheader('Content-Encoding', 'identity').lower() not in {'', 'identity'}:
                raise FetchError('content_encoding')
            declared = response.getheader('Content-Length')
            if declared is not None:
                try:
                    if not 0 <= int(declared) <= max_response_bytes:
                        raise FetchError('byte_limit')
                except ValueError:
                    raise FetchError('content_length') from None
            chunks, count = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                chunk = response.read1(min(16384, max_response_bytes - count + 1))
                if not chunk:
                    break
                count += len(chunk)
                if count > max_response_bytes:
                    raise FetchError('byte_limit')
                chunks.append(chunk)
            if declared is not None and count != int(declared):
                raise FetchError('content_length')
            body = b''.join(chunks)
            if b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
                raise FetchError('xml_declaration')
            return feedparser.parse(body)
    raise FetchError('redirect')


def _source_worker(pipe, source, timeout, allow_private_hosts, max_news_age_hours,
                   max_response_bytes, deadline, now, policy_path):
    from .article_content import extract, feed_excerpt

    metrics = dict(requested=False, parsed=False, entries=0, error='', items=[])
    try:
        feed = _read_feed(source, timeout, allow_private_hosts, max_response_bytes, deadline, metrics, policy_path)
        if not feed.version or feed.bozo:
            raise FetchError('invalid_feed')
        metrics.update(parsed=True, entries=len(feed.entries))
        seen = set()
        rejected = metrics["filters"] = Counter()
        for index, entry in enumerate(feed.entries):
            if len(metrics["items"]) >= 10:
                rejected["unscanned"] = len(feed.entries) - index
                break
            title = html.unescape(re.sub(r'<[^>]+>', '', entry.get('title', ''))).strip()[:1000]
            try:
                url = normalize_http_url(entry.get('link', '').strip())
            except UnsafeURLError:
                rejected["invalid_url"] += 1
                continue
            if index < 10 and source.local_body and title:
                body = extract(entry)
                if body:
                    metrics.setdefault("bodies", []).append((source, url, title, body))
            published = _parse_date(entry.get('published_parsed')) or _parse_date(entry.get('updated_parsed'))
            if published and published < now - timedelta(hours=max_news_age_hours):
                rejected["expired"] += 1
                continue
            if published and published > now + timedelta(minutes=5):
                rejected["future"] += 1
                continue
            if not title or url in seen:
                rejected["untitled" if not title else "duplicate"] += 1
                continue
            summary = feed_excerpt(entry)
            metrics['items'].append(NewsItem(title, url, summary, source.name, published))
            seen.add(url)
    except Exception as exc:
        metrics['error'] = ('url_policy' if isinstance(exc, UnsafeURLError) else
                            'timeout' if isinstance(exc, (TimeoutError, socket.timeout)) else
                            str(exc) if isinstance(exc, (Deferred, FetchError)) else 'transport_or_parse')
        metrics['items'] = []
    try:
        pipe.send(metrics)
    finally:
        pipe.close()


def fetch_source(source: RSSSource, timeout=15, *, allow_private_hosts=None,
                 max_news_age_hours=72, max_response_bytes=2097152, task_timeout=120,
                 now=None, health_path=None, _deadline=None, _observations=None, policy_path=None):
    """Fetch one source with a hard deadline; a valid empty feed is successful."""
    if (not isinstance(source, RSSSource) or not isinstance(source.name, str)
            or not source.name.strip() or len(source.name) > 128):
        raise ValueError('RSS source must have a name')
    if source.max_response_bytes is not None:
        max_response_bytes = source.max_response_bytes
    for value, low, high in ((timeout, .01, 120), (task_timeout, .01, 600),
                            (max_news_age_hours, 1, 8760), (max_response_bytes, 1, 10485760)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError('RSS resource limit is invalid')
    now = _utc(now)
    started = time.monotonic()
    deadline = min(_deadline or float('inf'), time.monotonic() + task_timeout)
    metrics = dict(requested=False, parsed=False, entries=0, error='timeout', items=[])
    context = multiprocessing.get_context('spawn')
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_source_worker, args=(send, source, timeout, allow_private_hosts,
        max_news_age_hours, max_response_bytes, deadline, now,
        Path(policy_path) if policy_path else _health_path(health_path).with_name("rss-access.sqlite3")), daemon=True)
    try:
        if time.monotonic() < deadline:
            process.start()
            send.close()
            if receive.poll(max(0, deadline - time.monotonic())):
                try:
                    metrics = receive.recv()
                except EOFError:
                    metrics['error'] = 'worker_failed'
    finally:
        send.close()
        receive.close()
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=.25)
            if process.is_alive():
                process.kill()
                process.join(timeout=.25)
            process.close()
    metrics["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    try:
        if _observations is None:
            _write_health([(source, metrics, now)], health_path)
        else:
            _observations.append((source, metrics, now))
    except (OSError, sqlite3.Error):
        logger.error('RSS source health persistence failed')
        raise FetchError('RSS source health persistence failed', code="health_storage") from None
    if metrics['error']:
        code = metrics['error']
        if code in COOLDOWNS:
            logger.info('RSS source skipped (%s)', code)
            raise FetchError('RSS source skipped: ' + code, code=code)
        logger.warning('RSS source failed (%s)', code)
        raise FetchError('RSS source failed: ' + code, code=code)
    return metrics['items']


def _fetch_single(source, timeout):
    try:
        return fetch_source(source, timeout)
    except FetchError:
        return []


def fetch_all(sources, timeout=15, *, allow_private_hosts=None, max_news_age_hours=72,
              max_response_bytes=2097152, task_timeout=120, now=None, health_path=None):
    global _rounds
    if not sources:
        return FetchBatch()
    if len(sources) > 100:
        raise ValueError('At most 100 RSS sources are allowed')
    deadline = time.monotonic() + task_timeout
    queues = {}
    for index, source in enumerate(sources):
        host = (urlsplit(source.url).hostname or "").rstrip(".").casefold()
        queues.setdefault(host, deque()).append(index)
    ready = deque(queues)
    workers = min(len(ready), 10)
    observations = [[] for _ in sources]
    batches, errors, running = {}, {}, {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while (ready or running) and time.monotonic() < deadline:
            while ready and len(running) < workers:
                host = ready.popleft()
                index = queues[host].popleft()
                future = executor.submit(
                    fetch_source, sources[index], timeout, allow_private_hosts=allow_private_hosts,
                    max_news_age_hours=max_news_age_hours, max_response_bytes=max_response_bytes,
                    task_timeout=task_timeout, now=now, health_path=health_path,
                    _deadline=deadline, _observations=observations[index])
                running[future] = host, index
            done, _ = wait(running, timeout=max(0, deadline-time.monotonic()) + .6,
                           return_when=FIRST_COMPLETED)
            if not done:
                logger.warning("RSS batch deadline exceeded")
                break
            for future in done:
                host, index = running.pop(future)
                if queues[host]:
                    ready.append(host)
                try:
                    batches[index] = future.result()
                except FetchError as error:
                    errors[index] = error.code
    records = [record for slot in observations for record in slot]
    if records:
        try:
            _write_health(records, health_path)
        except (OSError, sqlite3.Error):
            logger.error("RSS health write failed, keeping collected news")
    by_url, source_sets = {}, {}
    for index in sorted(batches):
        for item in batches[index]:
            by_url.setdefault(item.url, item)
            source_sets.setdefault(item.url, set()).add(item.source)
    for url, item in by_url.items():
        item.source_count = len(source_sets[url])
    _rounds += 1
    logger.info('RSS batch completed: %d unique articles', len(by_url))
    if _rounds % 10 == 0:
        try:
            _print_health_report(health_path)
        except (OSError, sqlite3.Error):
            logger.warning("RSS health summary unavailable")
    failures = [{"source": source.name, "code": errors.get(index, "timeout")}
                for index, source in enumerate(sources) if index not in batches]
    result = FetchBatch(by_url.values(), failures=len(failures), failed_sources=failures)
    result.bodies = [body for index in sorted(batches) for _, metrics, _ in observations[index] if not metrics["error"]
                     for body in metrics.get("bodies", [])]
    return result


def _print_health_report(health_path=None):
    health = get_source_health(health_path)
    logger.info('RSS health: %d sources, %d successes, %d failures, %d valid empty feeds',
                len(health), sum(row['success'] for row in health.values()),
                sum(row['fail'] for row in health.values()), sum(row['empty'] for row in health.values()))
