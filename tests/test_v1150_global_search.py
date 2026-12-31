# -*- coding: utf-8 -*-
"""v1.15.0：添加 / 编辑条目时可以**不填 Telegram 频道**。

背景（2026-12-29）：下载器前端本来就能「不指定频道搜」（`chatId = 0` →
`messages.searchGlobal`，官方客户端那套），但 `tgsearch` 的 `-chat` 是必填、
追更这边也跟着要求必填。现在改成：

- `tgsearch` 支持 `-global`（空 `-chat` 也算），每条命中自带 `chatId/chatTitle`；
- 追更侧 `telegram_chat` 允许留空，首次检查时先在全部会话里认出这部剧属于哪个
  频道，写回条目后再走原来的单频道流程；
- 顺手修掉「同一频道里第 2 季的集数被算成第 3 季进度」的串季问题。

这组断言盯住：命令拼装、命中反推频道、跨会话锁定、候选按会话分开、串季过滤。
不联网：`_tg_search` / `subprocess.run` 全部换成假数据。
"""
import json
import sys
import tempfile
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


def make_video(vid: int) -> dict:
    return {"id": vid, "file": f"v{vid}.mp4", "ext": "mp4", "size": 1024,
            "duration": 600}


def make_hit(chat_id: int, username: str, title: str, text: str,
             eps: int = 1, first_ep: int = 1, vid0: int = 100) -> dict:
    album = [make_video(vid0 + i) for i in range(eps)]
    return {"id": vid0, "text": text, "date": 1, "groupedId": 0, "album": album,
            "chatId": chat_id, "chatTitle": title, "chatUsername": username,
            "chatKind": "channel",
            "firstEp": first_ep}


def page_of(hits: list[dict], title: str = "全部会话") -> dict:
    return {"chatId": 0, "chatTitle": title, "query": "", "kind": "all",
            "total": len(hits), "scanned": len(hits), "hasMore": False,
            "hits": hits}


def cfg_of(tmp: Path, exe: Path) -> dict:
    return {"settings": {"tgsearch_exe": str(exe), "telegram_search_limit": 100,
                         "telegram_search_timeout": 60, "library_dir": str(tmp)},
            "items": []}


tmp = Path(tempfile.mkdtemp(prefix="omiyra_v1150_"))

# 1) 「没填频道」的判定：空串 / 空格 / "0" 都算全局，其余照旧按频道
check(core._tg_is_global("") is True, "空串应判为全局搜索")
check(core._tg_is_global("   ") is True, "只有空格也应判为全局搜索")
check(core._tg_is_global("0") is True, "\"0\" 应判为全局搜索")
check(core._tg_is_global("t.me/huangguamanju") is False, "t.me 链接不该判成全局")

# 2) 命中反推频道：有用户名给 t.me/xxx（浏览器能打开），没有给数字 ID
check(core._tg_chat_ref({"chatUsername": "abc", "chatId": 123}) == "t.me/abc",
      "有用户名应反推成 t.me/abc")
check(core._tg_chat_ref({"chatUsername": "", "chatId": 123}) == "123",
      "没用户名应反推成数字 ID")
check(core._tg_chat_ref({}) == "", "什么都没给时应返回空串")

# 3) 命令拼装：空频道走 -global（不带 -chat），有频道仍走 -chat
calls: list[list[str]] = []
real_run = core.subprocess.run


class _FakeProc:
    returncode = 0
    stdout = ""
    stderr = ""


def fake_run(cmd, *a, **kw):
    calls.append([str(c) for c in cmd])
    out = Path(cmd[cmd.index("-out") + 1])
    out.write_text(json.dumps({"hits": []}), encoding="utf-8")
    return _FakeProc()


core.subprocess.run = fake_run
real_exe = core.tgsearch_exe
fake_exe = tmp / "tgsearch.exe"
fake_exe.write_bytes(b"stub")
core.tgsearch_exe = lambda cfg: fake_exe
cfg = cfg_of(tmp, fake_exe)

core._tg_search_once("", "有五个姐姐的我", cfg, 50, 30)
core._tg_search_once("t.me/huangguamanju", "有五个姐姐的我", cfg, 50, 30)
core.subprocess.run = real_run
core.tgsearch_exe = real_exe
check(len(calls) == 2, "应该只起了两次 tgsearch")
check("-global" in calls[0] and "-chat" not in calls[0],
      f"空频道应走 -global 且不带 -chat，实际：{calls[0]}")
check("-chat" in calls[1] and "-global" not in calls[1],
      f"填了频道应走 -chat，实际：{calls[1]}")

# 4) 跨会话锁定：两个会话都有相近的，应锁定集数更全的那个，并写回条目
hits = [
    make_hit(111, "chan_a", "A 频道", "《有五个姐姐的我第三季》第1集", eps=1, vid0=200),
    make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第1-3集", eps=3, vid0=300),
    make_hit(333, "chan_c", "C 频道", "《完全没有关系的剧》第1集", eps=1, vid0=400),
]
real_search = core._tg_search
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(hits)
core._TG_SEARCH_MEM.clear()

item = {"id": "probe", "name": "有五个姐姐的我第三季", "kind": "telegram",
        "telegram_chat": "", "have_upto": 0, "season": 3}
