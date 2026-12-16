"""Audit local excerpts, optionally supplement from an explicitly permitted local feed."""
import argparse
import csv
from collections import Counter
from datetime import datetime
import html
from io import BytesIO
from pathlib import Path
import re
import sys

import feedparser

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.article_content import extract, lookup, supplement
from src.config import load_config
from src.pipeline import normalize_url
from src.storage import Storage


def import_feed(cfg, storage, name, path):
    source = next((s for s in cfg.rss_sources if s.name == name and s.local_body), None)
    if not source:
        raise ValueError("Source has no local_body permission")
    with path.open("rb") as handle:
        raw = handle.read(cfg.rss_max_response_bytes + 1)
    if len(raw) > cfg.rss_max_response_bytes or b"\0" in raw:
        raise ValueError("Oversize or unsupported feed")
    if re.search(br"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("Unsafe XML declaration")
    feed = feedparser.parse(BytesIO(raw))
    if not feed.version or feed.bozo:
        raise ValueError("Invalid RSS/Atom")
    candidates = []
    for entry in feed.entries:
        title = html.unescape(re.sub(r"<[^>]+>", "", entry.get("title", ""))).strip()[:1000]
        try:
            url = normalize_url(entry.get("link", ""))
        except ValueError:
            continue
        if title:
            candidates.append((source, url, title, extract(entry)))
    return supplement(cfg, storage, candidates)


def audit(cfg, storage):
    folder = Path(cfg.config_path).parent / "runtime"
    folder.mkdir(exist_ok=True)
    report = folder / datetime.now().strftime("content-history-%Y%m%d-%H%M%S-%f.csv")
    counts = Counter()
    last = 0
    with report.open("x", encoding="utf-8-sig", newline="") as out, storage.cursor(dictionary=True) as cur:
        writer = csv.writer(out)
        writer.writerow(["id", "excerpt_chars", "status"])
        while True:
            cur.execute("SELECT id,url,title,source,summary FROM news_items WHERE id>%s ORDER BY id LIMIT 250",
                        (last,))
            rows = cur.fetchall()
            if not rows:
                break
            for row in rows:
                last = row["id"]
                size = len(row["summary"] or "")
                status = "missing" if not size else "at_limit" if size == 500 else "excerpt"
                if lookup(cfg, row):
                    status = "supplemented"
                counts[status] += 1
                writer.writerow([last, size, status])
    return report, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--source")
    parser.add_argument("--feed", type=Path)
    args = parser.parse_args()
    if bool(args.source) != bool(args.feed):
        parser.error("--source and --feed must be supplied together")
    config = load_config(args.config)
    store = Storage(config.mysql)
    if args.feed:
        print("Updated:", import_feed(config, store, args.source, args.feed))
    print("Enabled:", sum(s.local_body for s in config.rss_sources), "/", len(config.rss_sources))
    print(*audit(config, store))
