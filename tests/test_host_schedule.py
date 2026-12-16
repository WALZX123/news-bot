from threading import Event
from unittest import TestCase
from unittest.mock import patch

from src.config import RSSSource
from src.fetcher import fetch_all


class HostScheduleTest(TestCase):
    def test_same_host_serial_and_another_host_can_start(self):
        started = Event()
        released = Event()
        calls = []

        def collect(source, *args, **options):
            calls.append(source.name)
            if source.name == "one":
                self.assertTrue(started.wait(2))
                released.set()
            elif source.name == "two":
                self.assertTrue(released.is_set())
            else:
                started.set()
            return []

        feeds = [RSSSource("one", "https://a.example.org/1"),
                 RSSSource("two", "http://A.example.org/2"),
                 RSSSource("other", "https://b.example.org/1")]
        with patch("src.fetcher.fetch_source", side_effect=collect):
            self.assertEqual(fetch_all(feeds).failures, 0)
        self.assertEqual(calls[-1], "two")
