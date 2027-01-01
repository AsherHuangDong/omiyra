# -*- coding: utf-8 -*-
"""A-001 契约：用 TM-02 的**实测样本**钉住三条兼容，谁改回去就当场红。

契约登记：`D:\\tools\\manager\\contracts\\TG-CLI-CONTRACT-v1.md`（A-001，2027-01-01 总经办登记）。
上游：`tgsearch` v0.3.1（TM-02，commit `ea1ebd9` / tag `v0.3.1`）。
样本：`D:\\tools\\manager\\platform\\contracts\\tgsearch-pages-sample.txt`
      （99,283 B，sha256 `e62b3d74…65d2e9`，`schemacheck -snapshot` rc=0）。

**样本原样拷了一份到本仓库** `tests/fixtures/tgsearch-pages-sample.txt`（字节一致，下面第一条
断言会核 sha256），这样单测不依赖 TM-05 的 `platform` 目录，也不会被人"顺手改一改"。

三条兼容（契约第三节第 2 条，TM-03 书面确认对象）：
 ①只读 payload 段、跳过 `#` 行；②按 `nextCursor` 续翻、原样回传；③`hasMore=false` 即停，
   不拿空游标重试。

**只对样本里真出现过的字段写断言**：payload 键 = chatId/chatTitle/hasMore/hits/kind/meta/
nextCursor/pages/query/scanned/total；meta 键 = tool/version/writtenAt/status/readMode/
sourceDbMtime/dataAgeSeconds/sha256/size；命中键 = album/chatId/chatKind/chatTitle/
chatUsername/date/groupedId/id/text；相册项键 = duration/ext/file/height/id/kind/size/width/text。
`total` 契约里明说不作断言项（服务端估算值会漂），这里只核它是整数、不核数值。

跑法：`py -3.12 tests\\test_tg_contract_a001.py`
退出码：全过 0，任一项失败 1。
"""
import hashlib
import json
import re
import sys
import types
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import updater_core as core  # noqa: E402

SAMPLE = TOOL / "tests" / "fixtures" / "tgsearch-pages-sample.txt"
SHA = "e62b3d74305d78541dcfb21854851ab58e0ad91dd7071db6b5f5e110fd65d2e9"

fail = 0
total_checks = 0


def check(name, cond, extra=""):
    global fail, total_checks
    total_checks += 1
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


raw = SAMPLE.read_bytes()
check("样本字节与契约登记一致（size 99283 / sha256 e62b3d74…65d2e9）",
      len(raw) == 99283 and hashlib.sha256(raw).hexdigest() == SHA,
      f"size={len(raw)} sha={hashlib.sha256(raw).hexdigest()[:12]}…")

text = raw.decode("utf-8")
lines = text.splitlines()
check("样本首行是证据包装头 `# tgsearch-evidence v1`",
      lines[0] == "# tgsearch-evidence v1", lines[0][:60])
check("样本只有 1 行 `#` 开头（没有把 payload 也注释掉）",
      sum(1 for ln in lines if ln.lstrip().startswith("#")) == 1)

payload = core._tg_read_out(SAMPLE)
check("① _tg_read_out 能读出 payload（dict）", isinstance(payload, dict), type(payload).__name__)

pay_keys = {"chatId", "chatTitle", "hasMore", "hits", "kind", "meta",
            "nextCursor", "pages", "query", "scanned", "total"}
check("① 读到的正是 payload 段：11 个契约键齐", set(payload) == pay_keys,
      f"缺 {sorted(pay_keys - set(payload))} 多 {sorted(set(payload) - pay_keys)}")
check("① 没把 meta 段当 payload（不含 readMode/tool/writtenAt）",
      not ({"readMode", "tool", "writtenAt", "sourceDbMtime"} & set(payload)),
      sorted(set(payload) & {"readMode", "tool", "writtenAt"}))

check("① 裸 read_json 读不出（所以必须走 _tg_read_out）",
      core.read_json(SAMPLE, {}) == {}, repr(core.read_json(SAMPLE, {}))[:80])

check("样本 query/kind/chatId/chatTitle 与契约示例一致（双生 / media / 全局）",
      payload.get("query") == "双生" and payload.get("kind") == "media"
      and payload.get("chatId") == 0
      and payload.get("chatTitle") == "全部会话",
      f"{payload.get('query')}/{payload.get('kind')}/{payload.get('chatId')}/{payload.get('chatTitle')}")

check("样本 pages=2（整数，≥1）", payload.get("pages") == 2, payload.get("pages"))
check("样本 scanned=2400", payload.get("scanned") == 2400, payload.get("scanned"))
check("total 是整数（契约明说估算值漂移，不核数值）",
      isinstance(payload.get("total"), int), type(payload.get("total")).__name__)

check("② 样本 hasMore=true", payload.get("hasMore") is True, payload.get("hasMore"))
cur = str(payload.get("nextCursor") or "")
check("② 样本 nextCursor 非空（契约不变量：hasMore=true ⇒ 游标非空）", bool(cur), repr(cur))
check("② 游标形态 4 段 `rate|peerId|peerKind|offsetId`",
      bool(re.fullmatch(r"\d+\|\d+\|[A-Za-z]+\|\d+", cur)), cur)
