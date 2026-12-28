"""Shared digest selection for the workbench preview and scheduled delivery."""
from datetime import timedelta
import difflib
import re

from . import analyzer
from .news_records import validate_records
from .related import coverage, duplicate_key, title_key
from .storage import json_ready, utc


def keyword_match(keyword, text, threshold=.7):
    """Literal keywords first, then configured word/window similarity."""
    keyword, text = keyword.casefold(), text.casefold()
    chinese = bool(re.search(r'[一-鿿]', keyword))
    if chinese and keyword in text:
        return True
    if not chinese and re.search(r'\b' + re.escape(keyword) + r'\b', text):
        return True
    candidates = (text[i:i+len(keyword)] for i in range(max(0,len(text)-len(keyword)+1))) if chinese else re.findall(r'\w+', text)
    return any(difflib.SequenceMatcher(None, keyword, token).ratio()>=threshold for token in candidates)


def fit_batch(config, items, operation, *, limit=0):
    # An individually oversized record must not starve later smaller records.
    # Everything omitted here stays pending and can be processed after a budget
    # change; no omitted ID is ever acknowledged as delivered.
    for offset in range(len(items)):
        window = items[offset:offset + limit] if limit else items[offset:]
        fitted = analyzer.fit_news_to_budget(json_ready(window),config.ai,
            operation,interests=config.ai_interests)
        if fitted:
            ids={row['id'] for row in fitted}
            return [row for row in window if row['id'] in ids]
    return []


def _weight(item, config):
    return next((weight for key, weight in (("tier1", 3), ("tier2", 2))
                 if item["source"] in config.source_weights.get(key, [])), 1)


def _rank(items, config):
    if any("source_count" not in row or "source_weight" not in row for row in items):
        counts = coverage(items)
        for row in items:
            row["source_count"] = counts[title_key(row["title"])]
            row["source_weight"] = _weight(row, config)
    items.sort(key=lambda row: (row.get("interest_score", 0), row["source_weight"] * row["source_count"],
                                utc(row["published_at"] or row["created_at"])), reverse=True)
    return items


def snapshot(rows):
    return [{"news_id": row["id"], "independent_source_count": row["source_count"],
             "publisher_count": row["source_count"], "source_weight": row["source_weight"],
             "interest_score": row.get("interest_score")} for row in rows]


def ranked_snapshot(rows, config):
    """Reconstruct ranking metadata for legacy batches without a snapshot."""
    return snapshot(_rank(rows, config))


def select_news(config, storage, clock):
    items, invalid = validate_records(storage.get_pending_news(limit=1000))
    storage.skip_news(invalid,'invalid_legacy_record')
    skipped = {"outside_news_age": [], "keywords": [], "similar_sent_or_batch": []}
    eligible = []
    for item in items:
        published = utc(item['published_at'] or item['created_at'])
        if not clock-timedelta(hours=getattr(config,'max_news_age_hours',72))<=published<=clock+timedelta(minutes=5):
            skipped['outside_news_age'].append(item['id'])
            continue
        text = item['title']+' '+(item['summary'] or '')
        kw = config.keywords
        match = lambda word: keyword_match(word, text, kw.fuzzy_threshold/100)
        if ((kw.include and not any(map(match,kw.include))) or
            (kw.require and not all(map(match,kw.require))) or any(map(match,kw.exclude))):
            skipped['keywords'].append(item['id'])
            continue
        eligible.append(item)
    # Reserve one in five candidate slots for the oldest backlog at saturation.
    cap = getattr(config, "max_candidates_per_run", 100)
    oldest = eligible[:cap // 5] if len(items) == 1000 else []
    reserved_ids = {row["id"] for row in oldest}
    eligible.sort(key=lambda row: (row["id"] in reserved_ids, _weight(row, config),
                                   utc(row["published_at"] or row["created_at"]), row["id"]), reverse=True)
    history = {title_key(t) for t in storage.get_recent_sent_titles(clock)} if config.incremental_mode else set()
    held = {title_key(t) for t in storage.get_batched_titles()} if config.incremental_mode else set()
    groups = {}
    candidates = []
    for row in eligible:
        key = duplicate_key(row["title"]) if config.incremental_mode else None
        if key in held:
            continue
        if key in history:
            skipped["similar_sent_or_batch"].append(row["id"])
        elif config.incremental_mode and key in groups:
            groups[key].append(row)
        elif len(groups) < cap:
            groups[key if key is not None else row["id"]] = [row]
            candidates.append(row)
    for reason, ids in skipped.items():
        if ids:
            storage.skip_news(ids, reason)
    # Keep alternate reports pending until a representative is actually delivered.
    counts = coverage([row for group in groups.values() for row in group])
    for row in candidates:
        row["source_count"] = counts[title_key(row["title"])]
        row["source_weight"] = _weight(row, config)
    eligible = _rank(candidates, config)
    if eligible:
        limit = 0 if config.ai_interests else config.max_news_per_run
        fitted = fit_batch(config, eligible, 'digest', limit=limit)
        if not fitted:
            raise analyzer.ModelBudgetError('No pending record fits the configured model budget')
        eligible=fitted
    if config.ai_interests and eligible:
        scores = analyzer.score_news_items(json_ready(eligible), config.ai_interests, config.ai)
        if len(scores)!=len(eligible) or any(isinstance(n,bool) or not isinstance(n,(int,float)) or not 0<=n<=10 for n in scores):
            raise ValueError('Invalid interest scores')
        selected, rejected = [], []
        for item, score in zip(eligible,scores):
            if score>=6:
                item['interest_score'] = score
                selected.append(item)
            else:
                rejected.append(item['id'])
        if rejected:
            storage.skip_news(rejected, 'low_interest')
        eligible = selected
    _rank(eligible,config)
    limit = config.max_news_per_run
    eligible = eligible[:limit] if limit else eligible
    return fit_batch(config, eligible, 'analysis') if eligible else []
