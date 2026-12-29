# -*- coding: utf-8 -*-
"""v1.15.3：条目名比频道正文少一段时，也要认得出这部剧。

背景（2026-12-29）：清单里「琼明暗黑版」这条 Telegram 条目一条报
「全部会话里也没认出这部剧属于哪个频道」，可同一部剧在下载器客户端里明明搜得到。
真机取证：`tgsearch -global -q 琼明暗黑版` 命中 45 条，其中 3 条是正片，正文写的是
「琼明神女录暗黑版 / 琼明神女录 暗黑版 第1集」。老规则（互相包含、前 5 字相同、
长度 ≥6 且相似度 ≥0.88）对 5 个字的「琼明暗黑版」三条都够不着，于是搜到了也丢掉。

这一版加两条容错：
- `_tg_same`：短名字的字**按顺序**散落在长名字里（中间插了几个字）也算同一部；
- `_tg_span_match`：正文没写书名号时，从正文里把这一段抠出来当剧名。

再加两条说明：认不出时告诉用户「正文里的剧名是 X」，频道缺集 / 只有试播集时点出来。

不联网：`_tg_search` 全部换成假数据，命中文本取自当天真实搜索结果。
"""
import sys
from pathlib import Path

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


def make_video(vid: int, ext: str = "mp4") -> dict:
    return {"id": vid, "file": f"v{vid}.{ext}", "ext": ext, "size": 1024,
            "duration": 600}


def make_hit(chat_id: int, username: str, title: str, text: str,
             eps: int = 1, first_ep: int = 1, vid0: int = 100,
             with_video: bool = True) -> dict:
    album = [make_video(vid0 + i) for i in range(eps)] if with_video else []
    return {"id": vid0, "text": text, "date": 1, "groupedId": 0, "album": album,
            "chatId": chat_id, "chatTitle": title, "chatUsername": username,
            "chatKind": "channel", "firstEp": first_ep}


def page_of(hits, title: str = "全部会话") -> dict:
    return {"chatId": 0, "chatTitle": title, "query": "", "kind": "all",
            "total": len(hits), "scanned": len(hits), "hasMore": False, "hits": hits}


CFG = {"settings": {"telegram_search_limit": 100, "telegram_search_timeout": 60,
                    "library_dir": "."}, "items": []}

# 当天真实命中的三条正片（原样摘录正文，只截短了尾巴）
REAL_HITS = [
    make_hit(1, "huangguo", "AI短剧|黄果|红果|AI成人短剧",
             "【全网首发】— ❗️❗️❗️\n🌟⚡️🔥【琼明神女录暗黑版】第1.1集 #改编 #暗黑版 #琼明神女录\n"
             "《琼明神女录暗黑版》EP1.1 完整剧集后续上线 ⭐⭐⭐", vid0=2156),
    make_hit(2, "manju", "ai短剧漫剧电影小镇",
             "#黄果短剧 #Ai成人短剧 #ai短剧 琼明神女录 暗黑版 第1集\n\n试道大会 陆嘉靖篇",
             vid0=71944),
    make_hit(3, "jingxuan", "Ai成人短剧精选",
             "#ai短剧 #Ai成人短剧 琼明神女录 暗黑版 第1集\n\n试道大会 陆嘉靖篇",
             vid0=54886),
]

# 1) 剧名容错：中间插字要认，插的是另一部剧的关键字不能认
check(core._tg_same("琼明暗黑版", "琼明神女录暗黑版") is True,
      "少写「神女录」应该仍认成同一部")
check(core._tg_same("琼明暗黑版", "琼明神女录 暗黑版") is True,
      "正文里带空格也要认（归一化后比）")
check(core._tg_same(core._tg_norm("琼明暗黑版"), core._tg_norm("琼明神女录暗黑版")) is True,
      "归一化之后仍然要认")
check(core._tg_same("琼明暗黑版", "琼明神女录道主篇") is False,
      "暗黑版不能认成道主篇")
check(core._tg_same("琼明神女录道主篇", "琼明神女录暗黑版") is False,
      "道主篇也不能认成暗黑版")
check(core._tg_same("神女录", "琼明神女录暗黑版") is False,
      "3 个字太短，不许按插字放宽")
check(core._tg_same("妈妈", "我的妈妈是老师") is False,
      "「妈妈」这种 2 字名不能因为插字规则串剧")
check(core._tg_same("有五个姐姐的我", "有五个姐姐的我第二季") is True,
      "插「第二季」仍算同一部（季号由 _tg_season_ok 单独把关）")

