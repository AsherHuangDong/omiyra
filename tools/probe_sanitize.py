# -*- coding: utf-8 -*-
"""把真机抓到的 tgsearch 快照洗成可入库的夹具，并记账（probe_upstream.py --sanitize 用）。

原始快照含用户真实频道名、正文、消息 ID：**只留本地、不进仓库**（红线）。
这里只把结构搬进 tests/fixtures/upstream/tgsearch-<版本>/：频道名/用户名/chatId/
消息 ID/正文/文件名全部换成示例值，并按洗过的正文重算头区 sha256/size，
让夹具自己也能被我们的读取器整份校验。

manifest.json 记真实样本的字节数、sha256、实测不变量——用来证明「测试跑的是上游
真样本的结构」，同时不泄露内容。
"""
import hashlib
import io
import json
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE_ROOT = os.path.join(REPO, "tests", "fixtures", "upstream")
MASK_CHAT_ID = 9000000001
MAGIC = b"# tgsearch-evidence v1"

# 原始快照名 → (夹具名, 人话说明, 保留合成 ID/游标)。
# 「保留合成 ID/游标」只对上游官方脱敏样本为 True：它们的命中消息 ID 已被上游
# 按序重编（1001…）、游标是 `1111…|channel|11111` 这类合成值，留着才能证明
# 「首页与续翻的消息 ID 零重合」是**上游真样本上的事实**；要洗的只有真实 chatId。
PLAN = [
    ("p1-global-p2", "s1-global-2pages", "全局搜 + 翻两页（-global -kind media -pages 2）", False),
    ("p2-chat-p2", "s2-chat-2pages", "单频道搜 + 翻两页（-chat … -pages 2）", False),
    ("p3-tail", "s3-tail-nocursor", "到底页（命中很少，hasMore=false 且游标空串）", False),
    ("p4-cursor", "s5-global-cursor-continued", "带 -cursor 续翻（游标取自全局首页）", False),
    # v0.6.0：上游自产的官方脱敏样本（docs/contracts/samples/v0.6.0）。入库前只把
    # 仍然真实的 chatId 换掉，避免真实会话 ID 随我方公开仓库扩散；其余结构原样保留。
    ("u1-global-p2", "s1-global-2pages", "0.6.0 样本：全局搜翻两页（pages=2 / hasMore=true / 游标四段）", True),
    ("u2-cursor-continue", "s5-global-cursor-continued", "0.6.0 样本：带上页游标续翻一页（pages=1 / hits=50）", True),
    ("u3-tail", "s3-tail-nocursor", "0.6.0 样本：到底页（hasMore=false 且 nextCursor 为空串）", True),
    ("u4-snapshot-partial", "s6-snapshot-partial", "0.6.0 样本：会话库被占走只读快照（PARTIAL_SUCCESS + 头区 errorCode）", True),
]

# 同一目录里可能同时存在旧探测 tag 与 0.6.0 官方样本 tag，取先命中的那个。
_TAG_ALIASES = {
    "global_p2": ("u1-global-p2", "p1-global-p2"),
    "cursor_cont": ("u2-cursor-continue", "p4-cursor"),
    "tail": ("u3-tail", "p3-tail"),
    "chat_p2": ("u2-chat-p2", "p2-chat-p2"),
    "snapshot_partial": ("u4-snapshot-partial",),
}


def _pick(tag_group, have):
    for tag in _TAG_ALIASES[tag_group]:
        if tag in have:
            return tag
    return None


def read_raw(raw_dir, tag):
    path = os.path.join(raw_dir, tag + ".txt")
    raw = io.open(path, "rb").read()
    head, body = raw.split(b"\n\n", 1)
    lines = head.split(b"\n")
    assert lines[0].strip() == MAGIC, "首行不是 tgsearch-evidence v1：%s" % path
    meta = json.loads(lines[1].decode("utf-8"))
    assert hashlib.sha256(body).hexdigest() == meta["sha256"], "原始快照自校验失败：%s" % path
    assert len(body) == meta["size"], "原始快照 size 不符：%s" % path
    return raw, meta, json.loads(body.decode("utf-8"))


