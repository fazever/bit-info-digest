from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.filter_llm import ArticleFilter
from src.mailer import render_digest_html
from src.models import Article, DigestItem
from src.storage import Storage


class TestPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.filter_cfg = {
            "user_profile": "北理工在校生，关注讲座、竞赛、招募和重要通知。",
            "whitelist_keywords": ["讲座", "竞赛", "招募", "报名", "通知"],
            "blacklist_keywords": ["喜报", "圆满落幕", "精彩回顾", "风采展示"],
            "llm": {
                "enabled": False,
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "",
                "model": "deepseek-chat",
                "min_score": 3,
            },
        }

    def test_rule_filter_blocks_promo_and_keeps_lecture(self) -> None:
        flt = ArticleFilter(self.filter_cfg)
        promo = Article(
            uid="rss:1",
            title="喜报！我院学子在XX活动中风采展示圆满落幕",
            url="https://example.com/1",
            source_name="某学院公众号",
            source_type="rss",
        )
        lecture = Article(
            uid="rss:2",
            title="【学术讲座】人工智能前沿论坛报名通知",
            url="https://example.com/2",
            source_name="计算机学院",
            source_type="rss",
            content="本周五晚 19:00 在良乡校区综合教学楼举办人工智能前沿讲座。",
        )
        r_promo = flt.evaluate(promo)
        r_lec = flt.evaluate(lecture)

        self.assertFalse(r_promo.keep)
        self.assertEqual(r_promo.tag, "宣传/无关")
        self.assertTrue(r_lec.keep)
        self.assertEqual(r_lec.tag, "讲座")

    @patch("src.filter_llm.requests.post")
    def test_llm_filter_parses_json_response(self, mock_post: MagicMock) -> None:
        cfg = dict(self.filter_cfg)
        cfg["llm"] = {
            "enabled": True,
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-test",
            "model": "deepseek-chat",
            "min_score": 3,
        }
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": '{"keep": true, "score": 5, "tag": "竞赛", "summary": "第十九届挑战杯校赛开始报名。", "deadline": "12月10日", "audience": "全体本科生及研究生", "reason": "重要学科竞赛"}'
                    }
                }
            ]
        }
        mock_post.return_value = mock_resp

        flt = ArticleFilter(cfg)
        art = Article(
            uid="rss:3",
            title="关于开展校级科创赛事的通知",
            url="https://example.com/3",
            source_name="校团委",
            source_type="rss",
            content="面向全体本科生及研究生，12月10日截止报名。",
            published_at=datetime(2026, 11, 29),
        )
        res = flt.evaluate(art)
        self.assertTrue(res.keep)
        self.assertEqual(res.method, "llm")
        self.assertEqual(res.score, 5)
        self.assertEqual(res.tag, "竞赛")
        self.assertEqual(res.deadline, "12月10日")

    def test_storage_dedup_and_html_render(self) -> None:
        flt = ArticleFilter(self.filter_cfg)
        art = Article(
            uid="web:abc",
            title="关于开展本科生科研训练项目招募的通知",
            url="https://jwb.bit.edu.cn/test.htm",
            source_name="北理工教务部",
            source_type="web",
            published_at=datetime(2026, 11, 28),
            content="面向全校本科生开放报名。",
        )
        res = flt.evaluate(art)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            st = Storage(db_path)
            self.assertFalse(st.is_seen(art.uid))
            st.save_article(art, res)
            self.assertTrue(st.is_seen(art.uid))
            st.mark_sent([art.uid])
            st.close()

        html_doc = render_digest_html([DigestItem(art, res)], [])
        self.assertIn("北理校园信息汇总日报", html_doc)
        self.assertIn(art.title, html_doc)


if __name__ == "__main__":
    unittest.main()
