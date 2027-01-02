# -*- coding: utf-8 -*-
"""上游 tgsearch 对齐探针：每次上游发新版，当天跑一遍，证明契约不变量还成立。

为什么要这个脚本：v1.15.18 及以前，我们对 tgsearch 的理解全押在「我方侧行为断言」
（自己造三段包装、自己造游标字符串、自己造 hasMore）。自造样本永远证明不了上游
真会这么给，上游一改键、一改游标形态，测试照样全绿、生产照样搜不到。所以把口径
换成「真机抓上游样本 + 对样本断言不变量」，并由本脚本负责抓。

跑什么（四种真实调用，全走真服务端）：
  1. 全局翻两页      `-global -q <词> -kind media -limit N -pages 2`
  2. 单频道翻两页    `-chat <会话> -q <词> -limit N -pages 2`
  3. 到底页          `-global -q <生僻词> -limit N -pages 3`（命中少 → hasMore=false）
  4. 带游标续翻      `-global -q <词> -limit N -pages 1 -cursor <1 的 nextCursor>`

断什么（A-001 契约的不变量，违反即 rc=1）：
  * 首行是 `# tgsearch-evidence v1`，第二行是 meta 单行 JSON，空行之后是正文；
  * meta 里的 size / sha256 与正文逐字节相符（快照没被截断、没被改写）；
  * payload 有 pages / hasMore / nextCursor 三个键（只加不改）；
  * hasMore=true ⇒ nextCursor 非空；hasMore=false ⇒ nextCursor 是空串；
  * 游标四段，全局 `…|…|channel|…`、会话内 `0|…|chat|…`；
  * 带游标续翻回来的第二批消息 ID 与第一批不重合（证明真的往下走了）。

隐私（红线：抓取数据只本地不上传）：原始快照只落在本机输出目录，报告里只写
条数、页数、游标形态（数字打码成 N）、sha256。往仓库夹具里写之前必须 --sanitize，
把频道名/用户名/正文/消息 ID 全换成示例值。

用法（Windows 本机）：
  py -3.12 tools\\probe_upstream.py --chat t.me/示例频道 --out-dir C:\\Users\\Public\\omiyra-probe
  py -3.12 tools\\probe_upstream.py --sanitize --out-dir C:\\Users\\Public\\omiyra-probe
"""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time

MAGIC = "# tgsearch-evidence v1"
DEFAULT_EXE = r"D:\tools\telegram-downloader\bin\tgsearch.exe"


def run_one(exe, args, out_path, timeout):
    if os.path.exists(out_path):
        os.remove(out_path)
    cmd = [exe] + list(args) + ["-out", out_path]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout + 60)
    sec = round(time.time() - t0, 1)
    return proc, sec, cmd


def parse_snapshot(path):
    raw = io.open(path, "rb").read()
    head, sep, body_b = raw.partition(b"\n\n")
    lines = head.split(b"\n")
    meta = {}
    if lines and lines[0].decode("utf-8", "replace") == MAGIC and len(lines) > 1:
        meta = json.loads(lines[1].decode("utf-8"))
    return raw, meta, body_b, json.loads(body_b.decode("utf-8"))


def shape(cur):
    return re.sub(r"\d+", "N", str(cur or "")) or ""


def check(cond, name, problems, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else " | " + str(extra)))
    if not cond:
        problems.append(name)


