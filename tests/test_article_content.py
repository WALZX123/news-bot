import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

from src.article_content import LIMIT, expire, extract, lookup, supplement
from src.config import AppConfig, RSSSource
from tools.backfill_content import import_feed


class ContentTest(unittest.TestCase):
    def test_html_and_limit(self):
        body = extract({"summary": "tiny", "content": [{"value": "<p>First</p><script>bad()</script><p>Next</p>"}]})
        self.assertEqual(body, ("content", "First\nNext", False))
        self.assertEqual(extract({"summary": "x" * (LIMIT + 1)}), ("summary", "x" * LIMIT, True))

    def test_history_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = RSSSource("wire", "https://example.org/feed")
            cfg = AppConfig(config_path=str(Path(tmp) / "config.yaml"), rss_sources=[source])
            storage = Mock()
            with self.assertRaisesRegex(ValueError, "permission"):
                import_feed(cfg, storage, "wire", Path(tmp) / "absent")
            url = "https://example.org/news"
            candidates = [(source, url, "story", ("content", "longer", False))]
            self.assertEqual(supplement(cfg, storage, candidates), 0)
            storage.cursor.assert_not_called()
            source.local_body = True
            cur = Mock()
            storage.cursor.return_value = nullcontext(cur)
            row = dict(url=url, source="other", title="story", summary="short")
            def matching_rows():
                return [dict(row, url_hash=cur.execute.call_args.args[1][0])]
            cur.fetchall.side_effect = matching_rows
            self.assertEqual(supplement(cfg, storage, candidates), 0)
            row["source"] = "wire"
            self.assertEqual(supplement(cfg, storage, candidates), 1)
            self.assertEqual(lookup(cfg, row)["text"], "longer")
            source.local_body = False
            self.assertIsNone(lookup(cfg, row))
            source.local_body = True
            version = lookup(cfg, row)["version"]
            updated = [(source, url, "story", ("content", "longer revision", False))]
            self.assertEqual(supplement(cfg, storage, updated), 1)
            self.assertFalse(expire(cfg, row, version))
            current = lookup(cfg, row)
            self.assertEqual(current["text"], "longer revision")
            self.assertNotEqual(version, current["version"])
            self.assertTrue(expire(cfg, row, current["version"]))
            self.assertFalse(expire(cfg, row, current["version"]))
            self.assertEqual(supplement(cfg, storage, candidates), 0)
            self.assertIsNone(lookup(cfg, row))