logs: list[str] = []
locked = core._tg_locate_chat(item, cfg, logs.append, item["name"])
check(locked == "t.me/chan_b", f"应锁定集数更全的 B 频道，实际 {locked}")
check(item.get("telegram_chat") == "t.me/chan_b", "应把频道写回条目")
check(item.get("tg_chat_id") == 222, "应把频道数字 ID 写回条目")
check(any("认出来了" in m for m in logs), "日志里要说清认出了哪个频道")

# 5) 一个都认不出来时留空，交给调用方报错（不能瞎锁一个频道）
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(
    [make_hit(444, "chan_d", "D 频道", "《别的剧》第1集", eps=1, vid0=500)])
item2 = {"id": "probe2", "name": "有五个姐姐的我第三季", "kind": "telegram",
         "telegram_chat": "", "have_upto": 0}
check(core._tg_locate_chat(item2, cfg, logs.append, item2["name"]) == "",
      "没有像的剧名时不该锁定任何频道")
check(not item2.get("telegram_chat"), "没锁定就不该写 telegram_chat")

# 6) 添加条目的候选：不限频道时**并成一条**，带全部来源频道（v1.15.11 起）
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of([
    make_hit(111, "chan_a", "A 频道", "《有五个姐姐的我第三季》第1集", eps=1, vid0=200),
    make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第1-3集", eps=3, vid0=300),
])
say: list[str] = []
cands = core._tg_search_candidates("", "有五个姐姐的我第三季", cfg, say.append)
check(len(cands) == 1, f"不限频道应并成 1 条候选，实际 {len(cands)} 条")
one = cands[0]
check(one["chat"] == "", f"合并候选不该锁死某个频道，实际 {one['chat']!r}")
check(len(one.get("chats") or []) >= 2,
      f"合并候选要带全部来源频道，实际 {one.get('chats')}")
check(one["latest"] >= 3, f"合并后的集数应到 3 集，实际 {one['latest']}")
check("频道合并" in str(one.get("chat_title") or ""), "候选名要写清是几个频道合并")
check(all("第" in str(one.get("detail") or "") for _ in [0]), "详情要写各频道覆盖到第几集")

# 7) 串季过滤：第 3 季的条目不能把第 2 季的集数算进来
mixed = [
    make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第二季》第1-10集", eps=10, vid0=600),
    make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第1-3集", eps=3, vid0=700),
]
eps, hit_title = core._tg_parse_hits(mixed, "有五个姐姐的我第三季")
check(max(eps) == 3, f"第三季的集数应只到 3，实际到 {max(eps)}")
check(hit_title == "有五个姐姐的我第三季", f"命中的剧名应是第三季，实际 {hit_title}")
eps2, _ = core._tg_parse_hits(mixed, "有五个姐姐的我第二季")
check(max(eps2) == 10, f"第二季仍应到 10 集，实际到 {max(eps2)}")
# 条目名没写季号时保持老行为（两种季都算），免得把没写季号的剧集数弄丢
eps3, _ = core._tg_parse_hits(mixed, "有五个姐姐的我")
check(max(eps3) == 10, f"没写季号的条目仍按老行为取全部，实际到 {max(eps3)}")

# 8) 整轮检查：空频道 → 全局找频道 + 逐频道核实（不锁死某一个），并集出「待补 N 集」
core._TG_SEARCH_MEM.clear()
calls2: list[tuple[str, str]] = []


def fake_search(chat, q, c, limit=100, timeout=120):
    calls2.append((str(chat), str(q)))
    if not str(chat).strip():
        return page_of([
            make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第1-3集", eps=3,
                     vid0=800),
        ])
    return page_of([
        make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第1-3集", eps=3,
                 vid0=900),
        make_hit(222, "chan_b", "B 频道", "《有五个姐姐的我第三季》第4集", eps=1,
                 vid0=950, first_ep=4),
    ], title="B 频道")


core._tg_search = fake_search
item3 = {"id": "probe3", "name": "有五个姐姐的我第三季", "kind": "telegram",
         "telegram_chat": "", "have_upto": 2, "season": 3}
res = core.check_telegram(item3, cfg, logs.append)
core._tg_search = real_search
core._TG_SEARCH_MEM.clear()
check(not res.error, f"整轮检查不该报错，实际：{res.error}")
check(res.latest == 4, f"应认到第 4 集，实际 {res.latest}")
check(len(res.new_messages) == 2, f"本地第 2 集之后应待补 2 集，实际 {len(res.new_messages)}")
check(item3.get("telegram_chat") == "",
      f"不限频道就不该锁死某个频道，实际 {item3.get('telegram_chat')!r}")
check([c.get("chat") for c in (item3.get("telegram_chats") or [])] == ["t.me/chan_b"],
      f"应把核实过的来源频道记进条目，实际 {item3.get('telegram_chats')}")
check(calls2 and calls2[0][0] == "", f"第一搜应是跨会话（空频道），实际 {calls2[:1]}")
check(any(c[0] == "t.me/chan_b" for c in calls2),
      f"认出频道后应再在单频道里核实集数，实际 {calls2}")

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v1150_global_search: 全部通过")
