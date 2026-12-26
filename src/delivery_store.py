"""Delivery batches, attempts and receipts. No outbound requests."""
import json
import uuid
from datetime import timedelta

from .storage_values import db_time, json_ready, utc


def _receipt_snapshot(raw):
    try:
        analysis = json.loads(raw)
        if not isinstance(analysis, dict):
            raise ValueError
        payload = analysis.get("_delivery")
        if not isinstance(payload, dict) or not isinstance(payload.get("markdown"), str) or not payload["markdown"].strip():
            raise ValueError
        mode = analysis.get("_publication_mode", "automatic")
        if mode not in ("manual", "automatic") or payload.get("mode", mode) != mode:
            raise ValueError
        # Legacy automatic snapshots carry selection metadata, manual ones carry a mode.
        if "mode" not in payload and mode == "automatic" and not analysis.get("_selection"):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise RuntimeError("delivery.invalid_analysis: verify stored batch before retry or reconciliation") from None
    return analysis


class DeliveryStore:
    def __init__(self, cursor, receipt_lock):
        self.receipt_lock = receipt_lock
        self.cursor = cursor

    def create_batch(self, ids, now=None, *, manual_id=None, analysis=None, selection=None):
        batch = manual_id or str(uuid.uuid4())
        status = 'manual_ready' if manual_id else 'analyzing'
        serialized = json.dumps(json_ready(analysis), ensure_ascii=False) if analysis else None
        if selection is not None and not manual_id and analysis is None:
            serialized = json.dumps({"_pending_selection": selection})
        with self.cursor(write=True) as cur:
            cur.execute('INSERT INTO delivery_batches '
                        '(id,status,news_count,created_at,updated_at,analysis_text) VALUES (%s,%s,%s,%s,%s,%s)',
                        (batch, status, len(ids), db_time(now), db_time(now), serialized))
            for news_id in ids:
                cur.execute('INSERT INTO batch_items (batch_id,news_id) VALUES (%s,%s)', (batch, news_id))
                cur.execute("UPDATE news_items SET processing_state='batched',batch_id=%s "
                            "WHERE id=%s AND (processing_state='pending' OR "
                            "(%s=1 AND processing_state='skipped' AND batch_id IS NULL AND COALESCE(skip_reason,'') NOT LIKE %s))",
                            (batch, news_id, int(bool(manual_id)), "operator_archived:%"))
                if cur.rowcount != 1:
                    raise RuntimeError('Candidate was already claimed')
        return self.get_batch(batch)

    def get_batch(self, batch_id):
        with self.cursor(dictionary=True) as cur:
            cur.execute('SELECT * FROM delivery_batches WHERE id=%s', (batch_id,))
            batch = cur.fetchone()
            if batch:
                cur.execute('SELECT n.* FROM news_items n JOIN batch_items b ON n.id=b.news_id '
                            'WHERE b.batch_id=%s ORDER BY n.id', (batch_id,))
                batch['items'] = cur.fetchall()
                batch['analysis'] = json.loads(batch['analysis_text']) if batch['analysis_text'] else None
                if batch['status'] in ('analyzing','analysis_failed') and batch['analysis']:
                    if '_pending_selection' in batch['analysis']:
                        batch['selection'] = batch['analysis']['_pending_selection']
                        batch['analysis'] = None
            return batch

    def get_retry_batch(self, *, now=None, lease_seconds=300):
        clock = utc(now)
        with self.cursor(dictionary=True) as cur:
            cur.execute("""SELECT b.id FROM delivery_batches b
                LEFT JOIN (SELECT batch_id, COUNT(*) AS failures FROM delivery_attempts
                           WHERE status='failed' GROUP BY batch_id) a ON a.batch_id=b.id
                WHERE b.status='ready' OR (b.status='analyzing' AND b.updated_at<%s)
                   OR (b.status='analysis_failed' AND (
                       (b.error_code IN ('analysis_failed','analysis_failed_1') AND b.updated_at<=%s)
                       OR (b.error_code='analysis_failed_2' AND b.updated_at<=%s)))
                   OR (b.status='send_failed' AND (
                       b.error_code='manual_reconciliation'
                       OR (COALESCE(a.failures,0)<2 AND b.updated_at<=%s)
                       OR (a.failures=2 AND b.updated_at<=%s)))
                ORDER BY b.created_at,b.id LIMIT 1""",
                tuple(db_time(clock-timedelta(seconds=seconds)) for seconds in
                      (lease_seconds, 300, 1200, 300, 1200)))
            row = cur.fetchone()
        return self.get_batch(row['id']) if row else None

    def retry_should_yield(self, batch_id):
        with self.cursor() as cur:
            cur.execute("SELECT id FROM delivery_batches ORDER BY updated_at DESC,id DESC LIMIT 1")
            latest = cur.fetchone()
            return bool(latest and latest[0] == batch_id)

    def resize_analysis_batch(self, batch_id, keep_ids, now=None):
        """Repack an unsent oversized batch; unselected rows remain pending."""
        keep_ids=list(dict.fromkeys(keep_ids))
        with self.cursor(write=True) as cur:
            cur.execute('SELECT status,analysis_text,error_code FROM delivery_batches WHERE id=%s', (batch_id,))
            row=cur.fetchone()
            if not row or row[0] not in ('analyzing','analysis_failed') or (row[1] and '_pending_selection' not in json.loads(row[1])):
                raise RuntimeError('Only unanalyzed batches may be resized')
            cur.execute('SELECT news_id FROM batch_items WHERE batch_id=%s', (batch_id,))
            original={r[0] for r in cur.fetchall()}
            if not set(keep_ids)<=original:
                raise ValueError('Replacement batch IDs must be a subset')
            released=original-set(keep_ids)
            for news_id in released:
                cur.execute("UPDATE news_items SET processing_state='pending',batch_id=NULL "
                            "WHERE id=%s AND batch_id=%s AND processing_state='batched'", (news_id,batch_id))
                cur.execute('DELETE FROM batch_items WHERE batch_id=%s AND news_id=%s', (batch_id,news_id))
            cur.execute("UPDATE delivery_batches SET news_count=%s,status=%s,error_code=%s,updated_at=%s "
                        "WHERE id=%s AND status IN ('analyzing','analysis_failed')",
                        (len(keep_ids), row[0] if keep_ids else 'canceled',
                         row[2] if keep_ids else 'repacked_budget',db_time(now),batch_id))
            if cur.rowcount!=1:
                raise RuntimeError('Batch changed while resizing')
        return self.get_batch(batch_id) if keep_ids else None

    def set_batch_analysis(self, batch_id, analysis, now=None, *, included_ids=None):
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE delivery_batches SET status='ready',analysis_text=%s,error_code='',updated_at=%s "
                        "WHERE id=%s AND status IN ('analyzing','analysis_failed')",
                        (json.dumps(json_ready(analysis), ensure_ascii=False), db_time(now), batch_id))
            if cur.rowcount != 1:
                raise RuntimeError('Analysis worker no longer owns an eligible batch')
            if included_ids is not None:
                cur.execute('SELECT news_id FROM batch_items WHERE batch_id=%s', (batch_id,))
                claimed = {row[0] for row in cur.fetchall()}
                visible = set(included_ids)
                if not visible or not visible <= claimed:
                    raise ValueError('Published articles must be a non-empty subset of the batch')
                for news_id in claimed - visible:
                    cur.execute("UPDATE news_items SET processing_state='pending',batch_id=NULL "
                                "WHERE id=%s AND batch_id=%s AND processing_state='batched'", (news_id, batch_id))
                    if cur.rowcount != 1:
                        raise RuntimeError('A batch article changed before it could be released')
                    cur.execute('DELETE FROM batch_items WHERE batch_id=%s AND news_id=%s', (batch_id, news_id))
                cur.execute('UPDATE delivery_batches SET news_count=%s WHERE id=%s', (len(visible), batch_id))

    def fail_analysis(self, batch_id, now=None):
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE delivery_batches SET status='analysis_failed',error_code=CASE error_code "
                        "WHEN 'analysis_failed' THEN 'analysis_failed_2' WHEN 'analysis_failed_1' THEN 'analysis_failed_2' "
                        "WHEN 'analysis_failed_2' THEN 'analysis_failed_3' WHEN 'analysis_failed_3' THEN 'analysis_failed_3' "
                        "ELSE 'analysis_failed_1' END,"
                        "updated_at=%s WHERE id=%s AND status IN ('analyzing','analysis_failed')", (db_time(now), batch_id))

    def begin_delivery(self, batch_id, now=None, *, manual=False):
        from .sender import delivery_payload
        attempt = str(uuid.uuid4())
        with self.cursor(write=True) as cur:
            eligible = ('manual_ready', 'manual_send_failed') if manual else ('ready', 'send_failed')
            cur.execute("SELECT analysis_text,news_count FROM delivery_batches WHERE id=%s AND status IN (%s,%s)",
                        (batch_id, *eligible))
            row = cur.fetchone()
            if not row:
                raise RuntimeError('Batch is not eligible for sending')
            analysis = json.loads(row[0])
            mode = "manual" if manual else "automatic"
            if analysis.get("_publication_mode", "automatic") != mode:
                raise RuntimeError("delivery.invalid_analysis: inconsistent publication mode")
            analysis['_delivery'] = dict(delivery_payload(analysis, row[1]), mode=mode)
            cur.execute("UPDATE delivery_batches SET status='sending',updated_at=%s,analysis_text=%s "
                        "WHERE id=%s AND status IN (%s,%s)",
                        (db_time(now), json.dumps(analysis, ensure_ascii=False), batch_id, *eligible))
            if cur.rowcount != 1:
                raise RuntimeError('Batch is not eligible for sending')
            cur.execute('INSERT INTO delivery_attempts (id,batch_id,status,started_at) VALUES (%s,%s,%s,%s)',
                        (attempt, batch_id, 'started', db_time(now)))
        return attempt

    def finish_delivery(self, batch_id, attempt_id, status, *, now=None, manual=False):
        if status not in ('succeeded', 'failed', 'unknown'):
            raise ValueError('Invalid delivery outcome')
        batch_status = {'succeeded':'sent', 'failed':'send_failed', 'unknown':'unknown'}[status]
        with self.cursor(write=True) as cur:
            cur.execute("SELECT status FROM delivery_attempts WHERE id=%s AND batch_id=%s",
                        (attempt_id,batch_id))
            active = cur.fetchone()
            if not active or active[0] != 'started':
                raise RuntimeError('Delivery attempt is not active for this batch')
            if status == "failed":
                cur.execute("SELECT analysis_text FROM delivery_batches WHERE id=%s FOR UPDATE", (batch_id,))
                snapshot = _receipt_snapshot(cur.fetchone()[0])
                # Never downgrade a manual attempt to an automatic retry.
                if manual or snapshot.get("_publication_mode") == "manual":
                    batch_status = "manual_send_failed"
            cur.execute("UPDATE delivery_batches SET status=%s,error_code=%s,updated_at=%s "
                        "WHERE id=%s AND status='sending'",
                        (batch_status, '' if status=='succeeded' else status, db_time(now), batch_id))
            if cur.rowcount != 1:
                raise RuntimeError('Delivery outcome already recorded')
            cur.execute('UPDATE delivery_attempts SET status=%s,error_code=%s,finished_at=%s WHERE id=%s',
                        (status, '' if status=='succeeded' else status, db_time(now), attempt_id))
            if status == 'succeeded':
                cur.execute('UPDATE news_items SET notified=1,processing_state=%s WHERE batch_id=%s', ('sent', batch_id))
                cur.execute('SELECT analysis_text,news_count FROM delivery_batches WHERE id=%s', (batch_id,))
                row = cur.fetchone()
                analysis = json.loads(row[0])
                cur.execute('INSERT INTO sent_logs (sent_at,news_count,analysis_text,sentiment,batch_id) '
                            'VALUES (%s,%s,%s,%s,%s)',
                            (db_time(now), row[1], row[0], str(analysis.get('sentiment',''))[:255], batch_id))

    def recover_inflight(self, now=None):
        # Only under pipeline_lock, so any sending record belongs to a dead run.
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE delivery_batches SET status='unknown',error_code='interrupted_send',updated_at=%s "
                        "WHERE status='sending'", (db_time(now),))
            cur.execute("UPDATE delivery_attempts SET status='unknown',error_code='interrupted_send',finished_at=%s "
                        "WHERE status='started'", (db_time(now),))

    def log_sent(self, news_count, analysis_text, sentiment=''):
        with self.cursor(write=True) as cur:
            cur.execute('INSERT INTO sent_logs (sent_at,news_count,analysis_text,sentiment) VALUES (%s,%s,%s,%s)',
                        (db_time(), news_count, analysis_text, sentiment[:255]))

    def get_last_sentiment(self):
        with self.cursor() as cur:
            cur.execute("SELECT sentiment FROM sent_logs WHERE sentiment!='' ORDER BY sent_at DESC LIMIT 1")
            row = cur.fetchone()
            return row[0] if row else ''

    def mark_all_notified(self):
        raise RuntimeError('Bulk acknowledgement removed; acknowledge an explicit delivery batch')

    def list_unknown_batches(self, limit=100):
        # Limit batches before joining articles. Receipt lookup must work even
        # when the analysis payload cannot be decoded.
        batches = {}
        with self.cursor(dictionary=True) as cur:
            cur.execute("""SELECT b.*, i.news_id FROM (
                SELECT id,status,news_count,error_code,created_at,updated_at
                FROM delivery_batches WHERE status IN ('unknown','sending')
                ORDER BY created_at,id LIMIT %s
            ) AS b LEFT JOIN batch_items AS i ON i.batch_id=b.id
            ORDER BY b.created_at,b.id,i.news_id""", (min(max(int(limit), 1), 100),))
            for row in cur.fetchall():
                news_id = row.pop("news_id")
                batch = batches.setdefault(row["id"], row)
                ids = batch.setdefault("news_ids", [])
                if news_id is not None:
                    ids.append(news_id)
        return json_ready(list(batches.values()))

    def reconcile_unknown(self, batch_id, outcome, receipt_note):
        """Record an operator's external receipt check, without sending anything."""
        if outcome not in ('confirmed-sent','confirmed-not-sent'):
            raise ValueError('An explicit confirmed delivery outcome is required')
        if not isinstance(receipt_note,str) or not 3<=len(receipt_note.strip())<=500:
            raise ValueError('Provide a receipt reference or verification note (3-500 characters)')
        with self.receipt_lock():
            self.recover_inflight()
            return self._record_receipt(batch_id, outcome, receipt_note)

    def _record_receipt(self, batch_id, outcome, receipt_note):
        with self.cursor(write=True) as cur:
            cur.execute('SELECT status,analysis_text,news_count FROM delivery_batches WHERE id=%s FOR UPDATE',(batch_id,))
            row=cur.fetchone()
            if not row or row[0]!='unknown':
                raise RuntimeError('Only an unknown batch can be reconciled')
            analysis = _receipt_snapshot(row[1])
            analysis['_delivery_reconciliation']={'outcome':outcome,'receipt_note':receipt_note.strip(),'at':utc().isoformat()}
            text=json.dumps(analysis,ensure_ascii=False)
            retry_status = 'manual_send_failed' if analysis.get('_publication_mode') == 'manual' else 'send_failed'
            status='sent' if outcome=='confirmed-sent' else retry_status
            cur.execute("UPDATE delivery_batches SET status=%s,analysis_text=%s,error_code='manual_reconciliation',updated_at=%s WHERE id=%s AND status='unknown'",
                        (status,text,db_time(),batch_id))
            if cur.rowcount!=1:
                raise RuntimeError('Batch changed during reconciliation')
            if outcome=='confirmed-sent':
                cur.execute("UPDATE news_items SET notified=1,processing_state='sent' WHERE batch_id=%s",(batch_id,))
                cur.execute('INSERT INTO sent_logs (sent_at,news_count,analysis_text,sentiment,batch_id) VALUES (%s,%s,%s,%s,%s)',
                            (db_time(),row[2],text,str(analysis.get('sentiment',''))[:255],batch_id))
            cur.execute('INSERT INTO delivery_attempts (id,batch_id,status,error_code,started_at,finished_at) VALUES (%s,%s,%s,%s,%s,%s)',
                        (str(uuid.uuid4()),batch_id,'reconciled_sent' if status=='sent' else 'reconciled_not_sent','manual_reconciliation',db_time(),db_time()))
        return {'batch_id':batch_id,'status':status,'sent_now':0,'message':'已保存人工核对结果；此命令没有发送消息'}
