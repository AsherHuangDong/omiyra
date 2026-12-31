# -*- coding: utf-8 -*-
"""「不填频道搜不到、填了频道就搜得到」的回归断言（2026-12-31，关键词「双生」）。

真机现象：添加条目时 Telegram 资源库留空频道 → 一条候选都没有；填上频道 → 有。

真机取证（`tgsearch.exe -global -q 双生 -limit 100`，两种过滤各跑一次）：

| 过滤          | 命中 | 其中视频文件 | 正文含「双生」 | 服务端扫过 |
|---------------|------|--------------|----------------|------------|
| 默认（all）   | 100  | 0            | 1              | 100        |
| `-kind media` | 20   | 44           | 5              | 1200       |

原因：全局搜索默认排序把「频道热度」也掺进去，头部 100 条被几个高频刷屏频道
的文字/图片帖占满；追更只认视频文件（`_tg_is_video` → mp4/mkv/…），整批被滤掉，
于是界面报「全部会话里没搜到」。单频道走 `messages.search` 范围小，命中的就是
该频道自己的剧本帖，所以「填了频道就能搜到」。

修法：跨会话（空频道 / "0"）这条路上给 tgsearch 加 `-kind media`；单频道命令保持
原样（那条路本来就没坏，别顺手改出回归）。批量预搜（`-batch`）里跨会话的行同样
要 media，否则预搜塞进缓存的空结果会盖掉真结果。

本文件不联网：`subprocess.run` 全部换成假数据。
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


def video(vid: int) -> dict:
    return {"id": vid, "kind": "document", "file": f"某剧 第{vid}集.mp4", "ext": "mp4",
            "size": 1024, "duration": 600}


def photo(vid: int) -> dict:
    return {"id": vid, "kind": "photo", "file": f"海报{vid}.jpg", "ext": "jpg",
            "size": 100, "duration": 0}


def hit(chat_id: int, title: str, text: str, album: list[dict],
        username: str = "") -> dict:
    return {"id": 1000 + chat_id, "text": text, "date": 1, "groupedId": 0,
            "album": album, "chatId": chat_id, "chatTitle": title,
            "chatUsername": username or f"chan{chat_id}", "chatKind": "channel"}


def page_of(hits: list[dict], title: str = "全部会话") -> dict:
    return {"chatId": 0, "chatTitle": title, "query": "", "total": len(hits),
            "scanned": len(hits), "hasMore": False, "hits": hits}


tmp = Path(tempfile.mkdtemp(prefix="omiyra_tgmedia_"))
fake_exe = tmp / "tgsearch.exe"
fake_exe.write_bytes(b"stub")
cfg = {"settings": {"tgsearch_exe": str(fake_exe), "telegram_search_limit": 100,
                    "telegram_search_timeout": 60, "library_dir": str(tmp)},
       "items": []}

# 1) 命令拼装：跨会话必须带 -kind media；单频道不许被顺带改掉
calls: list[list[str]] = []
real_run = core.subprocess.run
real_exe = core.tgsearch_exe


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
core.tgsearch_exe = lambda _cfg: fake_exe
try:
    core._tg_search_once("", "双生", cfg, 100, 60)
    core._tg_search_once("0", "双生", cfg, 100, 60)
    core._tg_search_once("t.me/hgdj798", "双生", cfg, 100, 60)
finally:
    core.subprocess.run = real_run
    core.tgsearch_exe = real_exe
    core._TG_SEARCH_MEM.clear()

check(len(calls) == 3, f"应该起三次 tgsearch，实际 {len(calls)}")
for i, ref in ((0, "空频道"), (1, "\"0\"")):
    cmd = calls[i]
    check("-global" in cmd, f"{ref} 应走 -global，实际 {cmd}")
    check("-kind" in cmd and cmd[cmd.index("-kind") + 1] == "media",
          f"{ref} 必须带 -kind media，实际 {cmd}")
check("-chat" in calls[2], f"填了频道应走 -chat，实际 {calls[2]}")
check("-kind" not in calls[2],
      f"单频道搜索保持原样（不带 -kind），实际 {calls[2]}")

# 2) 批量预搜：跨会话行 kind=media，单频道行 kind=all
reqs: list[list[dict]] = []


def fake_run_batch(cmd, *a, **kw):
    req_path = Path(cmd[cmd.index("-batch") + 1])
    reqs.append(json.loads(req_path.read_text(encoding="utf-8")))
    if "-out" in cmd:
        out = Path(cmd[cmd.index("-out") + 1])
        out.write_text(json.dumps([]), encoding="utf-8")
    return _FakeProc()


core.subprocess.run = fake_run_batch
core.tgsearch_exe = lambda _cfg: fake_exe
try:
    core.tg_prefetch_searches([("", "双生"), ("t.me/hgdj798", "双生")], cfg, jobs=2)
finally:
    core.subprocess.run = real_run
    core.tgsearch_exe = real_exe
    core._TG_SEARCH_MEM.clear()

check(len(reqs) == 1, f"两条关键词应只起一个批量进程，实际 {len(reqs)}")
if reqs:
    by_chat = {str(r.get("chat") or ""): r for r in reqs[0]}
    check(by_chat.get("", {}).get("kind") == "media",
          f"跨会话那条预搜必须是 kind=media，实际 {reqs[0]}")
    check(by_chat.get("t.me/hgdj798", {}).get("kind") == "all",
          f"单频道那条预搜保持 kind=all，实际 {reqs[0]}")

# 3) 数据层面：同一批命中的两种形态，验证「筛选前什么都不剩」这一环
#    3a) 默认 all 形态 = 刷屏频道的文字/图片帖，没有一个视频文件 → 必然 0 候选
spam = [
    hit(900, "刷屏频道A", "【包养全国学生】高中生…", [photo(i) for i in (1, 2)]),
    hit(901, "刷屏频道B", "据某网站消息，某法案已签署…", [photo(3)]),
    hit(902, "刷屏频道C", "酒店偷拍 01:50", [photo(4), photo(5)]),
]
groups = core._tg_group_hits(spam, "双生")
check(groups == {}, f"全是图片帖时不该分出一组，实际 {list(groups)}")
check(all(not core._tg_is_video(m) for h in spam for m in h["album"]),
      "这批命中里一个视频文件都没有（真机 all 形态就是这个样子）")

# 3b) media 形态 = 《双生》EP3 的相册里有 mp4 → 应分出候选并带集数
media_hits = [
    hit(3472, "AI短剧|黄果短剧", "#黄果短剧 #ai短剧 《双生》EP3 一边是表世界医生…",
        [photo(10), video(11)], username="hgdj798"),
    hit(3473, "Ai成人短剧精选", "【AI短剧】《双生》第3集易身 林知夏主演…",
        [video(13)], username="isqk99"),
    hit(3474, "无关频道", "《后视镜里面的她们》1-2集", [video(14)], username="other"),
]
core._TG_SEARCH_MEM.clear()
real_search = core._tg_search
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(media_hits)
try:
    got = core._tg_search_candidates("", "双生", cfg, lambda _m: None)
finally:
    core._tg_search = real_search
    core._TG_SEARCH_MEM.clear()

titles = {c["title"] for c in got}
chats = {c["chat"] for c in got}
covered = {c["chat"] for c in (got[0].get("chats") or [])} if got else set()
check(len(got) == 1, f"不限频道应并成 1 条《双生》候选，实际 {len(got)} 条：{titles}")
check(titles == {"双生"}, f"候选剧名应都是《双生》，实际 {titles}")
check(chats == {""}, f"合并候选不该锁死频道，实际 {chats}")
check(covered == {"t.me/hgdj798", "t.me/isqk99"},
      f"合并候选要带全部来源频道（无关频道不算），实际 {covered}")
check(all(c["latest"] == 3 for c in got), f"集数应认到第 3 集，实际 {[c['latest'] for c in got]}")
check(all(c["episodes"] >= 1 for c in got), "候选要带集数，界面才好显示")
check(all("t.me/" in c for c in covered), "频道应反推成 t.me/用户名")

# 4) 单频道那条路不受影响：同一个页数据、填了频道照样出候选
core._TG_SEARCH_MEM.clear()
core._tg_search = lambda chat, q, c, limit=100, timeout=120: page_of(media_hits, "AI短剧|黄果短剧")
try:
    got_chat = core._tg_search_candidates("t.me/hgdj798", "双生", cfg, lambda _m: None)
finally:
    core._tg_search = real_search
    core._TG_SEARCH_MEM.clear()
check(len(got_chat) >= 1, f"填了频道仍应出候选，实际 {len(got_chat)}")

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_tg_global_media_filter: 全部通过")
