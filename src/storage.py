"""MySQL repository; DDL is an explicit administrative operation only.

Instants are UTC; MySQL DATETIME stores naive UTC. Legacy records survive
additive migrations. Interrupted sends require reconciliation, never auto-resend.
"""
import hashlib
import json
import logging
import re
import uuid
import threading
from contextlib import contextmanager
from datetime import timedelta
import mysql.connector
from mysql.connector import pooling
from .config import MySQLConfig
from .storage_values import UTC, db_time, json_ready, utc  # compatibility exports
from .news_store import NewsStore
from .delivery_store import DeliveryStore
from .job_store import JobStore
from .report_store import ReportStore

logger = logging.getLogger('news_bot.storage')
CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS news_items (
 id INT AUTO_INCREMENT PRIMARY KEY, url_hash VARCHAR(64) NOT NULL UNIQUE,
 url VARCHAR(2048) NOT NULL, title VARCHAR(512) DEFAULT '', summary TEXT,
 source VARCHAR(128) DEFAULT '', published_at DATETIME NULL,
 notified TINYINT(1) NOT NULL DEFAULT 0,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 processing_state VARCHAR(24) NOT NULL DEFAULT 'pending',
 skip_reason VARCHAR(64) DEFAULT '', batch_id VARCHAR(36) NULL,
 INDEX idx_created_at(created_at), INDEX idx_pending(processing_state, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS sent_logs (
 id INT AUTO_INCREMENT PRIMARY KEY, sent_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 news_count INT NOT NULL DEFAULT 0, analysis_text LONGTEXT, sentiment VARCHAR(255) DEFAULT '',
 batch_id VARCHAR(36) NULL, UNIQUE KEY uq_sent_batch(batch_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS reports (
 id INT AUTO_INCREMENT PRIMARY KEY, report_type VARCHAR(16) NOT NULL,
 period_start DATE NOT NULL, period_end DATE NOT NULL, title VARCHAR(256) DEFAULT '',
 content LONGTEXT, news_count INT NOT NULL DEFAULT 0,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 INDEX idx_report_type(report_type), INDEX idx_period(period_start,period_end)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS delivery_batches (
 id VARCHAR(36) PRIMARY KEY, status VARCHAR(24) NOT NULL,
 analysis_text LONGTEXT NULL, news_count INT NOT NULL DEFAULT 0,
 error_code VARCHAR(64) DEFAULT '', created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS batch_items (
 batch_id VARCHAR(36) NOT NULL, news_id INT NOT NULL,
 PRIMARY KEY(batch_id,news_id), UNIQUE KEY uq_news_batch(news_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS delivery_attempts (
 id VARCHAR(36) PRIMARY KEY, batch_id VARCHAR(36) NOT NULL,
 status VARCHAR(24) NOT NULL, error_code VARCHAR(64) DEFAULT '',
 started_at DATETIME NOT NULL, finished_at DATETIME NULL, INDEX idx_attempt_batch(batch_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS report_periods (
 report_type VARCHAR(16) NOT NULL, period_start DATE NOT NULL,
 period_end DATE NOT NULL, status VARCHAR(24) NOT NULL,
 report_id INT NULL, error_code VARCHAR(64) DEFAULT '', updated_at DATETIME NOT NULL,
 PRIMARY KEY(report_type,period_start,period_end)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS task_jobs (
 id VARCHAR(36) PRIMARY KEY, kind VARCHAR(24) NOT NULL,
 status VARCHAR(24) NOT NULL, result_text LONGTEXT NULL,
 created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, INDEX idx_job_status(status,updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""


@contextmanager
def connection_cursor(conn, dictionary=False, write=False):
    cursor = None
    try:
        cursor = conn.cursor(dictionary=dictionary)
        yield cursor
        if write:
            conn.commit()
    except BaseException:
        if write:
            try:
                conn.rollback()
            except Exception:
                logger.error('Database rollback failed')
        raise
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            conn.close()


class Storage:
    def __init__(self, config: MySQLConfig, *, connection_factory=None):
        self.config = config
        self.delivery = DeliveryStore(self.cursor, self._receipt_lock)
        self.jobs = JobStore(self.cursor, self.pipeline_lock)
        self.news = NewsStore(self.cursor)
        self.reports = ReportStore(self.cursor)
        self._factory = connection_factory
        self._local = threading.local()
        self._lock_namespace = 'newsbot:' + hashlib.sha256(
            f'{config.host}:{config.port}/{config.database}'.encode()).hexdigest()[:40]
        self._pool = None
        if connection_factory is None:
            self._pool = pooling.MySQLConnectionPool(
                pool_name='newsbot_' + uuid.uuid4().hex[:12], pool_size=5,
                pool_reset_session=True, host=config.host, port=config.port,
                user=config.user, password=config.password, database=config.database,
                charset=config.charset, autocommit=False, use_pure=True,
                time_zone='+00:00', connection_timeout=10)

    def _get_connection(self):
        return self._factory() if self._factory else self._pool.get_connection()

    @contextmanager
    def cursor(self, *, dictionary=False, write=False, snapshot=False):
        if snapshot and write:
            raise ValueError("A snapshot is read-only")
        conn = self._get_connection()
        with connection_cursor(conn, dictionary, write) as cur:
            if snapshot:
                conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
            yield cur

    @classmethod
    def initialize(cls, config, *, legacy_timezone=None):
        if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', config.database):
            raise ValueError('Invalid MySQL database identifier')
        conn = mysql.connector.connect(host=config.host, port=config.port,
            user=config.user, password=config.password, charset=config.charset,
            use_pure=True, connection_timeout=10, time_zone='+00:00')
        with connection_cursor(conn, write=True) as cur:
            cur.execute(f'CREATE DATABASE IF NOT EXISTS `{config.database}` '
                        'CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
        store = cls(config)
        with store.pipeline_lock() as running, store.pipeline_lock('schema') as acquired:
            if not running:
                raise RuntimeError('Cannot migrate while a pipeline is running')
            if not acquired:
                raise RuntimeError('Database migration is already running')
            from .migrations import prepare_legacy_timezone, finalize_legacy_timezone
            prepare_legacy_timezone(store,legacy_timezone)
            store._init_tables()
            finalize_legacy_timezone(store)
        return store

    def _init_tables(self):
        with self.cursor(write=True) as cur:
            for sql in CREATE_TABLES_SQL.split(';'):
                if sql.strip():
                    cur.execute(sql.strip())
            added_state = self._add_column_if_missing(cur, 'news_items', 'processing_state',
                                                      "VARCHAR(24) NOT NULL DEFAULT 'pending'")
            self._add_column_if_missing(cur, 'news_items', 'notified', 'TINYINT(1) NOT NULL DEFAULT 0')
            self._add_column_if_missing(cur, 'news_items', 'skip_reason', "VARCHAR(64) DEFAULT ''")
            self._add_column_if_missing(cur, 'news_items', 'batch_id', 'VARCHAR(36) NULL')
            self._add_column_if_missing(cur, 'sent_logs', 'sentiment', "VARCHAR(255) DEFAULT ''")
            self._add_column_if_missing(cur, 'sent_logs', 'batch_id', 'VARCHAR(36) NULL')
            cur.execute("UPDATE news_items SET processing_state='sent' WHERE notified=1 AND processing_state='pending'")
            self._add_index(cur, 'news_items', 'idx_pending', '(processing_state,id)')
            self._add_index(cur, 'sent_logs', 'uq_sent_batch', '(batch_id)', unique=True)
            # Unique ledger preserves all legacy report rows, even duplicates.
            cur.execute("INSERT IGNORE INTO report_periods "
                        "(report_type,period_start,period_end,status,report_id,updated_at) "
                        "SELECT report_type,period_start,period_end,'succeeded',MIN(id),UTC_TIMESTAMP() "
                        "FROM reports GROUP BY report_type,period_start,period_end")

    @staticmethod
    def _add_column_if_missing(cur, table, column, definition):
        cur.execute('SELECT COUNT(*) FROM information_schema.columns '
                    'WHERE table_schema=DATABASE() AND table_name=%s AND column_name=%s', (table, column))
        if cur.fetchone()[0]:
            return False
        cur.execute(f'ALTER TABLE `{table}` ADD COLUMN `{column}` {definition}')
        return True

    @staticmethod
    def _add_index(cur, table, name, columns, unique=False):
        cur.execute('SELECT COUNT(*) FROM information_schema.statistics '
                    'WHERE table_schema=DATABASE() AND table_name=%s AND index_name=%s', (table, name))
        if not cur.fetchone()[0]:
            cur.execute(f'ALTER TABLE `{table}` ADD {"UNIQUE " if unique else ""}INDEX `{name}` {columns}')

    @contextmanager
    def pipeline_lock(self, purpose='pipeline'):
        conn, cur, acquired = self._get_connection(), None, False
        try:
            cur = conn.cursor()
            cur.execute('SELECT GET_LOCK(%s, 0)', (self._lock_namespace + ':' + purpose,))
            acquired = cur.fetchone()[0] == 1
            if acquired:
                owners = getattr(self._local, 'owners', {})
                owners[purpose] = (cur, self._lock_namespace + ':' + purpose)
                self._local.owners = owners
            yield acquired
        finally:
            getattr(self._local, 'owners', {}).pop(purpose, None)
            try:
                if acquired and cur is not None:
                    try:
                        cur.execute('SELECT RELEASE_LOCK(%s)', (self._lock_namespace + ':' + purpose,))
                        cur.fetchone()
                    except Exception:
                        logger.error('Pipeline lock connection was lost; no automatic reconnect')
            finally:
                try:
                    if cur is not None:
                        cur.close()
                finally:
                    conn.close()

    def assert_pipeline_lock(self, purpose='pipeline'):
        owner = getattr(self._local, 'owners', {}).get(purpose)
        if owner is None:
            raise RuntimeError('Pipeline lock is required')
        cur, name = owner
        cur.execute('SELECT IS_USED_LOCK(%s) = CONNECTION_ID()', (name,))
        row = cur.fetchone()
        if not row or row[0] != 1:
            raise RuntimeError('Pipeline lock ownership was lost')

    def save_news(self, url, title, summary, source, published_at=None, notified=False, *, now=None):
        return self.news.save_news(url, title, summary, source, published_at, notified, now=now)

    def ingest_news(self, items, *, now=None):
        return self.news.ingest_news(items, now=now)

    def filter_new_urls(self, urls):
        return self.news.filter_new_urls(urls)

    def is_duplicate(self, url):
        return self.news.is_duplicate(url)

    def get_pending_news(self, limit=1000):
        return self.news.get_pending_news(limit)

    def skip_news(self, ids, reason):
        return self.news.skip_news(ids, reason)

    def get_batched_titles(self):
        return self.news.get_batched_titles()

    def get_recent_sent_titles(self, now=None):
        return self.news.get_recent_sent_titles(now)

    def get_unnotified_count(self):
        return self.news.get_unnotified_count()

    def get_first_news_time(self):
        return self.news.get_first_news_time()

    def period_sample(self, start_date, end_date, limit=2000, *, minimum=0):
        return self.news.period_sample(start_date, end_date, limit, minimum=minimum)

    def count_news_for_period(self, start_date, end_date):
        return self.news.count_news_for_period(start_date, end_date)

    def get_news_for_period(self, start_date, end_date, limit=2000):
        return self.news.get_news_for_period(start_date, end_date, limit)

    def create_batch(self, ids, now=None, *, manual_id=None, analysis=None, selection=None):
        return self.delivery.create_batch(ids, now, manual_id=manual_id, analysis=analysis, selection=selection)

    def get_batch(self, batch_id):
        return self.delivery.get_batch(batch_id)

    def get_retry_batch(self, *, now=None, lease_seconds=300):
        return self.delivery.get_retry_batch(now=now, lease_seconds=lease_seconds)

    def retry_should_yield(self, batch_id):
        return self.delivery.retry_should_yield(batch_id)

    def resize_analysis_batch(self, batch_id, keep_ids, now=None):
        return self.delivery.resize_analysis_batch(batch_id, keep_ids, now)

    def set_batch_analysis(self, batch_id, analysis, now=None, *, included_ids=None):
        return self.delivery.set_batch_analysis(batch_id, analysis, now, included_ids=included_ids)

    def fail_analysis(self, batch_id, now=None):
        return self.delivery.fail_analysis(batch_id, now)

    def begin_delivery(self, batch_id, now=None, *, manual=False):
        return self.delivery.begin_delivery(batch_id, now, manual=manual)

    def finish_delivery(self, batch_id, attempt_id, status, *, now=None, manual=False):
        return self.delivery.finish_delivery(batch_id, attempt_id, status, now=now, manual=manual)

    def recover_inflight(self, now=None):
        return self.delivery.recover_inflight(now)

    def log_sent(self, news_count, analysis_text, sentiment=''):
        return self.delivery.log_sent(news_count, analysis_text, sentiment)

    def get_last_sentiment(self):
        return self.delivery.get_last_sentiment()

    def mark_all_notified(self):
        return self.delivery.mark_all_notified()

    def get_last_report_date(self, report_type):
        return self.reports.get_last_report_date(report_type)

    def get_completed_report_periods(self, report_type):
        return self.reports.get_completed_report_periods(report_type)

    def available_period(self, report_type, start, end, now, lease_seconds):
        return self.reports.available_period(report_type, start, end, now, lease_seconds)

    def get_report_period(self, report_type, start, end):
        return self.reports.get_report_period(report_type, start, end)

    def claim_report(self, report_type, start, end, now=None, *, lease_seconds=300):
        return self.reports.claim_report(report_type, start, end, now, lease_seconds=lease_seconds)

    def fail_report(self, report_type, start, end, now=None, *, error_code='report_failed'):
        return self.reports.fail_report(report_type, start, end, now, error_code=error_code)

    def save_report(self, report_type, period_start, period_end, title, content, news_count, *, now=None):
        return self.reports.save_report(report_type, period_start, period_end, title, content, news_count, now=now)

    def cleanup_old(self, days=400, *, now=None):
        if days<400:
            raise ValueError('Retention must cover at least 400 days')
        cutoff = db_time(utc(now)-timedelta(days=days))
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM news_items WHERE created_at<%s AND processing_state IN ('sent','skipped') "
                        "AND (batch_id IS NULL OR batch_id IN (SELECT id FROM delivery_batches WHERE status='sent'))", (cutoff,))
            deleted = cur.rowcount
            cur.execute("DELETE FROM task_jobs WHERE updated_at<%s AND status NOT IN ('queued','running')", (cutoff,))
            return deleted

    def recover_jobs(self, *, now=None):
        return self.jobs.recover_jobs(now=now)

    def create_job(self, kind, *, now=None):
        return self.jobs.create_job(kind, now=now)

    def update_job(self, job_id, status, result=None):
        return self.jobs.update_job(job_id, status, result)

    def get_job(self, job_id):
        return self.jobs.get_job(job_id)

    def list_unknown_batches(self, limit=100):
        return self.delivery.list_unknown_batches(limit)

    def reconcile_unknown(self, batch_id, outcome, receipt_note):
        return self.delivery.reconcile_unknown(batch_id, outcome, receipt_note)

    @contextmanager
    def _receipt_lock(self):
        with self.pipeline_lock() as acquired:
            if not acquired:
                raise RuntimeError('Wait for the running pipeline before reconciliation')
            self.ensure_runtime_ready()
            self.assert_pipeline_lock()
            yield

    def check_database(self):
        """Read-only schema/receipt summary; no collection or migration."""
        required = {'news_items':{'processing_state','skip_reason','batch_id'},
                    'sent_logs':{'batch_id'}, 'delivery_batches':{'status','analysis_text'},
                    'batch_items':{'batch_id','news_id'}, 'delivery_attempts':{'status'},
                    'report_periods':{'status','period_start','period_end'}, 'task_jobs':{'status','result_text'}}
        missing, counts = [], {}
        with self.cursor() as cur:
            for table, columns in required.items():
                cur.execute('SELECT column_name FROM information_schema.columns '
                            'WHERE table_schema=DATABASE() AND table_name=%s', (table,))
                actual = {row[0] for row in cur.fetchall()}
                missing.extend(f'{table}.{column}' for column in sorted(columns-actual))
                if actual:
                    cur.execute(f'SELECT COUNT(*) FROM `{table}`')
                    counts[table] = cur.fetchone()[0]
        try:
            self.ensure_runtime_ready()
        except (ValueError,RuntimeError):
            missing.append('legacy_timezone_migration_incomplete')
        return {'ready':not missing,'missing':missing,'counts':counts,
                'unknown_batches':self.list_unknown_batches() if not missing else []}

    def ensure_runtime_ready(self):
        with self.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
                        "AND table_name='schema_meta'")
            if not cur.fetchone()[0]:
                return
            cur.execute('SELECT meta_value FROM schema_meta WHERE meta_key=%s',('legacy_timezone_v1',))
            row=cur.fetchone()
            if row:
                state=json.loads(row[0])
                if not isinstance(state,dict) or state.get('status')!='converted':
                    raise RuntimeError('Legacy timezone migration incomplete; rerun --init-db')
