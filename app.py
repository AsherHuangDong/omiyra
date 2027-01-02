# -*- coding: utf-8 -*-
"""己间 OMIYRA · 统一入口（也是打包成 exe 的入口）。

用法：
    OMIYRA.exe                        # 打开界面
    OMIYRA.exe --engine --check       # 跑一次引擎（计划任务/子进程用的就是这条）

源码运行时仍然可以直接 `python gui.py` 或 `python video_updater.py`，行为不变。
"""
from __future__ import annotations

import os
import sys

# 引擎/维护类参数：带上这些参数说明用户想要"跑一次命令"，不是"开界面"。
# v1.14.5 前只在第一个参数是 `--engine` 时才转发，所以 `OMIYRA.exe --check --item X`
# 会静悄悄开出一个界面窗口（进程不退、日志一个字不写），上一次排查「闪一下就多一个窗口」
# 有一半是这条造成的。`--diag/--preflight/--set-aumid/--inspect` 由各自分支先处理。
CLI_FLAGS = {
    "--check", "--status", "--init", "--match", "--item", "--backup", "--restore",
    "--list-backups", "--managed", "--forget-missing", "--purge-bin",
    "--install-purge-task", "--quiet",
    # v1.15.16：补绑对面。漏进这张表的后果不是「参数不认识」而是**直接开界面**，
    # 命令行跑的人会以为卡住了（1.15.16 的单文件版就是这么翻车的，脚本里跑不动）。
    "--bind-alt",
}


def _cli_args(argv: list[str]) -> list[str] | None:
    """要跑引擎就返回引擎参数，要开界面就返回 None。"""
    if not argv:
        return None
    if argv[0] == "--engine":
        return argv[1:]
    if argv[0] in CLI_FLAGS:
        return argv
    return None


def _fix_std_streams() -> None:
    """打包成无控制台 exe 后 stdout/stderr 是 None，print 会抛异常。

    引擎是靠 print + 写日志双通道输出的，这里把空的流接到 devnull，
    保证无人值守跑（计划任务）时不会因为「没有控制台」而崩。
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main() -> int:
    _fix_std_streams()
    argv = sys.argv[1:]
    cli = _cli_args(argv)
    if cli is not None:
        sys.argv = [sys.argv[0]] + cli
        import video_updater
        return int(video_updater.main(cli) or 0)
    if argv and argv[0] == "--diag":
        # 打包成无控制台 exe 后 print 无处可去，所以诊断结果写进 diag.txt：
        #   OMIYRA.exe --diag   →  TOOL_DIR\diag.txt
        # 排查"图标/任务栏分组/数据写到哪了"时先跑这一条。
        import updater_core as core
        path = core.TOOL_DIR / "diag.txt"
        sys.argv = [sys.argv[0], "--diag"]
        with open(path, "w", encoding="utf-8") as fh:
            old = sys.stdout
            sys.stdout = fh
            try:
                import gui
                gui.main()
            finally:
                sys.stdout = old
        return 0
    if argv and argv[0] == "--preflight":
        # 环境体检（安装排查/首启向导同源）：结果写 TOOL_DIR\preflight.txt
        # 退出码：0 全部就绪 / 3 有必需项缺失（缺必需项就别指望追更能跑）
        return _preflight()
    if argv and argv[0] == "--set-aumid":
        # 安装器用：给 .lnk 写入任务栏身份（安装机没有 Python 时只能靠 exe 自己）
        #   OMIYRA.exe --set-aumid "C:\...\OMIYRA.lnk"
        # 失败也写一行 aumid.log 再退出，不弹未捕获异常窗口（会把安装器卡死）。
        if len(argv) < 2:
            return 2
        try:
            import brand
            import set_shortcut_aumid as aumid
            ok = aumid.write_aumid(argv[1], brand.TASKBAR_ID)
            if not ok:
                _log_aumid(argv[1], "write_aumid 返回失败")
                return 1
            return 0
        except Exception as exc:  # noqa: BLE001
            _log_aumid(argv[1], f"{type(exc).__name__}: {exc}")
            return 1
    if argv and argv[0] == "--inspect":
        # 安装器/排查用：把某个数据目录的摘要写成 inspect.json（条目数、rev、库版本）
        return _inspect(argv[1] if len(argv) > 1 else "")
    import gui
    gui.main()
    return 0


def _preflight() -> int:
    """环境体检：把"需要的程序在不在"写成 preflight.txt，并回一个退出码。"""
    import updater_core as core
    from engine import preflight

    try:
        cfg = core.load_config()
    except Exception:  # noqa: BLE001
        cfg = {}
    rows = preflight.probe(cfg, core=core)
    text = preflight.summary(cfg, core=core) + "\n\n" + preflight.render_text(rows)
    try:
        (core.TOOL_DIR / "preflight.txt").write_text(text, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return 3 if preflight.missing(cfg, core=core) else 0


def _log_aumid(lnk: str, msg: str) -> None:
    """任务栏身份写入失败时留痕：exe 是 windowed 的，没地方能看 traceback。"""
    import time
    from pathlib import Path
    try:
        base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        with open(base / "aumid.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {lnk} -> {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def _inspect(target: str) -> int:
    """数据目录体检：摘要写到 `<目标目录>\\inspect.json`。

    安装器拿它做"导入前后三值比对"：条目数、清单 rev、索引库 schema 版本
    三者都对上才算导入成功。没有 Python 的机器上也能跑，因为这就是 exe 自己。

    这个函数绝不能"静默失败"：打包成 windowed exe 后没有控制台可以看 traceback，
    所以任何异常都写进 inspect.json 的 error 字段。
    """
    import json
    import sqlite3
    from pathlib import Path

    root = Path(target) if target else Path(".")
    info: dict = {"dir": str(root.resolve()), "exists": root.exists()}
    try:
        cfg = root / "watchlist.json"
        info["config_exists"] = cfg.exists()
        if cfg.exists():
            data = json.loads(cfg.read_text(encoding="utf-8"))
            info["items"] = len(data.get("items") or [])
            info["rev"] = str(data.get("rev") or "")
            info["enabled"] = sum(1 for i in (data.get("items") or []) if i.get("enabled"))

        dbp = root / "library.db"
        info["db_exists"] = dbp.exists()
        if dbp.exists():
            # 只读打开，绝不迁移：体检不能改数据
            conn = sqlite3.connect(f"file:{dbp.as_posix()}?mode=ro", uri=True)
            try:
                row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
                info["schema"] = int(row[0]) if row and row[0] is not None else 0
                for table in ("asset", "file_record", "task", "managed_file"):
                    try:
                        info[f"rows_{table}"] = conn.execute(
                            f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    except sqlite3.Error:
                        info[f"rows_{table}"] = None
            finally:
                conn.close()
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        (root / "inspect.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
