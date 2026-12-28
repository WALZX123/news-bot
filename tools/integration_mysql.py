"""Exercise production SQL and snapshot restore in a disposable loopback MySQL 8 instance."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import MySQLConfig
from src.storage import Storage
from tools.database_snapshot import connect, snapshot_database, restore_to_new_database


def verify(cfg, root):
    store = Storage.initialize(cfg)
    now = datetime.now(timezone.utc)
    for i in range(2):
        store.save_news("https://example.org/fixture", "Fixture", "body", "wire", now, now=now)
    rows = store.get_pending_news()
    assert len(rows) == 1
    try:
        with store.cursor(write=True) as cur:
            cur.execute("UPDATE news_items SET title='rollback'")
            raise RuntimeError("rollback fixture")
    except RuntimeError as exc:
        assert str(exc) == "rollback fixture"
    assert store.get_pending_news()[0]["title"] == "Fixture"
    with store.pipeline_lock() as owned, Storage(cfg).pipeline_lock() as second:
        assert owned and not second
    batch = store.create_batch([rows[0]["id"]], now, selection=[{"news_id": rows[0]["id"]}])
    store.fail_analysis(batch["id"], now)
    backup = root / "fixture.json"
    result = snapshot_database(cfg, backup)
    restore_to_new_database(cfg, backup, "restored_fixture")
    restored = Storage(replace(cfg, database="restored_fixture")).get_batch(batch["id"])
    assert restored["status"] == "analysis_failed" and restored["items"][0]["title"] == "Fixture"
    assert restored["selection"] == batch["selection"]
    verify_report_storage(Storage(replace(cfg, database="restored_fixture")))
    verify_delivery_storage(Storage(replace(cfg, database="restored_fixture")))
    print("MySQL isolated restore OK", result)


def verify_delivery_storage(store):
    job = store.create_job("fetch")
    store.update_job(job, "running")
    store.update_job(job, "succeeded", {"message": "done"})
    try:
        store.update_job(job, "running")
    except RuntimeError as error:
        assert "job.inactive" in str(error)
    else:
        raise AssertionError("Late heartbeat overwrote completed job")
    assert store.get_job(job)["message"] == "done"

    ids = [row["id"] for row in store.get_pending_news()[:2]]
    batch = store.create_batch(ids)["id"]
    store.set_batch_analysis(batch, {"sentiment": "neutral"})
    attempt = store.begin_delivery(batch)
    store.finish_delivery(batch, attempt, "unknown")
    assert store.list_unknown_batches(1)[0]["news_ids"] == ids
    outcome = store.reconcile_unknown(batch, "confirmed-sent", "isolated fixture receipt")
    assert outcome["sent_now"] == 0 and not store.list_unknown_batches()
    assert store.get_batch(batch)["status"] == "sent"
    with store.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM sent_logs WHERE batch_id=%s", (batch,))
        assert cur.fetchone()[0] == 1
    print("MySQL terminal jobs and receipt reconciliation OK")


def verify_report_storage(store):
    from types import SimpleNamespace

    start = datetime(2001, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=7)
    items = [SimpleNamespace(url=f"https://example.org/report/{i}", title=str(i),
                             source="fixture", published_at=start+timedelta(days=i), summary="")
             for i in range(8)]
    assert store.ingest_news(items) == 8
    assert store.ingest_news(items) == 0
    total, rows = store.period_sample(start, end, limit=3)
    assert total == 7 and [r["title"] for r in rows] == ["0", "3", "6"]
    period = ("weekly", start.date(), end.date())
    assert store.claim_report(*period)
    assert not store.claim_report(*period)
    report_id = store.save_report(*period, "fixture", "{}", total)
    assert store.get_report_period(*period)["report_id"] == report_id
    assert not store.claim_report(*period)
    assert store.get_unnotified_count() == 9
    with store.cursor(snapshot=True) as reader:
        reader.execute("SELECT COUNT(*) FROM news_items")
        before = reader.fetchone()[0]
        assert store.save_news("https://example.org/concurrent", "new", "", "fixture", now=start)
        reader.execute("SELECT COUNT(*) FROM news_items")
        assert reader.fetchone()[0] == before
    assert store.count_news_for_period(start, end) == total + 1
    print("MySQL ingestion, concurrent snapshot, period sample, report lease and completion OK")


def main():
    if not __debug__:
        raise SystemExit("Integration checks require assertions. Disable Python optimization.")
    parser = argparse.ArgumentParser()
    parser.add_argument("mysqld", type=Path)
    parser.add_argument("--bench-reading", action="store_true")
    parser.add_argument("--chrome", type=Path)
    args = parser.parse_args()
    exe = args.mysqld.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="news-mysql-") as tmp:
        root = Path(tmp)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = MySQLConfig(host="127.0.0.1", port=port, user="root",
                          password=secrets.token_hex(24), database="fixture")
        init = root / "init.sql"
        init.write_text(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{cfg.password}';", encoding="ascii")
        cmd = [str(exe), "--no-defaults", f"--datadir={root / 'data'}", "--mysqlx=0", "--skip-log-bin"]
        subprocess.run(cmd + ["--initialize-insecure"], check=True, timeout=90)
        process = subprocess.Popen(cmd + ["--bind-address=127.0.0.1", f"--port={port}", f"--init-file={init}"])
        try:
            for _ in range(80):
                if process.poll() is not None:
                    raise RuntimeError("Temporary server stopped")
                try:
                    connection = connect(cfg)
                except Exception:
                    time.sleep(.25)
                    continue
                with connection.cursor() as cur:
                    cur.execute("SELECT @@datadir")
                    if Path(cur.fetchone()[0]).resolve() != (root / "data").resolve():
                        connection.close()
                        raise RuntimeError("Unexpected MySQL data directory")
                break
            else:
                raise TimeoutError("Temporary server unavailable")
            try:
                verify(cfg, root)
                from tools.pipeline_smoke import verify_replay
                verify_replay(replace(cfg, database="pipeline_fixture"), root, timeout=False)
                verify_replay(replace(cfg, database="timeout_fixture"), root, timeout=True)
                if args.bench_reading:
                    from tools.reading_benchmark import benchmark
                    connection.cursor().execute("USE fixture")
                    benchmark(connection)
                if args.chrome:
                    from browser_smoke import check
                    check(cfg, root, args.chrome.resolve(strict=True))
            finally:
                connection.cursor().execute("SHUTDOWN")
                connection.close()
                process.wait(timeout=25)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
