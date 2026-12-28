"""Conservative title-based comparisons for editorial review."""
from dataclasses import dataclass
from datetime import timedelta
from difflib import SequenceMatcher
import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from src.storage import utc
from src.summary_validation import has_new_excerpt
from src.url_safety import normalize_http_url

EVENT_WINDOW = timedelta(hours=48)
MAX_CANDIDATES = 300
MAX_RESULTS = 8
_DASHES = str.maketrans("‐‑‒–—−", "------")
_TRACKING = {"fbclid", "gclid", "dclid", "msclkid", "igshid", "mc_cid", "mc_eid"}

# Check specific actions before generic release/update words.
_ACTIONS = tuple((name, re.compile(pattern)) for name, pattern in (
    ("denial", r"否认|辟谣|澄清|\b(?:denies|denied|refutes?|debunks?)\b"),
    ("delay", r"推迟|延期|延后|\b(?:delays?|delayed|postpones?|postponed)\b"),
    ("recall", r"召回|\brecall(?:s|ed)?\b"),
    ("acquisition", r"收购|并购|\b(?:acqui(?:res?|red|sition)|buys)\b"),
    ("partnership", r"合作|携手|\b(?:partners?|partnership|teams up)\b"),
    ("earnings_preview", r"财报预告|将.{0,12}发布财报|\bto report.{0,30}(?:results|earnings)\b"),
    ("earnings", r"财报|财务业绩|\b(?:financial results|earnings report|reports earnings)\b"),
    ("sales", r"销量|交付量|\b(?:vehicle sales|deliveries)\b"),
    ("price", r"降价|涨价|\b(?:price cut|price increase)\b"),
    ("update", r"升级|更新|上调|下调|\b(?:upgrades?|updates?|boosts?|raises?|lowers?)\b"),
    ("launch_plan", r"计划.{0,12}(?:发布|推出)|将于.{0,15}(?:发布|推出)|\bwill (?:launch|release|unveil)\b"),
    ("launch", r"发布|推出|亮相|首发|\b(?:introduc(?:e[sd]?|ing)|launch(?:es|ed)?|unveil(?:s|ed)?|releases?)\b"),
))

_PRODUCTS = tuple((family, re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])")) for family, pattern in (
    ("gpt", r"gpt[ -]*([0-9]+(?:\.[0-9]+)*[a-z]?)"),
    ("gemini", r"gemini[ -]*([0-9]+(?:\.[0-9]+)*)"),
    ("deepseek", r"(?:deepseek|深度求索)[ -]*([rv][0-9]+(?:\.[0-9]+)*)"),
    ("qwen", r"(?:qwen|通义千问)[ -]*([0-9]+(?:\.[0-9]+)*)"),
    ("rtx", r"rtx[ -]*([0-9]{4}(?:[ -]*ti|[ -]*super)?)"),
    ("instinct", r"(?:instinct[ -]*)?mi[ -]*([0-9]{3}[a-z]{0,2})"),
    ("model", r"model[ -]*([3syx](?:[ -]+(?:long range|performance|l))?)"),
    ("xiaomi", r"(su7|yu7)"),
))

_ENTITIES = tuple((name, re.compile(pattern)) for name, pattern in (
    ("openai", r"openai"), ("nvidia", r"nvidia|英伟达"), ("amd", r"\bamd\b|超威半导体"),
    ("google", r"google|谷歌"), ("deepseek", r"deepseek|深度求索"),
    ("tesla", r"tesla|特斯拉"), ("byd", r"\bbyd\b|比亚迪"), ("tsmc", r"tsmc|台积电"),
    ("catl", r"catl|宁德时代"), ("xiaomi", r"xiaomi|小米"),
))
_YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)")
_QUARTER = re.compile(r"(?<![a-z0-9])q([1-4])(?![a-z0-9])|第?([1-4一二三四])季度?")
_QUARTER_NUMBERS = str.maketrans("一二三四", "1234")
_RECURRING = re.compile(r"早报|晚报|晨报|日报|周报|早知道|新闻汇总|\b(?:daily|weekly) (?:brief|digest|roundup|newsletter)\b")
_REVIEW = re.compile(r"评测|实测|差评|上手体验|\b(?:hands-on|reviews?|first impressions)\b")


