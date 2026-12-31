"""自查：tgsearch 的 `-out`「证据包装」必须被 `_tg_read_out()` 解出 payload。

三段格式：`# tgsearch-evidence v1` 头 / meta 一段 / payload 一段。
裸 `read_json`（json.load）会整段解析失败并被吞成 `{}` —— 那就是「CLI 搜到 39 条、
追更却说全部会话里没搜到」的成因。这里把它钉成断言，谁改回去就当场红。
"""
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import updater_core as core  # noqa: E402

HDR = "# tgsearch-evidence v1\n"
META = ('{"status":"PARTIAL_SUCCESS","readMode":"snapshot",'
        '"warnings":["会话库被占用，改用只读快照"]}\n')
BODY = ('{"chatId":0,"chatTitle":"全部会话","query":"双生","kind":"media",'
        '"total":11529,"scanned":2400,"hasMore":true,"pages":2,'
        '"nextCursor":"1798314621|3472522363|channel|3835748",'
        '"hits":[{"chatId":3918995486,"id":15,"text":"双生 01","date":1767000000}]}\n')
BATCH = ('[{"ok":true,"chat":"t.me/x","query":"双生",'
         '"page":{"chatId":1,"hits":[{"id":1,"text":"双生 02"}]}}]\n')

fail = 0


def check(name, cond, extra=""):
    global fail
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    wrapped = tmp / "wrapped.json"
    wrapped.write_text(HDR + META + BODY, encoding="utf-8")
    page = core._tg_read_out(wrapped)
    check("包装三段 → 取到 payload", page.get("query") == "双生", repr(page)[:120])
    check("payload 的 nextCursor 原样带回",
          page.get("nextCursor") == "1798314621|3472522363|channel|3835748")
    check("payload 的 hits 没丢", len(page.get("hits") or []) == 1)
    check("裸 read_json 读不出（说明必须走 _tg_read_out）",
          core.read_json(wrapped, {}) == {})

    plain = tmp / "plain.json"
    plain.write_text(BODY, encoding="utf-8")
    check("老格式裸 JSON 仍能读", core._tg_read_out(plain).get("query") == "双生")

    batch = tmp / "batch.json"
    batch.write_text(HDR + META + BATCH, encoding="utf-8")
    rows = core._tg_read_out(batch)
    check("批量模式返回 list", isinstance(rows, list) and rows and rows[0].get("ok") is True)

    missing = tmp / "nope.json"
    check("文件不存在返回空字典", core._tg_read_out(missing) == {})

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}")
sys.exit(1 if fail else 0)
