from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.config import AIConfig
from src.usage import reserve, finish, totals


class BudgetTests(unittest.TestCase):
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
