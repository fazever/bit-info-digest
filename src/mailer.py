from __future__ import annotations

import html
import logging
import os
import smtplib
from collections import defaultdict
from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from typing import Any

from src.models import DigestItem

logger = logging.getLogger(__name__)

TAG_ORDER = ["讲座", "竞赛", "招募", "奖助/交流", "通知", "其他"]
TAG_COLORS = {
    "讲座": "#2563eb",
    "竞赛": "#dc2626",
    "招募": "#059669",
    "奖助/交流": "#d97706",
    "通知": "#4f46e5",
    "其他": "#64748b",
}


def render_digest_html(
    kept_items: list[DigestItem],
    filtered_items: list[DigestItem],
    generated_at: datetime | None = None,
    alerts: list[str] | None = None,
) -> str:
    now = generated_at or datetime.now()
    date_str = now.strftime("%Y-%m-%d %H:%M")

    alerts_html = ""
    if alerts:
        alert_rows = "".join(
            f"<div style='margin-bottom:4px;'>&#9888;&#65039; {html.escape(msg)}</div>"
            for msg in alerts
        )
        alerts_html = f"""
        <div style="margin-top:14px;padding:12px 16px;background:#fef2f2;border:1px solid #fecaca;border-left:4px solid #dc2626;border-radius:8px;color:#991b1b;font-size:13px;line-height:1.6;">
          <div style="font-weight:700;margin-bottom:4px;">系统提醒（需要你处理）</div>
          {alert_rows}
        </div>
        """

    grouped: dict[str, list[DigestItem]] = defaultdict(list)
    for item in kept_items:
        grouped[item.result.tag].append(item)

    sections_html: list[str] = []
    ordered_tags = [t for t in TAG_ORDER if t in grouped] + [
        t for t in grouped if t not in TAG_ORDER
    ]

    for tag in ordered_tags:
        items = sorted(grouped[tag], key=lambda x: x.result.score, reverse=True)
        color = TAG_COLORS.get(tag, "#475569")
        cards_html: list[str] = []
        for item in items:
            a = item.article
            r = item.result
            pub = a.published_at.strftime("%Y-%m-%d") if a.published_at else "日期未知"
            meta_badges = [
                f"<span style='color:#475569;'>来源：{html.escape(a.source_name)}</span>",
                f"<span style='color:#64748b;'>发布：{pub}</span>",
                f"<span style='color:#0f766e;'>推荐度：{'★' * max(1, min(5, r.score))}</span>",
            ]
            if r.deadline:
                meta_badges.append(
                    f"<span style='background:#fef2f2;color:#b91c1c;padding:2px 6px;border-radius:4px;font-weight:600;'>截止：{html.escape(r.deadline)}</span>"
                )
            if r.audience:
                meta_badges.append(
                    f"<span style='background:#eff6ff;color:#1d4ed8;padding:2px 6px;border-radius:4px;'>面向：{html.escape(r.audience)}</span>"
                )

            cards_html.append(
                f"""
                <div style="border:1px solid #e2e8f0;border-left:4px solid {color};border-radius:8px;padding:14px 16px;margin-bottom:12px;background:#ffffff;">
                  <div style="font-size:16px;font-weight:600;line-height:1.45;margin-bottom:6px;">
                    <a href="{html.escape(a.url)}" target="_blank" style="color:#0f172a;text-decoration:none;">{html.escape(a.title)}</a>
                  </div>
                  <div style="font-size:12px;display:flex;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
                    {"".join(meta_badges)}
                  </div>
                  <div style="font-size:14px;color:#334155;line-height:1.6;">
                    {html.escape(r.summary)}
                  </div>
                  <div style="margin-top:8px;font-size:12px;">
                    <a href="{html.escape(a.url)}" target="_blank" style="color:{color};text-decoration:none;">查看原文 &rarr;</a>
                  </div>
                </div>
                """
            )

        sections_html.append(
            f"""
            <div style="margin-top:22px;">
              <h2 style="font-size:16px;margin:0 0 10px 0;color:{color};border-bottom:1px solid #e2e8f0;padding-bottom:6px;">
                {html.escape(tag)}（{len(items)}）
              </h2>
              {"".join(cards_html)}
            </div>
            """
        )

    if not kept_items:
        body_main = """
        <div style="padding:24px;text-align:center;color:#64748b;background:#f8fafc;border-radius:8px;margin-top:16px;">
          本次暂无符合条件的新通知、讲座、竞赛或招募消息。
        </div>
        """
    else:
        body_main = "".join(sections_html)

    filtered_list_html = ""
    if filtered_items:
        rows = "".join(
            f"<li style='margin-bottom:4px;'><a href='{html.escape(it.article.url)}' style='color:#64748b;text-decoration:none;'>"
            f"{html.escape(it.article.title)}</a>"
            f" <span style='color:#94a3b8;'>[{html.escape(it.article.source_name)} · {html.escape(it.result.reason)}]</span></li>"
            for it in filtered_items
        )
        filtered_list_html = f"""
        <div style="margin-top:28px;padding-top:14px;border-top:1px dashed #cbd5e1;font-size:12px;color:#64748b;">
          <div style="font-weight:600;margin-bottom:6px;">已自动过滤的纯宣传/低相关推送（{len(filtered_items)} 条，供核对）：</div>
          <ul style="margin:0;padding-left:18px;line-height:1.6;">{rows}</ul>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>北理校园信息汇总 - {now.strftime('%Y-%m-%d')}</title>
</head>
<body style="margin:0;padding:20px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif;color:#0f172a;">
  <div style="max-width:740px;margin:0 auto;background:#ffffff;border-radius:12px;padding:24px 28px;box-shadow:0 2px 10px rgba(15,23,42,0.06);">
    <div style="border-bottom:2px solid #0f172a;padding-bottom:12px;">
      <h1 style="margin:0;font-size:20px;color:#0f172a;">北理校园信息汇总日报</h1>
      <div style="margin-top:6px;font-size:13px;color:#64748b;">
        生成时间：{date_str} &nbsp;|&nbsp; 精选 <strong>{len(kept_items)}</strong> 条 &nbsp;|&nbsp; 已过滤 <strong>{len(filtered_items)}</strong> 条纯宣传/无关推送
      </div>
    </div>
    {alerts_html}
    {body_main}
    {filtered_list_html}
    <div style="margin-top:24px;font-size:11px;color:#94a3b8;text-align:center;">
      由 BIT Info Digest 自动生成 · 仅用于个人校园信息聚合
    </div>
  </div>
</body>
</html>
"""


