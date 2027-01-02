"""v1.15.19 · 与上游 tgsearch（telegram-downloader v0.5.2）对齐的实测断言。

以前这里断言的是「我方读法自洽」：自造三段包装、自造游标字符串、自造 hasMore。
自造的样本永远证明不了上游真会这么给。v1.15.19 起改成吃**真机抓取的上游快照**：
`tests/fixtures/upstream/tgsearch-0.5.2/` 里四份样本由 2027-01-03 00:29–00:35 在
本机用真实账号会话跑 `tgsearch -out` 得到，正文换成示例值后入库（原始文件与
sha256 记在 manifest.json，只留本地）。

钉住四件事：
1. 头区（`# tgsearch-evidence v1` + meta 单行 + 空行 + 正文）按真结构读；
2. `-pages` / `-cursor` 在**两种模式**都传（单频道以前只吃第一页）；
3. `hasMore=false ⇒ nextCursor 为空串`、到底即停、空游标不重试；
4. 带游标续翻回来的第二页与第一页不重合（真机实测 0 条重合）。
"""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import updater_core as core  # noqa: E402

FIX = TOOL / "tests" / "fixtures" / "upstream" / "tgsearch-0.5.2"
MANIFEST = json.loads((FIX / "manifest.json").read_text(encoding="utf-8"))

fail = 0


def check(name, cond, extra=""):
    global fail
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


def load(name):
    meta, body = core._tg_read_snapshot(FIX / (name + ".txt"))
    return meta, body


def seg_count(cur):
    return len(str(cur).split("|"))


print("== 1. 上游真样本（v0.5.2）：头区与正文都读对 ==")
m1, b1 = load("s1-global-2pages")
check("头区版本 = 0.5.2", m1.get("version") == "0.5.2", repr(m1)[:120])
check("头区状态 SUCCESS", m1.get("status") == "SUCCESS")
check("全局样本 pages=2", b1.get("pages") == 2, str(b1.get("pages")))
check("全局样本 hasMore=True", b1.get("hasMore") is True)
check("全局游标 4 段、形态 rate|peer|channel|id",
      seg_count(b1.get("nextCursor")) == 4 and b1.get("nextCursor").split("|")[2] == "channel",
      str(b1.get("nextCursor")))
check("命中条数与夹具一致",
      len(b1.get("hits") or []) == MANIFEST["samples"]["s1-global-2pages"]["hits"])
check("命中里 album 元素带 file/ext/kind（追更取片靠这三个键）",
      all(("file" in a and "ext" in a and "kind" in a)
          for h in (b1.get("hits") or []) for a in (h.get("album") or [])[:1]))

m2, b2 = load("s2-chat-2pages")
check("单频道游标形态 0|chatId|chat|id",
      seg_count(b2.get("nextCursor")) == 4
      and b2.get("nextCursor").split("|")[0] == "0"
      and b2.get("nextCursor").split("|")[2] == "chat", str(b2.get("nextCursor")))
check("单频道样本 pages=2", b2.get("pages") == 2)

print("== 2. 到底页：hasMore=false 且游标为空串 ==")
m3, b3 = load("s3-tail-nocursor")
check("到底页 hasMore=False", b3.get("hasMore") is False)
check("到底页 nextCursor 为空串", b3.get("nextCursor") == "", repr(b3.get("nextCursor")))
cur3, more3 = core._tg_page_next(b3)
check("到底页判定：不再往下翻", (cur3, more3) == ("", False), repr((cur3, more3)))

print("== 3. 带游标续翻：第二页与第一页不重合（真机 0 条重合）==")
m5, b5 = load("s5-chat-cursor-continued")
check("续翻页也是 1 页、仍有下一页", b5.get("pages") == 1 and b5.get("hasMore") is True)
ids2 = {h["id"] for h in b2.get("hits") or []}
ids5 = {h["id"] for h in b5.get("hits") or []}
check("两页消息 ID 零重合", not (ids2 & ids5), f"重合 {len(ids2 & ids5)} 条")
check("两页游标不同（说明真的往下走了）", b2.get("nextCursor") != b5.get("nextCursor"))
check("实测记账一致：manifest 记的重合数 =%d" % MANIFEST["measured"]["cursorContinuationOverlapIds"],
      len(ids2 & ids5) == MANIFEST["measured"]["cursorContinuationOverlapIds"])

print("== 4. 命令行：-pages / -cursor 单频道也要传 ==")
exe = Path("tgsearch.exe")
out = Path("out.json")
plain_chat = core._tg_search_cmd(exe, "t.me/x", "q", 50, 60, out)
check("单频道默认命令行与旧版逐字一致（不出现 -pages/-cursor）",
      plain_chat == [str(exe), "-chat", "t.me/x", "-q", "q", "-limit", "50",
                     "-timeout", "60", "-out", str(out)], " ".join(plain_chat))
deep_chat = core._tg_search_cmd(exe, "t.me/x", "q", 50, 60, out, pages=2, cursor="0|1|chat|9")
check("单频道带 pages/cursor 时两个旗标都在",
      "-pages" in deep_chat and "2" in deep_chat
      and "-cursor" in deep_chat and "0|1|chat|9" in deep_chat, " ".join(deep_chat))
plain_global = core._tg_search_cmd(exe, "", "q", 50, 60, out)
check("全局默认命令行不变（-kind media、无翻页旗标）",
      plain_global == [str(exe), "-global", "-q", "q", "-kind", "media", "-limit", "50",
                       "-timeout", "60", "-out", str(out)], " ".join(plain_global))
deep_global = core._tg_search_cmd(exe, "0", "q", 50, 60, out, pages=3, cursor="1|2|channel|3")
check("全局带 pages/cursor 时两个旗标都在",
      "-pages" in deep_global and "3" in deep_global and "-cursor" in deep_global)

