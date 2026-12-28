# -*- coding: utf-8 -*-
"""清单安全（v1.13.0）：坏文件不被空清单覆盖、.bak 兜底、耐久写入、自动备份。

全部在临时目录里跑，不碰真实清单。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core  # noqa: E402
from engine import backup as bk  # noqa: E402
import video_updater as vup  # noqa: E402

fails = []


def check(name, ok, extra=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {extra}" if extra else ""))
    if not ok:
        fails.append(name)


def use_tmp(tmp: Path) -> Path:
    """把 config 相关路径挪到临时目录（锁文件必须跟着走，不能锁到真清单）。"""
    cfg_file = tmp / "watchlist.json"
    core.CONFIG_FILE = cfg_file
    core.CONFIG_LOCK = cfg_file.with_name(cfg_file.name + ".lock")
    core.CONFIG_STATUS = {"status": "ok", "detail": "", "broken": "", "used_bak": False}
    return cfg_file


def cfg_with(n=2):
    cfg = core.default_config()
    cfg["items"] = [{"id": f"i{k}", "name": f"测试剧{k}", "enabled": True,
                     "have_upto": k + 1} for k in range(n)]
    return cfg


print("[1] 首次运行：没有文件 → 写默认配置")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    cfg = core.load_config()
    check("返回默认配置", cfg["items"] == [])
    check("磁盘上生成了清单", cfg_file.exists())
    check("状态是 ok", core.config_status()["status"] == "ok")

print("[2] 正常读：带 2 条")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    cfg_file.write_text(json.dumps(cfg_with(2), ensure_ascii=False), encoding="utf-8")
    cfg = core.load_config()
    check("读出 2 条", len(cfg["items"]) == 2)

print("[3] 坏文件 + 有 .bak → 自动用上一版恢复，坏文件留证")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    good = cfg_with(3)
    core.save_config(good)                      # 第一版
    again = core.load_config()
    core.save_config(again)                     # 第二版：这一版才把上一版留成 .bak
    cfg_file.write_text('{"items": [{"id": "x"', encoding="utf-8")   # 半截 JSON
    cfg = core.load_config()
    status = core.config_status()
    broken = list(Path(td).glob("watchlist.broken-*.json"))
    check("恢复成 3 条", len(cfg["items"]) == 3, f"实际 {len(cfg['items'])}")
    check("状态是 recovered", status["status"] == "recovered", status["status"])
    check("坏文件留了副本", len(broken) == 1, f"{len(broken)} 份")
    check("磁盘清单已恢复成合法 JSON",
          isinstance(json.loads(cfg_file.read_text(encoding="utf-8")), dict))

print("[4] 坏文件 + 没有 .bak → 只读运行，磁盘一个字节都不改")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    bad_text = '{"items": [{"id": "x"'
    cfg_file.write_text(bad_text, encoding="utf-8")
    before = cfg_file.read_bytes()
    cfg = core.load_config()
    after = cfg_file.read_bytes()
    status = core.config_status()
    broken = list(Path(td).glob("watchlist.broken-*.json"))
    check("内存里给的是空清单", cfg["items"] == [])
    check("状态是 broken", status["status"] == "broken", status["status"])
    check("磁盘坏文件原样保留（没被覆盖）", before == after)
    check("坏文件另存了一份副本", len(broken) == 1, f"{len(broken)} 份")
    check("副本内容就是坏内容", broken and broken[0].read_text(encoding="utf-8") == bad_text)

print("[5] 写清单后 .bak 是上一版")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    first = cfg_with(1)
    core.save_config(first)
    one = json.loads(cfg_file.read_text(encoding="utf-8"))
    second = cfg_with(5)
    second["_rev"] = one.get("rev")
    core.save_config(second)
    bak = cfg_file.with_suffix(cfg_file.suffix + ".bak")
    check("生成了 .bak", bak.exists())
    check(".bak 里是上一版（1 条）", len(json.loads(bak.read_text(encoding="utf-8"))["items"]) == 1)
    check("最新文件是 5 条", len(json.loads(cfg_file.read_text(encoding="utf-8"))["items"]) == 5)

print("[6] 写之前发现磁盘已坏：先留证再按内存写")
with tempfile.TemporaryDirectory() as td:
    cfg_file = use_tmp(Path(td))
    cfg_file.write_text('{"items": broken', encoding="utf-8")
    core.save_config(cfg_with(2))
    stash = list(Path(td).glob("watchlist.broken-*before-save*.json"))
    check("留了 before-save 副本", len(stash) == 1, f"{len(stash)} 份")
    check("写入成功（2 条）", len(json.loads(cfg_file.read_text(encoding="utf-8"))["items"]) == 2)

print("[7] 耐久写入：durable 写出来的文件一定可解析、且没留 .tmp")
with tempfile.TemporaryDirectory() as td:
    target = Path(td) / "a.json"
    core.write_json(target, {"k": "值"}, durable=True, keep_bak=True)
    check("可解析", json.loads(target.read_text(encoding="utf-8"))["k"] == "值")
    check("没有残留 .tmp", not target.with_suffix(".json.tmp").exists())

print("[8] 自动备份：第一次真备，十分钟内再跑跳过")
with tempfile.TemporaryDirectory() as td:
    tool = Path(td)
    (tool / "watchlist.json").write_text(json.dumps(cfg_with(1), ensure_ascii=False), encoding="utf-8")
    (tool / "state.json").write_text("{}", encoding="utf-8")
    core.TOOL_DIR = tool
    logs = []
    vup.auto_backup(lambda m: logs.append(m))
    folders = list(bk.backup_dir(tool).glob("*"))
    dbs = list(bk.backup_dir(tool).glob("library-*.db"))
    jsons = list(bk.backup_dir(tool).glob("watchlist-*.json"))
    check("没有库时只备清单、并说明", jsons and not dbs, f"json={len(jsons)} db={len(dbs)}")
    check("第一次的日志有内容", bool(logs), logs[0] if logs else "")
    # 造一个库文件，测节流
    import sqlite3
    conn = sqlite3.connect(str(tool / "library.db"))
    conn.execute("create table t(x)")
    conn.commit()
    conn.close()
    logs2 = []
    vup.auto_backup(lambda m: logs2.append(m))
    check("十分钟内跳过（没有再写库备份）",
          len(list(bk.backup_dir(tool).glob("library-*.db"))) == 0, f"logs={logs2}")

print("[9] 自动备份失败不阻断任务")
with tempfile.TemporaryDirectory() as td:
    tool = Path(td)
    core.TOOL_DIR = tool
    msgs = []
    orig = bk.backup_database

    def boom(*a, **kw):
        raise RuntimeError("模拟磁盘满")

    bk.backup_database = boom
    try:
        vup.auto_backup(lambda m: msgs.append(m))
    finally:
        bk.backup_database = orig
    check("记了一句但不抛异常", msgs and "不影响" in msgs[0], msgs[0] if msgs else "")

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
