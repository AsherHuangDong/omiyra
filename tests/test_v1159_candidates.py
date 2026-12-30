# -*- coding: utf-8 -*-
"""v1.15.9：候选表相似度按季区分 + 「站点/频道」列不再等于来源名。

三组断言（同名 / 带季 / 无关）+ 站点列用例。全部纯函数，不开窗、不联网、不写库。
"""

from __future__ import annotations

import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core          # noqa: E402


class ScoreCandidateTest(unittest.TestCase):
    """候选表分数：同名 1.00、带季明显低、无关 < 0.6。"""

    def test_same_name_is_one(self) -> None:
        self.assertEqual(core.score_candidate("爱情公寓", "爱情公寓"), 1.0)
        # 空格/全半角这类写法差异仍算同名
        self.assertEqual(core.score_candidate("爱情公寓", " 爱情公寓 "), 1.0)

    def test_season_mismatch_much_lower(self) -> None:
        """带季的必须明显低于同名——这正是老版把整列显示成 1.00 的毛病。"""
        same = core.score_candidate("爱情公寓", "爱情公寓")
        s3 = core.score_candidate("爱情公寓", "爱情公寓 第三季")
        s2 = core.score_candidate("爱情公寓", "爱情公寓 第二季")
        self.assertEqual(s3, core.SEASON_GAP_MIXED)
        self.assertEqual(s2, core.SEASON_GAP_MIXED)
        self.assertLess(s3, same - 0.10)          # 差 ≥ 0.10 才算"明显"
        self.assertLess(s2, same - 0.10)
        # 两边都写了季、季号不同：再低一档
        self.assertEqual(core.score_candidate("爱情公寓 第二季", "爱情公寓 第三季"),
                         core.SEASON_GAP_DIFF)
        self.assertLess(core.SEASON_GAP_DIFF, core.SEASON_GAP_MIXED)
        # 同季两处写法（第二季 / S2）应当算同一季 → 1.00
        self.assertEqual(core.score_candidate("爱情公寓 第二季", "爱情公寓 S2"), 1.0)

    def test_unrelated_stays_below_060(self) -> None:
        for other in ("武林外传", "琼明神女录暗黑版", "我在修仙世界当咸鱼的那些年（黄果版）"):
            with self.subTest(title=other):
                self.assertLess(core.score_candidate("爱情公寓", other), 0.60)

    def test_edition_suffix_is_not_same_name(self) -> None:
        """「特别篇（未删减版）」是同一部剧的另一个版本：不能给 1.00，但也不能掉出候选。"""
        v = core.score_candidate("爱情公寓", "爱情公寓 特别篇（未删减版）")
        self.assertEqual(v, core.SEASON_GAP_EDITION)
        self.assertLess(v, 1.0)
        self.assertGreaterEqual(v, 0.80)          # 仍要出现在候选表里（阈值 0.80）


class SiteColumnTest(unittest.TestCase):
    """「站点 / 频道」列：给域名 + 站内路径，不能再是品牌名。"""

    def test_site_of_url(self) -> None:
        self.assertEqual(core.site_of_url("https://youzidj.com/dramas/floor-33/"),
                         "youzidj.com/dramas/floor-33")
        self.assertEqual(core.site_of_url("https://www.yeguodj.com/drama/detail/4775/"),
                         "yeguodj.com/drama/detail/4775")
        self.assertEqual(core.site_of_url(""), "")

    def test_site_is_not_source_label(self) -> None:
        for src, url in (("youzi", "https://youzidj.com/dramas/ipartment/"),
                         ("yeguo", "https://yeguodj.com/drama/detail/4775/")):
            with self.subTest(src=src):
                site = core.site_of_url(url)
                self.assertTrue(site)
                self.assertNotEqual(site, core.SRC_LABELS.get(src, src))
                self.assertNotIn(core.SRC_LABELS.get(src, src), site)


if __name__ == "__main__":
    unittest.main(verbosity=2)
