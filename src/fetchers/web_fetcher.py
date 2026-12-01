from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urljoin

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

DATE_PATTERN = re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})")


def _parse_date(text: str) -> datetime | None:
    if not text:
        return None
    m = DATE_PATTERN.search(text)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _make_uid(url: str) -> str:
    digest = hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:24]
    return f"web:{digest}"


def _fetch_html(url: str, timeout: int) -> str:
    resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
    resp.raise_for_status()
    if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def _fetch_detail_text(url: str, detail_selector: str, timeout: int) -> str:
    try:
        html = _fetch_html(url, timeout=timeout)
    except Exception as exc:
        logger.debug("详情页抓取失败 (%s): %s", url, exc)
        return ""

    soup = BeautifulSoup(html, "html.parser")
    target = None
    if detail_selector:
        for sel in [s.strip() for s in detail_selector.split(",") if s.strip()]:
            target = soup.select_one(sel)
            if target:
                break
    node = target or soup.body or soup
    for tag in node(["script", "style", "noscript", "nav", "header", "footer"]):
        tag.decompose()
    text = node.get_text("\n", strip=True)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def fetch_web_source(
    source_cfg: dict[str, Any],
    timeout: int = 15,
    lookback_days: int = 7,
) -> list[Article]:
    """从校内官网列表页（如北理工教务部）采集通知公告。"""
    name = source_cfg.get("name", "未命名网站")
    url = source_cfg.get("url", "").strip()
    category = source_cfg.get("category", "校内网站")
    item_selector = source_cfg.get("item_selector", "li")
    link_selector = source_cfg.get("link_selector", "a")
    title_selector = source_cfg.get("title_selector", "")
    date_selector = source_cfg.get("date_selector", "")
    fetch_detail = bool(source_cfg.get("fetch_detail", False))
    detail_selector = source_cfg.get("detail_selector", "")
    max_items = int(source_cfg.get("max_items", 15))

    if not url:
        return []

    try:
        html = _fetch_html(url, timeout=timeout)
    except Exception as exc:
        logger.warning("网页采集失败 [%s] (%s): %s", name, url, exc)
        return []

    soup = BeautifulSoup(html, "html.parser")
    items = soup.select(item_selector)
    cutoff = datetime.now() - timedelta(days=lookback_days) if lookback_days > 0 else None

    articles: list[Article] = []
    for item in items[:max_items]:
        link_el = item.select_one(link_selector) if link_selector else item.find("a")
        if not link_el or not link_el.get("href"):
            continue
        href = str(link_el.get("href")).strip()
        if href.startswith(("javascript:", "#")):
            continue
        full_url = urljoin(url, href)

        title_el = item.select_one(title_selector) if title_selector else None
        title = (
            title_el.get_text(" ", strip=True)
            if title_el
            else (link_el.get("title") or link_el.get_text(" ", strip=True))
        )
        title = re.sub(r"\s+", " ", str(title)).strip()
        if not title:
            continue

        date_text = ""
        if date_selector:
            date_el = item.select_one(date_selector)
            if date_el:
                date_text = date_el.get_text(" ", strip=True)
        if not date_text:
            date_text = item.get_text(" ", strip=True)
        published_at = _parse_date(date_text)

        if cutoff and published_at and published_at < cutoff:
            continue

        content = ""
        if fetch_detail:
            content = _fetch_detail_text(full_url, detail_selector, timeout=timeout)

        articles.append(
            Article(
                uid=_make_uid(full_url),
                title=title,
                url=full_url,
                source_name=name,
                source_type="web",
                category=category,
                published_at=published_at,
                content=content,
            )
        )

    logger.info("网页采集完成 [%s]: 获取 %d 篇", name, len(articles))
    return articles


def fetch_web_sources(
    web_configs: list[dict[str, Any]],
    timeout: int = 15,
    lookback_days: int = 7,
) -> list[Article]:
    results: list[Article] = []
    for cfg in web_configs:
        if not cfg.get("enabled", True):
            continue
        results.extend(fetch_web_source(cfg, timeout=timeout, lookback_days=lookback_days))
    return results
