"""P4-B：引擎打点接线测试。

只验证「run_all 跑一轮时，任务库里真的留下 run + item 两层记录、状态按真实结果收口」。
完全不碰真机数据：临时目录建库，配盘/看板/网络全部打桩。
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import updater_core as core  # noqa: E402
from engine import tasks as T  # noqa: E402
from storage import database as db  # noqa: E402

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


class FakeBoard:
    def __init__(self) -> None:
        self.events = []

    def start(self):
        self.events.append("start")

    def set(self, fraction, text):
        pass

    def item_start(self, item, pos):
        pass

    def item_done(self, res):
        pass

    def finish(self, summary):
        self.events.append(("finish", summary))


def _run(items, tmpdir, with_recorder: bool = True, dry_run: bool = True, hook=None,
         retries: int = 0):
    """跑一轮 run_all。返回 (库连接, 录制器, 日志)。

    所有会写真实文件的收尾动作都被拦掉，只有任务库落在 tmpdir 里。
    默认 `item_retries=0`：这一套验的是"单次尝试"的接线（重试另见 W5）。
    """
    cfg = {"items": items, "settings": {"item_retries": int(retries)}}
    state = {"items": {}}
    monkey = []
    for name in ("save_config", "save_state", "gc_work_dir", "clear_detail_cache"):
        if hasattr(core, name):
            monkey.append((name, getattr(core, name)))
            setattr(core, name, lambda *a, **k: None)
    logs = []
    rec = None
    try:
        if with_recorder:
            rec = T.TaskRecorder(path=os.path.join(tmpdir, "library.db"))
        with T.session(rec):
            if hook is not None:
                hook(rec)
            core.run_all(cfg, state, lambda *a, **k: logs.append(str(a[0] if a else "")),
                         board=FakeBoard(), recorder=rec, dry_run=dry_run)
    finally:
        for name, fn in monkey:
            setattr(core, name, fn)
    return cfg, state, rec, logs


def _neuter_network(tmp_item_error: str = "模拟站点不可达", after=None):
    """把 check_catalog 换成桩：可选在抛错前先做点事（给取消测试用）。"""
    def stub(item, cfg, log):
        if after is not None:
            after(item, cfg, log)
        raise RuntimeError(tmp_item_error)
    return stub


def t1_run_and_item_tasks():
    """一轮跑完：1 个 run 任务 + 1 个 item 子任务，且都落到终态。"""
    with tempfile.TemporaryDirectory() as tmp:
        orig = core.check_catalog
        core.check_catalog = _neuter_network()
        cfg = state = rec = None
        try:
            cfg, state, rec, logs = _run(
                [{"id": "i1", "name": "测试剧", "enabled": True, "kind": "youzi"}], tmp)
        finally:
            core.check_catalog = orig
        path = os.path.join(tmp, "library.db")
        rec.close()
        conn = db.open_db(path)
        rows = db.list_tasks(conn)
        assert len(rows) == 2, f"应有 run+item 两条任务，实际 {len(rows)}"
        run_row = [r for r in rows if r["task_type"] == "run"][0]
        item_row = [r for r in rows if r["task_type"] == "item"][0]
        assert item_row["parent_id"] == run_row["id"], "item 任务必须挂在 run 下面"
        assert item_row["item_id"] == "i1", "item 任务要能反查到业务条目"
        assert item_row["status"] == "FAILED", f"条目抛错应为 FAILED，实际 {item_row['status']}"
        assert run_row["status"] == "COMPLETED", (
            f"条目失败但整轮跑完了，run 应为 COMPLETED，实际 {run_row['status']}")
        assert db.list_task_events(conn, item_row["id"]), "item 任务至少要有一条事件"
        conn.close()


def t2_item_task_of_lookup():
    """run_item 深处靠 task_of(item_id) 找回任务号。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "library.db")
        rec = T.TaskRecorder(path=path)
        run_id = rec.create_run("测试", mode="full", total=1)
        tid = rec.create_item(run_id, {"id": "x9", "name": "某剧"})
        assert rec.task_of("x9") == tid, "task_of 没找回任务号"
        rec.forget("x9")
        assert rec.task_of("x9") is None, "forget 之后不该还查得到"
        rec.finish(tid, "完成")
        rec.finish(run_id, "完成")
        rec.close()
        conn = db.open_db(path)
        assert db.get_task(conn, tid)["status"] == "COMPLETED"
        conn.close()


def t3_cancel_between_items():
    """取消请求在条目之间生效：后面的条目不再建任务。"""
    with tempfile.TemporaryDirectory() as tmp:
        items = [{"id": f"i{n}", "name": f"剧{n}", "enabled": True, "kind": "youzi"}
                 for n in range(1, 4)]
        calls = []

        def after_first(item, cfg, log):
            calls.append(item["id"])
            for row in T.active().open_tasks():
                if row["task_type"] == "run":
                    T.active().request_cancel(row["id"])

        orig = core.check_catalog
        core.check_catalog = _neuter_network(after=after_first)
        rec = None
        try:
            cfg, state, rec, logs = _run(items, tmp, hook=lambda r: None)
        finally:
            core.check_catalog = orig
        path = os.path.join(tmp, "library.db")
        rec.close()
        assert calls == ["i1"], f"取消后不应再处理下一条，实际处理了 {calls}"
        conn = db.open_db(path)
        run_row = [r for r in db.list_tasks(conn) if r["task_type"] == "run"][0]
        assert run_row["status"] == "CANCELLED", f"被取消的 run 应为 CANCELLED，实际 {run_row['status']}"
        conn.close()


