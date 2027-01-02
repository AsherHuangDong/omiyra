"""v0.6.0 契约：吃上游官方脱敏样本，头区 errorCode 只做缺失容错、不判成败。

上游 tgsearch 0.6.0（telegram-downloader，commit 589946d）把契约提到 `TG-CLI-CONTRACT v1`，
并给了四份真机脱敏样本（`docs/contracts/samples/v0.6.0/`）。我们把这些样本洗掉真实
chatId 后入库到 `tests/fixtures/upstream/tgsearch-0.6.0/`，命中消息 ID 与游标按上游
合成值原样保留——所以「续翻与首页零重合」「到底页游标空串」这两条仍是真样本上的事实。

钉住五件事：
1. 0.6.0 头区/正文照旧读得对（version/status/readMode/pages/hasMore/hits 全部对得上 manifest）；
2. 头区新增的 `errorCode` 在 SUCCESS 样本里**根本不存在**、正文 `meta.errorCode` 为 null；
   `PARTIAL_SUCCESS` 样本里两处都是 `PARTIAL_SUCCESS` —— 缺失、null、有值三种形态都得吃；
3. 判成败只看 `status`，`errorCode` 缺了/是 null/是别的值都不影响结果（缺失容错）；
4. `PARTIAL_SUCCESS`（会话库被占、结果来自只读快照）**不算失败**：命中照样返回；
5. 到底页、游标四段、续翻零重合这些不变量在 0.6.0 样本上继续成立。
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import updater_core as core  # noqa: E402

FIX = TOOL / "tests" / "fixtures" / "upstream" / "tgsearch-0.6.0"
MANIFEST = json.loads((FIX / "manifest.json").read_text(encoding="utf-8"))
SAMPLES = MANIFEST["samples"]

fail = 0


def check(name, cond, extra=""):
    global fail
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


def load(name):
    return core._tg_read_snapshot(FIX / (name + ".txt"))


def seg_count(cur):
    return len(str(cur).split("|"))


def body_bytes(name):
    raw = (FIX / (name + ".txt")).read_bytes()
    head, body = raw.split(b"\n\n", 1)
    return head, body


print("== 1. 0.6.0 官方样本：头区与正文都按真结构读 ==")
m1, b1 = load("s1-global-2pages")
check("头区版本 = 0.6.0", m1.get("version") == "0.6.0", repr(m1.get("version")))
check("头区状态 SUCCESS", m1.get("status") == "SUCCESS")
check("全局样本 pages=2", b1.get("pages") == 2, str(b1.get("pages")))
check("全局样本 hasMore=True", b1.get("hasMore") is True)
check("全局游标 4 段、形态 rate|peer|channel|id",
      seg_count(b1.get("nextCursor")) == 4 and b1["nextCursor"].split("|")[2] == "channel",
      str(b1.get("nextCursor")))
check("命中 100 条（与上游 manifest 的 hits 一致）",
      len(b1.get("hits") or []) == 100
      and len(b1["hits"]) == SAMPLES["s1-global-2pages"]["hits"])
check("头区 readMode=local", m1.get("readMode") == "local")
check("头区 sha256 与正文一致（洗过之后重算的自校验）",
      hashlib.sha256(body_bytes("s1-global-2pages")[1]).hexdigest() == m1.get("sha256"))

print("== 2. 0.6.0 新增头区 errorCode：SUCCESS 样本里没有这个键 ==")
check("SUCCESS 样本头区**不存在** errorCode 键（真实形态）",
      "errorCode" not in m1, repr(sorted(m1.keys())))
check("SUCCESS 样本正文 meta.errorCode 为 null",
      (b1.get("meta") or {}).get("errorCode") is None,
      repr((b1.get("meta") or {}).get("errorCode")))
check("正文 meta 键集完整（status/readMode/databaseLocked 都在）",
      {"status", "readMode", "databaseLocked"} <= set((b1.get("meta") or {}).keys()),
      repr(sorted((b1.get("meta") or {}).keys())))

m6, b6 = load("s6-snapshot-partial")
check("快照兜底样本头区 status=PARTIAL_SUCCESS", m6.get("status") == "PARTIAL_SUCCESS")
check("快照兜底样本头区 errorCode 与 status 同值",
      m6.get("errorCode") == m6.get("status") == "PARTIAL_SUCCESS", repr(m6.get("errorCode")))
check("快照兜底样本正文 meta.errorCode 同值",
      (b6.get("meta") or {}).get("errorCode") == "PARTIAL_SUCCESS")
check("快照兜底样本 readMode=snapshot、databaseLocked=true",
      m6.get("readMode") == "snapshot" and (b6.get("meta") or {}).get("databaseLocked") is True)
check("快照兜底样本带 warnings（要给人看的告警）",
      bool(m6.get("warnings") or (b6.get("meta") or {}).get("warnings")))

print("== 3. 缺失容错：flag 缺 / null / 异值 都不改变判读结果 ==")
with tempfile.TemporaryDirectory() as tmpd:
    tmp = Path(tmpd)
    src_head, src_body = body_bytes("s6-snapshot-partial")
    head_obj = json.loads(src_head.split(b"\n", 1)[1].decode("utf-8"))

    # (a) 头区整条去掉 errorCode
    h_no = {k: v for k, v in head_obj.items() if k != "errorCode"}
    p_no = tmp / "no_err.txt"
    p_no.write_bytes(b"# tgsearch-evidence v1\n"
                     + json.dumps(h_no, ensure_ascii=False).encode("utf-8")
                     + b"\n\n" + src_body)
    m_no, b_no = core._tg_read_snapshot(p_no)
    check("头区缺 errorCode 仍读得出正文（命中不丢）",
          len(b_no.get("hits") or []) == len(b6.get("hits") or []) == 50,
          f"{len(b_no.get('hits') or [])}")
    check("头区缺 errorCode 时 status 照旧可读", m_no.get("status") == "PARTIAL_SUCCESS")
    check("头区缺 errorCode 时 hasMore/游标判读不变",
          core._tg_page_next(b_no) == core._tg_page_next(b6))

    # (b) 头区 errorCode 为空串 / 异值：不允许改变判读
    for label, val in (("空串", ""), ("异值", "NOT_A_REAL_CODE")):
        h_x = dict(head_obj)
        h_x["errorCode"] = val
        p_x = tmp / ("x_%s.txt" % label)
        p_x.write_bytes(b"# tgsearch-evidence v1\n"
                        + json.dumps(h_x, ensure_ascii=False).encode("utf-8")
                        + b"\n\n" + src_body)
        m_x, b_x = core._tg_read_snapshot(p_x)
        check(f"头区 errorCode={label} 不影响命中数",
              len(b_x.get("hits") or []) == 50, str(len(b_x.get("hits") or [])))
        check(f"头区 errorCode={label} 不影响 status", m_x.get("status") == "PARTIAL_SUCCESS")

    # (c) 正文 meta 里没有 errorCode 键（更老的上游）
    body_obj = json.loads(src_body.decode("utf-8"))
    body_obj["meta"].pop("errorCode", None)
    p_c = tmp / "body_no_err.txt"
    p_c.write_bytes(src_head + b"\n\n"
                    + json.dumps(body_obj, ensure_ascii=False, indent=2).encode("utf-8"))
    m_c, b_c = core._tg_read_snapshot(p_c)
    check("正文 meta 缺 errorCode 仍读得出 50 条", len(b_c.get("hits") or []) == 50,
          str(len(b_c.get("hits") or [])))

print("== 4. 到底页 / 游标 / 续翻零重合：0.6.0 样本继续成立 ==")
m3, b3 = load("s3-tail-nocursor")
check("到底页 hasMore=False", b3.get("hasMore") is False)
check("到底页 nextCursor 为空串", b3.get("nextCursor") == "", repr(b3.get("nextCursor")))
check("到底页判定：不再往下翻", core._tg_page_next(b3) == ("", False),
      repr(core._tg_page_next(b3)))

m5, b5 = load("s5-global-cursor-continued")
check("续翻页 pages=1、hasMore=true", b5.get("pages") == 1 and b5.get("hasMore") is True)
check("续翻页命中 50 条", len(b5.get("hits") or []) == 50)
ids_p2 = {h["id"] for h in b1.get("hits") or []}
ids_cont = {h["id"] for h in b5.get("hits") or []}
check("续翻与首页消息 ID 零重合（上游合成 ID 原样保留，可复核）",
      not (ids_p2 & ids_cont), f"重合 {len(ids_p2 & ids_cont)} 条")
check("ID 区间对得上上游 manifest：1882918-1883017 / 1045426-1045475",
      (min(ids_p2), max(ids_p2)) == (1882918, 1883017)
      and (min(ids_cont), max(ids_cont)) == (1045426, 1045475),
      f"{min(ids_p2)}-{max(ids_p2)} / {min(ids_cont)}-{max(ids_cont)}")
check("清单记账一致：measured.cursorContinuationOverlapIds=0",
      MANIFEST["measured"]["cursorContinuationOverlapIds"] == 0
      and len(ids_p2 & ids_cont) == 0)

print("== 5. _tg_search_once：PARTIAL_SUCCESS 不算失败，_evidence 原样带出 ==")
real_run = core.subprocess.run


class _FakeProc(object):
    returncode = 0
    stdout = ""
    stderr = ""


def _mk_fake(sample):
    def _run(cmd, **kw):
        out_path = Path(cmd[cmd.index("-out") + 1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes((FIX / (sample + ".txt")).read_bytes())
        return _FakeProc()
    return _run


with tempfile.TemporaryDirectory() as tmpd:
    tmp = Path(tmpd)
    fake_exe = tmp / "tgsearch.exe"
    fake_exe.write_bytes(b"stub")
    cfg = {"settings": {"tgsearch_exe": str(fake_exe)}}
    try:
        core.subprocess.run = _mk_fake("s6-snapshot-partial")
        page = core._tg_search_once("", "示例关键词", cfg, 50, 30)
        ev = page.get("_evidence") or {}
        check("快照兜底下仍返回 50 条命中（不当失败）", len(page.get("hits") or []) == 50,
              str(len(page.get("hits") or [])))
        check("_evidence.version = 0.6.0", ev.get("version") == "0.6.0", repr(ev.get("version")))
        check("_evidence.status = PARTIAL_SUCCESS", ev.get("status") == "PARTIAL_SUCCESS")
        check("_evidence.readMode = snapshot", ev.get("readMode") == "snapshot")
        check("_evidence.warnings 透出上游告警（供界面提示）", bool(ev.get("warnings")),
              repr(ev.get("warnings"))[:120])

        core.subprocess.run = _mk_fake("s1-global-2pages")
        page2 = core._tg_search_once("", "示例关键词", cfg, 50, 30)
        ev2 = page2.get("_evidence") or {}
        check("SUCCESS 样本：命中 100 条", len(page2.get("hits") or []) == 100)
        check("SUCCESS 样本：_evidence 里没有 errorCode 也照常工作",
              ev2.get("version") == "0.6.0" and ev2.get("status") == "SUCCESS")
        check("我方 _evidence 不把 errorCode 当契约字段（缺失即无）",
              ev2.get("errorCode") is None, repr(ev2.get("errorCode")))
    finally:
        core.subprocess.run = real_run

print("== 6. 命令行与 0.5.2 逐字一致（0.6.0 没动旗标）==")
exe = Path("tgsearch.exe")
out = Path("out.json")
plain = core._tg_search_cmd(exe, "", "q", 50, 60, out)
check("全局默认命令行不变",
      plain == [str(exe), "-global", "-q", "q", "-kind", "media", "-limit", "50",
                "-timeout", "60", "-out", str(out)], " ".join(plain))
deep = core._tg_search_cmd(exe, "", "q", 50, 60, out, pages=2, cursor="1|2|channel|3")
check("-pages/-cursor 仍在", "-pages" in deep and "-cursor" in deep)

print("== 7. 夹具卫生：真实 chatId 不随公开仓库扩散 ==")
allow = {9000000001}
bad = set()
for name in ("s1-global-2pages", "s5-global-cursor-continued", "s3-tail-nocursor",
             "s6-snapshot-partial"):
    _, body = load(name)
    if int(body.get("chatId") or 0) not in allow:
        bad.add(body.get("chatId"))
    for h in body.get("hits") or []:
        if int(h.get("chatId") or 0) not in allow:
            bad.add(h.get("chatId"))
check("四份夹具里的 chatId 全部是示例值 9000000001", not bad, repr(sorted(bad))[:160])
sizes_ok = all(os.path.getsize(FIX / v["fixtureFile"]) == v["fixtureBytes"]
               for v in SAMPLES.values())
check("夹具字节数与 manifest 记账一致", sizes_ok)

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}")
sys.exit(1 if fail else 0)