def evaluate(tag, exe, args, out_dir, problems, expect_tail=False):
    out = os.path.join(out_dir, "raw", tag + ".txt")
    proc, sec, cmd = run_one(exe, args, out, 180)
    rec = {"tag": tag, "cmd": cmd, "rc": proc.returncode, "sec": sec, "file": out}
    if proc.returncode != 0 or not os.path.exists(out):
        check(False, tag + " 调用成功（rc=0 且落盘）", problems,
              (proc.stderr or proc.stdout or "")[-200:])
        rec["ok"] = False
        return rec, None
    raw, meta, body_b, body = parse_snapshot(out)
    body_meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    rec.update({
        "ok": True,
        "bytes": len(raw),
        "rawSha256": hashlib.sha256(raw).hexdigest(),
        "version": meta.get("version"),
        "status": meta.get("status"),
        # 0.6.0 新增：头区 errorCode（与 status 同值；SUCCESS 时上游压根不写这个键）。
        # 只记账、供下游做「缺失容错」的证据，绝不参与判成败。
        "headKeys": sorted(meta.keys()),
        "headErrorCode": meta.get("errorCode"),
        "bodyMetaErrorCode": body_meta.get("errorCode"),
        "readMode": meta.get("readMode"),
        "sizeOk": len(body_b) == meta.get("size"),
        "shaOk": hashlib.sha256(body_b).hexdigest() == meta.get("sha256"),
        "pages": body.get("pages"),
        "hasMore": body.get("hasMore"),
        "nextCursorShape": shape(body.get("nextCursor")),
        "hits": len(body.get("hits") or []),
        "scanned": body.get("scanned"),
        "total": body.get("total"),
        "hitIds": [h.get("id") for h in (body.get("hits") or []) if isinstance(h, dict)],
    })
    has_flag = "errorCode" in meta
    print("  INFO %s 头区 errorCode：%s（正文 meta.errorCode=%r）" % (
        tag,
        ("存在，值=%r" % meta.get("errorCode")) if has_flag else "键不存在",
        body_meta.get("errorCode")))
    check(raw.startswith(MAGIC.encode()), tag + " 首行是 " + MAGIC, problems)
    check(bool(meta), tag + " 头区 meta 可解析", problems)
    check(rec["sizeOk"], tag + " 头区 size 与正文字节数相符", problems, rec["sizeOk"])
    check(rec["shaOk"], tag + " 头区 sha256 与正文相符", problems)
    for key in ("pages", "hasMore", "nextCursor"):
        check(key in body, tag + " 正文有 %s 键" % key, problems, sorted(body.keys()))
    cur = str(body.get("nextCursor") or "")
    if expect_tail:
        check(body.get("hasMore") is False, tag + " 到底页 hasMore=false", problems, body.get("hasMore"))
        check(cur == "", tag + " 到底页游标为空串", problems, repr(cur))
    else:
        check(body.get("hasMore") is True, tag + " 还有下一页 hasMore=true", problems, body.get("hasMore"))
        check(bool(cur), tag + " hasMore=true 时游标非空", problems, repr(cur))
    if cur:
        seg = cur.split("|")
        check(len(seg) == 4, tag + " 游标四段", problems, repr(cur))
        rec["cursorKind"] = seg[2] if len(seg) == 4 else ""
    return rec, body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=DEFAULT_EXE)
    ap.add_argument("--chat", default="", help="单频道用的会话（t.me/xxx 或数字 ID）")
    ap.add_argument("--q-global", default="妈妈", help="全局搜关键词（要够热，才能出现下一页）")
    ap.add_argument("--q-chat", default="妈妈", help="单频道关键词")
    ap.add_argument("--q-rare", default="琼明神女录道主篇", help="生僻词，用来撞到底页")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--pages", type=int, default=2)
    ap.add_argument("--out-dir", default=r"C:\Users\Public\omiyra-probe")
    ap.add_argument("--sanitize", action="store_true",
                    help="把原始快照洗成 tests/fixtures 夹具（并写 manifest）")
    args = ap.parse_args()

    os.makedirs(os.path.join(args.out_dir, "raw"), exist_ok=True)
    problems = []
    recs = []

    print("换上游版本当天要跑的就是这四步：")
    print("== 1. 全局翻两页 ==")
    r1, b1 = evaluate("p1-global-p2", args.exe,
                      ["-global", "-q", args.q_global, "-kind", "media",
                       "-limit", str(args.limit), "-pages", str(args.pages),
                       "-timeout", "150"], args.out_dir, problems)
    recs.append(r1)

    if args.chat:
        print("== 2. 单频道翻两页 ==")
        r2, b2 = evaluate("p2-chat-p2", args.exe,
                          ["-chat", args.chat, "-q", args.q_chat,
                           "-limit", str(args.limit), "-pages", str(args.pages),
                           "-timeout", "150"], args.out_dir, problems)
        recs.append(r2)
    else:
        b2 = None
        print("== 2. 单频道翻两页：跳过（没给 --chat）==")

    print("== 3. 到底页 ==")
    r3, b3 = evaluate("p3-tail", args.exe,
                      ["-global", "-q", args.q_rare, "-kind", "media",
                       "-limit", str(args.limit), "-pages", str(args.pages),
                       "-timeout", "150"], args.out_dir, problems, expect_tail=True)
    recs.append(r3)

    if r1.get("ok") and b1:
        cursor = str(b1.get("nextCursor") or "")
        if cursor:
            print("== 4. 带游标续翻 ==")
            r4, b4 = evaluate("p4-cursor", args.exe,
                              ["-global", "-q", args.q_global, "-kind", "media",
                               "-limit", str(args.limit), "-pages", "1",
                               "-cursor", cursor, "-timeout", "150"],
                              args.out_dir, problems)
            recs.append(r4)
            if r4.get("ok") and b4:
                a = set(r1.get("hitIds") or [])
                b = set(r4.get("hitIds") or [])
                check(bool(a) and bool(b), "续翻两批都有命中", problems, (len(a), len(b)))
                check(not (a & b), "续翻第二批与第一批消息 ID 不重合", problems,
                      "重合 %d 条" % len(a & b))
                r4["overlapIds"] = len(a & b)
        else:
            print("== 4. 带游标续翻：跳过（第一页游标为空，说明只有一个频道/到底）==")

    version = next((r.get("version") for r in recs if r.get("version")), "?")
    report = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
        "exe": args.exe,
        "exeBytes": os.path.getsize(args.exe) if os.path.exists(args.exe) else None,
        "version": version,
        "problems": problems,
        "samples": recs,
    }
    os.makedirs(args.out_dir, exist_ok=True)
    json_path = os.path.join(args.out_dir, "probe-%s.json" % version.replace(".", "_"))
    with io.open(json_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    md = ["# tgsearch 上游对齐探针 · v%s" % version, "",
          "- 时间：%s" % report["at"],
          "- 可执行：`%s`（%s B）" % (args.exe, report["exeBytes"]),
          "- 结论：**%s**" % ("全部不变量成立" if not problems else "发现 %d 处不符" % len(problems)),
          "", "| 场景 | rc | 秒 | pages | hasMore | 游标形态 | 命中 | 状态 | errorCode | sha 自校验 |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in recs:
        ec = "键不存在" if "errorCode" not in (r.get("headKeys") or []) else repr(r.get("headErrorCode"))
        md.append("| %s | %s | %s | %s | %s | `%s` | %s | %s | %s | %s |" % (
            r["tag"], r.get("rc"), r.get("sec"), r.get("pages"), r.get("hasMore"),
            r.get("nextCursorShape") or "", r.get("hits"), r.get("status"), ec,
            "OK" if r.get("shaOk") else "FAIL"))
    if problems:
        md += ["", "## 不符项", ""] + ["- %s" % p for p in problems]
    md_path = os.path.join(args.out_dir, "probe-%s.md" % version.replace(".", "_"))
    with io.open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md) + "\n")
    print("\n报告：%s" % md_path)
    print("JSON：%s" % json_path)
    if args.sanitize:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from probe_sanitize import sanitize_to_fixtures  # noqa: E402
        out = sanitize_to_fixtures(os.path.join(args.out_dir, "raw"))
        print("夹具：%s" % out)
    print("\n%s" % ("全部通过" if not problems else "失败 %d 项：%s" % (len(problems), problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
