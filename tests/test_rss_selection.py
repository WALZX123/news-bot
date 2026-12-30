from unittest import TestCase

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
