# -*- coding: utf-8 -*-
"""调度与重试（P4）。

现状必须说清楚：**每日 09:00 的追更是 Windows 计划任务在跑**（`OMIYRA`，旧名 `视频追更管家`），
不在本进程里。所以这里不做"第二个定时器去抢着跑"，只提供三样东西：

1. `SourceGate`：同一来源/同一条目不许并发（进程内）；
2. `retry_plan`：失败重试的退避与上限（默认 3 次），给执行器统一口径；
3. `run_guarded`：手动/进程内触发一次运行时的互斥闸门——先抢进程锁，再抢跨进程 RunLock，
   拿不到就如实返回"已有任务在跑"，绝不并行开工。

`due()` 只用于界面上的"该不该提示可以再跑一轮"，不负责自己去跑。
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

DEFAULT_MAX_RETRIES = 3
DEFAULT_INTERVAL_MINUTES = 0          # 0 = 不做进程内自动定时（由计划任务负责）
BASE_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 600


def retry_plan(attempts: int, max_retries: int = DEFAULT_MAX_RETRIES) -> dict:
    """第 attempts 次失败之后该怎么办。attempts 从 1 开始计数。"""
    attempts = max(0, int(attempts or 0))
    max_retries = max(0, int(max_retries if max_retries is not None else DEFAULT_MAX_RETRIES))
    should = attempts < max_retries
    delay = 0
    if should:
        delay = min(MAX_DELAY_SECONDS, BASE_DELAY_SECONDS * (2 ** max(0, attempts - 1)))
        delay = max(BASE_DELAY_SECONDS, delay)
    return {"should_retry": should, "next_attempt": attempts + 1,
            "delay_seconds": delay, "attempts": attempts, "max_retries": max_retries}


def due(interval_minutes: int, last_ts: Optional[float], now: Optional[float] = None) -> bool:
    """按间隔判断"该不该再跑一轮"。interval<=0 表示不自动跑。"""
    if int(interval_minutes or 0) <= 0:
        return False
    if not last_ts:
        return True
    now = time.time() if now is None else float(now)
    return (now - float(last_ts)) >= int(interval_minutes) * 60


class SourceGate:
    """同一来源不许并发。多来源可以并行（互不影响）。

    `acquire` 是非阻塞的（拿不到就返回 False，老调用方按跳过处理）；
    `hold()` 是阻塞排队的上下文管理器，给"并发检查"这类必须全部跑完的场景用：
    同源的线程在这里等前一条跑完，不同源照常并行。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._busy: set[str] = set()

    def acquire(self, name: str) -> bool:
        key = str(name or "")
        with self._lock:
            if key in self._busy:
                return False
            self._busy.add(key)
            return True

    def release(self, name: str) -> None:
        with self._cond:
            self._busy.discard(str(name or ""))
            self._cond.notify_all()

    def busy(self) -> list[str]:
        with self._lock:
            return sorted(self._busy)

    def hold(self, name: str, timeout: float = 900.0):
        """占住某个来源直到这一条跑完；同源排队，超时则放行（宁可多一次并发，不卡死整轮）。"""
        return _SourceHold(self, name, timeout)


class _SourceHold:
    def __init__(self, gate: SourceGate, name: str, timeout: float) -> None:
        self.gate = gate
        self.key = str(name or "")
        self.timeout = max(1.0, float(timeout or 1.0))
        self.waited = 0.0

    def __enter__(self) -> "_SourceHold":
        deadline = time.monotonic() + self.timeout
        with self.gate._cond:
            while self.key in self.gate._busy:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                step = min(left, 1.0)
                self.gate._cond.wait(step)
                self.waited += step
            self.gate._busy.add(self.key)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.gate.release(self.key)


class RunGate:
    """一次运行的互斥闸门：进程内锁 + 跨进程 RunLock（复用引擎已有的那把 `.running.lock`）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held = False
        self._runlock = None

    def acquire(self) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        try:
            import updater_core as core          # 延迟导入：避免 engine ←→ core 循环
            lock = core.RunLock(core.LOCK_FILE)
            lock.__enter__()                     # 已有实例在跑会抛 RuntimeError
            self._runlock = lock
            self._held = True
            return True
        except Exception:  # noqa: BLE001 —— 已有任务在跑（RuntimeError）或锁文件写不了
            self._runlock = None
            try:
                self._lock.release()
            except RuntimeError:
                pass
            return False

    def release(self) -> None:
        if self._runlock is not None:
            try:
                self._runlock.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._runlock = None
        if self._held:
            self._held = False
        try:
            self._lock.release()
        except RuntimeError:
            pass


_RUN_GATE = RunGate()


def sync_library_from_watchlist(cfg: dict, log: Callable) -> None:
    """把清单的集数口径写回索引库（清单权威、库是投影）。任何异常都不许挡住追更。

    只在索引库已经存在时动手：全新装机还没建库，擅自建一个空库反而多出一个口径。
    这样测试里（仓库根没有 library.db）也不会被写脏。
    """
    try:
        from pathlib import Path

        from storage import database as _db
        from storage import library as lib_media

        if not Path(_db.DB_PATH).exists():
            return
        lib_media.sync_assets_from_watchlist(cfg.get("items") or [], log=log)
    except Exception:  # noqa: BLE001 —— 口径对齐失败不该影响这一轮追更
        pass


def precheck_before_run(cfg: dict, log: Callable) -> dict:
    """开跑前的只读预检。**任何情况下都不抛**：预检是"提醒"，不是"闸门"。

    结论（正常/异常）都会写进任务日志；异常时界面上会标「体检异常」，
    但本轮追更照常继续——挡住追更比漏检更糟。
    """
    try:
        from engine import precheck as precheck_mod
        return precheck_mod.run(cfg, log=log)
    except Exception as exc:  # noqa: BLE001 —— 连模块都 import 不了也必须留话
        try:
            log(f"开跑前预检没能执行：{type(exc).__name__}: {exc}（本轮照常继续）")
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "skipped": True, "reason": str(exc)}


def run_guarded(cfg: dict, state: dict, log: Callable, progress: Optional[Callable] = None,
                dry_run: bool = False, only_id: str = "",
                recorder=None) -> dict:
    """抢到闸门才跑一轮。抢不到就如实回答，不排队、不重试、不并行。"""
    if not _RUN_GATE.acquire():
        return {"started": False, "reason": "已有任务在跑，等它结束再试"}
    rec = None
    own_recorder = False
    try:
        import updater_core as core
        from engine import tasks as tasks_mod

        rec = recorder
        if rec is None and tasks_mod.active() is None:
            rec = tasks_mod.TaskRecorder(sink=log)
            own_recorder = True
        with tasks_mod.session(rec if rec is not None else tasks_mod.active()):
            # 开跑前先看一眼清单和磁盘对不对得上（只读、不阻塞、不弹窗）
            precheck_before_run(cfg, log)
            sync_library_from_watchlist(cfg, log)
            results = core.run_all(cfg, state, log, progress=progress,
                                   dry_run=dry_run, only_id=only_id,
                                   recorder=rec)
            # 跑完再对齐一次：这一轮新追到的集数也要立刻反映到媒体库，不能等下一轮
            sync_library_from_watchlist(cfg, log)
        return {"started": True, "results": results}
    except Exception as exc:  # noqa: BLE001
        return {"started": True, "error": str(exc)}
    finally:
        # 自己开的连接自己关；外面传进来的录制器由调用方负责关闭
        if own_recorder and rec is not None:
            try:
                rec.close()
            except Exception:  # noqa: BLE001
                pass
        _RUN_GATE.release()
