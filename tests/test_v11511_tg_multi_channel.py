# -*- coding: utf-8 -*-
"""v1.15.11 · 不限频道 = 所有来源频道合并

条目没填频道时，不再「先锁一个频道」，而是：全局搜出提过这部剧的频道 →
逐个频道核实集数 → 按集并成一张完整表 → 用户看到一条结果就能下载。
下载时按频道分组跑 tdl，并把「文件→集数」直接交回去（不同频道消息 ID 撞号不串集）。
"""
import json
import shutil
import sys
import tempfile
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


def rec(ep, mid, file="", dur=600):
    return {"id": int(mid), "file": file or f"ep{ep}.mp4", "ep": int(ep),
            "exact": True, "dur": int(dur), "size": 5 * 1024 * 1024}


# 1) 并集：同一集多个频道都有时用排序靠前的那个，每集记来源频道
chans = [
    {"chat": "t.me/aiduanju981", "chat_id": -1001, "title": "A", "score": 1.0,
     "eps": {1: rec(1, 11), 2: rec(2, 12)}},
    {"chat": "t.me/isqk99", "chat_id": -1002, "title": "B", "score": 0.98,
     "eps": {2: rec(2, 22), 3: rec(3, 23), 5: rec(5, 25), 6: rec(6, 26)}},
    {"chat": "t.me/hgdj798", "chat_id": -1003, "title": "C", "score": 0.95,
     "eps": {2: rec(2, 32)}},
]
merged = core._tg_merge_channel_eps(chans)
check(sorted(merged) == [1, 2, 3, 5, 6], f"并集应是 1、2、3、5、6，实际 {sorted(merged)}")
check(merged[2]["id"] == 12 and merged[2]["chat"] == "t.me/aiduanju981",
      "同一集多频道都有时应用排最前的频道（A），实际 " + str(merged[2]))
check(merged[3]["chat"] == "t.me/isqk99", "第 3 集应来自 B 频道")
check(merged[6]["chat_title"] == "B", "每集要记住来源频道名，下载时要回那个频道取")
check(core._tg_channel_span(chans[0]) == "第 1–2 集", "覆盖范围应写成第 1–2 集")
check(core._tg_channel_span(chans[2]) == "仅第 2 集", "单集应写「仅第 N 集」")

# 2) 检查：并集后报「合并到第几集 + 每频道覆盖 + 待补 N 集」
item = {"id": "multi", "name": "双生", "kind": "telegram", "telegram_chat": "",
        "telegram_chats": [{"chat": c["chat"], "chat_id": c["chat_id"], "title": c["title"]}
                           for c in chans],
        "have_upto": 1}
res = core._check_telegram_multi(item, core.default_config(), lambda _m: None, chans, "双生")
check(not res.error, f"并集检查不该报错，实际 {res.error}")
check(res.latest == 6, f"合并后应到第 6 集，实际 {res.latest}")
check([int(m["ep"]) for m in res.new_messages] == [2, 3, 5, 6],
      f"本地第 1 集之后待补 2、3、5、6，实际 {[m.get('ep') for m in res.new_messages]}")
check(all(m.get("chat") for m in res.new_messages), "每个待补集都要带来源频道")
check("3 个频道合并" in res.note, f"说明里要写清合并了几个频道，实际：{res.note}")
check("缺口" in res.note, f"并集里第 4 集缺失要如实说，实际：{res.note}")

# 3) 空频道检查：走「全局找频道 + 逐频道核实」，并把频道表写回条目
calls: list[tuple[str, str]] = []


def page_of(hits, title="频道名"):
    return {"chatTitle": title, "chatId": hits[0].get("chatId") if hits else 0, "hits": hits}


def hit(mid, cid, name, text, album, user=""):
    return {"id": mid, "chatId": cid, "chatTitle": name, "chatUsername": user,
            "text": text, "album": album}


def vid(mid, name="x.mp4", dur=600):
    return {"id": mid, "file": name, "type": "message", "duration": dur,
            "size": 5 * 1024 * 1024}


real_search = core._tg_search


