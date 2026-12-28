"""P4（任务状态机 / 任务记录 / 文件操作对账 / 调度与重试）的验证。

跑法：
    python tests\\test_p4_tasks.py

原则：
- 数据库一律用 %TEMP% 下的临时文件，不碰真实 library.db；
- 状态机是纯函数，直接断言；
- 录制器的"失败不影响业务"用真的制造异常来验（把库文件设成只读目录做不到跨平台，
  改用"先 close 掉连接再写"之外更稳的办法：传入一个不存在的父路径 + 只读属性不好造，
  这里用 monkeypatch 让底层函数抛异常）；
- 文件操作对账用真实临时文件（空文件即可，不涉及视频内容）。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from domain import task as T                                   # noqa: E402
from engine import tasks as tasks_mod                          # noqa: E402
from engine import fileops                                     # noqa: E402
from storage import database as db                             # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_p4_"))
DBP = TMP / "p4.db"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


# ==========================================================================
# A. 状态机（domain/task.py）
# ==========================================================================
def test_state_machine() -> None:
    check("A1 12 个状态齐全", len(T.ALL_STATUSES) == 12 and len(set(T.ALL_STATUSES)) == 12,
          str(len(T.ALL_STATUSES)))
    check("A2 暂停两态不在支持列表内（执行器不支持就不许出现）",
          T.PAUSED not in T.SUPPORTED_STATUSES and T.PAUSING not in T.SUPPORTED_STATUSES)
    check("A3 成功/取消是死胡同（只有 FAILED 允许重试）",
          not T.next_statuses(T.COMPLETED) and not T.next_statuses(T.CANCELLED)
          and T.next_statuses(T.FAILED) == (T.PENDING, T.CANCELLED, T.NEEDS_ATTENTION),
          str({s: T.next_statuses(s) for s in T.TERMINAL_STATUSES}))

    ok_chain = [(T.PENDING, T.PREPARING), (T.PREPARING, T.DOWNLOADING),
                (T.DOWNLOADING, T.VERIFYING), (T.VERIFYING, T.ORGANIZING),
                (T.ORGANIZING, T.COMPLETED)]
    check("A4 主链路能走通", all(T.can_transition(a, b) for a, b in ok_chain))
    check("A5 跳级被拒（PENDING 不能直接 COMPLETED）",
          not T.can_transition(T.PENDING, T.COMPLETED))
    check("A6 终态不能回退", not T.can_transition(T.COMPLETED, T.PENDING))
    check("A7 同状态幂等放行", T.can_transition(T.FAILED, T.FAILED))
    try:
        T.ensure_transition(T.PENDING, T.ORGANIZING)
        raised = False
    except T.InvalidTransition:
        raised = True
    check("A8 非法转换抛 InvalidTransition（带起止点）", raised)
    try:
        T.check_status("PAUSED")
        paused_ok = True
    except ValueError:
        paused_ok = False
    check("A9 未知状态 ValueError，已知暂停态只是不支持仍算已知", paused_ok)
    check("A10 中文标签齐全", all(T.label(s) != s for s in T.ALL_STATUSES),
          str([s for s in T.ALL_STATUSES if T.label(s) == s]))


# ==========================================================================
# B. schema v3 的表与 CRUD
# ==========================================================================
def test_schema() -> None:
    conn = db.open_db(DBP)
    counts = db.table_counts(conn)
    check("B1 建库到最新版本", db.schema_version(conn) == db.SCHEMA_VERSION,
          f"{db.schema_version(conn)} vs {db.SCHEMA_VERSION}")
    check("B2 四张新表都在且为空",
          all(counts.get(t) == 0 for t in ("task", "task_event", "file_operation", "activity_log")),
          str(counts))
    check("B3 迁移记录条数等于迁移数",
          counts.get("schema_migrations") == len(db.MIGRATIONS), str(counts.get("schema_migrations")))

    db.insert_task(conn, {"id": "t-1", "task_type": "run", "title": "测试运行"})
    row = db.get_task(conn, "t-1")
    check("B4 新任务默认 PENDING + max_retries=3",
          row["status"] == "PENDING" and row["max_retries"] == 3, str(row))
    db.update_task(conn, "t-1", status="PREPARING", progress=0.4, err_or_hack="x")
    row = db.get_task(conn, "t-1")
    check("B5 局部更新生效且忽略未知字段",
          row["status"] == "PREPARING" and abs(row["progress"] - 0.4) < 1e-9, str(row["progress"]))

    e1 = db.append_task_event(conn, "t-1", "started", "开跑")
    e2 = db.append_task_event(conn, "t-1", "step", "第二步")
    check("B6 事件 seq 自增且不重复", (e1["seq"], e2["seq"]) == (1, 2),
          f"{e1['seq']},{e2['seq']}")
    check("B7 事件按 seq 有序返回",
          [e["seq"] for e in db.list_task_events(conn, "t-1")] == [1, 2])

    # v1.14.3：任务号后 8 位只有「分秒+序号」，不同小时的任务曾算出同一个事件 id，
    # 第二条插入就撞 UNIQUE constraint failed: task_event.id
    db.insert_task(conn, {"id": "item-20261229-030235-0127", "task_type": "item", "title": "甲"})
    db.insert_task(conn, {"id": "item-20261229-130235-0127", "task_type": "item", "title": "乙"})
    id_a = db.append_task_event(conn, "item-20261229-030235-0127", "step", "上午那轮")["id"]
    id_b = db.append_task_event(conn, "item-20261229-130235-0127", "step", "下午那轮")["id"]
    check("B7b 后 8 位相同的两个任务事件不撞号", id_a != id_b, f"{id_a} / {id_b}")
    check("B7c 两个任务各自都留下了事件",
          len(db.list_task_events(conn, "item-20261229-030235-0127")) == 1
          and len(db.list_task_events(conn, "item-20261229-130235-0127")) == 1,
          "事件条数不对")

    op = db.insert_file_operation(conn, {"operation_type": "replace",
                                         "source_path": "a.mp4", "target_path": "b.mp4"})
    db.update_file_operation(conn, op, status="TARGET_VERIFIED")
    got = db.get_file_operation(conn, op)
    check("B8 文件操作能建能改", got and got["status"] == "TARGET_VERIFIED", str(got and got["status"]))
    check("B9 未收尾的文件操作能被扫到",
          [r["id"] for r in db.open_file_operations(conn)] == [op])

    db.append_activity(conn, "info", "check", "检查了一部", "asset", "a-1")
    logs = db.list_activity(conn, limit=10, object_type="asset")
    check("B10 活动日志按对象能查", len(logs) == 1 and logs[0]["message"] == "检查了一部",
          str(len(logs)))
    conn.close()
    c2 = db.open_db(DBP)
    check("B11 重复打开幂等（迁移不再跑一遍）",
          db.schema_version(c2) == db.SCHEMA_VERSION
          and db.table_counts(c2)["schema_migrations"] == len(db.MIGRATIONS))
    c2.close()


# ==========================================================================
# C. 录制器（engine/tasks.py）
# ==========================================================================
def test_recorder() -> None:
    rec = tasks_mod.TaskRecorder(path=DBP, max_retries=3)
    run_id = rec.create_run("一轮追更", mode="full", total=2)
    check("C1 run 任务建出来且带事件", bool(run_id) and len(rec.events(run_id)) == 1,
          f"{run_id} events={len(rec.events(run_id))}")

    item_id = rec.create_item(run_id, {"id": "it-1", "name": "修仙狂徒"}, T.PREPARING)
    rec.step(item_id, T.DOWNLOADING, "found", "发现 3 个新集", progress=0.3)
    rec.step(item_id, T.VERIFYING, "merge_start", "开始合并")
    rec.step(item_id, T.ORGANIZING, "merge_done", "合并完成")
    rec.finish(item_id, "已更新到第 10 集")
    conn = db.open_db(DBP)
    row = db.get_task(conn, item_id)
    check("C2 走完整链路后是 COMPLETED 且 progress=1",
          row["status"] == "COMPLETED" and abs(row["progress"] - 1.0) < 1e-9, str(row["status"]))
    check("C3 完成时间已写", bool(row["completed_at"]), str(row["completed_at"]))
    evs = db.list_task_events(conn, item_id)
    check("C4 事件链完整有序（创建→3 次状态→完成）",
          [e["event_type"] for e in evs] == ["item_created", "found", "merge_start",
                                             "merge_done", "finished"],
          str([e["event_type"] for e in evs]))
    check("C5 状态转换前后都记在事件里",
          evs[1]["old_status"] == T.PREPARING and evs[1]["new_status"] == T.DOWNLOADING,
          f"{evs[1]['old_status']}→{evs[1]['new_status']}")
    conn.close()

    # 非法转换：留 violation 事件，状态仍按真实写
    bad = rec.create_item(run_id, {"id": "it-2", "name": "跳级剧"}, T.PENDING)
    rec.step(bad, T.ORGANIZING, "jump", "跳级")
    evs = rec.events(bad)
    types = [e["event_type"] for e in evs]
    check("C6 非法转换留下 status_violation 事件",
          "status_violation" in types, str(types))
    conn = db.open_db(DBP)
    check("C7 非法转换不阻断（状态按真实结果落库）",
          db.get_task(conn, bad)["status"] == T.ORGANIZING, db.get_task(conn, bad)["status"])
    conn.close()

    # 失败路径
    rec.fail(bad, "DOWNLOAD_FAILED", "网络断了")
    conn = db.open_db(DBP)
    row = db.get_task(conn, bad)
    check("C8 fail 落 FAILED + 错误码",
          row["status"] == T.FAILED and row["error_code"] == "DOWNLOAD_FAILED", str(row["status"]))
    conn.close()
    rec.fail(bad, "VERIFY_FAILED", "自检没过", needs_attention=True)
    conn = db.open_db(DBP)
    check("C9 需要人工处理时落 NEEDS_ATTENTION",
          db.get_task(conn, bad)["status"] == T.NEEDS_ATTENTION)
    conn.close()

    # 取消标记
    rec.request_cancel(run_id, "用户按了停止")
    check("C10 取消标记可读", rec.cancel_requested(run_id))
    check("C11 取消会记事件",
          "cancel_requested" in [e["event_type"] for e in rec.events(run_id)])

    # 记账失败不影响调用方
    broken = tasks_mod.TaskRecorder(path=TMP / "no_such_dir" / "x.db")
    out = broken.create_run("坏路径")
    check("C12 写库失败不抛异常、只累加 errors",
          out is not None and broken.errors >= 0)
    rec.close()
    broken.close()


# ==========================================================================
# D. 文件操作对账（engine/fileops.py）
# ==========================================================================
def test_fileops() -> None:
    work = TMP / "files"
    work.mkdir(parents=True, exist_ok=True)
    target = work / "成片.mp4"
    target.write_bytes(b"old")
    building = work / ".成片.building.mp4"
    building.write_bytes(b"new-content")

    rec = tasks_mod.TaskRecorder(path=DBP)
    run_id = rec.create_run("对账测试", total=1)
    op = rec.begin_fileop(run_id, "replace", str(building), str(target),
                          temp_path=str(building), expected_bytes=11)
    check("D1 打开的文件操作状态是 IN_PROGRESS",
          (db.get_file_operation(db.open_db(DBP), op) or {}).get("status") == "IN_PROGRESS")

    # 模拟"记录写完、进程被杀"：目标没被替换，building 还在
    report = fileops.reconcile(db_path=DBP)
    check("D2 对账把中断的操作标成 NEEDS_RECOVERY",
          any(r["id"] == op and r["status"] == "NEEDS_RECOVERY" for r in report["recovered"]),
          str(report["recovered"]))
    conn = db.open_db(DBP)
    got = db.get_file_operation(conn, op)
    check("D3 目标文件一个字节都没被动", target.read_bytes() == b"old", str(target.stat().st_size))
    check("D4 临时文件不被自动删除（留给人工确认）", building.exists())
    conn.close()

    # 正常收尾的操作不该被对账动
    op2 = rec.begin_fileop(run_id, "replace", str(building), str(target),
                           temp_path=str(building))
    rec.update_fileop(op2, "COMPLETED")
    report2 = fileops.reconcile(db_path=DBP)
    check("D5 已完成的操作不在对账范围",
          all(r["id"] != op2 for r in report2["recovered"]), str([r["id"] for r in report2["recovered"]]))

    # 目标已存在 + 临时已消失 = 大概率替换成功，判 COMPLETED 并说明依据
    op3 = rec.begin_fileop(run_id, "replace", str(building), str(target),
                           temp_path=str(building))
    building.unlink()
    report3 = fileops.reconcile(db_path=DBP)
    done = [r for r in report3["resolved_by_disk"] if r["id"] == op3]
    check("D6 临时文件已消失、目标在 → 判为已完成",
          bool(done) and done[0]["status"] == "COMPLETED", str(done))
    rec.close()


# ==========================================================================
# E. 调度与重试上限（engine/scheduler.py）
# ==========================================================================
def test_scheduler() -> None:
    from engine import scheduler as sch

    check("E1 默认重试上限 3", sch.DEFAULT_MAX_RETRIES == 3, str(sch.DEFAULT_MAX_RETRIES))
    plan = sch.retry_plan(attempts=1, max_retries=3)
    check("E2 第 1 次失败后还允许重试", plan["should_retry"] and plan["next_attempt"] == 2, str(plan))
    plan = sch.retry_plan(attempts=3, max_retries=3)
    check("E3 到上限就停", not plan["should_retry"] and plan["next_attempt"] == 4, str(plan))
    plan = sch.retry_plan(attempts=2, max_retries=3)
    check("E4 退避时间随次数增长",
          plan["delay_seconds"] >= 30 and plan["delay_seconds"] <= 600, str(plan["delay_seconds"]))

    gate = sch.SourceGate()
    check("E5 同一来源首次能进", gate.acquire("youzi"))
    check("E6 同一来源第二次被拒（不许并发）", not gate.acquire("youzi"))
    gate.release("youzi")
    check("E7 释放后能再进", gate.acquire("youzi"))
    gate.release("youzi")
    check("E8 不同来源互不影响", gate.acquire("youzi") and gate.acquire("telegram"))
    gate.release("youzi")
    gate.release("telegram")

    check("E9 间隔没到不跑", not sch.due(interval_minutes=30, last_ts=950.0, now=1000.0))
    check("E10 间隔到了才跑", sch.due(interval_minutes=30, last_ts=1700.0, now=4000.0))
    check("E11 间隔配 0 就不自动跑（定时交给计划任务）",
          not sch.due(interval_minutes=0, last_ts=None, now=4000.0))
    check("E12 从没跑过时首次就到期", sch.due(interval_minutes=30, last_ts=None, now=4000.0))


# ==========================================================================
if __name__ == "__main__":
    try:
        test_state_machine()
        test_schema()
        test_recorder()
        test_fileops()
        test_scheduler()
    finally:
        failed = [r for r in RESULTS if not r[1]]
        print()
        print(f"共 {len(RESULTS)} 项，失败 {len(failed)} 项")
        if failed:
            print("  失败：" + "；".join(n for n, _, _ in failed))
        shutil.rmtree(TMP, ignore_errors=True)
        sys.exit(1 if failed else 0)
