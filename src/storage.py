from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from src.models import Article, FilterResult


class Storage:
    """基于 SQLite 的文章去重与历史记录存储。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS articles (
                uid TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                category TEXT,
                published_at TEXT,
                kept INTEGER NOT NULL,
                score INTEGER NOT NULL,
                tag TEXT,
                summary TEXT,
                deadline TEXT,
                audience TEXT,
                reason TEXT,
                method TEXT,
                sent INTEGER NOT NULL DEFAULT 0,
                processed_at TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def is_seen(self, uid: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM articles WHERE uid = ?", (uid,))
        return cur.fetchone() is not None

    def save_article(self, article: Article, result: FilterResult, sent: bool = False) -> None:
        pub_str = article.published_at.isoformat() if article.published_at else None
        self.conn.execute(
            """
            INSERT OR REPLACE INTO articles (
                uid, title, url, source_name, source_type, category, published_at,
                kept, score, tag, summary, deadline, audience, reason, method,
                sent, processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                article.uid,
                article.title,
                article.url,
                article.source_name,
                article.source_type,
                article.category,
                pub_str,
                1 if result.keep else 0,
                result.score,
                result.tag,
                result.summary,
                result.deadline,
                result.audience,
                result.reason,
                result.method,
                1 if sent else 0,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()

    def mark_sent(self, uids: list[str]) -> None:
        if not uids:
            return
        self.conn.executemany(
            "UPDATE articles SET sent = 1 WHERE uid = ?",
            [(uid,) for uid in uids],
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
