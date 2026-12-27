# -*- coding: utf-8 -*-
"""每日定时以计划任务为准：启动时把配置对齐过去；读任务时间要带缓存。

背景：老版本安装器/后台写回曾把 settings.daily_time 冲回 09:00，任务仍在 18:00，
顶栏于是长期挂着「每日 09:00 · 实际 18:00」。现在启动时以任务时间为准对齐。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gui

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


print("[1] 对齐：以计划任务时间为准")
cfg = {"settings": {"daily_time": "09:00", "library_dir": "X"}, "items": []}
check("配置 09:00、任务 18:00 → 改成 18:00",
      gui.sync_daily_time_from_task(cfg, getter=lambda: "18:00") is True
      and cfg["settings"]["daily_time"] == "18:00")
check("其它设置项不受影响", cfg["settings"].get("library_dir") == "X")

cfg2 = {"settings": {"daily_time": "18:00"}, "items": []}
check("两边一致 → 不写、返回 False",
      gui.sync_daily_time_from_task(cfg2, getter=lambda: "18:00") is False
      and cfg2["settings"]["daily_time"] == "18:00")

cfg3 = {"settings": {"daily_time": "09:00"}, "items": []}
check("读不到任务时间 → 保持配置不动",
      gui.sync_daily_time_from_task(cfg3, getter=lambda: "") is False
      and cfg3["settings"]["daily_time"] == "09:00")

cfg4: dict = {}
check("配置里本来没有 settings 也不炸",
      gui.sync_daily_time_from_task(cfg4, getter=lambda: "18:00") is True
      and cfg4["settings"]["daily_time"] == "18:00")

print("[2] 读任务时间：解析 + 缓存 60 秒 + 隐藏窗口")


class _Proc:
    returncode = 0


calls = {"n": 0, "flags": []}


def make_fake(out: str):
    def fake(*_a, **kw):
        calls["n"] += 1
        calls["flags"].append(kw.get("creationflags"))
        p = _Proc()
        p.stdout = out
        return p
    return fake


orig_run = gui.subprocess.run
try:
    # 真实中文版 schtasks 的字段是「开始时间:  18:00:00」（日期在另一行）
    gui.subprocess.run = make_fake("开始时间:                           18:00:00\n")
    gui._TASK_TIME_CACHE.update({"at": 0.0, "value": ""})
    t1 = gui.query_task_time()
    t2 = gui.query_task_time()
    t3 = gui.query_task_time()
    check("中文版输出解析成 18:00", t1 == "18:00" and t2 == "18:00" and t3 == "18:00", t1)
    check("连问三次只起一次 schtasks（缓存生效）", calls["n"] == 1, f"起了 {calls['n']} 次")
    check("调 schtasks 时隐藏窗口", all(f for f in calls["flags"]), str(calls["flags"]))

    before = calls["n"]
    gui.query_task_time(force=True)
    check("force=True 会重新查（改完定时要回读真的）", calls["n"] == before + 1)

    gui.subprocess.run = make_fake("Start Time:                         7:05:00\n")
    gui._TASK_TIME_CACHE.update({"at": 0.0, "value": ""})
    check("英文版输出也能解析并补零", gui.query_task_time() == "07:05", gui.query_task_time())

    gui.subprocess.run = make_fake("没有开始时间这一行\n")
    gui._TASK_TIME_CACHE.update({"at": 0.0, "value": ""})
    check("读不出时间返回空串", gui.query_task_time() == "")
    check("读不出也缓存（不会每轮刷新都起进程）",
          gui.query_task_time() == "")
finally:
    gui.subprocess.run = orig_run
    gui._TASK_TIME_CACHE.update({"at": 0.0, "value": ""})

print("[3] 界面接线：启动时对齐")
gsrc = (ROOT / "gui.py").read_text(encoding="utf-8")
check("App.__init__ 调了 sync_daily_time_from_task",
      "synced_time = sync_daily_time_from_task(self.cfg)" in gsrc)
check("对齐过时间时按内存 settings 落盘",
      "keep_disk_settings=not synced_time" in gsrc)
check("状态栏刷新不强制查任务（走缓存）",
      "real = query_task_time()" in gsrc)

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
