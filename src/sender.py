import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
import html
import re

import requests

from .config import DingTalkConfig
from .related import digest_stories
from .summary_validation import comparison_text, has_new_excerpt
from .url_safety import normalize_http_url, UnsafeURLError

logger = logging.getLogger("news_bot.sender")

DINGTALK_MAX_CHARS = 20000
# Local conservative byte policy; actual tenant/platform limit needs live acceptance.
DINGTALK_MAX_BYTES = 18000


class DeliveryUnknownError(RuntimeError):
    """The POST may have arrived; reconcile manually before resending."""


def _build_signed_url(webhook_url: str, secret: str) -> str:
    timestamp = str(round(time.time() * 1000))
    sign_str = f"{timestamp}\n{secret}"
    sign = base64.b64encode(
        hmac.new(secret.encode(), sign_str.encode(), hashlib.sha256).digest()
    ).decode()
    parsed = urllib.parse.urlsplit(webhook_url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key not in {"timestamp", "sign"}]
    query.extend([("timestamp", timestamp), ("sign", sign)])
    return urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(query)))


def _safe_text(value):
    value = html.escape(str(value), quote=False)
    return re.sub(r"([\\`*\[\]{}()#!|_])", r"\\\1", value)


def _markdown_url(value):
    try:
        url = normalize_http_url(value)
        # Parentheses and spaces in URLs must not escape Markdown link syntax.
        return url.replace("(", "%28").replace(")", "%29").replace("<", "%3C").replace(">", "%3E")
    except UnsafeURLError:
        return ""


def _visible_urls(markdown):
    return set(re.findall(r"\[原文\]\((https?://[^\r\n)]+)\)", markdown))


def visible_article_ids(payload, articles):
    urls = _visible_urls(payload["markdown"])
    return [article["id"] for article in articles if _markdown_url(article["url"]) in urls]


def _short(value, limit):
    text = " ".join((value or "").split())
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return _safe_text(text)


def _story_summary(item, evidence):
    """Prefer the digest summary, then the linked excerpt, without another model call."""
    sources = [evidence[key] for key in item.get("evidence_ids", []) if key in evidence]
    excerpts = [" ".join((row.get("summary") or "").split()) for row in sources if has_new_excerpt(row)]
    fallback = "材料不足，请查看原文。"
    if sources and not any(excerpts):
        return fallback
    titles = {comparison_text(row.get("title")) for row in sources}
    titles.add(comparison_text(item.get("title")))
    for value in [item.get("summary"), item.get("brief"), *excerpts]:
        text = " ".join((value or "").split())
        if not text or text == fallback or comparison_text(text) in titles:
            continue
        if len(text) > 80:
            end = max(text.rfind(mark, 0, 80) for mark in "。！？")
            if end >= 0 and comparison_text(text[:end + 1]) not in titles:
                text = text[:end + 1]
        return _short(text, 80)
    return fallback


def _format_markdown(analysis: dict, news_count: int) -> str:
    """Compact delivery only. Keep the original analysis for local review."""
    manual = analysis.get("_publication_mode") == "manual"
    parts = ["# 新闻速览"]
    headline = _short(analysis.get("headline") or analysis.get("one_liner"), 36)
    if headline:
        parts.append(f"> {headline}")
    items = analysis.get("top8") or analysis.get("top5") or [
        item for group in (analysis.get("categories") or {}).values() for item in group
    ] or analysis.get("deep_reads", [])
    evidence = {row["id"]: row for row in analysis.get("_evidence", [])}
    if not manual and analysis.get("top8"):
        items = digest_stories(items, evidence)
    seen = set()
    count = 0
    for item in items:
        urls = item.get("urls") or [item.get("url", "")]
        links = list(dict.fromkeys(filter(None, map(_markdown_url, urls))))
        fresh = [url for url in links if url not in seen]
        if links and not fresh:
            continue
        if not manual and count >= 8:
            parts.append("> 消息过长，已省略其余条目。")
            break
        seen.update(fresh)
        count += 1
        title = _short(item.get("title"), 36)
        references = " ".join(f"[原文]({url})" for url in fresh)
        if len(fresh) > 1:
            references = f"{len(fresh)} 篇报道 " + references
        parts.append(f"**{count}. {title}** {references}".rstrip())
        parts[-1] += "  \n" + _story_summary(item, evidence)
    parts.append(f"手动选稿 {news_count} 条 | 可能含 AI 摘要 | 仅供学习交流" if manual else
                 f"共分析 {news_count} 条新闻 | 由 AI 生成 | 仅供学习交流")
    return "\n\n".join(parts)


