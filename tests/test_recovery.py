# -*- coding: utf-8 -*-
"""engine/recovery.py（v1.6 · NEEDS_RECOVERY 一键处理）测试。

全部在临时目录 + 临时索引库里做，不碰真实数据。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import storage.database as db  # noqa: E402
from engine import fileops, recovery  # noqa: E402

fails = []
total = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global total
    total += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def make(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


work = Path(tempfile.mkdtemp(prefix="omiyra-recovery-"))
dbp = work / "library.db"
conn = db.open_db(dbp)

# --- 造 6 条待处理记录 ---
old = make(work / "a_目标_旧.mp4", 100)              # 目标在、大小≠expected
same = make(work / "b_目标_新.mp4", 200)             # 目标在、大小==expected
gone_target = work / "c_目标_不在.mp4"                # 目标不在
temp_ok = make(work / "c_临时.mp4", 300)              # 临时在且大小对
lost_t = work / "d_目标_不在.mp4"                     # 目标不在
lost_p = work / "d_临时_不在.mp4"                     # 临时也不在

ids = {
    "stale": db.insert_file_operation(conn, {
        "id": "op-stale", "operation_type": "replace", "target_path": str(old),
        "temp_path": str(work / "a_临时_不在.mp4"), "status": fileops.NEEDS_RECOVERY,
        "expected_bytes": 250, "error_message": "旧"}),
    "fresh": db.insert_file_operation(conn, {
        "id": "op-fresh", "operation_type": "replace", "target_path": str(same),
        "temp_path": str(work / "b_临时_不在.mp4"), "status": fileops.NEEDS_RECOVERY,
        "expected_bytes": 200}),
    "restorable": db.insert_file_operation(conn, {
        "id": "op-restore", "operation_type": "replace", "target_path": str(gone_target),
        "temp_path": str(temp_ok), "status": fileops.NEEDS_RECOVERY,
        "expected_bytes": 300}),
    "lost": db.insert_file_operation(conn, {
        "id": "op-lost", "operation_type": "replace", "target_path": str(lost_t),
        "temp_path": str(lost_p), "status": fileops.NEEDS_RECOVERY}),
    "no_size": db.insert_file_operation(conn, {
        "id": "op-nosize", "operation_type": "replace", "target_path": str(old),
        "temp_path": str(work / "e_临时_不在.mp4"), "status": fileops.NEEDS_RECOVERY}),
    "wrong_temp": db.insert_file_operation(conn, {
        "id": "op-wrongtemp", "operation_type": "replace",
        "target_path": str(work / "f_目标_不在.mp4"),
        "temp_path": str(make(work / "f_临时.mp4", 10)), "status": fileops.NEEDS_RECOVERY,
        "expected_bytes": 999}),
}
check("六条记录都入库", len(ids) == 6)
conn.close()

# --- inspect 的建议要对 ---
rows = {r["id"]: r for r in recovery.listing(dbp)}
check("listing 覆盖 6 条", len(rows) == 6, str(len(rows)))
check("目标大小≠预期 → 建议下轮重做", rows["op-stale"]["suggest"] == "retry",
      rows["op-stale"]["suggest"])
check("目标大小==预期 → 建议确认完成", rows["op-fresh"]["suggest"] == "done",
      rows["op-fresh"]["suggest"])
check("目标不在、临时完整 → 建议放回", rows["op-restore"]["suggest"] == "restore",
      rows["op-restore"]["suggest"])
check("目标与临时都不在 → 建议标为丢失", rows["op-lost"]["suggest"] == "lost",
      rows["op-lost"]["suggest"])
check("没有预期大小 → 交给人", rows["op-nosize"]["suggest"] == "manual",
      rows["op-nosize"]["suggest"])
check("临时大小≠预期 → 不放回", rows["op-wrongtemp"]["suggest"] == "manual"
      and not rows["op-wrongtemp"]["can_restore"])

# --- 一键落定：只收 done 那一批 ---
old_bytes_before = old.read_bytes()
res = recovery.auto_resolve(dbp)
check("一键只落定 1 条", res["done"] == 1, str(res["done"]))
check("剩下 5 条仍在清单里", len(res["left"]) == 5, str(len(res["left"])))
check("一键不动任何文件", old.read_bytes() == old_bytes_before and same.exists())

conn = db.open_db(dbp)
status = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM file_operation")}
conn.close()
check("op-fresh → COMPLETED", status["op-fresh"] == fileops.COMPLETED, status["op-fresh"])
check("其余仍是 NEEDS_RECOVERY",
      all(status[k] == fileops.NEEDS_RECOVERY
          for k in ("op-stale", "op-restore", "op-lost", "op-nosize", "op-wrongtemp")))

# --- 单条动作 ---
r = recovery.apply(dbp, rows["op-stale"], "retry")
check("重做 → FAILED", r["ok"] and r["status"] == fileops.FAILED, r["message"])
check("重做不改文件", old.read_bytes() == old_bytes_before)

r = recovery.apply(dbp, rows["op-lost"], "lost")
check("标为丢失 → FAILED", r["ok"] and r["status"] == fileops.FAILED, r["message"])

r = recovery.apply(dbp, rows["op-nosize"], "confirm_done")
check("目标在时能人工确认完成", r["ok"] and r["status"] == fileops.COMPLETED, r["message"])
check("确认完成不改文件", old.read_bytes() == old_bytes_before)

r = recovery.apply(dbp, rows["op-wrongtemp"], "restore_temp")
check("目标不在但临时不完整 → 拒绝放回", not r["ok"] and not (work / "f_目标_不在.mp4").exists(),
      r["message"])
conn = db.open_db(dbp)
check("拒绝时状态不变",
      conn.execute("SELECT status FROM file_operation WHERE id='op-wrongtemp'").fetchone()[0]
      == fileops.NEEDS_RECOVERY)
conn.close()

before = temp_ok.read_bytes()
r = recovery.apply(dbp, rows["op-restore"], "restore_temp")
check("放回成功", r["ok"] and r["status"] == fileops.COMPLETED, r["message"])
check("目标文件出现且内容一致",
      gone_target.exists() and gone_target.read_bytes() == before)
check("临时文件已消失", not temp_ok.exists())
check("放回不覆盖已有文件（另一条目标仍在）", old.exists() and same.exists())

r = recovery.apply(dbp, rows["op-restore"], "restore_temp")
check("同一条再放回一次 → 拒绝（目标已存在）", not r["ok"], r["message"])

r = recovery.apply(dbp, rows["op-lost"], "delete_everything")
check("未知动作被拒", not r["ok"] and "不认识" in r["message"], r["message"])
r = recovery.apply(dbp, {}, "retry")
check("空记录被拒", not r["ok"], r["message"])

conn = db.open_db(dbp)
acts = [dict(x) for x in conn.execute(
    "SELECT event_type, message FROM activity_log ORDER BY id")]
conn.close()
check("每个成功动作都进了活动流", len([a for a in acts if a["event_type"].startswith("fileop")]) >= 5,
      str(len(acts)))
check("活动流里有『一键落定』记录",
      any("一键落定" in (a["message"] or "") for a in acts))

# --- 真实库不受影响：本测试只碰临时库 ---
check("测试库在临时目录", str(dbp).startswith(str(work)))

print()
print(f"共 {total} 项，失败 {len(fails)} 项")
if fails:
    print("失败项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
