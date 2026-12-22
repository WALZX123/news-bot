"""Run from the repository root with python -m tools.evaluate_events."""
from datetime import datetime, timedelta, timezone

from src.related import event_groups

# Synthetic pairs, not production accuracy data. Labels describe a single development.
CASES = [
    (True, 1, "海岚发布星辰 X20 手机", "海岚正式发布星辰 X20 手机"),
    (True, 3, "云桥集团宣布收购远山科技", "远山科技将被云桥集团收购"),
    (True, 6, "林江市地铁三号线今日开通", "林江市地铁三号线今日开通！"),
    (True, 48, "北港机场新航站楼正式启用", "北港机场新航站楼正式启用"),
    (True, 2, "青禾汽车召回 A23 电动车", "青禾宣布召回旗下 A23 电动车"),
    (True, 1, "东城博物馆周一暂停开放", "东城博物馆周一闭馆一天"),
    (False, 1, "海岚发布星辰 X20 手机", "海岚发布星辰 X21 手机"),
    (False, 1, "青禾汽车召回 A23 电动车", "青禾汽车发布 A23 电动车"),
    (False, 2, "远山集团发布2025年年度财报", "远山集团发布2026年年度财报"),
    (False, 4, "北港宣布新增12条国际航线", "南港宣布新增15条国际航线"),
    (False, 1, "云桥宣布收购远山科技", "云桥否认收购远山科技"),
    (False, 168, "东城周末天气预报", "东城周末天气预报"),
]


def evaluate():
    tp = fp = fn = tn = 0
    for index, (same, hours, left, right) in enumerate(CASES, 1):
        rows = [
            dict(id=i, title=title, url=f"https://example.org/{i}", created_at=None,
                 published_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i * hours))
            for i, title in enumerate((left, right))
        ]
        grouped = len(event_groups(rows)) == 1
        if grouped != same:
            print(index, "missed" if same else "merged", left, right)
        tp += grouped and same
        fp += grouped and not same
        fn += not grouped and same
        tn += not grouped and not same
    print(f"{tp=} {fp=} {fn=} {tn=}")
    print(f"precision={tp/max(1,tp+fp):.3f} recall={tp/max(1,tp+fn):.3f} "
          f"F1={2*tp/max(1,2*tp+fp+fn):.3f}")


if __name__ == "__main__":
    evaluate()
