from __future__ import annotations

import hashlib
import logging
import re
from calendar import timegm
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser
import requests
from bs4 import BeautifulSoup

from src.models import Article

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}


def _html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def _parse_entry_time(entry: Any) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    try:
        ts = timegm(parsed)
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().replace(tzinfo=None)
    except Exception:
        return None


def _make_uid(prefix: str, raw_key: str) -> str:
    digest = hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()[:24]
    return f"{prefix}:{digest}"


def fetch_rss_source(
    source_cfg: dict[str, Any],
    timeout: int = 15,
    lookback_days: int = 7,
) -> list[Article]:
    """从单个 WeWe RSS / 标准 RSS / Atom 源采集文章。"""
    name = source_cfg.get("name", "未命名 RSS")
    url = source_cfg.get("url", "").strip()
    category = source_cfg.get("category", "微信公众号")
    if not url:
        return []

    headers = dict(DEFAULT_HEADERS)
    auth_code = source_cfg.get("auth_code")
    if auth_code:
        headers["Authorization"] = str(auth_code)

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("RSS 采集失败 [%s] (%s): %s", name, url, exc)
        return []

    cutoff = datetime.now() - timedelta(days=lookback_days) if lookback_days > 0 else None
    articles: list[Article] = []

    # 兼容 we-mp-rss 等提供的 JSON Feed（自带精确的公众号名称 channel_name / feed.name）
    content_type = (resp.headers.get("Content-Type") or "").lower()
    if url.lower().endswith(".json") or "application/json" in content_type:
        try:
            payload = resp.json()
        except Exception as exc:
            logger.warning("JSON Feed 解析失败 [%s]: %s", name, exc)
            return []
        for item in payload.get("items", []) or []:
            title = str(item.get("title") or "").strip()
            link = str(item.get("link") or item.get("url") or "").strip()
            if not title or not link:
                continue

            published_at: datetime | None = None
            raw_time = item.get("updated") or item.get("date_published") or item.get("pubDate")
            if raw_time:
                try:
                    dt = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
                    published_at = dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
                except Exception:
                    published_at = None

            if cutoff and published_at and published_at < cutoff:
                continue

            raw_html = str(item.get("content") or item.get("content_html") or item.get("description") or "")
            content = _html_to_text(raw_html)
            feed_obj = item.get("feed") if isinstance(item.get("feed"), dict) else {}
            display_source = (
                str(item.get("channel_name") or feed_obj.get("name") or item.get("author") or name).strip()
                or name
            )
            uid_key = item.get("id") or link
            articles.append(
                Article(
                    uid=_make_uid("rss", str(uid_key)),
                    title=title,
                    url=link,
                    source_name=display_source,
                    source_type="rss",
                    category=category,
                    published_at=published_at,
                    content=content,
                )
            )
        logger.info("JSON Feed 采集完成 [%s]: 获取 %d 篇", name, len(articles))
        return articles

    feed = feedparser.parse(resp.content)

    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue

        published_at = _parse_entry_time(entry)
        if cutoff and published_at and published_at < cutoff:
            continue

        # 优先取全文 content，其次 summary/description
        raw_html = ""
        if entry.get("content") and isinstance(entry.content, list):
            raw_html = entry.content[0].get("value", "")
        if not raw_html:
            raw_html = entry.get("summary") or entry.get("description") or ""
        content = _html_to_text(raw_html)

        # 如果是 WeWe RSS 的 all.atom 汇总源，作者字段通常是公众号名
        author = (entry.get("author") or "").strip()
        display_source = author if (author and "全部" in name) else name

        uid_key = entry.get("id") or link
        articles.append(
            Article(
                uid=_make_uid("rss", str(uid_key)),
                title=title,
                url=link,
                source_name=display_source,
                source_type="rss",
                category=category,
                published_at=published_at,
                content=content,
            )
        )

    logger.info("RSS 采集完成 [%s]: 获取 %d 篇", name, len(articles))
    return articles


def fetch_rss_sources(
    rss_configs: list[dict[str, Any]],
    timeout: int = 15,
    lookback_days: int = 7,
) -> list[Article]:
    results: list[Article] = []
    for cfg in rss_configs:
        if not cfg.get("enabled", True):
            continue
        results.extend(fetch_rss_source(cfg, timeout=timeout, lookback_days=lookback_days))
    return results
