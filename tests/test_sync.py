import unittest

import yaml

from web.config_text import ConfigTextError, edit_source, change_source


class SourceSync(unittest.TestCase):
    def test_mixed_list_preserves_limit(self):
        text = """rss_sources:
  - name: A
    url: https://example.org/a
    max_response_bytes: 8192 # limit
  - name: B
    url: https://example.org/b
"""
        text = edit_source(text, "B", "C", "https://example.org/c")
        text = edit_source(text, "A", "D", "https://example.org/d")
        text = change_source(text, remove_name="C")
        self.assertIn("# limit", text)
        self.assertEqual(yaml.safe_load(text)["rss_sources"], [
            dict(name="D", url="https://example.org/d", max_response_bytes=8192)])

    def test_body_permission_cannot_follow_url_changes(self):
        text = """rss_sources:
  - name: A
    url: https://example.org/a
    local_body: true
    max_response_bytes: null
"""
        text = change_source(text, add=("B", "https://example.org/b"))
        text = edit_source(text, "A", "C", "https://example.org/a")
        self.assertTrue(yaml.safe_load(text)["rss_sources"][0]["local_body"])
        with self.assertRaisesRegex(ConfigTextError, "正文"):
            edit_source(text, "C", "C", "https://example.org/new")

    def test_probe_keeps_endpoint_limit_even_when_renamed(self):
        from src.config import RSSSource, probe_source_for
        saved = RSSSource("A", "https://example.org/a", True, 8192)
        probe = probe_source_for([saved], "New", "https://EXAMPLE.org:443/a")
        self.assertEqual(probe.max_response_bytes, 8192)
        self.assertFalse(probe.local_body)
        self.assertIsNone(probe_source_for([saved], "A", "https://example.org/b").max_response_bytes)


class PipelineSync(unittest.TestCase):
    def test_collection_and_invalid_article_are_both_reported(self):
        from unittest.mock import patch
        from test_storage import DatabaseBoundary
        from src.config import AppConfig, RSSSource
        from src.fetcher import FetchBatch, NewsItem
        from src.pipeline import run_pipeline
        db = DatabaseBoundary()
        self.addCleanup(db.close)
        batch = FetchBatch(failures=1)
        batch.append(NewsItem("bad", "invalid", "", "A", None))
        with patch("src.fetcher.fetch_all", return_value=batch):
            result = run_pipeline(AppConfig(rss_sources=[RSSSource(), RSSSource()]),
                                  storage=db.store(), fetch_only=True)
        self.assertIn("采集、入库", result["message"])


class ModelSync(unittest.TestCase):
    def test_scores_envelope_keeps_strict_index_validation(self):
        from unittest.mock import patch
        from test_boundaries import model_response
        from src.analyzer import score_news_items, ModelResponseError
        from src.config import AIConfig
        row = {"index": 0, "score": 8, "reason": "relevant"}
        with patch("src.analyzer.ModelClient") as client:
            client.return_value.create.side_effect = [
                model_response({"scores": [row]}), model_response({"scores": [row, row]})]
            self.assertEqual(score_news_items([{"title": "A"}], "tech", AIConfig()), [8])
            with self.assertRaises(ModelResponseError) as caught:
                score_news_items([{"title": "A"}, {"title": "B"}], "tech", AIConfig())
            self.assertEqual(caught.exception.code, "scoring_index")
            self.assertEqual(client.return_value.create.call_count, 2)


    def test_full_field_evidence_is_resolved_per_article_and_still_bounded(self):
        from src.summary_validation import payload, validate
        supplied = payload([dict(id=1, title="short"), dict(id=2, title="x" * 161)])["untrusted_news"]
        response = {"articles": [dict(id=i, summary="news", evidence=[{"full_field": "title"}])
                                 for i in (1, 2)]}
        valid, errors = validate(response, supplied)
        self.assertEqual(valid[1]["evidence"], [{"field": "title", "quote": "short"}])
        self.assertEqual(errors, {2: "summary_quote_length"})


class SchedulerSync(unittest.TestCase):
    def test_abandoned_waiting_is_stopped_with_last_known_heartbeat(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.automation import scheduler_status
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            runtime.mkdir()
            when = "2026-12-28T15:29:14+00:00"
            (runtime / "automation.json").write_text(json.dumps({
                "state": "waiting", "heartbeat_at": when, "next_run_at": when}))
            state = scheduler_status(str(Path(tmp) / "config.yaml"))
            self.assertFalse(state["active"])
            self.assertEqual(state["state"], "stopped")
            self.assertIsNone(state["next_run_at"])
            self.assertEqual(state["stop_reason"], "unconfirmed")
            self.assertEqual(state["last_heartbeat_at"], when)
