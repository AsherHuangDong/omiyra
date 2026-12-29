# -*- coding: utf-8 -*-
"""v1.14.5：`OMIYRA.exe --check/--status/...` 必须真的跑命令，不能悄悄开界面。

背景（2026-12-29 真机取证撞上的）：app.py 原来只认第一个参数是 `--engine`，
其余参数一律落到 `gui.main()`。于是 `OMIYRA.exe --check --item <id>` 会静悄悄
弹出一个界面窗口——进程不退、日志一个字不写，看起来像"卡住了"。
这组断言盯住参数分派这一层（不启动真实进程，只测 `app._cli_args`）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def main() -> int:
    # 1. 引擎参数要原样转发（带 --engine 前缀的老写法仍要支持）
    check(app._cli_args(["--engine", "--quiet"]) == ["--quiet"], "--engine 前缀没剥掉")
    check(app._cli_args(["--engine"]) == [], "--engine 单独一个参数应转发空列表")
    # 2. 不带 --engine 的维护参数也要转发（这就是这次的 bug）
    check(app._cli_args(["--check", "--item", "x1"]) == ["--check", "--item", "x1"],
          "裸 --check 没被当成命令")
    check(app._cli_args(["--status"]) == ["--status"], "--status 没被当成命令")
    check(app._cli_args(["--backup", "--quiet"]) == ["--backup", "--quiet"],
          "--backup 没被当成命令")
    check(app._cli_args(["--purge-bin", "--check"]) == ["--purge-bin", "--check"],
          "--purge-bin 没被当成命令")
    # 3. 界面与专用分支必须先落到各自入口，不能被 CLI 抢走
    check(app._cli_args([]) is None, "无参数应开界面")
    check(app._cli_args(["--preflight"]) is None, "--preflight 不该走引擎")
    check(app._cli_args(["--diag"]) is None, "--diag 不该走引擎")
    check(app._cli_args(["--inspect", r"C:\x"]) is None, "--inspect 不该走引擎")
    check(app._cli_args(["--set-aumid", "x.lnk"]) is None, "--set-aumid 不该走引擎")
    check(app._cli_args(["随便一条不是参数的"]) is None, "未知参数应开界面")
    # 4. 参数集合必须覆盖 video_updater 的全部子命令（少一个就是下一个"静默开界面"）
    import video_updater  # noqa: F401  —— 只为确认模块可导入，参数表本身在 app 里
    for flag in ("--check", "--status", "--init", "--match", "--backup", "--restore",
                 "--list-backups", "--managed", "--forget-missing", "--purge-bin",
                 "--install-purge-task"):
        check(flag in app.CLI_FLAGS, f"{flag} 不在 CLI_FLAGS 里")

    print(f"通过 {ok} 项，失败 {len(bad)} 项")
    for b in bad:
        print("  ✗", b)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
