# -*- coding: utf-8 -*-
"""视频追更管家 · 统一入口（也是打包成 exe 的入口）。

用法：
    视频追更管家.exe                 # 打开界面
    视频追更管家.exe --engine --check  # 跑一次引擎（计划任务/子进程用的就是这条）

源码运行时仍然可以直接 `python gui.py` 或 `python video_updater.py`，行为不变。
"""
from __future__ import annotations

import os
import sys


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
    if argv and argv[0] == "--engine":
        sys.argv = [sys.argv[0]] + argv[1:]
        import video_updater
        return int(video_updater.main(argv[1:]) or 0)
    import gui
    gui.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
