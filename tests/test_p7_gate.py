"""P7-D：SourceGate 的阻塞排队（`hold`）与并发检查接线。

只测闸门本身 + `run_all` 的并发检查路径会不会被闸门挡住；
不碰真机数据、不下载任何东西（`run_item` 全打桩）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import updater_core as core  # noqa: E402
from engine import scheduler as sched  # noqa: E402

FAILED = []


def check(name: str, fn) -> None:
    try:
        fn()
        print(f"PASS  {name}")
    except AssertionError as exc:
        FAILED.append((name, str(exc)))
        print(f"FAIL  {name}: {exc}")
    except Exception:  # noqa: BLE001
        FAILED.append((name, traceback.format_exc(limit=3)))
        print(f"ERROR {name}")
        traceback.print_exc(limit=3)


def test_hold_is_exclusive() -> None:
    """同源第二条必须等第一条出闸，而不是插进来一起跑。"""
    gate = sched.SourceGate()
    marks: list[str] = []
    order: list[int] = []

    def worker(n: int) -> None:
        with gate.hold("youzi"):
            order.append(n)
            marks.append(f"in{n}")
            time.sleep(0.15)
            marks.append(f"out{n}")

    t1 = threading.Thread(target=worker, args=(1,))
    t2 = threading.Thread(target=worker, args=(2,))
    t1.start()
    time.sleep(0.02)
    t2.start()
    t1.join(5)
    t2.join(5)
    assert order == [1, 2], f"同源未串行：{order}"
    assert marks == ["in1", "out1", "in2", "out2"], f"实测交叠：{marks}"
    assert gate.busy() == [], f"出闸后仍占着：{gate.busy()}"


def test_hold_different_source_parallel() -> None:
    """不同来源不互相挡：两条各睡 0.2 秒，总耗时应远小于 0.4 秒。"""
    gate = sched.SourceGate()
    started = time.monotonic()

    def worker(src: str) -> None:
        with gate.hold(src):
            time.sleep(0.2)

    ts = [threading.Thread(target=worker, args=(s,)) for s in ("youzi", "telegram")]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    spent = time.monotonic() - started
    assert spent < 0.35, f"跨源竟然串行了：{spent:.2f}s"


def test_hold_releases_on_exception() -> None:
    """体内抛异常也要出闸，否则后面整轮都卡死在这个源上。"""
    gate = sched.SourceGate()
    try:
        with gate.hold("youzi"):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert gate.busy() == [], f"异常后闸没开：{gate.busy()}"
    assert gate.acquire("youzi") is True
    gate.release("youzi")


def test_acquire_still_nonblocking() -> None:
    """老的 acquire 语义不能变：拿不到立刻 False。"""
    gate = sched.SourceGate()
    assert gate.acquire("youzi") is True
    assert gate.acquire("youzi") is False
    gate.release("youzi")
    assert gate.acquire("youzi") is True
    gate.release("youzi")


class FakeBoard:
    def __init__(self) -> None:
        self.items = []

    def start(self):
        pass

    def set(self, fraction, text):
        pass

    def prefetch(self, fraction, text):
        pass

    def item_start(self, item, pos):
        pass

    def item_done(self, res):
        self.items.append(res)

    def finish(self, *args, **kwargs):
        pass


def test_index_db_lives_in_data_dir() -> None:
    """索引库必须跟着数据目录走。

    打包成 onedir 后 `storage/database.py` 在 `_internal\\` 里，若按 `__file__` 推算，
    界面会读 `_internal\\library.db` 而引擎写 `TOOL_DIR\\library.db`——任务页永远空。
    """
    from storage import database as db
    from storage import dbguard
    sandbox = dbguard.sandbox_root()
    # v1.15.7：测试模式下默认库必须落在沙箱根里（守门规则），其余情况跟数据目录走
    want = (Path(sandbox) / db.DB_NAME) if (sandbox and dbguard.test_mode()) \
        else (core.TOOL_DIR / db.DB_NAME)
    assert db.DB_PATH == want, f"DB_PATH={db.DB_PATH} 应为 {want}"
    assert "_internal" not in str(db.DB_PATH), f"索引库落到了 _internal：{db.DB_PATH}"


def _run_check_peak(sources: list[str]) -> int:
    """跑一遍 `run_all(dry_run=True)`，返回同源并发峰值。

    **必须把写盘动作全部关掉**：`run_all` 内部有 `save_config(cfg)`（对账/补齐候选源时），
    不隔离的话它会把这里造的 8 条 `example.com` 假条目整份写进真实的 `watchlist.json`。
    这在 2026-12-27 19:30 真实发生过一次（134 条清单被覆盖成 8 条假数据，靠安装器备份才恢复），
    所以这里显式打桩：`save_config` 不落盘、`gc_work_dir` 不扫开发目录。
    """
    with tempfile.TemporaryDirectory() as tmp:
        cfg = core.default_config()
        cfg["settings"]["material_dir"] = tmp
        cfg["settings"]["library_dir"] = tmp
        cfg["settings"]["check_workers"] = 4
        cfg["settings"]["ffmpeg"] = "ffmpeg"
        cfg["settings"]["ffprobe"] = "ffprobe"
        cfg["items"] = [{"id": f"it{i}", "name": f"剧{i}", "url": f"https://example.com/{i}",
                         "source_id": src, "enabled": True}
                        for i, src in enumerate(sources)]

        live = {"n": 0, "peak": 0}
        lock = threading.Lock()

        def fake_run_item(item, cfg_, state, log_, progress=None, dry_run=False):
            with lock:
                live["n"] += 1
                live["peak"] = max(live["peak"], live["n"])
            time.sleep(0.08)
            with lock:
                live["n"] -= 1
            return {"id": item["id"], "name": item["name"], "status": "ok",
                    "message": "", "new": 0, "have": 0, "latest": 0}

        saved = {"run_item": core.run_item, "prefetch_details": core.prefetch_details,
                 "save_config": core.save_config, "save_state": core.save_state,
                 "append_run_record": core.append_run_record,
                 "gc_work_dir": core.gc_work_dir}
        core.run_item = fake_run_item
        core.prefetch_details = lambda *a, **k: None
        core.save_config = lambda *a, **k: None            # 绝不写真实清单
        core.save_state = lambda *a, **k: None             # 绝不清真实进度（items 会变成空）
        core.append_run_record = lambda *a, **k: None      # 绝不往运行历史里塞假记录
        core.gc_work_dir = lambda *a, **k: None            # 绝不扫开发目录
        try:
            core.run_all(cfg, {"items": {}}, lambda *_a, **_k: None, dry_run=True,
                         board=FakeBoard(), recorder=None)
        finally:
            core.run_item = saved["run_item"]
            core.prefetch_details = saved["prefetch_details"]
            core.save_config = saved["save_config"]
            core.save_state = saved["save_state"]
            core.append_run_record = saved["append_run_record"]
            core.gc_work_dir = saved["gc_work_dir"]
        return live["peak"]


def test_run_all_check_path_serials_same_source() -> None:
    """`run_all(dry_run=True)` 走并发检查分支时，同一 source_id 的条目不许交叠。"""
    peak = _run_check_peak(["youzi"] * 8)
    assert peak == 1, f"同源条目并发度应为 1，实测 {peak}"


def test_run_all_check_path_parallel_across_sources() -> None:
    """闸门只挡同源，跨源必须还能并行（否则等于把并发检查关掉了）。"""
    peak = _run_check_peak(["youzi", "telegram", "youzi", "telegram"] * 2)
    assert peak >= 2, f"跨源竟然串行，实测并发度 {peak}"


def main() -> int:
    print("== P7-D SourceGate / 并发检查 ==")
    check("同源串行", test_hold_is_exclusive)
    check("跨源并行", test_hold_different_source_parallel)
    check("异常也放行", test_hold_releases_on_exception)
    check("acquire 仍非阻塞", test_acquire_still_nonblocking)
    check("索引库跟着数据目录走", test_index_db_lives_in_data_dir)
    check("run_all 并发检查同源不交叠", test_run_all_check_path_serials_same_source)
    check("run_all 并发检查跨源仍并行", test_run_all_check_path_parallel_across_sources)
    if FAILED:
        print(f"\n{len(FAILED)} 项失败")
        return 1
    print("\n全部通过（7 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