print("== 5. 不变量兜底：上游犯规也不能空转 ==")
check("hasMore=false + 残留游标 → 停",
      core._tg_page_next({"hasMore": False, "nextCursor": "0|1|chat|9"}) == ("", False))
check("hasMore=true 但游标空 → 停（空游标重试等于重搜第一页）",
      core._tg_page_next({"hasMore": True, "nextCursor": ""}) == ("", False))
check("老上游（无 hasMore）+ 有游标 → 继续（0.3.0 行为不变）",
      core._tg_page_next({"nextCursor": "1|2|channel|3"}) == ("1|2|channel|3", True))
check("非字典输入不炸", core._tg_page_next(None) == ("", False))

print("== 6. 老格式 / 坏样本容错 ==")
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    legacy = tmp / "legacy.json"
    legacy.write_text(json.dumps({"query": "双生", "hits": [{"id": 1}],
                                  "nextCursor": "1|2|channel|3"}, ensure_ascii=False),
                      encoding="utf-8")
    mleg, bleg = core._tg_read_snapshot(legacy)
    check("老格式裸 JSON 仍读得出 payload", bleg.get("query") == "双生" and mleg == {})

    full = (FIX / "s3-tail-nocursor.txt").read_bytes()
    cut = tmp / "cut.txt"
    cut.write_bytes(full[: len(full) // 2])
    mcut, bcut = core._tg_read_snapshot(cut)
    check("被截断的快照读不出 payload（不会当成成功）", bcut == {}, repr(bcut)[:80])

    nohead = tmp / "nohead.json"
    nohead.write_text('{"hits":[{"id":1}],', encoding="utf-8")
    check("半截 JSON 读不出", core._tg_read_out(nohead) == {})

print("== 7. _tg_search_once 会把头区挂成 _evidence（版本可追溯）==")
real_run = core.subprocess.run


class _FakeProc(object):
    returncode = 0
    stdout = ""
    stderr = ""


def fake_run(cmd, **kw):
    # 把 fixture 原样拷到命令里的 -out 位置，模拟 tgsearch 成功落盘
    out_path = Path(cmd[cmd.index("-out") + 1])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes((FIX / "s1-global-2pages.txt").read_bytes())
    return _FakeProc()


try:
    core.subprocess.run = fake_run
    page = core._tg_search_once("", "示例", {"settings": {}}, 50, 60)
    ev = page.get("_evidence") or {}
    check("_evidence.version = 0.5.2", ev.get("version") == "0.5.2", repr(ev)[:120])
    check("_evidence 不影响 hits", len(page.get("hits") or []) > 0)
    check("_evidence.status 原样带出", ev.get("status") == "SUCCESS")
finally:
    core.subprocess.run = real_run

print("== 8. 单频道首屏没认出 → 带游标续翻（真机能力的落点）==")
calls = []


def fake_search(chat, query, cfg, limit=100, timeout=120):
    calls.append(("first", chat, query))
    return {"chatId": 9000000001, "chatTitle": "示例频道", "pages": 1, "hasMore": True,
            "nextCursor": "0|9000000001|chat|44852",
            "hits": [{"chatId": 9000000001, "chatTitle": "示例频道", "id": 1,
                      "text": "别的追更剧 第01集",
                      "album": [{"id": 11, "kind": "document", "ext": "mp4",
                                 "file": "别的追更剧-01.mp4"}]}]}


def fake_once(chat, query, cfg, limit, timeout, pages=1, cursor=""):
    calls.append(("cursor", chat, query, cursor))
    return {"chatId": 9000000001, "chatTitle": "示例频道", "pages": 1, "hasMore": False,
            "nextCursor": "",
            "hits": [{"chatId": 9000000001, "chatTitle": "示例频道", "id": 2,
                      "text": "目标追更剧 第03集",
                      "album": [{"id": 22, "kind": "document", "ext": "mp4",
                                 "file": "目标追更剧-03.mp4"}]}]}


real_search, real_once = core._tg_search, core._tg_search_once
real_prefetch = core.tg_prefetch_searches
try:
    core._tg_search = fake_search
    core._tg_search_once = fake_once
    core.tg_prefetch_searches = lambda *a, **k: 0
    cfg = {"settings": {"telegram_search_pages": 2}}
    got = core._tg_probe_channels(
        [{"chat": "t.me/x", "chat_id": 9000000001, "title": "示例频道"}], "目标追更剧", cfg,
        lambda *a, **k: None, query_limit=1)
    check("续翻后被认出来（拿到第 3 集）",
          bool(got) and max(got[0]["eps"]) == 3, repr(got)[:160])
    check("确实用了 -cursor 续翻", any(c[0] == "cursor" for c in calls), repr(calls))
finally:
    core._tg_search, core._tg_search_once = real_search, real_once
    core.tg_prefetch_searches = real_prefetch

print("== 9. 关掉续翻（telegram_search_pages=1）时不多打一次请求 ==")
calls.clear()
try:
    core._tg_search = fake_search
    core._tg_search_once = fake_once
    core.tg_prefetch_searches = lambda *a, **k: 0
    got = core._tg_probe_channels(
        [{"chat": "t.me/x", "chat_id": 9000000001, "title": "示例频道"}], "目标追更剧",
        {"settings": {"telegram_search_pages": 1}},
        lambda *a, **k: None, query_limit=1)
    check("不续翻就没有 cursor 调用", not any(c[0] == "cursor" for c in calls), repr(calls))
    check("不续翻时返回空（首屏确实没有这部剧）", got == [], repr(got)[:120])
finally:
    core._tg_search, core._tg_search_once = real_search, real_once
    core.tg_prefetch_searches = real_prefetch

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}")
sys.exit(1 if fail else 0)