def original_identity(url):
    try:
        parts = urlsplit(normalize_http_url(url))
    except ValueError:
        return None
    # Preserve parameters that can select a different article or edition.
    query = tuple((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                  if key.casefold() not in _TRACKING and not key.casefold().startswith("utm_"))
    return parts.scheme, parts.netloc, parts.path, query


@dataclass(frozen=True)
class Headline:
    text: str
    action: str | None
    products: frozenset[tuple[str, str]]
    entities: frozenset[str]
    years: frozenset[str]
    quarters: frozenset[str]
    roundup: bool
    review: bool
    numbers: tuple[str, ...]


def _headline(text):
    normalized = unicodedata.normalize("NFKC", (text or "")[:512]).translate(_DASHES).casefold().strip()
    sections = normalized.split(";")
    roundup = len(sections) >= 3 or bool(_RECURRING.search(normalized))
    if roundup:
        normalized = sections[0]
    action = next((name for name, pattern in _ACTIONS if pattern.search(normalized)), None)
    products = frozenset((family, re.sub(r"[ -]+", "", hit.group(1)))
                         for family, pattern in _PRODUCTS for hit in pattern.finditer(normalized))
    entities = frozenset(name for name, pattern in _ENTITIES if pattern.search(normalized))
    quarters = frozenset((hit.group(1) or hit.group(2)).translate(_QUARTER_NUMBERS)
                         for hit in _QUARTER.finditer(normalized))
    return Headline(" ".join(re.findall(r"\w+", normalized)), action, products, entities,
                    frozenset(_YEAR.findall(normalized)), quarters, roundup, bool(_REVIEW.search(normalized)),
                    tuple(re.findall(r"\d+", normalized)))


def _match(left, right):
    if left.action and right.action and left.action != right.action:
        return None
    if any(a and b and a.isdisjoint(b) for a, b in ((left.years, right.years), (left.quarters, right.quarters))):
        return None
    shared_products = left.products & right.products
    if left.products and right.products and not shared_products:
        return None
    if left.action and left.action == right.action and shared_products:
        if left.action == "launch" and left.review != right.review:
            return 1, "launch_review"
        if left.roundup or right.roundup:
            return 1, "roundup"
        return 2, "model_action"
    if left.roundup or right.roundup:
        return None
    if left.text == right.text and len(left.text) >= 6:
        return 2, "similar_title"
    if min(len(left.text.replace(" ", "")), len(right.text.replace(" ", ""))) < 12:
        return None
    threshold = 0.85 if left.entities & right.entities else 0.93
    if left.numbers != right.numbers:
        return None
    matcher = SequenceMatcher(None, left.text, right.text, autojunk=False)
    if matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold:
        return 1, "similar_title"
    return None


def article_time(row):
    for value in (row["published_at"], row["created_at"]):
        if value:
            try:
                return utc(value)
            except (ValueError, TypeError, AttributeError):
                continue
    return None


def related_stories(anchor, candidates):
    anchor_time = article_time(anchor)
    if anchor_time is None:
        return []
    headline = _headline(anchor["title"])
    identity = original_identity(anchor["url"])
    ranked = []
    for row in candidates:
        stamp = article_time(row)
        if stamp is None:
            continue
        seconds = abs((stamp - anchor_time).total_seconds())
        if row["id"] == anchor["id"] or seconds > EVENT_WINDOW.total_seconds():
            continue
        original = original_identity(row["url"])
        if not original:
            continue
        match = (3, "same_link") if identity and identity == original else _match(headline, _headline(row["title"]))
        if match:
            priority, reason = match
            ranked.append(((priority, -seconds, row["id"]), original, row, reason))
    ranked.sort(reverse=True, key=lambda item: item[0])
    seen, results = set(), []
    for _, original, row, reason in ranked:
        if original not in seen:
            seen.add(original)
            results.append((row, reason))
        if len(results) == MAX_RESULTS:
            break
    return results


def title_key(title):
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def duplicate_key(title):
    # A recurring column can carry an entirely new issue under an unchanged title.
    return None if _RECURRING.search(title) else title_key(title)


def coverage(rows):
    """Count publishers in the candidate set, never infer independent evidence."""
    groups = {}
    for row in rows:
        groups.setdefault(title_key(row["title"]), set()).add(row["source"])
    counts = {key: set(names) for key, names in groups.items()}
    parsed = [(key, _headline(key)) for key in groups]
    for i, (key, head) in enumerate(parsed):
        for other, candidate in parsed[:i]:
            match = _match(head, candidate)
            if match and match[1] in ("similar_title", "model_action"):
                counts[key].update(groups[other])
                counts[other].update(groups[key])
    return {key: len(names) for key, names in counts.items()}


def _event_key(title, headline):
    # Only normalize narrow wording variants for editorial candidates.
    # Keep attribution, product identifiers and negations in the comparison.
    key = title_key(title)
    if headline.action == "launch":
        return re.sub(r"(?<!非)正式发布", "发布", key)
    if headline.action == "recall":
        return key.replace("宣布召回旗下", "召回")
    return key


def event_groups(rows):
    """Compare each candidate with one anchor, avoiding transitive merges."""
    groups = []
    for row in rows:
        stamp = article_time(row)
        title = _headline(row["title"])
        identity = original_identity(row["url"])
        key = _event_key(row["title"], title)
        for when, anchor, url, anchor_key, items in groups:
            if not stamp or not when or abs(stamp - when) > EVENT_WINDOW:
                continue
            if ((identity and identity == url) or (not title.roundup and key == anchor_key)
                    or _match(title, anchor)):
                items.append(row)
                break
        else:
            groups.append((stamp, title, identity, key, [row]))
    return [items for _, _, _, _, items in groups]


def _digest_key(row):
    """Allow presentation variants only. Preserve signs, units and event qualifiers."""
    title = title_key(row.get("title", "")).rstrip("。!.")
    if len(title) < 10 or _RECURRING.search(title) or _REVIEW.search(title):
        return None
    title = re.sub(r"正式(?=发布|推出|亮相)", "", title)
    excerpt = row.get("summary") or ""
    if not has_new_excerpt(row):
        return None
    figures = tuple(re.findall(r"[+−-]?\d+(?:\.\d+)?[%万亿元]?", excerpt))
    qualifiers = tuple(re.findall(r"辟谣|澄清|否认|更正|修正|延期|撤回|取消|尚未|不实|并非|不|未|无|否|没有", excerpt))
    return title, figures, qualifiers


def digest_stories(items, evidence):
    """Merge only cross-publisher single-source matches within one ranked digest."""
    result, anchors = [], []
    for item in sorted(items, key=lambda story: story.get("rank", 9)):
        ids = item.get("evidence_ids", [])
        row = evidence.get(ids[0]) if len(ids) == 1 else None
        if not row or not row.get("source") or not row.get("url") or not row.get("published_at"):
            result.append(item)
            continue
        key = _digest_key(row)
        stamp = article_time(dict(row, created_at=None))
        if not key or not stamp:
            result.append(item)
            continue
        for previous, times, publishers, story in anchors:
            if (previous == key and row["source"] not in publishers
                    and all(abs(stamp - time) <= EVENT_WINDOW for time in times)):
                story["urls"].append(row["url"])
                story["evidence_ids"].append(row["id"])
                publishers.add(row["source"])
                times.append(stamp)
                break
        else:
            story = dict(item, urls=[row["url"]], evidence_ids=list(ids))
            result.append(story)
            anchors.append((key, [stamp], {row["source"]}, story))
    return result