def t4_no_recorder_is_silent():
    """没有录制器时整条链路照跑，不建任何任务。"""
    with tempfile.TemporaryDirectory() as tmp:
        orig = core.check_catalog
        core.check_catalog = _neuter_network()
        try:
            cfg, state, rec, logs = _run(
                [{"id": "i1", "name": "测试剧", "enabled": True, "kind": "youzi"}],
                tmp, with_recorder=False)
        finally:
            core.check_catalog = orig
        assert rec is None
        assert not os.path.exists(os.path.join(tmp, "library.db")), "没有录制器不该建库"
        assert state["items"]["i1"]["last_result"].startswith("失败"), "失败仍要写回条目状态"


def t5_retry_reuses_one_task():
    """条目重试（v1.14.0 默认 2 次）走同一个任务号：任务表仍只有 run + item 两行。

    退避等待换成 0 秒，免得测试真的睡 30/60 秒。
    """
    class FakeSched:
        @staticmethod
        def retry_plan(attempts, max_retries=3):
            return {"should_retry": int(attempts) < int(max_retries),
                    "delay_seconds": 0, "attempts": attempts,
                    "max_retries": max_retries}

    with tempfile.TemporaryDirectory() as tmp:
        orig_catalog, orig_sched, orig_sleep = (core.check_catalog, core._sched_mod,
                                                core._sleep_cancellable)
        core.check_catalog = _neuter_network()
        core._sched_mod = lambda: FakeSched
        core._sleep_cancellable = lambda seconds, run_task, rec: False
        rec = None
        try:
            cfg, state, rec, logs = _run(
                [{"id": "i1", "name": "测试剧", "enabled": True, "kind": "youzi"}],
                tmp, retries=2)
        finally:
            core.check_catalog, core._sched_mod, core._sleep_cancellable = (
                orig_catalog, orig_sched, orig_sleep)
        path = os.path.join(tmp, "library.db")
        rec.close()
        conn = db.open_db(path)
        rows = db.list_tasks(conn)
        assert len(rows) == 2, f"重试不该多建任务行，实际 {len(rows)} 行：{[r['id'] for r in rows]}"
        item_row = [r for r in rows if r["task_type"] == "item"][0]
        assert item_row["status"] == "FAILED", f"三次都失败，item 应为 FAILED，实际 {item_row['status']}"
        evs = db.list_task_events(conn, item_row["id"])
        kinds = [str(e.get("event_type") or "") for e in evs]
        assert "retry_attempt" in kinds, f"重试要留事件，实际 {kinds}"
        conn.close()
        retried = sum(1 for line in logs if "次重试" in line)
        assert retried == 2, f"应重试 2 次（共 3 次尝试），实际日志 {retried} 次：{logs}"


def t6_engine_exit_code() -> None:
    """计划任务读退出码：抢不到闸门（已有一轮在跑）要算成功，不能记成失败。"""
    import video_updater as vu

    assert vu._engine_exit_code({"started": True, "results": []}) == 0, "正常跑完应为 0"
    assert vu._engine_exit_code({"started": True, "error": "boom"}) == 1, "真出错应为 1"
    busy = vu._engine_exit_code({"started": False, "reason": "已有任务在跑，等它结束再试"})
    assert busy == 0, f"并发跳过应为 0（计划任务不该显示失败），实际 {busy}"
    assert vu._engine_exit_code({"started": False, "reason": "别的怪原因"}) == 3, "其它原因保留 3"


def t7_lock_skip_is_zero_exit() -> None:
    """实证：跨进程锁真被占住时，闸门如实回「已有任务在跑」，计划任务退出码是 0。

    这条走的是真锁文件（`.running.lock` 里写本进程 PID），不是构造假 dict，
    所以能证明「并发跳过」这条路本身就回 0，而不只是映射表写对了。
    """
    import video_updater as vu
    from engine import scheduler as sched

    lock = core.RunLock(core.LOCK_FILE)
    lock.__enter__()                      # 自己先占住，等于「上一轮还在跑」
    try:
        got = sched.run_guarded({}, {}, lambda *a, **k: None)
    finally:
        lock.__exit__(None, None, None)
    assert got.get("started") is False, f"锁被占时不该开跑，实际 {got}"
    assert "已有任务在跑" in str(got.get("reason") or ""), f"原因要如实写出来，实际 {got}"
    code = vu._engine_exit_code(got)
    assert code == 0, f"并发跳过必须是 0（否则计划任务又显示红叉），实际 {code}"
    assert not core.LOCK_FILE.exists(), "测完必须把锁文件清掉，别留给下一轮"


def main() -> int:
    check("W1 一轮跑完留下 run + item 两层任务", t1_run_and_item_tasks)
    check("W2 task_of / forget 能按条目找回任务号", t2_item_task_of_lookup)
    check("W3 取消在条目之间生效", t3_cancel_between_items)
    check("W4 没有录制器时完全静默", t4_no_recorder_is_silent)
    check("W5 重试复用同一个任务号（不多建行）", t5_retry_reuses_one_task)
    check("W6 计划任务退出码：并发跳过算成功、出错算 1", t6_engine_exit_code)
    check("W7 真占锁时 run_guarded 回跳过、退出码 0", t7_lock_skip_is_zero_exit)
    print()
    if FAILED:
        print(f"共 7 项，失败 {len(FAILED)} 项")
        return 1
    print("共 7 项，失败 0 项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