def mask_cursor(cur):
    s = str(cur or "")
    if not s:
        return ""
    seg = s.split("|")
    if len(seg) != 4:
        return "0|%d|chat|1000" % MASK_CHAT_ID
    rate, peer, kind, offset = seg
    off = int(offset) if offset.isdigit() else 0
    rate_out = "0" if rate in ("0", "") else str(1800000000 + off % 10)
    return "|".join([rate_out, str(MASK_CHAT_ID), kind, str(1000 + off % 500)])


def mask_body(body, salt=0, keep_ids=False):
    """洗一份正文。keep_ids=True 时保留命中消息 ID / 相册 ID / 游标原值。

    上游官方样本的空档：命中消息 ID 与游标已被上游重编成合成值（1001…、
    `1111…|channel|11111`），但 chatId 仍是真实会话 ID。所以这类样本只换
    chatId / 频道名 / 用户名 / 正文 / 文件名，ID 与游标原样保留——「首页与续翻
    消息 ID 零重合」这条才有可复核的事实基础。
    """
    out = json.loads(json.dumps(body))
    out["chatId"] = MASK_CHAT_ID
    out["chatTitle"] = "示例频道"
    if not keep_ids:
        out["nextCursor"] = mask_cursor(out.get("nextCursor"))
    seq = 0
    for hit in out.get("hits") or []:
        seq += 1
        hit["chatId"] = MASK_CHAT_ID
        hit["chatTitle"] = "示例频道"
        hit["chatUsername"] = "demo_chan"
        if not keep_ids:
            hit["id"] = salt * 100000 + 10000 + seq
        if "date" in hit and not keep_ids:
            hit["date"] = "2027-01-01T00:00:00Z"
        if "text" in hit:
            hit["text"] = "示例正文 %03d" % seq
        for j, m in enumerate(hit.get("album") or []):
            if not keep_ids:
                m["id"] = salt * 100000 + 20000 + seq * 10 + j
            if m.get("file"):
                ext = str(m.get("ext") or "mp4")
                m["file"] = "示例-%03d-%d.%s" % (seq, j, ext)
            if "text" in m:
                m["text"] = ""
    return out


def write_fixture(out_dir, name, body, meta, salt=0, keep_ids=False):
    masked = mask_body(body, salt, keep_ids=keep_ids)
    body_b = json.dumps(masked, ensure_ascii=False, indent=2).encode("utf-8")
    m = dict(meta)
    m.pop("sourceDbMtime", None)
    m["sha256"] = hashlib.sha256(body_b).hexdigest()
    m["size"] = len(body_b)
    m["sanitized"] = True
    m["sourceSha256"] = meta["sha256"]
    head = "# tgsearch-evidence v1\n" + json.dumps(m, ensure_ascii=False) + "\n\n"
    path = os.path.join(out_dir, name + ".txt")
    with io.open(path, "wb") as f:
        f.write(head.encode("utf-8") + body_b)
    return path, os.path.getsize(path), m


