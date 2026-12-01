from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import requests

from src.models import Article, FilterResult

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一位专门服务北京理工大学在校生的校园信息筛选助手。
你的核心任务：判断一篇校园公众号推文或校内网站通知是否对学生具有实际参与价值或知情价值，并过滤掉“纯宣传/活动回顾/喜报/风采展示/领导调研/节日问候”等推送。

请严格只输出一个 JSON 对象，不要包含 markdown 代码块或多余解释，字段如下：
{
  "keep": true 或 false,
  "score": 1到5的整数（5=高度重要或高价值机会；4=值得关注的讲座/竞赛/招募/通知；3=一般性通知；2=偏宣传但略有信息；1=纯宣传/回顾/无关）,
  "tag": "讲座" | "竞赛" | "招募" | "通知" | "奖助/交流" | "宣传/无关" | "其他",
  "summary": "不超过90字的精炼中文摘要，直接说清楚是什么事、有什么收获或要求",
  "deadline": "提取的报名/提交截止时间（如无则填空字符串）",
  "audience": "面向人群（如：全体本科生、研究生、不限专业等；如未提及则填空字符串）",
  "reason": "一句话说明保留或过滤的理由"
}
"""


def _extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


def _guess_tag_by_rule(text: str) -> str:
    if any(k in text for k in ("讲座", "报告", "论坛", "沙龙", "宣讲", "工作坊")):
        return "讲座"
    if any(k in text for k in ("竞赛", "大赛", "挑战杯", "互联网+", "大创")):
        return "竞赛"
    if any(k in text for k in ("招募", "招新", "纳新", "志愿者", "实习")):
        return "招募"
    if any(k in text for k in ("奖学金", "评优", "交换", "交流", "公派", "推免")):
        return "奖助/交流"
    if any(k in text for k in ("通知", "公告", "选课", "考试", "报名", "选拔", "遴选")):
        return "通知"
    return "其他"


def _rule_evaluate(
    article: Article,
    whitelist: list[str],
    blacklist: list[str],
) -> FilterResult:
    title = article.title
    text_all = f"{article.title}\n{article.content[:600]}"
    hit_white = [kw for kw in whitelist if kw in title]
    hit_black = [kw for kw in blacklist if kw in title]

    if hit_black and not hit_white:
        return FilterResult(
            keep=False,
            score=1,
            tag="宣传/无关",
            summary=article.title,
            reason=f"命中纯宣传/回顾黑名单关键词: {', '.join(hit_black[:3])}",
            method="rule",
        )

    if hit_white:
        snippet = article.content[:110].replace("\n", " ").strip()
        summary = snippet + ("..." if len(article.content) > 110 else "") if snippet else article.title
        return FilterResult(
            keep=True,
            score=4,
            tag=_guess_tag_by_rule(text_all),
            summary=summary,
            reason=f"命中关注关键词: {', '.join(hit_white[:3])}",
            method="rule",
        )

    # 校内教务部网站默认偏重要通知，规则模式下保守保留
    if article.source_type == "web":
        snippet = article.content[:110].replace("\n", " ").strip()
        summary = snippet + ("..." if len(article.content) > 110 else "") if snippet else article.title
        return FilterResult(
            keep=True,
            score=3,
            tag=_guess_tag_by_rule(text_all),
            summary=summary,
            reason="校内官网通知（规则模式默认保留）",
            method="rule",
        )

    return FilterResult(
        keep=False,
        score=2,
        tag="宣传/无关",
        summary=article.title,
        reason="规则模式：标题未命中关注关键词",
        method="rule",
    )


class ArticleFilter:
    """两阶段过滤器：本地关键词预筛 + OpenAI 兼容大模型精准过滤与摘要。"""

    def __init__(self, filter_cfg: dict[str, Any], timeout: int = 30) -> None:
        self.user_profile = str(filter_cfg.get("user_profile", "")).strip()
        self.whitelist = [str(k) for k in filter_cfg.get("whitelist_keywords", []) if k]
        self.blacklist = [str(k) for k in filter_cfg.get("blacklist_keywords", []) if k]
        self.timeout = timeout

        llm_cfg = filter_cfg.get("llm", {}) or {}
        self.llm_enabled = bool(llm_cfg.get("enabled", False))
        self.base_url = str(llm_cfg.get("base_url", "")).rstrip("/")
        self.api_key = (
            os.environ.get("BIT_DIGEST_LLM_API_KEY", "").strip()
            or str(llm_cfg.get("api_key", "")).strip()
        )
        self.model = str(llm_cfg.get("model", "deepseek-chat")).strip()
        self.min_score = int(llm_cfg.get("min_score", 3))
        self.max_content_chars = int(llm_cfg.get("max_content_chars", 1800))

        self.llm_ready = bool(self.llm_enabled and self.base_url and self.api_key and self.model)
        if self.llm_enabled and not self.llm_ready:
            logger.warning(
                "已启用大模型过滤但未检测到 API Key（可配置 config.yaml 或环境变量 BIT_DIGEST_LLM_API_KEY），将自动降级为本地规则模式。"
            )

    def evaluate(self, article: Article) -> FilterResult:
        # 阶段 1：标题明确命中黑名单且未命中白名单 -> 直接本地过滤，节省 Token
        hit_white = [kw for kw in self.whitelist if kw in article.title]
        hit_black = [kw for kw in self.blacklist if kw in article.title]
        if hit_black and not hit_white:
            return FilterResult(
                keep=False,
                score=1,
                tag="宣传/无关",
                summary=article.title,
                reason=f"本地预过滤命中黑名单: {', '.join(hit_black[:3])}",
                method="rule",
            )

        if not self.llm_ready:
            return _rule_evaluate(article, self.whitelist, self.blacklist)

        try:
            return self._call_llm(article)
        except Exception as exc:
            logger.warning("大模型评估失败 [%s]，降级为规则模式: %s", article.title, exc)
            return _rule_evaluate(article, self.whitelist, self.blacklist)

    def _call_llm(self, article: Article) -> FilterResult:
        content_preview = (article.content or "")[: self.max_content_chars].strip()
        if not content_preview:
            content_preview = "（无正文，仅提供标题与来源）"

        pub_str = article.published_at.strftime("%Y-%m-%d") if article.published_at else "未知"
        user_prompt = (
            f"【用户画像与偏好】\n{self.user_profile}\n\n"
            f"【待筛选内容】\n"
            f"- 来源：{article.source_name}（分类：{article.category}）\n"
            f"- 发布日期：{pub_str}\n"
            f"- 标题：{article.title}\n"
            f"- 正文节选：\n{content_preview}\n"
        )

        endpoint = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        raw_content = data["choices"][0]["message"]["content"]
        parsed = _extract_json_object(raw_content)

        score = int(parsed.get("score", 1))
        keep_flag = bool(parsed.get("keep", False)) and score >= self.min_score
        return FilterResult(
            keep=keep_flag,
            score=score,
            tag=str(parsed.get("tag", "其他")).strip() or "其他",
            summary=str(parsed.get("summary", article.title)).strip() or article.title,
            deadline=str(parsed.get("deadline", "")).strip(),
            audience=str(parsed.get("audience", "")).strip(),
            reason=str(parsed.get("reason", "")).strip(),
            method="llm",
        )
