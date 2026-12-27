import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

from src.article_content import LIMIT, expire, extract, lookup, supplement
from src.config import AppConfig, RSSSource
from tools.backfill_content import import_feed


class ContentTest(unittest.TestCase):
    def test_feed_excerpt_respects_format_and_body_boundary(self):
        import feedparser
        from src.article_content import feed_excerpt

        def atom(fields):
            xml = '<feed xmlns="http://www.w3.org/2005/Atom"><entry>' + fields + '</entry></feed>'
            return feedparser.parse(xml).entries[0]

        self.assertEqual(feed_excerpt(atom('<summary type="text/markdown">**public**</summary>')), "**public**")
        body = atom("<content>local only</content>")
        self.assertEqual(feed_excerpt(body), "")
        self.assertEqual(extract(body), ("content", "local only", False))
        self.assertEqual(feed_excerpt(atom("<summary>2 &lt; 3 &gt; 1</summary><content>body</content>")), "2 < 3 > 1")
        self.assertEqual(feed_excerpt(atom("<summary>" + "中"*501 + "</summary>")), "中"*500)
        xml = ('<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
               '<item><content:encoded>private</content:encoded></item>'
               '<item><description><![CDATA[<p>One</p><p>Two &amp; three</p>]]></description></item>'
               '</channel></rss>')
        first, second = feedparser.parse(xml).entries
        self.assertEqual(feed_excerpt(first), "")
        self.assertEqual(feed_excerpt(second), "One Two & three")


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
