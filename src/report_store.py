"""Report periods, generation leases and atomic completion."""
from datetime import date, timedelta

from .storage_values import db_time, utc


def occupied(status, updated_at, now, lease_seconds):
    return status == "succeeded" or (
        status == "generating" and utc(updated_at) >= utc(now) - timedelta(seconds=lease_seconds)
    )


class ReportStore:
    def __init__(self, cursor):
        self.cursor = cursor

    def get_last_report_date(self, report_type):
        with self.cursor() as cur:
            cur.execute("SELECT MAX(period_end) FROM report_periods WHERE report_type=%s AND status='succeeded'", (report_type,))
            row = cur.fetchone()
            return row[0] if row else None

    def get_completed_report_periods(self, report_type):
        with self.cursor() as cur:
            cur.execute("SELECT period_start,period_end FROM report_periods "
                        "WHERE report_type=%s AND status='succeeded'", (report_type,))
            return {(date.fromisoformat(str(a)), date.fromisoformat(str(b))) for a,b in cur.fetchall()}

    def get_report_period(self, report_type, start, end):
        with self.cursor(dictionary=True) as cur:
            cur.execute("SELECT status,error_code,report_id FROM report_periods WHERE report_type=%s "
                        "AND period_start=%s AND period_end=%s", (report_type, start, end))
            return cur.fetchone()

    def available_period(self, report_type, start, end, now, lease_seconds):
        """None means occupied, an empty mapping means no prior attempt."""
        with self.cursor(dictionary=True) as cur:
            cur.execute("SELECT status,error_code,updated_at FROM report_periods WHERE report_type=%s "
                        "AND period_start=%s AND period_end=%s", (report_type, start, end))
            row = cur.fetchone()
        if row and occupied(row["status"], row["updated_at"], now, lease_seconds):
            return None
        return row or {}

    def claim_report(self, report_type, start, end, now=None, *, lease_seconds=300):
        with self.cursor(write=True) as cur:
            cur.execute('INSERT IGNORE INTO report_periods '
                        '(report_type,period_start,period_end,status,updated_at) VALUES (%s,%s,%s,%s,%s)',
                        (report_type, start, end, 'generating', db_time(now)))
            if cur.rowcount == 1:
                return True
            cur.execute('SELECT status,updated_at FROM report_periods WHERE report_type=%s AND period_start=%s AND period_end=%s',
                        (report_type, start, end))
            row = cur.fetchone()
            if row and occupied(row[0], row[1], now, lease_seconds):
                return False
            cur.execute("UPDATE report_periods SET status='generating',error_code='',updated_at=%s WHERE report_type=%s "
                        'AND period_start=%s AND period_end=%s', (db_time(now), report_type, start, end))
            return True

    def fail_report(self, report_type, start, end, now=None, *, error_code='report_failed'):
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE report_periods SET status='failed',error_code=%s,updated_at=%s "
                        "WHERE report_type=%s AND period_start=%s AND period_end=%s AND status='generating'",
                        (error_code[:64], db_time(now), report_type, start, end))

    def save_report(self, report_type, period_start, period_end, title, content, news_count, *, now=None):
        with self.cursor(write=True) as cur:
            cur.execute('SELECT status FROM report_periods WHERE report_type=%s AND period_start=%s AND period_end=%s FOR UPDATE',
                        (report_type,period_start,period_end))
            current=cur.fetchone()
            if not current or current[0]!='generating':
                raise RuntimeError('Report period is no longer eligible for completion')
            cur.execute('INSERT INTO reports (report_type,period_start,period_end,title,content,news_count,created_at) '
                        'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                        (report_type, period_start, period_end, title[:256], content, news_count, db_time(now)))
            report_id = cur.lastrowid
            cur.execute("UPDATE report_periods SET status='succeeded',report_id=%s,error_code='',updated_at=%s "
                        'WHERE report_type=%s AND period_start=%s AND period_end=%s',
                        (report_id, db_time(now), report_type, period_start, period_end))
        return report_id
