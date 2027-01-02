# -*- coding: utf-8 -*-
"""v1.15.18 · 认对面时的「同版」闸门：季号按对面自己的名字算，分卷词必须一致

来由：143 条存量补绑实测，135 条认出里有 10 条把「第 N 季」认到了**基础剧名**上
（`母上攻略第二季` → `母上攻略` 24 集、`老丈人走后…第二季` → 基础剧 20 集、
`母子同欢第二季` → 16 集、`有五个姐姐的我第三季` → 10 集 …）。
根因：老代码 `same_edition(orig, title, want, want)` 把**条目的季号同时也当成对面的季号**，
两侧永远「同季」，闸门形同没装；而 `_tg_season_ok` 只在频道正文写了季号时才拦，
没写季号的基础剧照样放行。下一轮按「对面集数大就整轮走对面取片」，
等于把第一季的集往第二季成片里合。

这里钉住：
1) `side_edition_ok()` 的判定表：季号、分卷词（番外/上篇/下篇…）、版本标记；
2) `discover_side(..., "telegram")` 在真候选流上确实跳过基础剧、认同季那条；
3) 不误伤：不带季号、不带分卷词的条目照旧认；季字段为空时按名字里的「第二季」算。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

ok = 0
bad: list[str] = []


def check(cond, msg):
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


EO = core.side_edition_ok

# ---------------------------------------------------------------- 1) 判定表：季号
check(core.season_from_name("母上攻略第二季") == 2, "名字里的第二季要认得出季号")
check(EO("母上攻略第二季", "母上攻略", 2) is False,
      "「X第二季」不许认成基础剧「X」（对面是第 1 季的内容）")
check(EO("母上攻略第二季", "母上攻略第二季", 2) is True, "同名同季要认")
check(EO("有五个姐姐的我第三季", "有五个姐姐的我", 3) is False,
      "第三季认到基础剧要拦（实测对面 10 集 vs 本地 4 集）")
check(EO("有五个姐姐的我第一季", "有五个姐姐的我", 1) is True,
      "第一季认到没写季号的基础剧算同季（没写季＝第 1 季）")
check(EO("韵母攻略2048版第二季", "韵母攻略2048版", 2) is False,
      "「2048版第二季」认到「2048版」要拦（版本对、季不对）")
check(EO("韵母攻略2048版第二季", "韵母攻略2048版第二季", 2) is True,
      "两个后缀都一致才认")
check(EO("X第二季", "X第三季", 2) is False, "季号不同一律不认")
check(EO("X", "X第二季", 1) is False, "第 1 季条目不许认到第二季")
check(EO("妈妈陪我睡", "妈妈陪我睡", 0) is True, "都不带季号的同名条目照旧认（不误伤）")
check(EO("妈妈陪我睡", "妈妈陪我睡", 1) is True, "season 字段写 1、名字不带季也照旧认")

# ---------------------------------------------------------------- 2) 判定表：分卷词
check(EO("女友帮我操闺蜜番外", "女友帮我操闺蜜", 1) is False,
      "「X番外」不许认成「X」（番外常被主剧冒充）")
check(EO("女友帮我操闺蜜番外", "女友帮我操闺蜜番外", 1) is True, "番外认番外要认")
check(EO("黄金男孩：我和六个美女的绅士游戏-下篇", "黄金男孩：我和六个美女的绅士游戏", 1) is False,
      "下篇不许认成上篇/正片")
check(EO("黄金男孩：我和六个美女的绅士游戏-下篇", "黄金男孩：我和六个美女的绅士游戏-下篇", 1) is True,
      "下篇认下篇要认")
check(core.part_markers("某某特辑") == frozenset({"特辑"}), "分卷词识别")
check(core.part_markers("某某") == frozenset(), "没有分卷词就是空集")
check(EO("琼明神女录黄果", "琼明神女录黄果版", 1) is True,
      "只差一个「版」字的两种写法不该被拦（真实清单里 10 条是这么绑上的）")

# ---------------------------------------------------------------- 3) 真候选流：discover_side
real_search = core._tg_search_candidates
real_exists = core.tgsearch_exe


def cand(title, latest, score=0.95, chat="t.me/a"):
    return {"kind": "telegram", "chat": chat, "chat_title": "频道A", "title": title,
            "url": "", "latest": int(latest), "episodes": int(latest), "score": score}


def item(name, season=0, kind="youzi", iid="it"):
    return {"id": iid, "name": name, "kind": kind, "season": season, "have_upto": 4,
            "url": "https://youzidj.com/dramas/x", "alt": {}}


def bind(it, cands, cfg=None):
    core.tgsearch_exe = lambda cfg_: Path(sys.executable)
    core._tg_search_candidates = lambda *a, **k: list(cands)
    try:
        return core.discover_side(it, "telegram", cfg or {"settings": {}}, lambda _m: None)
    finally:
        core._tg_search_candidates = real_search
        core.tgsearch_exe = real_exists


# 候选顺序按分数排：基础剧 24 集分更高，老代码就会绑它
i1 = item("母上攻略第二季", season=2)
got1 = bind(i1, [cand("母上攻略", 24, 0.97), cand("母上攻略第二季", 5, 0.93)])
check(got1 is True, "同季候选存在时要认上")
check(i1["alt"]["telegram"]["latest"] == 5,
      f"要跳过基础剧 24 集那条、认第二季 5 集那条，实际 {i1['alt'].get('telegram', {}).get('latest')}")
check(i1["alt"]["telegram"]["title"] == "母上攻略第二季",
      f"绑上的对面标题要对，实际 {i1['alt'].get('telegram', {}).get('title')}")

# 只剩基础剧时：宁可留空也不认
i2 = item("老丈人走后，我成为了一家之主第二季", season=2)
got2 = bind(i2, [cand("老丈人走后，我成为了一家之主", 20, 0.97)])
check(got2 is False, "对面只有基础剧（20 集）时不许绑")
check("telegram" not in (i2.get("alt") or {}), f"没认出不该留半截身份，实际 {i2.get('alt')}")

# season 字段空着，名字里写着第二季：按名字算，仍不许认基础剧
i3 = item("母子同欢第二季", season=0)
got3 = bind(i3, [cand("母子同欢", 16, 0.97)])
check(got3 is False, "season 字段为空时也要按名字里的「第二季」拦基础剧")

# 番外不许认主剧
i4 = item("女友帮我操闺蜜番外", season=0)
got4 = bind(i4, [cand("女友帮我操闺蜜", 20, 0.96)])
check(got4 is False, "番外认到主剧要拦")
i5 = item("女友帮我操闺蜜番外", season=0)
got5 = bind(i5, [cand("女友帮我操闺蜜番外", 20, 0.96)])
check(got5 is True and i5["alt"]["telegram"]["latest"] == 20, "番外认番外要认")

# 不误伤：普通条目照旧认
i6 = item("妈妈是舞厅小姐", season=1)
got6 = bind(i6, [cand("妈妈是舞厅小姐", 24, 0.96)])
check(got6 is True and i6["alt"]["telegram"]["latest"] == 24, "普通条目（带 season 字段）照旧认")
i7 = item("办公室御姐攻略", season=0)
got7 = bind(i7, [cand("办公室御姐攻略", 10, 0.96)])
check(got7 is True and i7["alt"]["telegram"]["latest"] == 10, "普通条目（不带 season）照旧认")

# 第一季条目认到基础剧：要认（否则第一季全废）
i8 = item("有五个姐姐的我第一季", season=1)
got8 = bind(i8, [cand("有五个姐姐的我", 10, 0.95)])
check(got8 is True and i8["alt"]["telegram"]["latest"] == 10, "第一季认基础剧要认")

# 影库侧同样受分卷词管：番外条目不许认到主剧页
i9 = item("某某番外", season=1, kind="telegram")
check(EO("某某番外", "某某", 1) is False and EO("某某番外", "某某番外", 1) is True,
      "影库侧走的是同一个闸门")

print(f"通过 {ok} 项")
if bad:
    print("失败 %d 项：" % len(bad))
    for m in bad:
        print("  -", m)
    print("test_v11518_alt_edition_guard: 有失败")
    sys.exit(1)
print("test_v11518_alt_edition_guard: 全部通过")
