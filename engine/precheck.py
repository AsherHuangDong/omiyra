# -*- coding: utf-8 -*-
"""追更前的预检（只读 · 不阻塞 · 不弹窗）。

为什么要有：一轮追更可能把「成片失联 / 集数不符 / 同族两份」这类问题接着往前推，
越推越偏。开跑前先看一眼清单和磁盘对不对得上，**有异常就在任务日志里说清楚，
并在总览页标「体检异常」**——不允许闷头跑完、事后才发现跑错了底片。

三条约束（对应验收单里的「不阻塞、不弹窗、不静默」）：
- 只读：调 `engine.audit.audit(cfg, probe=False)`，不探测时长、不改清单、不动视频；
- 不阻塞：本模块自己吞掉所有异常，预检挂了也照常追更，只留一行日志；
- 不弹窗：结论落在 `<数据目录>\\precheck.json`，界面读这个文件（不弹 messagebox）。

`precheck.json` 是跨进程的：引擎（子进程）写、界面读。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

import updater_core as core
from engine import audit as audit_mod

SCHEMA = 1
FILE_NAME = "precheck.json"
BADGE_TEXT = "体检异常"
# 60 秒内已经预检过就沿用结论：界面上连点几次「检查这一条」不该每次都扫一遍磁盘
REUSE_SECONDS = 60


def status_path(root=None) -> Path:
    return Path(str(root or core.TOOL_DIR)) / FILE_NAME


def save_status(st: dict, root=None) -> Path:
    """原子写结论文件（先写 .tmp 再 replace）。"""
    path = status_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return path
    return path


def read_status(root=None) -> dict:
    """读上次预检结论；没有/坏了返回空 dict（界面据此显示"还没预检过"）。"""
    path = status_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def judge(res: dict) -> dict:
    """从 `engine.audit.audit()` 的结果里判「有没有异常」。

    口径写死：**硬性问题（level != info）或没人认领的成片 > 0 就算异常**。
    只算 info 的（比如"成片从中途开始"）是正常用法，不标异常。
    """
    problems = res.get("problems") or []
    hard = [p for p in problems if p.get("level") != "info"]
    hard_kinds: dict[str, int] = {}
    all_kinds: dict[str, int] = {}
    for p in problems:
        kind = str(p.get("kind") or "")
        all_kinds[kind] = all_kinds.get(kind, 0) + 1
        if p.get("level") != "info":
            hard_kinds[kind] = hard_kinds.get(kind, 0) + 1
    orphans = len(res.get("orphans") or [])
    return {
        "ok": not hard and not orphans,
        "hard": len(hard),
        "info": len(problems) - len(hard),
        "orphans": orphans,
        "hard_kinds": dict(sorted(hard_kinds.items(), key=lambda kv: (-kv[1], kv[0]))),
        "kinds": dict(sorted(all_kinds.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


def status_line(st: dict) -> str:
    """界面状态栏用的一行；`st` 为空表示还没预检过（返回空串，别硬造结论）。"""
    if not st:
        return ""
    if st.get("skipped"):
        return f"预检跳过（{str(st.get('reason') or '')[:40]}）"
    if st.get("ok"):
        return f"起跑前体检正常（{st.get('total') or 0} 条）"
    bits = [f"体检异常：硬性问题 {int(st.get('hard') or 0)} 处"]
    if st.get("orphans"):
        bits.append(f"没人认领的成片 {int(st['orphans'])} 个")
    return "、".join(bits)


def _describe_kinds(st: dict) -> str:
    rows = st.get("hard_kinds") or {}
    parts = [f"{audit_mod.TITLES.get(k, k)} {v} 处" for k, v in list(rows.items())[:4]]
    if len(rows) > 4:
        parts.append(f"等 {len(rows)} 类")
    return "、".join(parts)


def run(cfg: dict, log=print, root=None, label: str = "",
        min_interval_sec: int = REUSE_SECONDS) -> dict:
    """跑一次预检并把结论落盘；返回结论文档（异常也返回，不抛）。"""
    started = time.time()
    label = str(label or root or core.TOOL_DIR)
    prev = read_status(root)
    if min_interval_sec > 0 and prev and prev.get("checked_at"):
        try:
            age = (datetime.now() - datetime.fromisoformat(str(prev["checked_at"]))).total_seconds()
        except ValueError:
            age = 1e9
        if 0 <= age < min_interval_sec:
            log(f"开跑前预检：沿用 {int(age)} 秒前的结论 —— {status_line(prev)}")
            return prev

    st = {"schema": SCHEMA, "checked_at": datetime.now().isoformat(timespec="seconds"),
          "ok": True, "skipped": False, "reason": "", "hard": 0, "info": 0,
          "orphans": 0, "total": 0, "hard_kinds": {}, "kinds": {},
          "summary": "", "badge": "", "elapsed_sec": 0.0, "root": label}
    try:
        res = audit_mod.audit(cfg, probe=False, label=label)
    except Exception as exc:  # noqa: BLE001 —— 预检挂了不许挡住追更，但要留话
        st["skipped"] = True
        st["reason"] = f"体检没跑起来：{type(exc).__name__}: {exc}"
        st["elapsed_sec"] = round(time.time() - started, 1)
        save_status(st, root)
        log(f"开跑前预检跳过：{st['reason']}（本轮照常继续）")
        return st

    st.update(judge(res))
    st["total"] = int(res.get("total") or 0)
    st["summary"] = audit_mod.summary_text(res)
    st["badge"] = "" if st["ok"] else BADGE_TEXT
    st["elapsed_sec"] = round(time.time() - started, 1)
    save_status(st, root)
    if st["ok"]:
        log(f"开跑前预检：{st['summary']}（{st['elapsed_sec']} s）")
    else:
        log(f"⚠ 开跑前预检：{BADGE_TEXT} —— 硬性问题 {st['hard']} 处"
            f"（{_describe_kinds(st) or '见报告'}）"
            + (f"、没人认领的成片 {st['orphans']} 个" if st["orphans"] else "")
            + f"；本轮照常继续，先看「总览 / 库体检」或 logs\\library-audit-*.md"
            f"（预检 {st['elapsed_sec']} s，只读）")
    return st
