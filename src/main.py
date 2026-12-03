from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from src.fetchers import fetch_rss_sources, fetch_web_sources
from src.filter_llm import ArticleFilter
from src.keepalive import interactive_weread_login, renew_weread_cookie, trigger_we_mp_rss_sync
from src.mailer import render_digest_html, save_local_html, send_email
from src.models import DigestItem
from src.storage import Storage


def setup_logging(log_path: str | Path) -> None:
    log_file = Path(log_path)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(
            f"未找到配置文件: {config_path}\n"
            f"请先复制 config.example.yaml 为 config.yaml 并填入你的配置。"
        )
    with config_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def run_pipeline(
    config_path: Path,
    dry_run: bool = False,
    ignore_seen: bool = False,
    limit: int | None = None,
    keepalive_only: bool = False,
) -> Path | None:
    cfg = load_config(config_path)
    general = cfg.get("general", {}) or {}
    setup_logging(general.get("log_path", "logs/digest.log"))
    logger = logging.getLogger("bit_digest")

    alerts: list[str] = []
    keepalive_cfg = cfg.get("keepalive", {}) or {}
    keepalive_ok = True
    if keepalive_cfg.get("enabled", False):
        keepalive_ok, alert_msg = renew_weread_cookie(keepalive_cfg)
        if not keepalive_ok and alert_msg:
            alerts.append(alert_msg)

    if keepalive_only:
        return None

    if keepalive_cfg.get("enabled", False) and keepalive_ok:
        trigger_we_mp_rss_sync(keepalive_cfg)

    timeout = int(general.get("request_timeout", 15))
    lookback_days = int(general.get("lookback_days", 7))
    max_items = limit if limit is not None else int(general.get("max_items_per_run", 50))

    storage = Storage(general.get("db_path", "data/digest.db"))
    try:
        sources = cfg.get("sources", {}) or {}
        rss_articles = fetch_rss_sources(
            sources.get("rss", []) or [],
            timeout=timeout,
            lookback_days=lookback_days,
        )
        web_articles = fetch_web_sources(
            sources.get("web", []) or [],
            timeout=timeout,
            lookback_days=lookback_days,
        )
        all_articles = rss_articles + web_articles
        logger.info("本次共采集到 %d 篇文章（RSS: %d, 网页: %d）", len(all_articles), len(rss_articles), len(web_articles))

        # 去重
        new_articles = []
        seen_in_run: set[str] = set()
        for art in all_articles:
            if art.uid in seen_in_run:
                continue
            seen_in_run.add(art.uid)
            if not ignore_seen and storage.is_seen(art.uid):
                continue
            new_articles.append(art)

        if max_items > 0 and len(new_articles) > max_items:
            logger.info("新文章数 (%d) 超过单次上限 (%d)，仅处理前 %d 篇。", len(new_articles), max_items, max_items)
            new_articles = new_articles[:max_items]

        email_cfg = cfg.get("email", {}) or {}
        send_when_empty = bool(email_cfg.get("send_when_empty", False))
        if not new_articles and not alerts and not send_when_empty:
            logger.info("没有需要处理的新文章。")
            return None

        article_filter = ArticleFilter(cfg.get("filter", {}) or {}, timeout=max(timeout, 30))
        kept_items: list[DigestItem] = []
        filtered_items: list[DigestItem] = []

        for art in new_articles:
            res = article_filter.evaluate(art)
            item = DigestItem(article=art, result=res)
            if res.keep:
                kept_items.append(item)
                logger.info("[保留 %d★ | %s | %s] %s", res.score, res.tag, res.method, art.title)
            else:
                filtered_items.append(item)
                logger.info("[过滤 %d★ | %s] %s (%s)", res.score, res.method, art.title, res.reason)

            if not dry_run:
                storage.save_article(art, res, sent=False)

        html_content = render_digest_html(kept_items, filtered_items, alerts=alerts)

        out_path: Path | None = None
        local_cfg = cfg.get("local_output", {}) or {}
        if local_cfg.get("enabled", True) or dry_run:
            out_path = save_local_html(html_content, local_cfg.get("output_dir", "output"))
            logger.info("本地 HTML 日报已保存: %s", out_path.resolve())

        should_send = bool(kept_items) or bool(alerts) or send_when_empty
        if not dry_run and should_send:
            prefix = "【需重新扫码】" if alerts else ""
            if kept_items:
                subject = f"{prefix}北理校园信息汇总 ({datetime.now().strftime('%m-%d')}) · 精选 {len(kept_items)} 条"
            else:
                subject = f"{prefix}北理校园信息汇总 ({datetime.now().strftime('%m-%d')}) · 今日无新精选（运行正常）"
            sent = send_email(email_cfg, subject, html_content)
            if sent:
                storage.mark_sent([it.article.uid for it in kept_items])
        elif dry_run:
            logger.info("dry-run 模式：不写入去重数据库、不发送邮件。")

        return out_path
    finally:
        storage.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="北京理工大学校内公众号与官网信息聚合过滤工具")
    parser.add_argument(
        "-c",
        "--config",
        default="config.yaml",
        help="配置文件路径（默认: config.yaml）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="试运行：只抓取、过滤并生成本地 HTML 预览，不发送邮件也不写入去重记录",
    )
    parser.add_argument(
        "--ignore-seen",
        action="store_true",
        help="忽略 SQLite 已读记录，重新处理最近的文章",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="限制本次最多处理的文章数（调试用）",
    )
    parser.add_argument(
        "--keepalive-only",
        action="store_true",
        help="仅执行微信读书 Cookie 自动续期，不抓取文章也不发邮件",
    )
    parser.add_argument(
        "--weread-login",
        action="store_true",
        help="弹出本机 Edge 浏览器扫码登录微信读书，并同步完整 Cookie 到 we-mp-rss",
    )
    args = parser.parse_args()
    if args.weread_login:
        cfg = load_config(Path(args.config))
        general = cfg.get("general", {}) or {}
        setup_logging(general.get("log_path", "logs/digest.log"))
        ok = interactive_weread_login(cfg.get("keepalive", {}) or {})
        sys.exit(0 if ok else 1)

    run_pipeline(
        config_path=Path(args.config),
        dry_run=args.dry_run,
        ignore_seen=args.ignore_seen,
        limit=args.limit,
        keepalive_only=args.keepalive_only,
    )


if __name__ == "__main__":
    main()
