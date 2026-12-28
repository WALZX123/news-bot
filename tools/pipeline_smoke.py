"""Two passes through the production pipeline on a disposable MySQL database."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from unittest.mock import patch

import requests

from src.config import AIConfig, AppConfig, DingTalkConfig, PushTimeWindow, RSSSource
from src.pipeline import run_pipeline
from src.storage import Storage


@contextmanager
def local_feed():
    # Two distinct feed endpoints mirror the same story without bypassing feed cooldowns.
    rss = b"""<rss version="2.0"><channel><title>Wire</title>
        <item><title>Launch</title><link>https://example.org/launch</link>
        <description><![CDATA[<p>Launch</p><p>on Monday.</p>]]></description></item>
        </channel></rss>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            robots = self.path == "/robots.txt"
            body = b"User-agent: *\nAllow: /\n" if robots else rss
            self.send_response(200)
            self.send_header("Content-Type", "text/plain" if robots else "application/rss+xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def verify_replay(mysql, root, *, timeout):
    store = Storage.initialize(mysql)
    config = AppConfig(mysql=mysql, config_path=str(root / mysql.database / "config.yaml"),
                       ai=AIConfig(api_key="fixture", base_url="https://model.invalid/v1"), dingtalk=DingTalkConfig("https://example.invalid/hook"),
                       push_time_window=PushTimeWindow(0, 24), allow_private_rss_hosts=["127.0.0.1"])
    for period in ("weekly", "monthly", "quarterly", "yearly"):
        setattr(config.reports, period, False)
    output = dict(headline="Daily", sentiment="中性", categories={}, trends=[], controversies=[],
                  deep_reads=[], data_highlights=[], top8=[dict(rank=1, title="Launch", importance="高",
                  summary="Launch on Monday.", evidence_ids=["n0"], url="https://wrong.invalid/")])
    with local_feed() as base, patch("src.model_api.httpx.Client.post") as model, patch("src.sender.requests.post") as post:
        model.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps(output)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }
        if timeout:
            post.side_effect = requests.ReadTimeout("fixture")
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"errcode": 0}
        for index in range(2):
            config.rss_sources = [RSSSource("wire", f"{base}/feed-{index}")]
            result = run_pipeline(config, storage=store)
            assert result["fetched"] == 1 and result["inserted"] == 1 - index, result
            assert result["sent"] == (0 if timeout else 1 - index), result
            if timeout and index == 0:
                assert result["status"] == "partial", result
                # Check before the next cycle can recover an unfinished POST.
                with store.cursor() as cursor:
                    cursor.execute("SELECT b.status,a.status FROM delivery_batches b "
                                   "JOIN delivery_attempts a ON a.batch_id=b.id")
                    assert cursor.fetchall() == [("unknown", "unknown")]
                    cursor.execute("SELECT notified FROM news_items")
                    assert cursor.fetchall() == [(0,)]
            else:
                assert result["errors"] == 0, result
        if timeout:
            batch, = store.list_unknown_batches()
            store.reconcile_unknown(batch["id"], "confirmed-sent", "fixture receipt")
            assert not store.list_unknown_batches()
        model.assert_called_once()
        assert "Launch on Monday." in model.call_args.kwargs["json"]["messages"][-1]["content"]
        post.assert_called_once()
        message = post.call_args.kwargs["json"]["markdown"]["text"]
        assert "https://example.org/launch" in message and "wrong.invalid" not in message
        assert "Launch on Monday." in message
        with store.cursor() as cursor:
            cursor.execute("SELECT summary,notified,processing_state FROM news_items")
            assert cursor.fetchall() == [("Launch on Monday.", 1, "sent")]
            cursor.execute("SELECT COUNT(*) FROM sent_logs")
            assert cursor.fetchone()[0] == 1
            cursor.execute("SELECT status FROM delivery_batches")
            assert cursor.fetchall() == [("sent",)]
    outcome = "timeout reconciled" if timeout else "acknowledged"
    print(f"RSS replay ({outcome}): one insert, one model call, one POST OK")