def _smart_truncate(markdown_text: str, max_chars: int = 20000, *, max_bytes=None) -> str:
    """Reserve the mandatory footer before trimming a bounded UTF-8 prefix."""
    limit = min(max_bytes if max_bytes is not None else DINGTALK_MAX_BYTES, max_chars)
    if len(markdown_text) <= max_chars and len(markdown_text.encode("utf-8")) <= limit:
        return markdown_text
    match = re.search(r"((?:共分析|手动选稿) [^\n]*仅供学习交流)\s*$", markdown_text)
    footer = match.group(1) if match else "由 AI 生成 | 仅供学习交流"
    suffix = "\n\n> 消息过长，部分内容已省略；完整简报保存在本地。\n\n" + footer
    reserve = len(suffix.encode("utf-8"))
    if reserve > limit:
        return footer.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
    body = markdown_text[:match.start()] if match else markdown_text
    prefix = body.encode("utf-8")[:limit - reserve].decode("utf-8", errors="ignore")
    # Prefer complete lines when possible; keep a prefix of one oversized line.
    if "\n" in prefix and len(prefix.rsplit("\n", 1)[0]) > len(prefix) // 2:
        prefix = prefix.rsplit("\n", 1)[0]
    return prefix + suffix


def delivery_payload(analysis: dict, news_count: int) -> dict:
    saved = analysis.get("_delivery")
    if isinstance(saved, dict) and isinstance(saved.get("markdown"), str):
        return saved
    full = _format_markdown(analysis, news_count)
    markdown = _smart_truncate(full, DINGTALK_MAX_CHARS)
    return {"markdown": markdown, "visible_links": len(_visible_urls(markdown)), "truncated": full != markdown}


def send_to_dingtalk(analysis: dict, news_count: int, config: DingTalkConfig) -> bool:
    markdown_text = delivery_payload(analysis, news_count)["markdown"]
    try:
        url = normalize_http_url(config.webhook_url)
    except UnsafeURLError:
        logger.error("DingTalk endpoint is invalid")
        return False
    if config.secret:
        url = _build_signed_url(url, config.secret)
    payload = {"msgtype": "markdown", "markdown": {"title": "每日新闻简报", "text": markdown_text}}
    response = None
    try:
        # One attempt. Core owns retry state and manual reconciliation of unknown.
        response = requests.post(url, json=payload, timeout=(5, 15), allow_redirects=False)
    except requests.ConnectTimeout:
        logger.warning("DingTalk connection timed out before delivery")
        return False
    except requests.RequestException:
        logger.warning("DingTalk delivery unknown (transport)")
        raise DeliveryUnknownError("Delivery unknown; reconcile this batch before retrying") from None
    try:
        status = response.status_code
        if not 200 <= status < 300:
            logger.warning("DingTalk rejected HTTP status %d", status)
            if status >= 500:
                raise DeliveryUnknownError("Delivery unknown; server receipt unavailable")
            return False
        try:
            data = response.json()
        except Exception:
            logger.warning("DingTalk delivery unknown (invalid receipt)")
            raise DeliveryUnknownError("Delivery unknown; invalid receipt") from None
        if not isinstance(data, dict) or type(data.get("errcode")) is not int:
            logger.warning("DingTalk delivery unknown (invalid receipt schema)")
            raise DeliveryUnknownError("Delivery unknown; invalid receipt schema")
        if data["errcode"] != 0:
            logger.warning("DingTalk rejected message (business code %d)", data["errcode"])
            return False
        logger.info("DingTalk acknowledged delivery")
        return True
    finally:
        try:
            response.close()
        except Exception:
            # Cleanup cannot turn an acknowledged delivery into a retry.
            logger.warning("DingTalk response cleanup failed")
