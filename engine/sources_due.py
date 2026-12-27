"""来源级周期检查的"谁该查了"判定 —— 纯函数，不联网、不写库。

背景（FRS §5）：来源字段含 `check_interval_seconds`，但 P3 起只做了手动检查 +
每日 09:00 整轮追更，没有"按来源各自的间隔到期就查一次"。这个模块只回答三件事：

1. 这个来源上次检查之后，下一次该在什么时间（`next_check_at`）；
2. 现在这一批来源里，哪些已经到期（`due_sources`）；
3. 界面上那句人话是什么（`interval_text` / `next_text`）。

真正的执行（联网取内容）在 `gui.py` 里的来源页链路上，这里不碰网络。
约定：
- `check_interval_seconds <= 0` 表示"不单独按间隔检查"，只随整轮追更（默认值，老库升级后也是 0，
  所以升级本身不会偷偷开始联网）；
- 停用的来源一律不算到期；
- 从没检查过的启用来源第一次就算到期（首次抓一遍）；
- 上次检查失败（status=error）也按间隔重试，不会因为一次失败就永久不查。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

TS_FORMAT = "%Y-%m-%d %H:%M:%S"

# 界面下拉用的预设（秒）。0 排第一：默认不单独检查。
INTERVAL_CHOICES: tuple[tuple[int, str], ...] = (
    (0, "不单独检查（只随整轮追更）"),
    (900, "每 15 分钟"),
    (1800, "每 30 分钟"),
    (3600, "每小时"),
    (21600, "每 6 小时"),
    (43200, "每 12 小时"),
    (86400, "每天"),
)


def interval_seconds(row: dict) -> int:
    """从来源行里取间隔（秒），非法值按 0。"""
    try:
        got = int(row.get("check_interval_seconds") or 0)
    except (TypeError, ValueError):
        return 0
    return got if got > 0 else 0


def parse_ts(text: Any) -> datetime | None:
    """按库里的 `YYYY-MM-DD HH:MM:SS` 解析；解析不了返回 None（不编时间）。"""
    if not text:
        return None
    got = str(text).strip().replace("T", " ")
    for fmt in (TS_FORMAT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(got, fmt)
        except ValueError:
            continue
    return None


def next_check_at(row: dict) -> datetime | None:
    """下一次该检查的时间。不单独检查 / 时间解析不了时返回 None。"""
    step = interval_seconds(row)
    if step <= 0:
        return None
    last = parse_ts(row.get("last_check_at"))
    if last is None:
        return None          # 没跑过：由 due_sources 判为"立即到期"，不编一个过去的时间
    return last + timedelta(seconds=step)


def is_due(row: dict, now: datetime | None = None) -> bool:
    """这个来源现在该不该自动检查。"""
    if not row.get("enabled"):
        return False
    step = interval_seconds(row)
    if step <= 0:
        return False
    now = now or datetime.now()
    last = parse_ts(row.get("last_check_at"))
    if last is None:
        return True          # 从没跑过：先跑一次
    return now >= last + timedelta(seconds=step)


def due_sources(rows: list[dict], now: datetime | None = None) -> list[dict]:
    """筛出到期的来源，最久没查的排前面（一次只跑一个时，先跑最欠的那个）。"""
    now = now or datetime.now()
    picked = [r for r in rows if is_due(r, now)]

    def _age(row: dict) -> float:
        last = parse_ts(row.get("last_check_at"))
        return (now - last).total_seconds() if last else 10 ** 12

    picked.sort(key=_age, reverse=True)
    return picked


def interval_text(seconds: int) -> str:
    """间隔的中文说法（表里显示这一列，不显示裸数字）。"""
    step = int(seconds or 0)
    for value, label in INTERVAL_CHOICES:
        if value == step:
            return label.replace("（只随整轮追更）", "")
    if step <= 0:
        return "不单独检查"
    if step % 86400 == 0:
        return f"每 {step // 86400} 天"
    if step % 3600 == 0:
        return f"每 {step // 3600} 小时"
    if step % 60 == 0:
        return f"每 {step // 60} 分钟"
    return f"每 {step} 秒"


def next_text(row: dict, now: datetime | None = None) -> str:
    """下次检查的人话：不单独检查 / 待首次检查 / 剩余时长 / 已到期。"""
    step = interval_seconds(row)
    if step <= 0:
        return "—"
    if parse_ts(row.get("last_check_at")) is None:
        return "待首次检查"
    due = next_check_at(row)
    if due is None:
        return "—"
    now = now or datetime.now()
    left = (due - now).total_seconds()
    if left <= 0:
        return "已到期"
    if left >= 3600:
        return f"{int(left // 3600)} 小时后"
    return f"{max(1, int(left // 60))} 分钟后"