def fake_search(chat, q, c, limit=100, timeout=120):
    calls.append((str(chat), str(q)))
    if not str(chat).strip():
        return page_of([
            hit(1, -1001, "A 频道", "《双生》第1-2集", [vid(11, "a1.mp4")], "aiduanju981"),
            hit(2, -1002, "B 频道", "《双生》第3集", [vid(23, "b3.mp4")], "isqk99"),
        ])
    if str(chat) == "t.me/aiduanju981":
        return page_of([hit(1, -1001, "A 频道", "《双生》第1-2集",
                            [vid(11, "a1.mp4"), vid(12, "a2.mp4")], "aiduanju981")])
    return page_of([hit(2, -1002, "B 频道", "《双生》第3集", [vid(23, "b3.mp4")], "isqk99")])


core._tg_search = fake_search
core._TG_SEARCH_MEM.clear()
try:
    item2 = {"id": "multi2", "name": "双生", "kind": "telegram", "telegram_chat": "",
             "have_upto": 0}
    res2 = core.check_telegram(item2, core.default_config(), lambda _m: None)
finally:
    core._tg_search = real_search
    core._TG_SEARCH_MEM.clear()
check(not res2.error, f"空频道检查不该报错，实际 {res2.error}")
check(res2.latest == 3, f"两个频道并集应到第 3 集，实际 {res2.latest}")
check([int(m["ep"]) for m in res2.new_messages] == [1, 2, 3],
      f"应待补 1、2、3 集，实际 {[m.get('ep') for m in res2.new_messages]}")
check(item2.get("telegram_chat") == "", "不限频道时不该把某个频道写死进条目")
check(len(item2.get("telegram_chats") or []) == 2,
      f"应把两个来源频道记进条目，实际 {item2.get('telegram_chats')}")
check(calls and calls[0][0] == "", f"第一搜应是跨会话，实际 {calls[:1]}")

# 4) 下载按频道分组：两个频道的消息 ID 撞号（都是 500）也不能串集
TITLE = "双生"
work = Path(tempfile.mkdtemp(prefix="omiyra-multich-"))
mat = work / "material"
mat.mkdir(parents=True)
runs: list[dict] = []
real_run_tdl = core.run_tdl
real_dur = core._tg_duration


def fake_run_tdl(args, cfg, timeout=180):
    d = Path(args[args.index("-d") + 1])
    payload = json.loads(Path(args[args.index("-f") + 1]).read_text(encoding="utf-8"))
    runs.append(payload)
    for m in payload["messages"]:
        p = d / f"{TITLE}-{m['id']}_{Path(m.get('file') or 'v.mp4').name}"
        p.write_bytes(b"\0" * (2 * 1024 * 1024))
    return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()


core.run_tdl = fake_run_tdl
core._tg_duration = lambda path, cfg: 600.0
try:
    item3 = {"id": "multi3", "name": TITLE, "kind": "telegram", "telegram_chat": "",
             "telegram_chats": [{"chat": "t.me/aiduanju981", "chat_id": -1001, "title": "A"},
                                {"chat": "t.me/isqk99", "chat_id": -1002, "title": "B"}],
             "have_upto": 0, "material_dir": str(mat)}
    targets = [dict(rec(1, 500, "s1.mp4"), chat="t.me/aiduanju981", chat_id=-1001),
               dict(rec(2, 500, "s2.mp4"), chat="t.me/isqk99", chat_id=-1002)]
    files = core.download_telegram(item3, targets, core.default_config(), lambda _m: None)
finally:
    core.run_tdl = real_run_tdl
    core._tg_duration = real_dur

check(len(runs) == 2, f"两个频道应各跑一次 tdl，实际 {len(runs)} 次")
check([r["id"] for r in runs] == [-1001, -1002],
      f"每次 tdl 要用对应频道的数字 ID，实际 {[r['id'] for r in runs]}")
check([len(r["messages"]) for r in runs] == [1, 1],
      f"每集应进各自频道的 subset，实际 {[len(r['messages']) for r in runs]}")
check(len(files) == 2, f"两集都应落到素材目录，实际 {[p.name for p in files]}")
check(len({p.name for p in files}) == 2,
      f"同消息 ID 撞号时不能互相覆盖，实际 {[p.name for p in files]}")
mapping = {str(p): ep for p, ep in item3.get("_tg_last_files") or []}
check(sorted(mapping.values()) == [1, 2],
      f"「文件→集数」应是一集一条且不串号，实际 {mapping}")
check(all(Path(k).exists() for k in mapping), "映射里的文件都该真的存在")
check(not any(p.name.startswith(".tg_stage_") for p in mat.iterdir()),
      "下载用的暂存目录收尾要清干净")

shutil.rmtree(work, ignore_errors=True)

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v11511_tg_multi_channel: 全部通过")
