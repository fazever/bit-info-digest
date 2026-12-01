from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Article:
    """采集到的原始文章/通知。"""

    uid: str
    title: str
    url: str
    source_name: str
    source_type: str  # "rss" | "web"
    category: str = ""
    published_at: Optional[datetime] = None
    content: str = ""


@dataclass
class FilterResult:
    """过滤与大模型摘要结果。"""

    keep: bool
    score: int  # 1-5
    tag: str  # 讲座 | 竞赛 | 招募 | 通知 | 奖助/交流 | 宣传/无关 | 其他
    summary: str
    deadline: str = ""
    audience: str = ""
    reason: str = ""
    method: str = "rule"  # "rule" | "llm"


@dataclass
class DigestItem:
    """进入最终汇总日报的条目。"""

    article: Article
    result: FilterResult
    created_at: datetime = field(default_factory=datetime.now)
