import sqlite3
import unittest

from workbench.backend.reading import Reading


class ReadingTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.db = db
        Reading.initialize(db)
        self.a = Reading(db, "A")
        self.b = Reading(db, "B")

    def test_marks_are_scoped_and_independent(self):
        self.a.mark([1, 2, 1], "seen", True)
        self.a.mark([1], "favorite", True)
        self.assertEqual(self.a.flags([1, 2]), {
            1: {"seen": True, "favorite": True},
            2: {"seen": True, "favorite": False},
        })
        self.assertEqual(self.b.flags([1]), {})

    def test_filter_includes_favorites_or_excludes_seen(self):
        self.a.mark([1, 2], "favorite", True)
        self.a.mark([2, 3], "seen", True)
        self.assertCountEqual(self.a.favorites(unread=False), [1, 2])
        self.assertEqual(self.a.favorites(unread=True), [1])
        self.assertCountEqual(self.a.seen_ids(), [2, 3])
        self.assertEqual(self.b.seen_ids(), [])
        self.assertEqual(self.b.favorites(unread=False), [])
        self.a.mark([2], "seen", False)
        self.assertCountEqual(self.a.favorites(unread=True), [1, 2])

    def test_rollback_preserves_prior_marks(self):
        with self.db:
            self.a.mark([1], "favorite", True)
        with self.assertRaises(ValueError), self.db:
            self.a.mark([1, 2], "seen", True)
            self.a.mark([1], "unknown", True)
        self.assertEqual(self.a.flags([1, 2]), {1: {"seen": False, "favorite": True}})
        self.assertEqual(self.a.flags([]), {})