# 2) 正文里抠剧名：能抠出这一段，跨度太大的广告文案抠不出来
check(core._tg_span_match(core._tg_norm("琼明神女录 暗黑版 第1集"), "琼明暗黑版")
      == "琼明神女录暗黑版",
      f"应从正文抠出「琼明神女录暗黑版」，实际 {core._tg_span_match(core._tg_norm('琼明神女录 暗黑版 第1集'), '琼明暗黑版')!r}")
check(core._tg_span_match("琼xxx明xxx暗xxx黑xxx版", "琼明暗黑版") == "",
      "字离得太远的不能当成剧名")
check(core._tg_span_match(core._tg_norm("完全没有关系的剧 琼 明"), "琼明暗黑版") == "",
      "缺字的正文不能抠出剧名")

# 3) 用真实三条命中解析：一部剧、只到第 1 集、剧名取正文写法
eps, title = core._tg_parse_hits(REAL_HITS, "琼明暗黑版")
check(sorted(eps) == [1], f"应认出第 1 集，实际 {sorted(eps)}")
check(title == "琼明神女录暗黑版", f"正文剧名应取「琼明神女录暗黑版」，实际 {title!r}")
groups = core._tg_group_hits(REAL_HITS, "琼明暗黑版")
check(len(groups) == 1, f"三条命中应归成一部，实际 {len(groups)} 组")
check(sum(g["hits"] for g in groups.values()) == 3,
      f"三条正片都应算进这一组，实际 {sum(g['hits'] for g in groups.values())}")

# 4) 广告号的长文案 + 没视频的消息不能算进来
noise = [
    make_hit(9, "daohang", "搜索引擎 中文导航 超级索引",
             "🥇全国站街资源_全国扫街_暗巷分享\n🥈寻欢丨全国站街/红灯区公开榜\n"
             "琼 明 神 女 录 暗 黑 版 这几个字散落在一大段广告里", with_video=False),
    make_hit(1, "huangguo", "AI短剧|黄果|红果|AI成人短剧",
             "【琼明神女录暗黑版】第1集", with_video=False),
]
check(core._tg_group_hits(noise, "琼明暗黑版") == {},
      "没有视频的消息和长广告都不该被认成这部剧")

# 5) 跨会话定位：条目名少一段也要能锁定频道
real_search = core._tg_search
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(REAL_HITS)
item = {"id": "qm", "name": "琼明暗黑版", "kind": "telegram", "telegram_chat": "",
        "have_upto": 1}
logs: list[str] = []
hint: dict = {}
locked = core._tg_locate_chat(item, CFG, logs.append, "琼明暗黑版", hint=hint)
check(locked == "t.me/huangguo", f"应锁定黄果频道，实际 {locked}")
check(item.get("telegram_chat") == "t.me/huangguo", "应把频道写回条目")
check(hint == {}, "认出来了就不该留失败提示")

# 6) 整轮检查：认到频道、只到第 1 集时要说清「后面还没发」
item2 = {"id": "qm2", "name": "琼明暗黑版", "kind": "telegram", "telegram_chat": "",
         "have_upto": 1}
res = core.check_telegram(item2, CFG, logs.append)
check(not res.error, f"整轮检查不该报错，实际 {res.error}")
check(res.latest == 1, f"应到第 1 集，实际 {res.latest}")
check("只见到第 1 集" in res.note, f"说明里要点出后面还没发，实际：{res.note}")
check("琼明神女录暗黑版" in res.note, f"说明里要用正文剧名，实际：{res.note}")

# 7) 真认不出来时：错误说明里带出正文更像的剧名
weird = [make_hit(7, "guo", "AI短剧|黄果|红果|AI成人短剧",
                  "《琼明神女传暗黑篇》第1集 试道大会", vid0=900)]
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(weird)
item3 = {"id": "qm3", "name": "琼明暗黑版", "kind": "telegram", "telegram_chat": "",
         "have_upto": 0}
res3 = core.check_telegram(item3, CFG, logs.append)
check(bool(res3.error), "一个字都对不上时仍要报错，不能瞎锁频道")
check("琼明神女传暗黑篇" in (res3.error or ""),
      f"错误说明应带出正文里的剧名，实际：{res3.error}")
check(not item3.get("telegram_chat"), "认不出来就不能写频道")

# 8) 认不出来、又确实没有相近剧名时保持老文案
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of([
    make_hit(8, "x", "X 频道", "《完全无关的剧》第1集", vid0=990)])
item4 = {"id": "qm4", "name": "琼明暗黑版", "kind": "telegram", "telegram_chat": "",
         "have_upto": 0}
res4 = core.check_telegram(item4, CFG, logs.append)
check("没认出这部剧属于哪个频道" in (res4.error or ""),
      f"老文案要保住，实际：{res4.error}")

core._tg_search = real_search
core._TG_SEARCH_MEM.clear()

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v1153_telegram_alias: 全部通过")