def sanitize_to_fixtures(raw_dir, upstream_label=""):
    """raw 目录 → tests/fixtures/upstream/tgsearch-<版本>/ + manifest.json。"""
    have = {tag for tag, _, _, _ in PLAN if os.path.exists(os.path.join(raw_dir, tag + ".txt"))}
    if not have:
        raise SystemExit("raw 目录里没有可洗的样本：%s" % raw_dir)
    # 先取版本号，夹具目录按上游版本命名
    version = ""
    for tag in have:
        meta = read_raw(raw_dir, tag)[1]
        version = str(meta.get("version") or "")
        break
    out_dir = os.path.join(FIXTURE_ROOT, "tgsearch-%s" % (version or "unknown"))
    os.makedirs(out_dir, exist_ok=True)
    manifest = {
        "upstream": upstream_label or ("tgsearch v%s" % version),
        "sanitize": "chatId/频道名/用户名/正文/文件名替换为示例值；头区 sha256/size 按洗过后的正文重算，"
                    "另存 sourceSha256 指向原始正文。idsKeptAsUpstream=true 的样本来自上游官方脱敏件，"
                    "其命中消息 ID 与游标本来就是合成值，原样保留（便于复核「续翻与首页零重合」）",
        "samples": {},
    }
    bodies = {}
    for tag, fix_name, desc, keep_ids in PLAN:
        if tag not in have:
            continue
        raw, meta, body = read_raw(raw_dir, tag)
        bodies[tag] = body
        path, size, m = write_fixture(out_dir, fix_name, body, meta,
                                      salt=len(manifest["samples"]) + 1, keep_ids=keep_ids)
        ids = sorted(int(h.get("id") or 0) for h in body.get("hits") or [] if h.get("id"))
        manifest["samples"][fix_name] = {
            "desc": desc,
            "idsKeptAsUpstream": bool(keep_ids),
            "rawBytes": len(raw),
            "rawSha256": hashlib.sha256(raw).hexdigest(),
            "rawBodySha256": meta["sha256"],
            "upstreamVersion": meta.get("version"),
            "upstreamStatus": meta.get("status"),
            # 0.6.0 起头区新增 errorCode（与 status 同值；SUCCESS 样本里该键**不存在**）。
            # 只记账，不参与任何判成败的逻辑。
            "upstreamHeadErrorCode": meta.get("errorCode"),
            "bodyMetaErrorCode": (body.get("meta") or {}).get("errorCode"),
            "bodyMetaKeys": sorted((body.get("meta") or {}).keys()),
            "readMode": meta.get("readMode"),
            "pages": body.get("pages"),
            "hasMore": body.get("hasMore"),
            "nextCursorShape": re.sub(r"\d+", "N", str(body.get("nextCursor") or "")) or "",
            "hits": len(body.get("hits") or []),
            "hitIdMin": ids[0] if ids else None,
            "hitIdMax": ids[-1] if ids else None,
            "scanned": body.get("scanned"),
            "total": body.get("total"),
            "fixtureBytes": size,
            "fixtureFile": os.path.basename(path),
        }
    p2_tag = _pick("global_p2", have)
    cont_tag = _pick("cursor_cont", have)
    tail_tag = _pick("tail", have)
    chat_tag = _pick("chat_p2", have)
    snap_tag = _pick("snapshot_partial", have)
    measured = {}
    if p2_tag and cont_tag:
        a = {h.get("id") for h in bodies[p2_tag].get("hits") or []}
        b = {h.get("id") for h in bodies[cont_tag].get("hits") or []}
        measured.update({
            "cursorContinuationOverlapIds": len(a & b),
            "firstPageHits": len(a),
            "continuedHits": len(b),
        })
        measured["globalCursorShape"] = re.sub(
            r"\d+", "N", str((bodies[p2_tag] or {}).get("nextCursor") or ""))
        measured["continueCursorShape"] = re.sub(
            r"\d+", "N", str((bodies[cont_tag] or {}).get("nextCursor") or ""))
    if chat_tag:
        measured["chatCursorShape"] = re.sub(
            r"\d+", "N", str((bodies[chat_tag] or {}).get("nextCursor") or ""))
    if tail_tag:
        measured["tailHasMore"] = bodies[tail_tag].get("hasMore")
        measured["tailNextCursor"] = bodies[tail_tag].get("nextCursor")
    if snap_tag:
        measured["snapshotStatus"] = (bodies[snap_tag].get("meta") or {}).get("status")
        measured["snapshotBodyErrorCode"] = (bodies[snap_tag].get("meta") or {}).get("errorCode")
        measured["snapshotDatabaseLocked"] = (bodies[snap_tag].get("meta") or {}).get("databaseLocked")
    if measured:
        manifest["measured"] = measured
    with io.open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(manifest, ensure_ascii=False, indent=2))
        f.write("\n")
    return out_dir


if __name__ == "__main__":
    import sys
    src = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\Public\omiyra-probe\raw"
    print(sanitize_to_fixtures(src))
