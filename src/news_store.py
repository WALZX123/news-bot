"""News ingestion, candidate reads and read-only period sampling."""
import hashlib
from datetime import timedelta

from .storage_values import db_time, json_ready, utc


def _insert(cur, url, title, summary, source, published_at, notified, now):
    if not isinstance(url, str) or len(url) > 2048 or not isinstance(source, str) or len(source) > 128:
        raise ValueError("News URL/source exceeds storage limits")
    cur.execute("INSERT INTO news_items "
                "(url_hash,url,title,summary,source,published_at,notified,processing_state,created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE url_hash=url_hash",
                (hashlib.sha256(url.encode()).hexdigest(), url, title[:512], summary, source,
                 db_time(published_at) if published_at else None, int(notified),
                 "sent" if notified else "pending", db_time(now)))
    return cur.rowcount == 1


def _period_count(cur, start, end):
    cur.execute("SELECT COUNT(*) AS total FROM news_items WHERE COALESCE(published_at,created_at)>=%s "
                "AND COALESCE(published_at,created_at)<%s", (start, end))
    return cur.fetchone()["total"]


class NewsStore:
    def __init__(self, cursor):
        self.cursor = cursor

    def save_news(self, url, title, summary, source, published_at=None, notified=False, *, now=None):
        with self.cursor(write=True) as cur:
            return _insert(cur, url, title, summary, source, published_at, notified, now)

    def ingest_news(self, items, *, now=None):
        with self.cursor(write=True) as cur:
            return sum(_insert(cur, item.url, item.title, item.summary, item.source,
                               item.published_at, False, now) for item in items)

    def filter_new_urls(self, urls):
        urls = list(dict.fromkeys(urls))
        if not urls:
            return []
        existing = set()
        with self.cursor(dictionary=True) as cur:
            for offset in range(0, len(urls), 500):
                hashes = [hashlib.sha256(u.encode()).hexdigest() for u in urls[offset:offset+500]]
                cur.execute('SELECT url_hash FROM news_items WHERE url_hash IN (' +
                            ','.join(['%s'] * len(hashes)) + ')', hashes)
                existing.update(r['url_hash'] for r in cur.fetchall())
        return [u for u in urls if hashlib.sha256(u.encode()).hexdigest() not in existing]

    def is_duplicate(self, url):
        return not self.filter_new_urls([url])

    def get_pending_news(self, limit=1000):
        with self.cursor(dictionary=True) as cur:
            cur.execute("SELECT * FROM news_items WHERE processing_state='pending' ORDER BY id LIMIT %s",
                        (min(max(int(limit), 1), 1000),))
            rows = cur.fetchall()
            if limit != 1000 or len(rows) < 1000:
                return rows
            cur.execute("SELECT * FROM news_items WHERE processing_state='pending' ORDER BY id DESC LIMIT 500")
            return rows[:500] + list(reversed(cur.fetchall()))

    def skip_news(self, ids, reason):
        if ids:
            with self.cursor(write=True) as cur:
                cur.execute("UPDATE news_items SET processing_state='skipped',skip_reason=%s "
                            "WHERE processing_state='pending' AND id IN (" + ','.join(['%s'] * len(ids)) + ')',
                            [reason[:64]] + list(ids))

    def get_batched_titles(self):
        with self.cursor(dictionary=True) as cur:
            cur.execute("SELECT title FROM news_items WHERE processing_state='batched'")
            return [row["title"] for row in cur.fetchall()]

    def get_recent_sent_titles(self, now=None):
        with self.cursor(dictionary=True) as cur:
            cur.execute("SELECT title FROM news_items WHERE processing_state='sent' AND created_at >= %s",
                        (db_time(utc(now)-timedelta(days=7)),))
            return [row['title'] for row in cur.fetchall()]

    def get_unnotified_count(self):
        with self.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM news_items WHERE processing_state IN ('pending','batched')")
            return cur.fetchone()[0]

    def get_first_news_time(self):
        with self.cursor() as cur:
            cur.execute('SELECT MIN(COALESCE(published_at,created_at)) FROM news_items')
            row = cur.fetchone()
            return utc(row[0]) if row and row[0] is not None else None

    def period_sample(self, start_date, end_date, limit=2000, *, minimum=0):
        """Count and sample within one read transaction, ordered by time then ID."""
        start, end = db_time(start_date), db_time(end_date)
        limit = min(max(1, int(limit)), 2000)
        with self.cursor(dictionary=True, snapshot=True) as cur:
            count = _period_count(cur, start, end)
            if count < minimum:
                return count, []
            sql = ('SELECT id,title,url,summary,source,published_at,created_at FROM news_items '
                   'WHERE COALESCE(published_at,created_at)>=%s AND COALESCE(published_at,created_at)<%s '
                   'ORDER BY COALESCE(published_at,created_at),id')
            if count <= limit:
                cur.execute(sql + ' LIMIT %s', (start, end, limit))
                return count, json_ready(cur.fetchall())
            positions = [1+round(i*(count-1)/(limit-1)) for i in range(limit)] if limit>1 else [1+count//2]
            cur.execute('SELECT id,title,url,summary,source,published_at,created_at FROM '
                        '(SELECT id,title,url,summary,source,published_at,created_at, '
                        'ROW_NUMBER() OVER (ORDER BY COALESCE(published_at,created_at),id) AS rownum '
                        'FROM news_items WHERE COALESCE(published_at,created_at)>=%s '
                        'AND COALESCE(published_at,created_at)<%s) AS numbered '
                        'WHERE rownum IN (' + ','.join(['%s']*len(positions)) + ') ORDER BY rownum',
                        [start,end]+positions)
            return count, json_ready(cur.fetchall())

    def count_news_for_period(self, start_date, end_date):
        with self.cursor(dictionary=True) as cur:
            return _period_count(cur, db_time(start_date), db_time(end_date))

    def get_news_for_period(self, start_date, end_date, limit=2000):
        return self.period_sample(start_date, end_date, limit)[1]