def save_local_html(html_content: str, output_dir: str | Path) -> Path:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"digest_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.html"
    out_path = out_dir / filename
    out_path.write_text(html_content, encoding="utf-8")
    return out_path


def send_email(
    email_cfg: dict[str, Any],
    subject: str,
    html_content: str,
) -> bool:
    if not email_cfg.get("enabled", False):
        logger.info("邮件发送未启用（email.enabled=false），跳过发送。")
        return False

    smtp_host = str(email_cfg.get("smtp_host", "")).strip()
    smtp_port = int(email_cfg.get("smtp_port", 465))
    use_ssl = bool(email_cfg.get("use_ssl", True))
    username = str(email_cfg.get("username", "")).strip()
    password = (
        os.environ.get("BIT_DIGEST_SMTP_PASSWORD", "").strip()
        or str(email_cfg.get("password", "")).strip()
    )
    sender_name = str(email_cfg.get("sender_name", "北理校园情报小助手")).strip()
    to_addrs = [str(a).strip() for a in email_cfg.get("to_addrs", []) if str(a).strip()]

    if not (smtp_host and username and password and to_addrs):
        logger.warning("邮件配置不完整（缺少 smtp_host/username/password/to_addrs），跳过发送。")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header(sender_name, "utf-8")), username))
    msg["To"] = ", ".join(to_addrs)
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    if use_ssl:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
            server.login(username, password)
            server.sendmail(username, to_addrs, msg.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.starttls()
            server.login(username, password)
            server.sendmail(username, to_addrs, msg.as_string())

    logger.info("邮件已发送至: %s", ", ".join(to_addrs))
    return True
