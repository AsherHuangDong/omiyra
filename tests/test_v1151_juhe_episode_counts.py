# -*- coding: utf-8 -*-
"""v1.15.1：添加对话框里搜出来的影库候选要能直接看到集数。

背景（2026-12-29）：用户截图里「集数」一列是「—」——聚合影库搜索只回标题和链接，
集数是空的。现在搜索收尾时对每条影库候选多读一次剧集页，把「共 N 集」补上；
读不到就留空显示「—」，不拿别的数字顶上。

这组断言盯住：集数补齐、多季按最多的一季报、读不到不编数字、界面文案口径。
不联网：CatalogService 换成假对象，detail 直接回构造好的季/集。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core      # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def season(name: str, indexes: list[int]):
    eps = [SimpleNamespace(index=i, name=f"第{i}集", url=f"u{i}", locked=False)
           for i in indexes]
    return SimpleNamespace(name=name, episodes=eps, url="")


def detail(seasons):
    return SimpleNamespace(title="随便", seasons=seasons, cover="", desc="")


class FakeCatalog:
    """按 url 决定给什么剧集页：正常、多季、空、直接抛错。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def detail(self, source_id: str, url: str):
        self.calls.append((source_id, url))
        if url.endswith("/boom"):
            raise RuntimeError("剧集页 502")
        if url.endswith("/empty"):
            return detail([])
        if url.endswith("/multi3"):
            return detail([season("第一季", list(range(1, 11))),
                           season("第三季", list(range(1, 5)))])
        if url.endswith("/multi"):
            return detail([season("第一季", list(range(1, 11))),
                           season("第二季", list(range(1, 5)))])
        return detail([season("正片", list(range(1, 31)))])


def cand(url: str, source: str = "youzi", kind: str = "youzi", label: str | None = None) -> dict:
    return {"kind": kind, "source": source, "title": f"剧 {url}",
            "url": url, "score": 0.95,
            "source_label": label or core.SRC_LABELS.get(source, source),
            "detail": core.SRC_LABELS.get(source, source)}


def main() -> None:
    # 1) 正常一部：补上「共 30 集」，详情列带上集数，Telegram 候选不动
    core.clear_detail_cache()
    cat = FakeCatalog()
    rows = [cand("https://youzidj.com/dramas/a1"),
            {"kind": "telegram", "chat": "t.me/x", "title": "剧", "score": 0.9,
             "latest": 4, "episodes": 3, "detail": "频道｜1–4 集"}]
    core._juhe_annotate_counts(rows, cat, lambda _m: None)
    check(rows[0].get("episodes") == 30, "正常一部应补上 episodes=30")
    check(rows[0].get("latest") == 30, "正常一部 latest 应为 30")
    check("共 30 集" not in str(rows[0].get("detail")),
          "单季的集数只出现在集数列，详情列不重复")
    check(len(cat.calls) == 1, "8 条 Telegram 候选不该触发剧集页请求")
    check(rows[1].get("detail") == "频道｜1–4 集", "Telegram 候选的详情列不应被改写")

    # 2) 多季页面、剧名没点季：报「集数最多的那一季」，并说明整页有几季
    core.clear_detail_cache()
    multi = [cand("https://youzidj.com/dramas/multi")]
    core._juhe_annotate_counts(multi, FakeCatalog(), lambda _m: None)
    check(multi[0].get("episodes") == 10, "没点季时按最多的那一季报 10 集")
    check(multi[0].get("latest") == 10, "没点季时 latest 应取最多的那一季（10 集）")
    check(multi[0].get("seasons") == 2, "多季应记 seasons=2")
    check("2 季" in str(multi[0].get("detail")), "多季应在详情列说明季数")

    # 2b) 剧名点明第 3 季：一页装多季时不能报整页集数，要报那一季的
    core.clear_detail_cache()
    third = [dict(cand("https://youzidj.com/dramas/multi3"),
                  title="有五个姐姐的我 · 第3季")]
    core._juhe_annotate_counts(third, FakeCatalog(), lambda _m: None, name="有五个姐姐的我第三季")
    check(third[0].get("episodes") == 4, "点了第 3 季应报那一季的 4 集，不是整页 14 集")
    check(third[0].get("latest") == 4, "点了第 3 季 latest 应为 4")
    check("整页 2 季 14 集" in str(third[0].get("detail")),
          "详情列应说明整页其实几季几集（集数不在这一列重复）")

    # 3) 剧集页读不到：不许编数字，只留空 + 记一句日志
    core.clear_detail_cache()
    notes: list[str] = []
    bad_row = [cand("https://youzidj.com/dramas/boom")]
    core._juhe_annotate_counts(bad_row, FakeCatalog(), notes.append)
    check("episodes" not in bad_row[0], "读不到时不能写 episodes")
    check("latest" not in bad_row[0], "读不到时不能写 latest")
    check(bad_row[0].get("detail") == "柚子短剧", "读不到时详情列保持原样")
    check(any("集数没读到" in n for n in notes), "读不到应在日志里说一句")

    # 4) 一集都没解析出来：同样是留空，不当成 0 集
    core.clear_detail_cache()
    empty = [cand("https://youzidj.com/dramas/empty")]
    core._juhe_annotate_counts(empty, FakeCatalog(), lambda _m: None)
    check(empty[0].get("episodes") in (None, 0) and not empty[0].get("episodes"),
          "空剧集页不能算出集数")

    # 5) 野果候选走同一条路（source 不同、接口一样）
    core.clear_detail_cache()
    yg = [cand("https://yeguodj.com/detail/b1", source="yeguo")]
    core._juhe_annotate_counts(yg, FakeCatalog(), lambda _m: None)
    check(yg[0].get("episodes") == 30, "野果候选也应补上集数")
    check(str(yg[0].get("detail")).startswith("野果短剧"), "野果详情列用野果的显示名")

    # 6) 界面口径：影库写「共 N 集」，Telegram 写「第 N 集」，都没有就「—」
    import gui      # noqa: E402 - 只为取那个静态方法，不建窗口

    check(gui.SmartAddDialog._episode_text({"kind": "youzi", "episodes": 30}) == "共 30 集",
          "界面：影库候选显示「共 30 集」")
    check(gui.SmartAddDialog._episode_text({"kind": "youzi"}) == "—",
          "界面：影库候选没读到集数显示「—」")
    check(gui.SmartAddDialog._episode_text({"kind": "telegram", "latest": 4}) == "第 4 集",
          "界面：Telegram 候选仍显示「第 4 集」")

    print(f"通过 {ok} 项")
    if bad:
        for b in bad:
            print("FAILED", b)
        raise SystemExit(1)
    print("test_v1151_juhe_episode_counts: 全部通过")


if __name__ == "__main__":
    main()
