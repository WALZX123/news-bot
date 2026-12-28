from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from src import analyzer
from src.config import AIConfig
from src.usage import reserve, finish, totals


class BudgetTests(unittest.TestCase):
    def test_bad_model_output_keeps_reported_usage_and_redacts_reason(self):
        cases = [
            ([], "invalid_model_response"),
            ([{"message": {}, "finish_reason": "stop"}], "invalid_model_response"),
            ([{"message": {"content": "bad"}, "finish_reason": "stop"}], "invalid_json"),
            ([{"message": {"content": "{}"}, "finish_reason": "private-value"}], "incomplete_model_output"),
        ]
        for choices, code in cases:
            with self.subTest(code=code), TemporaryDirectory() as tmp, patch("httpx.Client.post") as post:
                cfg = AIConfig(api_key="fixture", _usage_path=str(Path(tmp)/"usage.db"))
                post.return_value.json.return_value = {
                    "choices": choices, "usage": {"prompt_tokens": 60, "completion_tokens": 10}}
                with self.assertRaises(analyzer.ModelResponseError) as caught:
                    analyzer.probe_model(cfg)
                post.assert_called_once()
                self.assertEqual(caught.exception.code, code)
                record, = analyzer.get_model_usage()
                self.assertNotIn("private-value", str(record))
                self.assertEqual(record["error_code"], code)
                row, = totals(cfg)["rows"]
                self.assertEqual((row["actual"], row["reserved"]), (70, 0))

    def test_oversized_token_count_does_not_overflow_ledger(self):
        with TemporaryDirectory() as tmp, patch("httpx.Client.post") as post:
            cfg = AIConfig(api_key="fixture", _usage_path=str(Path(tmp)/"usage.db"))
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2**62 - 1, "completion_tokens": 2**62 - 1}}
            analyzer.probe_model(cfg)
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "end_turn"}],
                "usage": {"prompt_tokens": 60, "completion_tokens": 10}}
            analyzer.probe_model(cfg)
            row, = totals(cfg)["rows"]
            self.assertEqual((row["calls"], row["actual"]), (2, 70))
            self.assertGreater(row["reserved"], 0)
            cfg.daily_token_budget = row["reserved"] + 71
            self.assertTrue(reserve(cfg, "test", 1))

    def test_transport_failures_keep_reservation_without_retry(self):
        for status, code in [(429, "rate_limited"), (500, "provider_error"), (503, "provider_error"), (None, "timeout")]:
            with self.subTest(status=status), TemporaryDirectory() as tmp, patch("httpx.Client.post") as post:
                cfg = AIConfig(api_key="fixture", _usage_path=str(Path(tmp)/"usage.db"))
                if status:
                    post.return_value = httpx.Response(status, request=httpx.Request("POST", "https://example.invalid"))
                else:
                    post.side_effect = httpx.ReadTimeout("fixture")
                with self.assertRaises(analyzer.ModelRequestError) as caught:
                    analyzer.probe_model(cfg)
                self.assertEqual(caught.exception.code, code)
                post.assert_called_once()
                row, = totals(cfg)["rows"]
                self.assertEqual((row["calls"], row["actual"]), (1, 0))
                self.assertGreater(row["reserved"], 0)

    def test_calendar_rollover_and_parallel_reservations(self):
        with TemporaryDirectory() as tmp:
            cfg = AIConfig(_usage_path=str(Path(tmp)/"usage.db"), daily_token_budget=100, monthly_token_budget=150)

            def request(_):
                try:
                    return reserve(cfg, "test", 90)
                except ValueError:
                    return None

            with patch("src.usage.today", return_value="2026-12-30"), ThreadPoolExecutor(4) as pool:
                tickets = [v for v in pool.map(request, range(4)) if v]
                self.assertEqual(len(tickets), 1)
                finish(cfg, tickets[0], {"input_tokens": 60, "output_tokens": 10})
                self.assertEqual(totals(cfg)["rows"][0]["actual"], 70)
            with patch("src.usage.today", return_value="2026-12-31"):
                self.assertIsNone(request(None))
                self.assertTrue(reserve(cfg, "test", 80))
            with patch("src.usage.today", return_value="2027-01-01"):
                self.assertTrue(request(None))
