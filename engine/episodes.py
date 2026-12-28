# -*- coding: utf-8 -*-
"""集级账本：把「追到第 15 集」这个水位拆成每集一条记录。

为什么需要它：`have_upto=15` 只说明"追到第 15 集"，既不说明 1–15 集都在同一个文件里，
也不说明中间没有缺号。在此之前，"缺了第 7 集"和"整片只有 14 集"在清单上长得一模一样，
只能靠人翻播放器去数。

数据来源分三级，写在 `episode.source` 里：

- `merge`    合并那一刻逐段记下来的，时长来自每段自己的 ffprobe 结果 → 可信（verified=1）
- `log`      从 `logs/*.log` 的合并记录回溯重建 → 新段精确，旧成片按集数均分（verified=0）
- `estimate` 只能拿成片总时长按集数均分 → 只知道"有几集"，不知道每集边界（verified=0）

约束：只增不改。schema v7 只是新增 `episode` 表，`asset.have_upto` 照旧是主判断，
账本负责回答"到底缺哪一集、每集多长"。
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import updater_core as core
from storage import database as db

SOURCES = ("merge", "log", "estimate")

# 日志里的段行：`[05:24:31]     母姐攻略1-12.mp4：1080x1920 · h264 · 1:08:59 · 3.9GB`
_SEG = re.compile(r"^\[[\d:]+\]\s+(?P<name>.+?)：(?P<w>\d+)x(?P<h>\d+) · .*? · (?P<dur>[\d:]+) · ")
_MERGE_START = re.compile(r"开始合并 (?P<n>\d+) 个片段")
_DONE = re.compile(r"✓ 完成：(?P<path>.+?)（")
_ITEM = re.compile(r"【(?P<i>\d+)/(?P<n>\d+)】(?P<name>.+?)（(?P<src>[^）]*)）")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def clock_to_sec(text: str) -> Optional[float]:
    """`1:08:59` / `5:36` / `336.2` → 秒。"""
    text = (text or "").strip()
    if not text:
        return None
    parts = text.split(":")
    try:
        nums = [float(p) for p in parts if p != ""]
    except ValueError:
        return None
    if not nums:
        return None
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total if total > 0 else None


def _conn():
    """账本连接。

    默认跟着 `updater_core.TOOL_DIR` 走（源码=工程目录，exe=安装目录），
    但命令行工具/测试要能指向另一份库（例如给装好的程序回填日志），
    所以允许 `OMIYRA_DB` 覆盖。
    """
    override = os.environ.get("OMIYRA_DB")
    return db.connect(Path(override) if override else None)


def ensure_schema() -> None:
    """把库升到最新（幂等）。界面/引擎随时可能先于启动流程碰到账本。"""
    conn = _conn()
    try:
        db.init_db(conn)
    finally:
        conn.close()


def clear(asset_id: str, conn=None) -> None:
    own = conn is None
    if own:
        conn = _conn()
    try:
        conn.execute("DELETE FROM episode WHERE asset_id = ?", (str(asset_id),))
        if own:
            conn.commit()
    finally:
        if own:
            conn.close()


def write(asset_id: str, rows: Iterable[dict], conn=None) -> int:
    """整体替换某条目的账本。rows 里每项：episode_no / duration / start_sec / end_sec / source / verified / note。"""
    own = conn is None
    if own:
        conn = _conn()
    try:
        conn.execute("DELETE FROM episode WHERE asset_id = ?", (str(asset_id),))
        now = _now()
        count = 0
        for row in rows:
            no = int(row.get("episode_no") or 0)
            if no <= 0:
                continue
            conn.execute(
                "INSERT INTO episode(asset_id, file_path, episode_no, start_sec, end_sec, duration,"
                "                   source, verified, note, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (str(asset_id), str(row.get("file_path") or ""), no,
                 row.get("start_sec"), row.get("end_sec"), row.get("duration"),
                 str(row.get("source") or "merge"), int(bool(row.get("verified"))),
                 row.get("note"), now, now),
            )
            count += 1
        if own:
            conn.commit()
        return count
    finally:
        if own:
            conn.close()


def load(asset_id: str, conn=None) -> list[dict]:
    own = conn is None
    if own:
        conn = _conn()
    try:
        rows = conn.execute(
            "SELECT episode_no, start_sec, end_sec, duration, source, verified, note, file_path"
            "  FROM episode WHERE asset_id = ? ORDER BY episode_no", (str(asset_id),)
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception:      # noqa: BLE001 —— 老库还没迁移时当作"没有账本"
        return []
    finally:
        if own:
            conn.close()


def load_many(asset_ids: Iterable[str], conn=None) -> dict[str, list[dict]]:
    own = conn is None
    if own:
        conn = _conn()
    out: dict[str, list[dict]] = {}
    try:
        ids = [str(a) for a in asset_ids]
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            marks = ",".join("?" * len(chunk))
            rows = conn.execute(
                f"SELECT asset_id, episode_no, start_sec, end_sec, duration, source, verified, note"
                f"  FROM episode WHERE asset_id IN ({marks}) ORDER BY asset_id, episode_no", chunk
            ).fetchall()
            for r in rows:
                out.setdefault(str(r["asset_id"]), []).append(dict(r))
        return out
    except Exception:      # noqa: BLE001
        return {}
    finally:
        if own:
            conn.close()


def missing(rows: list[dict], upto: int) -> list[int]:
    """记着追到第 upto 集，账本里 1..upto 之间缺哪几集。"""
    have = {int(r["episode_no"]) for r in rows if (r.get("episode_no") or 0) > 0}
    if upto <= 0:
        return []
    return [n for n in range(1, int(upto) + 1) if n not in have]


def renumber_dense(asset_id: str, upto: int) -> int:
    """把账本压成连续的 1..upto（按每段的起始秒排序），返回改了几集。

    只在「账本行数正好等于成片集数」时才动手：那说明不是真的缺集，只是编号被认错了
    （素材名里带「第3期」被当成第 3 集那类）。行数不一致就原样留着，缺集是真实信息。
    """
    try:
        upto = int(upto or 0)
        if upto <= 0:
            return 0
        rows = load(asset_id)
        if len(rows) != upto:
            return 0
        ordered = sorted(rows, key=lambda r: float(r.get("start_sec") or 0))
        if [int(r["episode_no"]) for r in ordered] == list(range(1, upto + 1)):
            return 0
        for index, row in enumerate(ordered, 1):
            row["episode_no"] = index
            row["note"] = row.get("note") or "集号已按合并顺序校正"
        write(asset_id, ordered)
        return len(ordered)
    except Exception:      # noqa: BLE001 —— 账本修不了不该把追更搞挂
        return 0


def summary(rows: list[dict]) -> dict:
    """给界面/报告用的一行摘要。"""
    if not rows:
        return {"count": 0, "first": 0, "last": 0, "duration": 0.0,
                "verified": 0, "source": ""}
    nos = [int(r["episode_no"]) for r in rows]
    dur = 0.0
    for r in rows:
        d = r.get("duration")
        if d:
            dur += float(d)
    sources = {str(r.get("source") or "") for r in rows}
    return {
        "count": len(rows),
        "first": min(nos),
        "last": max(nos),
        "duration": dur,
        "verified": sum(1 for r in rows if r.get("verified")),
        "source": "/".join(sorted(s for s in sources if s)),
    }


# ---------------------------------------------------------------- 写账本：合并时
def rows_from_segments(file_path, segments: list[dict]) -> list[dict]:
    """由合并的各段生成账本（按传入顺序累加 start/end，调用方负责先按集号排序）。

    每项 {episode_no, duration}；可带 source/verified/note，不带就按 merge 可信处理。
    """
    rows: list[dict] = []
    cursor = 0.0
    for seg in segments:
        no = int(seg.get("episode_no") or 0)
        dur = seg.get("duration")
        if no <= 0:
            continue
        each = float(dur) if dur else None
        rows.append({
            "episode_no": no,
            "duration": each,
            "start_sec": round(cursor, 3),
            "end_sec": round(cursor + each, 3) if each else None,
            "source": str(seg.get("source") or "merge"),
            "verified": int(seg.get("verified") if seg.get("verified") is not None else 1),
            "note": seg.get("note"),
            "file_path": str(file_path or ""),
        })
        if each:
            cursor += each
    return rows


def record_merge(asset_id: str, file_path, segments: list[dict]) -> int:
    """合并成功后的落账。失败只返回 0，不抛——账本不该把合并搞挂。"""
    try:
        ensure_schema()
        rows = rows_from_segments(file_path, segments)
        return write(asset_id, rows) if rows else 0
    except Exception:      # noqa: BLE001
        return 0


def estimate_from_duration(asset_id: str, file_path, total_seconds: float,
                           episodes: int, note: str = "") -> int:
    """没有更细的证据时，按集数均分（只说明有几集，不说明边界）。"""
    try:
        if not total_seconds or not episodes:
            return 0
        each = float(total_seconds) / int(episodes)
        rows = []
        for no in range(1, int(episodes) + 1):
            rows.append({
                "episode_no": no,
                "duration": round(each, 3),
                "start_sec": round(each * (no - 1), 3),
                "end_sec": round(each * no, 3),
                "source": "estimate",
                "verified": 0,
                "note": note or "按集数均分，未逐集校验",
                "file_path": str(file_path or ""),
            })
        ensure_schema()
        return write(asset_id, rows)
    except Exception:      # noqa: BLE001
        return 0


# ---------------------------------------------------------------- 从日志回溯重建
def _segments_from_log(log_dir: Path) -> dict[str, list[dict]]:
    """解析 logs/*.log，得到 {条目名: [每轮 {segments:[{name,dur}], out:路径}]}，按时间顺序。"""
    rounds: dict[str, list[dict]] = {}
    for path in sorted(Path(log_dir).glob("*.log")):
        current = ""
        pending: list[dict] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            m = _ITEM.search(line)
            if m:
                current = m.group("name").strip()
                pending = []
                continue
            m = _SEG.match(line)
            if m:
                pending.append({"name": m.group("name").strip(),
                                "dur": clock_to_sec(m.group("dur"))})
                continue
            m = _MERGE_START.search(line)
            if m and current:
                # 段行在"开始合并 N 个片段"之前紧邻出现，取最后 N 条
                n = int(m.group("n"))
                segs = pending[-n:] if n > 0 else []
                rounds.setdefault(current, []).append({"segments": segs, "out": ""})
                pending = []
                continue
            m = _DONE.search(line)
            if m and current and rounds.get(current):
                rounds[current][-1]["out"] = m.group("path").strip()
                pending = []
    return rounds


def _episode_no(name: str) -> Optional[int]:
    """从段文件名猜集号：`母姐攻略-13` / `剧名1-13` / `剧名S01E13`。

    不用 merge_core 里的 `parse_episode_number`：那会把 VideoMerger 整包拉进来，
    而账本只需要一个数字。
    """
    stem = Path(name).stem
    try:
        parsed = core.parse_merged_file(Path(stem))
    except Exception:      # noqa: BLE001
        parsed = None
    if parsed and parsed.get("end"):
        return int(parsed["end"])
    m = re.search(r"[Ss]\d{1,2}[Ee](\d{1,4})", stem)
    if m:
        return int(m.group(1))
    m = re.search(r"[-\s_](\d{1,4})$", stem)
    if m:
        return int(m.group(1))
    m = re.search(r"(?<!\d)(\d{1,4})$", stem)
    if m:
        return int(m.group(1))
    return None


def rebuild_from_logs(log_dir: Path, names: Optional[dict[str, str]] = None) -> dict:
    """把日志里的合并记录还原成账本。

    `names` 是 {条目名: asset_id}；不给就按同名条目自己找 id。
    返回 {"items": 重建条数, "episodes": 账本条数, "detail": [(名字, 集数, 来源)]}
    """
    rounds = _segments_from_log(Path(log_dir))
    if names is None:
        names = _asset_ids_by_title()
    rebuilt = 0
    total = 0
    detail: list[tuple[str, int, str]] = []
    drift: list[str] = []
    for title, spins in rounds.items():
        asset_id = names.get(title)
        if not asset_id:
            continue
        ledger: list[dict] = []
        for spin in spins:
            segs = spin.get("segments") or []
            if not segs:
                continue
            first = segs[0]
            first_no = _episode_no(first["name"])
            others = segs[1:]
            # 第一个段是旧成片：首轮只能均分，之后沿用已有账本
            if first_no and first_no >= 2 and others:
                if not ledger:
                    each = (first.get("dur") or 0) / first_no
                    for no in range(1, first_no + 1):
                        ledger.append({"episode_no": no, "duration": round(each, 3),
                                       "source": "log", "verified": 0,
                                       "note": "旧成片按集数均分"})
                else:
                    # 对账：账本累计时长 vs 这一轮旧成片时长。差太多说明中间有集不在账上
                    got = sum(float(r.get("duration") or 0) for r in ledger)
                    want = float(first.get("dur") or 0)
                    if want and got and abs(got - want) / want > 0.03:
                        drift.append(f"{title}：账本累计 {got:.0f}s，旧成片 {want:.0f}s")
            elif others and not ledger and first_no == 1:
                ledger.append({"episode_no": 1, "duration": first.get("dur"),
                               "source": "log", "verified": 1})
            for seg in others:
                no = _episode_no(seg["name"])
                if not no:
                    continue
                ledger = [r for r in ledger if int(r["episode_no"]) != no]
                ledger.append({"episode_no": no, "duration": seg.get("dur"),
                               "source": "log", "verified": 1})
        if not ledger:
            continue
        ledger.sort(key=lambda r: int(r["episode_no"]))
        # 补 start/end：按顺序累加（老集均分已含时长，能累加）
        cursor = 0.0
        for r in ledger:
            d = r.get("duration")
            r["start_sec"] = round(cursor, 3)
            r["end_sec"] = round(cursor + float(d), 3) if d else None
            if d:
                cursor += float(d)
        ensure_schema()
        wrote = write(asset_id, [{**r, "file_path": spins[-1].get("out") or ""} for r in ledger])
        rebuilt += 1
        total += wrote
        detail.append((title, wrote, "log"))
    return {"items": rebuilt, "episodes": total, "detail": detail, "drift": drift}


def _asset_ids_by_title() -> dict[str, str]:
    """清单里的 名字 → id（同名多条时取第一条，账本只按 id 存）。"""
    try:
        cfg = core.load_config()
    except Exception:      # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    for item in cfg.get("items") or []:
        name = str(item.get("name") or "").strip()
        if name and name not in out:
            out[name] = str(item.get("id") or "")
    return out


def rebuild_all(log_dir: Optional[Path] = None, names: Optional[dict[str, str]] = None) -> dict:
    """给界面/命令行用：用 logs 目录回溯重建全部账本。"""
    target = Path(log_dir) if log_dir else Path(core.LOG_DIR)
    return rebuild_from_logs(target, names)
