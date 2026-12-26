"""Legacy web task leases, capacity and terminal results."""
import json
import uuid
from datetime import timedelta

from .storage_values import db_time, json_ready, utc


LEASE = timedelta(seconds=900)


class InactiveJob(RuntimeError):
    """A late worker must not overwrite a recovered or terminal task."""


class JobStore:
    def __init__(self, cursor, pipeline_lock):
        self.cursor = cursor
        self.pipeline_lock = pipeline_lock

    def recover_jobs(self, *, now=None):
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE task_jobs SET status='recovery_required',result_text=%s "
                        "WHERE status IN ('queued','running') AND updated_at<%s",
                        (json.dumps({'message':'任务租约已过期，请核对任务及发送批次状态'}), db_time(utc(now)-LEASE)))
            return cur.rowcount

    def create_job(self, kind, *, now=None):
        with self.pipeline_lock('jobs') as acquired:
            if not acquired:
                return None
            self.recover_jobs(now=now)
            with self.cursor(write=True) as cur:
                cur.execute("SELECT COUNT(*) FROM task_jobs WHERE status IN ('queued','running')")
                if cur.fetchone()[0]>=2:
                    return None
                job_id = str(uuid.uuid4())
                cur.execute('INSERT INTO task_jobs (id,kind,status,created_at,updated_at) VALUES (%s,%s,%s,%s,%s)',
                            (job_id, kind[:24], 'queued', db_time(now), db_time(now)))
                return job_id

    def update_job(self, job_id, status, result=None):
        if status not in ('queued','running','succeeded','failed','partial','waiting','busy','skipped','recovery_required'):
            raise ValueError('Invalid job status')
        with self.cursor(write=True) as cur:
            cur.execute("SELECT status,updated_at FROM task_jobs WHERE id=%s FOR UPDATE", (job_id,))
            row = cur.fetchone()
            if not row or row[0] not in ("queued", "running") or utc(row[1]) < utc() - LEASE:
                raise InactiveJob("job.inactive: missing, expired or completed job")
            if row[0] == "running" and status == "queued":
                raise RuntimeError("job.regression: running job cannot be requeued")
            cur.execute('UPDATE task_jobs SET status=%s,result_text=%s,updated_at=%s WHERE id=%s',
                        (status, json.dumps(json_ready(result or {}), ensure_ascii=False), db_time(), job_id))

    def get_job(self, job_id):
        with self.cursor(dictionary=True) as cur:
            cur.execute('SELECT * FROM task_jobs WHERE id=%s', (job_id,))
            row = cur.fetchone()
            if row:
                row = json_ready(row)
                row['result'] = json.loads(row.pop('result_text') or '{}')
                row['message'] = row['result'].get('message','')
            return row
