from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.config import RSSSource
from src.fetcher import _source_worker
from src.rss_policy import Deferred, check_rules


class RSSSelectionTests(TestCase):
    def test_rule_suffix_and_wildcards(self):
        for pattern, clear, denied in [
            ("/*?*", "/rss/", "/rss/?a"),
            ("/**/Con*/", "/index.php", "/x/Content/"),
            ("/*?s=", "/feed/", "/feed/?s=1"),
            ("*/ajax/", "/rss/news/", "/rss/ajax/data"),
            ("/feed$", "/feed/news", "/feed"),
            ("/a*b$", "/abx", "/abcdb"),
            ("/a*b*c", "/acb", "/abc"),
            ("/private*", "/public", "/%70rivate"),
        ]:
            with self.subTest(pattern=pattern):
                rules = f"User-agent: *\nDisallow: {pattern}"
                check_rules(rules, clear)
                with self.assertRaisesRegex(Deferred, "robots_denied"):
                    check_rules(rules, denied)

    @patch("src.fetcher._read_feed")
    def test_old_first_page_does_not_hide_recent_entries(self, read):
        now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        entries = [dict(title=str(i), link=f"https://example.org/{i}",
                        published_parsed=now.replace(year=2025 if i < 10 else 2026).timetuple())
                   for i in range(23)]
        read.return_value = SimpleNamespace(version="rss20", bozo=False, entries=entries)
        pipe = Mock()
        _source_worker(pipe, RSSSource("test", "https://example.org/"), 15, None, 72,
                       2097152, 0, now, None)
        result = pipe.send.call_args.args[0]
        self.assertFalse(result["error"])
        self.assertEqual(dict(result["filters"]), {"expired": 10, "unscanned": 3})
        self.assertEqual([x.title for x in result["items"]], [str(i) for i in range(10, 20)])
