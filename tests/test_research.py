from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from src.related import duplicate_key, event_groups
from tools.local_snapshot import snapshot


class ResearchTests(unittest.TestCase):
    def test_wal_snapshot_restore_integrity_and_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "workbench/runtime/drafts.sqlite3"
            store.parent.mkdir(parents=True)
            with closing(sqlite3.connect(store)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE research(notes TEXT)")
                db.execute("INSERT INTO research VALUES('fixture')")
                db.commit()
                snapshot(root, root / "copy")
            snapshot(root / "copy", root / "restore", True)
            with closing(sqlite3.connect(root / "restore" / store.relative_to(root))) as db:
                self.assertEqual(db.execute("SELECT notes FROM research").fetchone(), ("fixture",))
            with self.assertRaises(FileExistsError):
                snapshot(root, root / "copy")
            (root / "copy" / store.relative_to(root)).write_bytes(b"damaged fixture")
            with self.assertRaises(ValueError):
                snapshot(root / "copy", root / "invalid", True)

    def test_editorial_pairs(self):
        now = datetime.now(timezone.utc)
        def story(index, title):
            return dict(id=index, title=title, created_at=now, published_at=now, url=f"https://example.org/{index}")

        for left, right, grouped in [
            ("北星发布 T30 平板", "北星正式发布 T30 平板", True),
            ("青山宣布召回旗下 K36 车型", "青山召回 K36 车型", True),
            ("北星非正式发布 T30 平板", "北星发布 T30 平板", False),
            ("北星计划发布 T30 平板", "北星正式发布 T30 平板", False),
            ("北星否认发布 T30 平板", "北星正式发布 T30 平板", False),
            ("北星发布 T30 平板", "北星正式发布 T31 平板", False),
            ("制造业新订单指数为 51.1", "制造业新订单指数为 51.2", False),
            ("企业计划关闭生产基地并裁员一万人", "企业否认关闭生产基地并裁员一万人", False),
            ("行业日报：最新就业动态", "行业日报：最新就业动态", False),
            ("东区厂房改造", "东区厂房改造", True),
            ("制造业就业人数统计结果正式公布", "制造业就业人数统计结果正式公布！", True),
            ("OpenAI 发布 GPT-6.2", "Introducing GPT-6.2", True),
        ]:
            with self.subTest(left=left):
                groups = event_groups([story(1,left),story(2,right)])
                self.assertEqual(len(groups), 1 if grouped else 2)
        self.assertIsNone(duplicate_key("行业日报：最新就业动态"))
        self.assertNotEqual(duplicate_key("企业确认裁员"), duplicate_key("企业否认裁员"))
