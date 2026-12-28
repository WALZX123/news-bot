from copy import deepcopy
import unittest

from src.sender import delivery_payload, visible_article_ids


def digest(second="星海科技正式发布新一代云平台！", stamp="2026-12-16T11:00:00Z"):
    rows = [
        dict(id="n0", title="星海科技发布新一代云平台", source="甲", summary="支持多语言。",
             url="https://a.example.org/1", published_at="2026-12-16T10:00:00Z"),
        dict(id="n1", title=second, source="乙", summary="支持多语言。",
             url="https://b.example.org/2", published_at=stamp),
    ]
    return dict(_evidence=rows, top8=[
        dict(rank=2-i, title=f"报道{i}", summary=f"摘要{i}", evidence_ids=[r["id"]],
             urls=[r["url"]], url=r["url"]) for i, r in enumerate(rows)
    ])


class DigestGrouping(unittest.TestCase):
    def test_repeated_title_cannot_borrow_another_publishers_excerpt(self):
        data = digest()
        lead = data["_evidence"][1]
        lead["summary"] = "  " + lead["title"] + "  "
        before = deepcopy(data)
        payload = delivery_payload(data, 2)
        self.assertNotIn("摘要1", payload["markdown"])
        self.assertIn("材料不足，请查看原文。", payload["markdown"])
        self.assertIn("摘要0", payload["markdown"])
        self.assertEqual(["n0", "n1"], visible_article_ids(payload, data["_evidence"]))
        self.assertEqual(before, data)

    def test_multi_source_summary_repeating_a_title_uses_actual_excerpt(self):
        data = digest()
        first, other = data["_evidence"]
        first["summary"] = first["title"] + "。"
        story = data["top8"][0]
        story.update(summary=first["title"], evidence_ids=["n0", "n1"], urls=[first["url"], other["url"]])
        data["top8"] = [story]
        text = delivery_payload(data, 2)["markdown"]
        self.assertNotIn(first["title"], text)
        self.assertIn(other["summary"], text)

    def test_ranked_summary_and_all_originals_survive_without_mutation(self):
        data = digest()
        before = deepcopy(data)
        payload = delivery_payload(data, 2)
        self.assertIn("1. 报道1", payload["markdown"])
        self.assertIn("摘要1", payload["markdown"])
        self.assertNotIn("摘要0", payload["markdown"])
        self.assertEqual(["n0", "n1"], visible_article_ids(payload, data["_evidence"]))
        self.assertEqual(data, before)

    def test_keep_followups_and_uncertain_matches_separate(self):
        for data in [digest("星海科技否认发布新一代云平台"), digest("星海科技发布新一代云平台评测"),
                     digest("星海科技发布新一代云平台2"), digest(stamp=None),
                     digest(stamp="2026-12-19T10:00:00Z")]:
            with self.subTest(row=data["_evidence"][1]):
                text = delivery_payload(data, 2)["markdown"]
                self.assertIn("摘要0", text)
                self.assertIn("摘要1", text)

    def test_conflicting_excerpts_and_same_publisher_do_not_merge(self):
        for change in (dict(summary="不支持多语言。"), dict(summary="星海科技正式发布新一代云平台"),
                       dict(summary="取消发布。"), dict(summary="支持 3 种语言。"),
                       dict(source="甲"), dict(summary="")):
            data = digest()
            data["_evidence"][1].update(change)
            text = delivery_payload(data, 2)["markdown"]
            self.assertIn("2. 报道0", text)

    def test_manual_order_and_snapshots_stay_intact(self):
        data = digest()
        data["_publication_mode"] = "manual"
        saved = delivery_payload(data, 2)
        self.assertLess(saved["markdown"].index("摘要0"), saved["markdown"].index("摘要1"))
        del data["_publication_mode"]
        data["_delivery"] = saved
        self.assertEqual(saved, delivery_payload(data, 2))