check("② 游标第 3 段是 peerKind（channel / chat / user）",
      cur.split("|")[2] in ("channel", "chat", "user"), cur)

hits = payload.get("hits") or []
check("样本 hits 40 条", len(hits) == 40, len(hits))
hit0 = hits[0] if hits else {}
check("命中键齐全（album/chatId/chatKind/chatTitle/chatUsername/date/groupedId/id/text）",
      set(hit0) >= {"album", "chatId", "chatKind", "chatTitle", "chatUsername",
                    "date", "groupedId", "id", "text"},
      sorted(hit0))
album0 = (hit0.get("album") or [{}])[0]
check("相册项键齐全（duration/ext/file/height/id/kind/size/width）",
      set(album0) >= {"duration", "ext", "file", "height", "id", "kind", "size", "width"},
      sorted(album0))

# ---------------------------------------------------------------- ② 原样回传
cfg = {"settings": {}}
seen = []


def fake_run(cmd, **kw):
    seen.append(list(cmd))
    out = cmd[cmd.index("-out") + 1]
    Path(out).write_bytes(raw)          # 上游把真实样本写到 -out
    return types.SimpleNamespace(returncode=0, stdout="", stderr="")


real_run = core.subprocess.run
core.subprocess.run = fake_run
try:
    page = core._tg_search_once("", "双生", cfg, 100, 5, pages=2, cursor=cur)
    cmd1 = seen[-1]
    check("② 续翻时 -cursor 原样回传（一字不改）",
          "-cursor" in cmd1 and cmd1[cmd1.index("-cursor") + 1] == cur,
          cmd1[cmd1.index("-cursor") + 1] if "-cursor" in cmd1 else "无 -cursor")
    check("② 续翻时 -pages 透传", cmd1[cmd1.index("-pages") + 1] == "2", cmd1)
    check("② 带游标那次读回来的还是同一个 payload",
          page.get("nextCursor") == cur and len(page.get("hits") or []) == 40,
          page.get("nextCursor"))

    core._tg_search_once("", "双生", cfg, 100, 5)
    cmd0 = seen[-1]
    check("老调用（不带新 flag）命令行与 0.3.0 逐字一致：无 -pages / -cursor",
          "-pages" not in cmd0 and "-cursor" not in cmd0, cmd0)
finally:
    core.subprocess.run = real_run

# ---------------------------------------------------------------- ③ hasMore=false 即停
def run_all_channels(pages_payloads):
    """用桩替掉联网部分，只看分页决策。"""
    calls = []

    def fake_search(chat, q, cfg_, limit, sec):
        calls.append({"cursor": "", "round": 1, "via": "cached"})
        idx = min(len(calls) - 1, len(pages_payloads) - 1)
        return pages_payloads[idx]

    def fake_once(chat, q, cfg_, limit, sec, pages=1, cursor=""):
        calls.append({"cursor": cursor, "pages": pages, "via": "direct"})
        idx = min(len(calls) - 1, len(pages_payloads) - 1)
        return pages_payloads[idx]

    saved = (core._tg_search, core._tg_search_once, core.tg_prefetch_searches,
             core._tg_probe_channels)
    core._tg_search = fake_search
    core._tg_search_once = fake_once
    core.tg_prefetch_searches = lambda *a, **k: 0
    core._tg_probe_channels = lambda *a, **k: []
    try:
        core._tg_all_channels("双生", {"settings": {"telegram_search_pages": 2}},
                              lambda *_: None)
    finally:
        (core._tg_search, core._tg_search_once, core.tg_prefetch_searches,
         core._tg_probe_channels) = saved
    return calls


p_false = {"hasMore": False, "nextCursor": "", "hits": [{"chatId": 1, "chatTitle": "A"}]}
calls = run_all_channels([p_false])
check("③ hasMore=false + 空游标 → 只搜 1 次，不重试", len(calls) == 1, calls)

p_bad = {"hasMore": False, "nextCursor": cur, "hits": [{"chatId": 1, "chatTitle": "A"}]}
calls = run_all_channels([p_bad])
check("③ hasMore=false 但上游犯规给了游标 → 仍然立刻停（不拿残留游标空转）",
      len(calls) == 1, calls)

p_true = {"hasMore": True, "nextCursor": cur, "hits": [{"chatId": 1, "chatTitle": "A"}]}
calls = run_all_channels([p_true])
check("② hasMore=true → 第二轮带同一游标续翻", len(calls) == 2
      and calls[1].get("cursor") == cur and calls[1].get("via") == "direct", calls)

p_legacy = {"hits": [{"chatId": 1, "chatTitle": "A"}], "nextCursor": cur}
calls = run_all_channels([p_legacy])
check("老上游（0.3.0 无 hasMore）仍按「有游标就翻」的老口径走", len(calls) == 2, calls)

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}  （共 {total_checks} 项）")
sys.exit(1 if fail else 0)
