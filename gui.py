# -*- coding: utf-8 -*-
"""己间 OMIYRA · 客户端

两件事：
1. 维护追更清单（哪些剧、片源在哪、已经追到第几集）；
2. 看运行过程和结果（进度、当前动作、逐部结果、实时日志、历史记录）。

任务本身用独立进程启动（和计划任务同一个入口），所以关闭窗口不会中断运行；
计划任务在后台跑的时候，打开本窗口同样能实时看到它在做什么。
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def _apply_root_sandbox_from_argv() -> str:
    """`--root <目录>`：把整个数据目录搬进沙箱（取证/回归专用）。

    必须在 `import updater_core` **之前**执行——`updater_core.TOOL_DIR` 是模块级常量，
    导入之后就改不动了。第 8 轮那次翻车就是因为取证进程和真实进程共用同一个
    `TOOL_DIR`：测试条目、受管清单全写进了真实 library.db。
    """
    argv = list(sys.argv[1:])
    root = ""
    for idx, item in enumerate(argv):
        if item == "--root" and idx + 1 < len(argv):
            root = argv[idx + 1]
        elif item.startswith("--root="):
            root = item.split("=", 1)[1]
    if not root:
        return ""
    root = os.path.abspath(os.path.expanduser(root))
    os.makedirs(root, exist_ok=True)
    os.environ["OMIYRA_ROOT"] = root
    os.environ["OMIYRA_TEST_MODE"] = "1"
    os.environ["OMIYRA_SANDBOX_ROOT"] = root
    return root


_SANDBOX_ROOT = _apply_root_sandbox_from_argv()

import updater_core as core  # noqa: E402  —— 必须在沙箱环境变量之后导入
import brand
import storage.repository as repo
import storage.database as db_lib
import storage.library as lib_media
import storage.migrate_json as mig_json
import shared.schema as schema
import adapters.sources as src_adapters
from adapters.sources import base as src_base
from engine import rule_engine as rules_eng
from engine import recovery as recovery_mod
from engine import sources_due as due_mod
from engine import source_events as src_events
from engine import audit as audit_engine
from engine import episodes as ep_engine
from engine import verify as verify_mod
from engine import family as family_mod
from engine import pending as pending_mod
from engine import status as status_mod
from engine import errinfo as errinfo_mod
from engine import precheck as precheck_mod
# 界面层：颜色/字号/间距令牌与全部 ttk 样式都收在 ui.theme 里（A 方案·渐进换皮）
from ui import theme as ui_theme
from ui import widgets as ui_w
from ui import icons as ui_icons
from ui import tabs as ui_tabs
from ui import selftest as ui_selftest

APP_TITLE = brand.APP_NAME
TASK_NAME = brand.TASK_NAME
# 任务栏按 AUMID 分组：这个值要和桌面快捷方式的 System.AppUserModel.ID 一致，
# 否则窗口会被并到「pythonw」那一组里，和聚合影库、视频无损合并混在一起。
AUMID = brand.TASKBAR_ID

# 片源 id → 界面显示名（聚合影库里启用哪个源就显示哪个）
SRC_NAMES = {"youzi": "柚子短剧", "yeguo": "野果短剧"}

# 媒体库「格式」筛选：下拉第一项表示不筛；其余值来自索引库里真实出现过的扩展名
ALL_EXT_LABEL = "全部格式"
# 媒体库「状态」筛选：全部 / 只看缺失 / 只看同名同大小的疑似重复
LIB_VIEW_ALL = "全部"
# 媒体库刷新时按磁盘对账的最小间隔（秒）：边打字边 stat 没必要，5 秒足够"实时"
LIB_RECONCILE_EVERY = 5.0
# 媒体库排序下拉：「标题 ↑」→ (列 key, 是否降序)。表头点击与下拉共用这一份映射，
# 两边不会出现"表头按季排、下拉写着标题"这种各说各话。
LIB_SORT_ITEMS = (
    ("标题 ↑", ("title", False)), ("标题 ↓", ("title", True)),
    ("季 ↑", ("season", False)), ("文件 ↓", ("files", True)),
    ("时长 ↓", ("duration", True)), ("分辨率 ↓", ("res", True)),
    ("状态 ↑", ("status", False)), ("目录 ↑", ("path", False)),
)
LIB_SORT_OF_LABEL = dict(LIB_SORT_ITEMS)
LIB_COL_NAME = {"title": "标题", "season": "季", "have": "本地", "files": "文件",
                "duration": "时长", "res": "分辨率", "state": "状态",
                "status": "状态", "path": "目录"}


def _duration_text(value) -> str:
    """秒 → 「2:14:08」。表格里的时长按设计稿用冒号分段，比「134.1 分」好扫。"""
    try:
        total = int(float(value or 0))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
# 媒体库列 key → storage.library.list_assets 的排序键（列名和库里的字段名不完全一样）
LIB_SORT_OF_COLUMN = {"have": "have_upto", "state": "status"}
# 活动日志筛选：显示中文、库里存英文
ACT_LEVEL_ALL = "全部级别"
ACT_TYPE_ALL = "全部类型"
ACT_LEVELS = {ACT_LEVEL_ALL: "", "信息": "info", "警告": "warn", "错误": "error"}
ACT_LIMIT = 500

# 任务页筛选：与 engine/overview 的三个任务桶同义，只做显示分类
TASK_FILTER_ALL = "全部"
TASK_FILTERS = (TASK_FILTER_ALL, "失败待处理", "正在执行", "等待处理", "已完成")

# 添加条目时可选的自定义资源库（显示文案 → core.smart_search 的 mode）
RES_JUHE = "聚合影库（默认）"
RES_TG = "Telegram 频道"
RES_AUTO = "自动（影库→已追频道）"
RES_MODES = {RES_JUHE: "juhe", RES_TG: "telegram", RES_AUTO: "auto"}

STATUS_TEXT = {
    "ok": "已最新",
    "updated": "已更新",
    "pending": "有新集",
    "error": "失败",
    "skip": "跳过",
    "skipped": "跳过",     # 引擎写的是 skipped（过去式），界面上不能漏出来当英文
    "done": "完成",
}
STATUS_TAG = {"updated": "ok_row", "pending": "warn_row", "error": "bad_row",
              "skip": "skip_row", "skipped": "skip_row"}


def _mid_ellipsis(text: str, limit: int = 30) -> str:
    """文件名太长时掐中间：保住开头的剧名和结尾的「-15.mp4」这类关键信息。

    对话框底部那行是"成片库里有：<文件名>（到第 N 集）"，
    剧名动辄七八十个字，整行会把右边的「接着往后续集」开关挤出窗口。
    """
    s = str(text or "")
    if len(s) <= limit or limit < 8:
        return s
    head = (limit - 1) // 2 + 1
    tail = limit - head - 1
    return s[:head] + "…" + s[-tail:]

# 来源检查状态 → 界面文案（P3）。前置「●」让状态列和媒体库/清单读起来同一种语言，
# 状态列的整行着色仍由 tag 负责（Treeview 单元格不能单独上底色）
SRC_STATUS_TEXT = {
    "unknown": "● 未检查",
    "ready": "● 可用",
    "empty": "● 没取到内容",
    "invalid": "● 配置不对",
    "error": "● 检查失败",
}


def center_window(win: tk.Misc, width: int, height: int,
                  parent: tk.Misc | None = None) -> None:
    """把窗口摆到父窗口正中间；没有父窗口（或父窗口还没显示）就摆到屏幕正中。

    Tk 新建窗口默认落在左上角（+0+0）：主窗口看起来像贴在屏幕角上，对话框还会
    甩到离父窗口很远的地方。所有窗口统一走这里定位。

    注意 Tk 的 `+x+y` 指的是窗口外框，而人眼看到的是客户区，中间差着标题栏和边框；
    所以先摆一次，量出这段偏移再回退一次，客户区中心才和父窗口客户区中心重合。
    """
    win.update_idletasks()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    px = py = 0
    pw, ph = sw, sh
    if parent is not None:
        try:
            pw, ph = parent.winfo_width(), parent.winfo_height()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
        except tk.TclError:
            pw = ph = 0
            px = py = 0
        if pw <= 1 or ph <= 1:
            pw, ph = sw, sh
            px = py = 0
    x = px + (pw - width) // 2
    y = py + (ph - height) // 2
    win.geometry(f"{width}x{height}+{x}+{y}")
    win.update_idletasks()
    try:
        dx = win.winfo_rootx() - x
        dy = win.winfo_rooty() - y
    except tk.TclError:
        dx = dy = 0
    if dx or dy:
        x, y = x - dx, y - dy
    # 别把标题栏推到屏幕外（父窗口贴着屏幕边、或窗口比屏幕还宽时）
    x = max(0, min(x, max(0, sw - width)))
    y = max(0, min(y, max(0, sh - height)))
    win.geometry(f"{width}x{height}+{x}+{y}")

    def _fine_tune() -> None:
        """窗口真正显示出来后再对一次：没 map 的时候量不出标题栏有多高。"""
        try:
            if not win.winfo_exists():
                return
            cur_x, cur_y = win.winfo_rootx(), win.winfo_rooty()
            gm = win.wm_geometry()
        except tk.TclError:
            return
        tx = px + (pw - width) // 2
        ty = py + (ph - height) // 2
        ddx, ddy = cur_x - tx, cur_y - ty
        if abs(ddx) <= 2 and abs(ddy) <= 2:
            return
        parts = gm.replace("x", "+").split("+")
        if len(parts) != 4:
            return
        try:
            gx, gy = int(parts[2]), int(parts[3])
        except ValueError:
            return
        win.geometry(f"{width}x{height}+{max(0, gx - ddx)}+{max(0, gy - ddy)}")

    with contextlib.suppress(tk.TclError):
        win.after(20, _fine_tune)


def enable_dpi() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def enable_aumid() -> None:
    """给本进程一个独立的任务栏身份，避免和别的 pythonw 程序挤在一个图标里。"""
    if os.name != "nt":
        return
    with contextlib.suppress(Exception):
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(AUMID)


def current_aumid() -> str:
    """读回本进程的 AUMID，用来确认任务栏身份真的生效（--diag 用）。"""
    if os.name != "nt":
        return ""
    import ctypes
    buf = ctypes.c_wchar_p()
    hr = ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(buf))
    if hr != 0:
        return f"(读取失败 hr=0x{hr & 0xFFFFFFFF:08x})"
    value = buf.value or ""
    with contextlib.suppress(Exception):
        ctypes.windll.ole32.CoTaskMemFree(buf)
    return value


def parse_time(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def tail_log_lines(limit: int = 40) -> tuple[str, str]:
    """当日日志的最后几行 + 日志文件路径（读不到就回空串，不抛）。"""
    path = core.latest_log_path()
    if not path:
        return "", ""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:  # noqa: BLE001
        return "", str(path)
    return "\n".join(raw[-limit:]), str(path)


class DetailDialog:
    """「详情 / 日志」：把一句失败说成人话，并给一条能直接点开日志的路。

    四类最常撞上的问题（片源失效 / 磁盘写满 / 库被占用 / 体检异常）走
    `engine.errinfo` 的同一套分类，界面只负责排版；认不出来也照样摆出原文和日志尾巴，
    绝不吞证据——用户要的是"为什么"和"去哪儿看"，不是一个"失败"。
    """

    def __init__(self, parent: tk.Misc, subject: str = "", raw: str = "",
                 extra: str = "", title: str = "详情 / 日志",
                 on_open_dir=None) -> None:
        self.parent = parent
        self.info = errinfo_mod.classify(raw)
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.configure(background=ui_theme.CANVAS)
        center_window(self.win, 720, 620, parent)
        pad = ui_theme.px(self.win, 16)

        top = ttk.Frame(self.win, padding=(pad, ui_theme.px(self.win, 12)))
        top.pack(fill="both", expand=True)

        ttk.Label(top, text=subject or "（未选中条目）", style="Title.TLabel",
                  wraplength=ui_theme.px(self.win, 660), justify="left").pack(anchor="w")
        bad = self.info["kind"] != "unknown"
        self.status_var = tk.StringVar(value=f"状态：{self.info['title']}")
        self.status_label = tk.Label(
            top, textvariable=self.status_var, background=ui_theme.SURFACE,
            foreground=ui_theme.DANGER if bad else ui_theme.INK,
            font=(ui_theme.FONT_UI, ui_theme.SIZE_H2, "bold"), anchor="w", justify="left",
            wraplength=ui_theme.px(self.win, 660))
        self.status_label.pack(fill="x", pady=(ui_theme.px(self.win, 8), 0))

        self.reason_label = ttk.Label(
            top, text=self.info["reason"], style="Meta.TLabel", justify="left",
            wraplength=ui_theme.px(self.win, 660))
        self.reason_label.pack(fill="x", pady=(ui_theme.px(self.win, 4), 0))
        self.hint_label = ttk.Label(
            top, text="下一步：" + self.info["hint"], justify="left",
            wraplength=ui_theme.px(self.win, 660))
        self.hint_label.pack(fill="x", pady=(ui_theme.px(self.win, 4), ui_theme.px(self.win, 8)))

        ttk.Label(top, text="原始说明", style="Meta.TLabel").pack(anchor="w")
        self.raw_text = ui_theme.text_widget(top, height=3, wrap="word",
                                            font=(ui_theme.FONT_MONO, 9))
        self.raw_text.pack(fill="x", pady=(ui_theme.px(self.win, 2), ui_theme.px(self.win, 6)))
        self.raw_text.insert("1.0", self.info["raw"] or "（没有记录到具体原因）")
        self.raw_text.configure(state="disabled")

        if extra:
            ttk.Label(top, text="附加结论", style="Meta.TLabel").pack(anchor="w")
            self.extra_text = ui_theme.text_widget(top, height=3, wrap="word",
                                                   font=(ui_theme.FONT_MONO, 9))
            self.extra_text.pack(fill="x", pady=(ui_theme.px(self.win, 2), ui_theme.px(self.win, 6)))
            self.extra_text.insert("1.0", extra)
            self.extra_text.configure(state="disabled")

        tail, path = tail_log_lines()
        self.log_path_var = tk.StringVar(value=f"日志文件：{path or '（今天还没有日志）'}")
        ttk.Label(top, textvariable=self.log_path_var, style="Meta.TLabel",
                  wraplength=ui_theme.px(self.win, 660), justify="left").pack(anchor="w")
        self.log_text = ui_theme.text_widget(top, height=10, wrap="none",
                                             font=(ui_theme.FONT_MONO, 9))
        self.log_text.pack(fill="both", expand=True, pady=(ui_theme.px(self.win, 2), 0))
        self.log_text.insert("1.0", tail or "（日志为空）")
        self.log_text.configure(state="disabled")

        btns = ttk.Frame(self.win, padding=(pad, 0, pad, ui_theme.px(self.win, 12)))
        btns.pack(fill="x")
        ttk.Button(btns, text="打开日志文件", command=self.open_log).pack(side="left")
        if on_open_dir is not None:
            ttk.Button(btns, text="打开日志目录", command=on_open_dir).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="复制详情", command=self.copy_detail).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="关闭", command=self.close).pack(side="right")

    # ---- 动作
    def open_log(self) -> None:
        path = core.latest_log_path()
        if not path:
            messagebox.showinfo(APP_TITLE, "今天还没有日志文件。")
            return
        with contextlib.suppress(Exception):
            os.startfile(str(path))          # noqa: S606 —— 打开记事本看日志

    def copy_detail(self) -> None:
        text = "\n".join([
            f"状态：{self.info['title']}",
            f"原因：{self.info['reason']}",
            f"下一步：{self.info['hint']}",
            f"原文：{self.info['raw']}",
        ])
        self.win.clipboard_clear()
        self.win.clipboard_append(text)

    def close(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.win.destroy()


class App:
    def __init__(self, root: tk.Tk, initial_tab: str = "monitor") -> None:
        self.root = root
        self.initial_tab = initial_tab
        self.cfg = repo.load_config()
        # 历史脏数据：早期「接着往后续集」不校验季号，第 2 季条目被绑到第 1 季的成片，
        # 集数虚高后永远「已最新」。启动时断开这种错绑（只改这一项，别的不动）。
        fixed_items = core.detach_wrong_season_items(self.cfg)
        # 每日时间以计划任务为准：设置里那个值曾被安装器/后台写回冲回 09:00，
        # 任务还是 18:00，顶栏于是长期挂着两个时间。
        synced_time = sync_daily_time_from_task(self.cfg)
        # 清单读不出来时（只读运行）绝不能顺手写回：那会把一份内存里的默认配置
        # 盖到损坏但还可能人工捞回来的清单上。修数据的动作等用户看过提示再说。
        self.cfg_status = core.config_status()
        if (fixed_items or synced_time) and self.cfg_status.get("status") != "broken":
            # 对齐过时间就必须让内存 settings 生效；只改了条目则仍以磁盘 settings 为准
            repo.save_config(self.cfg, keep_disk_settings=not synced_time)
        self.state = repo.load_state()
        self.log_path: Path | None = None
        self.log_offset = 0
        self.log_lines = 0
        self.last_items_sig = ""
        self.last_runs_sig = ""
        self.stop_requested_at = 0.0
        # 运行中新增的条目排在这里，当前这轮结束后由界面接上（始终只有一个 worker）
        self.pending_ids: list[str] = []
        self._was_running = False

        root.title(APP_TITLE)
        # 1180×820 / 1000×660 都是 96dpi 下的设计尺寸。高 DPI 屏上字号与 px() 同比变大，
        # 窗口若还是这么多物理像素，内容就被挤爆（150% 实测 7 处文字被裁）。所以窗口
        # 跟着 DPI 同比放大，屏幕装不下时按屏幕收（宁可小一点，别把标题栏推到窗外）。
        win_w = min(ui_theme.px(root, 1180), root.winfo_screenwidth() - ui_theme.px(root, 40))
        win_h = min(ui_theme.px(root, 820), root.winfo_screenheight() - ui_theme.px(root, 90))
        center_window(root, win_w, win_h)
        root.minsize(min(ui_theme.px(root, 1000), win_w),
                     min(ui_theme.px(root, 660), win_h))
        # 图标：新品牌图标优先，旧 icon.ico 只作回落（源码运行时的目录布局与打包后不同）
        for cand in (core.RES_DIR / "assets" / "omiyra.ico",
                     core.RES_DIR / "omiyra.ico",
                     core.TOOL_DIR / "assets" / "omiyra.ico",
                     core.RES_DIR / "icon.ico",
                     core.TOOL_DIR / "icon.ico"):
            if cand.exists():
                try:
                    root.iconbitmap(str(cand))
                except Exception:
                    continue
                break

        self._build_style()
        self._build_ui()
        self.refresh_table()
        self.refresh_history()
        self._tail_log(first=True)
        self.poll()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        # P4：等窗口先画出来再对账，避免启动瞬间把主线程卡在数据库上
        root.after(500, self.reconcile_fileops)

        # 首启向导与环境自检：向导只在第一次开，以后想再看走「设置每日定时」旁边不需要；
        # 环境体检本身随时能跑（OMIYRA.exe --preflight），所以这里不重复提示。
        if not self.cfg["settings"].get("wizard_done"):
            root.after(350, lambda: WelcomeWizard(self))
        elif not self.cfg["items"]:
            root.after(400, self.first_run)

        # 清单坏过就当面说清楚：用户最怕的是"打开发现少了几十条"却不吭声
        if self.cfg_status.get("status") in ("recovered", "broken"):
            root.after(700, self._tell_config_status)

    def _tell_config_status(self) -> None:
        """把最近一次读清单的结果说清楚（恢复用了哪份、坏文件在哪）。"""
        info = self.cfg_status or {}
        status = info.get("status")
        detail = info.get("detail") or ""
        broken = info.get("broken") or ""
        if status == "recovered":
            body = (f"{detail}\n\n清单可能有最近一次改动没落进备份，请核对一下清单内容。\n"
                    f"备份目录：{Path(core.TOOL_DIR) / 'backups'}")
            icon = "warning"
        elif status == "broken":
            body = (f"{detail}\n\n这次打开用的是临时空清单，磁盘上的清单没有被改动。\n"
                    f"建议：先别在界面上增删条目，到程序目录找到 {Path(broken).name if broken else 'watchlist.broken-*.json'} "
                    f"检查（多半是手工编辑时多了/少了符号），或从备份目录挑一份恢复。\n"
                    f"备份目录：{Path(core.TOOL_DIR) / 'backups'}")
            icon = "error"
        else:
            return
        self._ui_note(f"清单状态：{status} —— {detail}")
        try:
            if icon == "error":
                messagebox.showerror(APP_TITLE, body, parent=self.root)
            else:
                messagebox.showwarning(APP_TITLE, body, parent=self.root)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 样式
    def _build_style(self) -> None:
        """样式全部委托 `ui.theme.apply()`，本文件不再散落任何硬编码色值。

        为什么集中：原来 52 处 `style=`、25 处 `foreground=`、18 处 `tag_configure`
        各写各的色号，改一次界面要翻四五处，容易改一半。现在只有 ui/theme.py 一个来源。
        """
        self.m = ui_theme.apply(self.root)
        self.root.configure(background=ui_theme.CANVAS)

    # ------------------------------------------------------------------ 界面
    def _build_ui(self) -> None:
        """主窗口骨架：品牌带 / 工具栏 / 标签区 / 状态栏。

        这一版按设计稿重排，结构仍是"顶部两条通栏 + 中央标签区 + 底部状态栏"：

        - 品牌带：整屏唯一的大深色块，左侧 logo + 名称 + 口号两行，右侧
          「每日 09:00 · 已启用」「状态」「关于」「设置」四颗小字/图标按钮；
        - 工具栏：通栏白带（与浅灰画布分开），按钮一律"图标 + 文字"，
          右侧一句 `选中一行后 [右键] 可编辑 / 移除`；
        - 标签区：自绘下划线式标签（`ui.tabs.TabBar`），标题后带数量角标；
        - 状态栏：左段说"上次跑得怎样"，右段是日志路径。

        所有高度仍由"内容 + 内边距"自然撑开，不写死像素——换字号或上高 DPI
        都不会把按钮裁掉。
        """
        m = self.m
        T = ui_theme
        small = (T.FONT_UI, T.SIZE_SMALL)

        # ── 一、品牌带
        head = tk.Frame(self.root, background=T.DEEP, borderwidth=0, highlightthickness=0)
        head.pack(side="top", fill="x")
        tk.Frame(head, height=1, background=T.DEEP_2, borderwidth=0).pack(side="bottom", fill="x")
        headbox = tk.Frame(head, background=T.DEEP)
        headbox.pack(fill="x", padx=m.page_pad, pady=(m.gap_inline, m.gap_inline))

        # 右侧先 pack（固定内容先占位），左侧标识最后占剩余空间；
        # 反过来会让玩家在窄窗下先被挤掉设置/关于。
        self.btn_settings = self._head_button(headbox, "设置", "gear", self.show_settings)
        self.btn_settings.pack(side="right", padx=(m.gap, 0))
        self.btn_about = self._head_button(headbox, "关于", "info", self.show_about)
        self.btn_about.pack(side="right", padx=(m.gap_inline, 0))
        self.badge = ttk.Label(headbox, text="● 空闲", style="HeadBadge.TLabel")
        self.badge.pack(side="right", padx=(0, m.gap))
        # 定时任务那条"每日 09:00 · 已启用"：这是当前状态而不是设置项，
        # 所以留在品牌带；真正改时间在「设置」里。
        self.head_daily_var = tk.StringVar(value="")
        self.head_daily = ttk.Label(headbox, textvariable=self.head_daily_var,
                                    style="HeadSub.TLabel")
        self.head_daily.pack(side="right", padx=(0, m.gap))

        ident = tk.Frame(headbox, background=T.DEEP)
        ident.pack(side="left")
        mark = ui_w.brand_label(ident, 34, bg=T.DEEP)
        if mark is not None:
            mark.pack(side="left", padx=(0, m.gap_inline))
        textbox = tk.Frame(ident, background=T.DEEP)
        textbox.pack(side="left")
        ttk.Label(textbox, text=APP_TITLE, style="HeadTitle.TLabel").pack(anchor="w")
        ttk.Label(textbox, text=brand.SLOGAN, style="HeadSub.TLabel").pack(anchor="w")

        # ── 二、状态栏
        # 必须在内容区之前 pack：内容区是 fill="both", expand=True，
        # 它先 pack 就会吃掉整个可用空间，后 pack 的状态栏只能拿到 0 像素。
        self.status_var = tk.StringVar()
        self.status_tail_var = tk.StringVar()
        statusbar = tk.Frame(self.root, background=T.STATUS_BAR, borderwidth=0,
                             highlightthickness=0)
        statusbar.pack(side="bottom", fill="x")
        tk.Frame(statusbar, height=1, background=T.LINE, borderwidth=0).pack(side="top", fill="x")
        sbrow = tk.Frame(statusbar, background=T.STATUS_BAR)
        sbrow.pack(fill="x", padx=m.page_pad, pady=(4, 4))
        self._sbrow = sbrow
        # 两个 label 都**不挂** textvariable：文字由 `_refit_status()` 按可用宽度截。
        # 为什么必须自己截：右段"日志 <很长路径>"先 pack(side=right)，宽度等于它的
        # 请求宽；请求宽比整行还长时，pack 不会让它变窄，只会把它的左端推到负坐标，
        # 右端照旧按请求宽画——结果最后一截被窗口右沿切掉（150% 实测 8px）。
        self.status_tail_label = tk.Label(sbrow, anchor="e",
                                          background=T.STATUS_BAR, foreground=T.INK_DIM,
                                          font=small)
        self.status_tail_label.pack(side="right")
        self.status_label = tk.Label(sbrow, anchor="w",
                                     background=T.STATUS_BAR, foreground=T.INK_MID,
                                     font=small)
        self.status_label.pack(side="left", fill="x", expand=True)
        for _var in (self.status_var, self.status_tail_var):
            _var.trace_add("write", lambda *_: self._refit_status())
        sbrow.bind("<Configure>", lambda _e: self._refit_status(), add="+")
        self.status_label.bind("<Enter>", lambda _e: ui_w.tip_if_clipped(
            self.status_label, self.status_var.get()))
        self.status_tail_label.bind("<Enter>", lambda _e: ui_w.tip_if_clipped(
            self.status_tail_label, self.status_tail_var.get()))
        for _lbl in (self.status_label, self.status_tail_label):
            _lbl.bind("<Leave>", lambda _e: ui_w.hide_tip(), add="+")

        # ── 三、工具栏（通栏白带）
        tbar, trow = ui_w.toolbar(self.root, pady=(m.gap_inline, m.gap_inline))
        tbar.pack(side="top", fill="x")

        # 右侧先 pack：日志目录（固定宽）+ 竖线 + 右键提示（弹性文字）
        self.btn_logdir = self._tool_button(trow, "日志目录", "folder", self.open_log_dir)
        self.btn_logdir.pack(side="right")
        tk.Frame(trow, width=1, background=T.LINE).pack(side="right", fill="y",
                                                        padx=(0, m.gap))
        # 「选中一行后 [右键] 可编辑 / 移除」这句提示已撤掉（用户要求不展示）：
        # 右键能力本身还在，清单页页脚也还写着这一句，工具栏不再占这段宽度。

        # 左侧：媒体库 / 添加 / 追更 三组，用竖线分开（组标题文字不做——窄窗会挤）
        self.btn_scan = self._tool_button(trow, "扫描成片库", "scan", self.scan_library)
        self.btn_scan.pack(side="left")
        self.btn_match = self._tool_button(trow, "自动匹配片源", "sparkle", self.match_sources)
        self.btn_match.pack(side="left", padx=(6, 0))
        ui_w.group_sep(trow)
        self.btn_add = self._tool_button(trow, "添加", "plus", self.add_item)
        self.btn_add.pack(side="left")
        ui_w.group_sep(trow)
        self.btn_run = self._tool_button(trow, "开始追更", "play",
                                         lambda: self.start_task(check_only=False),
                                         style="Accent.TButton", color="white")
        self.btn_run.pack(side="left")
        self.btn_check = self._tool_button(trow, "只检查", "eye",
                                           lambda: self.start_task(check_only=True))
        self.btn_check.pack(side="left", padx=(6, 0))
        self.btn_stop = self._tool_button(trow, "停止", "stop", self.stop_task,
                                          style="Stop.TButton", color="danger")
        self.btn_stop.pack(side="left", padx=(6, 0))
        # 停止禁用时图标要跟着变灰（PhotoImage 不能染色，只能换一张图）
        self._btn_stop_img_on = getattr(self.btn_stop, "image", "")
        self._btn_stop_img_off = (ui_icons.get(self.root, "stop", "dim")
                                  or self._btn_stop_img_on)
        self.btn_stop.configure(image=self._btn_stop_img_off)
        # 「详情 / 日志」不占工具栏（再放一个按钮会把最后一个挤到只剩图标，
        # 1180 宽已实测裁掉 45px）：入口放在真正会失败的地方——总览的体检那行、
        # 清单行右键、任务页按钮、运行监控的动作行，四处都能到。
        # 编辑/删除已从工具栏移走：改成选中一行后右键（见 _bind_row_menu）。

        # ── 四、内容区
        outer = ttk.Frame(self.root, padding=(m.page_pad, m.gap))
        outer.pack(fill="both", expand=True)

        # 目录变量：屏幕上看不到，但扫描/追更/设置都在用，保留在数据层。
        # 成片/素材这两个一次性地址的入口在「设置」里，主界面不为它们占一整行。
        self.library_var = tk.StringVar(value=self.cfg["settings"]["library_dir"])
        self.material_var = tk.StringVar(value=self.cfg["settings"]["material_dir"])

        # ── 五、标签区（保留顶部标签导航，不改成左侧导航）
        self.nb = ui_tabs.TabBar(outer)
        self.nb.pack(fill="both", expand=True)

        self.tab_overview = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_list = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_monitor = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_history = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_library = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_source = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_rule = ttk.Frame(self.nb, padding=(0, 8))
        self.tab_task = ttk.Frame(self.nb, padding=(0, 8))
        self.nb.add(self.tab_overview, text="总览")
        self.nb.add(self.tab_list, text="追更清单", badge=str(len(self.cfg.get("items") or [])))
        self.nb.add(self.tab_monitor, text="运行监控")
        self.nb.add(self.tab_history, text="运行历史")
        self.nb.add(self.tab_library, text="媒体库")
        self.nb.add(self.tab_source, text="来源")
        self.nb.add(self.tab_rule, text="规则")
        self.nb.add(self.tab_task, text="任务")

        self._build_overview_tab()
        self._build_list_tab()
        self._build_monitor_tab()
        self._build_history_tab()
        self._build_library_tab()
        self._build_source_tab()
        self._build_rule_tab()
        self._build_task_tab()
        self._sync_buttons(False)
        # 所有表格统一挂"选中行高亮"：Treeview 的 selected 底色会被行 tag 的状态色盖掉，
        # 只靠 style.map 是看不见的（ui_w.watch_selection 里有详细说明）
        for name in ("tree", "lib_tree", "src_tree", "rule_tree", "task_tree",
                     "ev_tree", "act_tree", "res_tree", "hist_tree"):
            widget = getattr(self, name, None)
            if isinstance(widget, ttk.Treeview):
                ui_w.watch_selection(widget)
        # 单元格 tooltip：列宽放不下时鼠标停上去给全文（表格是"裁剪"的重灾区）
        self._elide_trees = (self.tree, self.lib_tree, self.src_tree, self.rule_tree,
                             self.task_tree, self.ev_tree, self.act_tree, self.res_tree,
                             self.hist_tree, self.ov_recent, self.ov_activity,
                             self.ov_sources)
        ui_w.attach_cell_tips(*self._elide_trees)
        # 单元格省略号：显示层截断（一定带 …），全文留在 TreeElide 里给复制/打开用
        ui_w.attach_tree_elide(*self._elide_trees)
        tabs = {"overview": self.tab_overview, "list": self.tab_list,
                "monitor": self.tab_monitor, "history": self.tab_history,
                "library": self.tab_library, "source": self.tab_source,
                "rule": self.tab_rule, "task": self.tab_task}
        self.nb.select(tabs.get(self.initial_tab, self.tab_monitor))
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        # initial_tab 是"直接 select"，不经过标签事件，所以首屏那一页要自己刷一次：
        # 否则 `OMIYRA.exe --tab library` 打开是一张空表（用户看到的仍是 139 部）
        self.root.after(60, self._on_tab_changed)
        self.root.after(1200, self._startup_reconcile)
        self.root.after(2600, self._silent_gc)
        self.root.after(900, self._prime_tab_badges)

    # ---------------------------------------------------------------- 骨架零件
    def _head_button(self, parent: tk.Misc, text: str, icon: str, command) -> ttk.Button:
        """品牌带上的小按钮：图标 + 文字，无边框（不与主操作抢视线）。"""
        btn = ttk.Button(parent, text=text, style="HeadG.TButton", command=command)
        img = ui_icons.get(self.root, icon, "light")
        if img is not None:
            btn.configure(image=img, compound="left")
            btn.image = img          # 必须保引用，否则被 GC 成空白按钮
        return btn

    def _tool_button(self, parent: tk.Misc, text: str, icon: str, command,
                     style: str = "TButton", color: str = "ink") -> ttk.Button:
        """工具栏按钮：图标 + 文字。缺图标时自动退化成纯文字（不报错、不留空位）。"""
        btn = ttk.Button(parent, text=text, style=style, command=command)
        img = ui_icons.get(self.root, icon, color)
        if img is not None:
            btn.configure(image=img, compound="left")
            btn.image = img
        return btn

    def _sync_running_badge(self, pid: int | None) -> None:
        """品牌带上的运行状态：运行中=浅蓝点，已停止/空闲=灰蓝点。

        文案保持很短：它坐在「每日 09:00」旁边，长一点就会把设置/关于挤走。
        """
        with contextlib.suppress(Exception):
            if pid:
                self.badge.configure(text=f"● 运行中 · {pid}", foreground="#9CC3E8")
            else:
                self.badge.configure(text="● 空闲", foreground="#8FA2BE")

    def _prime_tab_badges(self) -> None:
        """启动约 1 秒后补上「来源 N / 规则 N」角标。

        为什么不放在 `_build_ui` 里：那两处要开索引库，主界面会晚 100ms 才出现。
        """
        try:
            conn = db_lib.open_db()
            try:
                n_src = len(src_adapters.describe_sources(conn))
                n_rule = len(rules_eng.load_rules(conn))
            finally:
                with contextlib.suppress(Exception):
                    conn.close()
            self.nb.set_badge(self.tab_source, str(n_src))
            self.nb.set_badge(self.tab_rule, str(n_rule))
        except Exception:  # noqa: BLE001
            return


    def _startup_reconcile(self) -> None:
        """启动时对一次账：成片被改名/挪动过就跟着更新，不用等用户手动扫描。"""
        try:
            merged = core.dedupe_items(self.cfg)
            changes = core.reconcile_items(self.cfg)
        except Exception:  # noqa: BLE001
            return
        if not changes and not merged:
            return
        repo.save_config(self.cfg, keep_disk_settings=True)
        self.refresh_table()
        bits = []
        if changes:
            names = "、".join(Path(c["new"]).name for c in changes[:2])
            bits.append(f"成片位置已更新（{names}{' 等' + str(len(changes)) + ' 条' if len(changes) > 2 else ''}）")
        if merged:
            bits.append(f"合并了 {len(merged)} 条重复条目")
        self.status_var.set("；".join(bits))

    # ---------------------------------------------------------------- 总览页（U1）
    def _metric_card(self, parent: tk.Misc, title: str):
        """一个指标小卡：标题 / 大数字 / 一句副文本。

        返回 (卡, 数字StringVar, 副文本StringVar, 副文本Label)。
        用 StringVar 而不是直接改 Label：刷数字只要 `.set()`，不用每轮重设文案。
        """
        T = ui_theme
        box = tk.Frame(parent, background=T.SURFACE, borderwidth=0,
                       highlightthickness=1, highlightbackground=T.LINE,
                       highlightcolor=T.LINE)
        tk.Label(box, text=title, background=T.SURFACE, foreground=T.INK_MID,
                 font=(T.FONT_UI, T.SIZE_SMALL), anchor="w").pack(
            fill="x", padx=T.px(parent, 14), pady=(T.px(parent, 10), 0))
        value_var = tk.StringVar(value="—")
        # 数字与副标题都走 ClipLabel：150% 下"143 部 · 145 个文件"这种长数字会顶到
        # 卡片右框线，Tk 默认直接裁掉一个字（看着像排版坏了）。改成放不下就"…"，
        # 鼠标停上去给全文——变量里始终是全文，测试读 `.get()` 不受影响。
        ui_w.ClipLabel(box, textvariable=value_var, background=T.SURFACE,
                       foreground=T.INK, font=(T.FONT_UI, T.SIZE_H1, "bold"),
                       anchor="w", pad=T.px(parent, 4)).pack(
            fill="x", padx=T.px(parent, 14))
        sub_var = tk.StringVar(value="")
        sub = ui_w.ClipLabel(box, textvariable=sub_var, background=T.SURFACE,
                             foreground=T.INK_DIM, font=(T.FONT_UI, T.SIZE_SMALL),
                             anchor="w")
        sub.pack(fill="x", padx=T.px(parent, 14), pady=(0, T.px(parent, 10)))
        return box, value_var, sub_var, sub

    def _build_overview_tab(self) -> None:
        """总览：一眼看清"我有什么、在跑什么、哪里出错"。

        PRD 明确"不做复杂数据分析后台"，所以这里只有四张指标卡 + 三张小表，
        全部数据来自 `engine/overview.py`（只读聚合，不改库）。
        """
        T, m = ui_theme, self.m
        # 同上：150% 下总览的三段（指标卡 / 两张小表 / 片源状态）也放不下，
        # 而 grid 会把带 weight 的那一行压到只剩表头——最近入库和最近活动就空了。
        page = self._scroll_page(self.tab_overview)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        # ── 一、四张指标卡
        cards = ttk.Frame(page)
        cards.grid(row=0, column=0, sticky="we", pady=(0, m.gap))
        for i in range(4):
            # weight 负责"跟着窗口长"，minsize=0 负责"窗口窄的时候敢缩"。
            # 以前只写 uniform：uniform 会按最大那张卡的需求定宽，四张卡一起
            # 顶出去，150% 下第 4 张卡的右边框直接被顶到画布外。
            cards.columnconfigure(i, weight=1, uniform="metric", minsize=0)
        self.ov = {}
        # 卡的容器也留一份：总览上的「N 个文件已找不到」「N 条失败待处理」
        # 原来只是会变红的文字，点不进去——现在整张卡可点，直接落到能处理它的那一页
        self._ov_boxes: dict[str, tk.Frame] = {}
        for i, (key, title) in enumerate((("library", "媒体库"), ("size", "占用空间"),
                                          ("watch", "追更清单"), ("task", "任务"))):
            box, value, sub, sub_label = self._metric_card(cards, title)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else m.gap_inline, 0))
            self.ov[key] = (value, sub, sub_label)
            self._ov_boxes[key] = box
        self._bind_card_click(self._ov_boxes["task"], self.goto_task_failed)
        self._bind_card_click(self._ov_boxes["library"], self.goto_library_missing)

        # ── 二、左"最近入库" / 右"任务与最近活动"
        mid = ttk.Frame(page)
        mid.grid(row=1, column=0, sticky="nsew")
        mid.columnconfigure(0, weight=3, uniform="mid", minsize=0)
        mid.columnconfigure(1, weight=2, uniform="mid", minsize=0)
        mid.rowconfigure(0, weight=1)

        left_card, left = ui_w.section(mid, "最近入库")
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, m.gap_inline))
        cols = ("title", "ep", "files", "added")
        self.ov_recent = ttk.Treeview(left, columns=cols, show="headings",
                                      selectmode="browse")
        # 剧名与入库时间都可缩：窄窗里先压剧名（它是弹性信息，点进去还有详情），
        # 而不是把最右的"入库时间"整列裁掉——那正是 150% 下的观感。
        ui_w.configure_columns(self.ov_recent, {
            "title": ("剧名", 240, "w"), "ep": ("收录到", 80, "center"),
            "files": ("文件", 60, "center"), "added": ("入库时间", 130, "w")},
            stretch=("title", "added"))
        self.ov_recent.pack(fill="both", expand=True, padx=1, pady=(6, 1))
        self.ov_recent_empty = ui_w.empty_state(
            left, "媒体库还是空的", "先去「媒体库」页点「扫描成片库」", icon=36,
            bg=T.SURFACE)
        self.ov_recent_empty.place(relx=0.5, rely=0.42, anchor="center")

        right_card, right = ui_w.section(mid, "任务与最近活动")
        right_card.grid(row=0, column=1, sticky="nsew")
        self.ov_task_line = tk.StringVar(value="—")
        # 这一行既要写"在跑/等待/失败"，也要在开跑前预检有异常时标出「体检异常」，
        # 所以留一份 Label 引用（异常时整行转红，不只改字）。
        # 用 ClipLabel 而不是 wraplength：wraplength 是绝对值，150% 下会比卡片还宽，
        # 反而把右边顶出去；放不下就省略号 + tooltip，行高也稳定（不会突然变两行）。
        self.ov_task_label = ui_w.ClipLabel(right, textvariable=self.ov_task_line,
                                            background=T.CANVAS, foreground=T.INK,
                                            font=(T.FONT_UI, T.SIZE_BODY), anchor="w",
                                            justify="left", pad=T.px(right, 6))
        self.ov_task_label.pack(fill="x", padx=T.px(right, 4), pady=(T.px(right, 2), 6))
        # 这行会写「·　体检异常…」，光变红不够——点开就是体检详情（分类计数 + 报告路径）
        self.ov_task_label.configure(cursor="hand2")
        self.ov_task_label.bind("<Button-1>", lambda _e: self.detail_precheck())
        cols = ("time", "level", "msg")
        self.ov_activity = ttk.Treeview(right, columns=cols, show="headings",
                                        selectmode="browse", height=6)
        ui_w.configure_columns(self.ov_activity, {
            "time": ("时间", 66, "w"), "level": ("级别", 56, "center"),
            "msg": ("说明", 260, "w")}, stretch=("msg", "time"))
        self.ov_activity.pack(fill="both", expand=True, padx=1, pady=(0, 1))
        self.ov_activity_empty = ui_w.empty_state(
            right, "还没有自动化活动", "跑一次追更或只检查，这里会出现记录", icon=32,
            bg=T.SURFACE)
        self.ov_activity_empty.place(relx=0.5, rely=0.55, anchor="center")
        ui_w.paint_tree_tags(self.ov_activity)

        # ── 三、来源一行
        src_card, src = ui_w.section(page, "片源状态")
        src_card.grid(row=2, column=0, sticky="we", pady=(m.gap, 0))
        cols = ("name", "adapter", "enabled", "last", "note")
        self.ov_sources = ttk.Treeview(src, columns=cols, show="headings",
                                       selectmode="browse", height=4)
        ui_w.configure_columns(self.ov_sources, {
            "name": ("名称", 190, "w"), "adapter": ("适配器", 100, "w"),
            "enabled": ("启用", 50, "center"), "last": ("上次检查", 150, "w"),
            "note": ("上次结果", 340, "w")}, stretch=("note", "name", "last"))
        self.ov_sources.pack(fill="x", padx=1, pady=(6, 1))
        self.ov_src_empty = ui_w.empty_state(
            src, "还没有片源", "去「来源」页新增一个，或跑一次自动匹配", icon=32,
            bg=T.SURFACE)
        self.ov_src_empty.place(relx=0.5, rely=0.5, anchor="center")
        ui_w.paint_tree_tags(self.ov_sources)

    def _bind_card_click(self, box: tk.Misc, handler) -> None:
        """整张指标卡（含卡里的三行文字）都可以点：子控件不单独绑，就点不动。"""
        def _walk(widget) -> None:
            with contextlib.suppress(tk.TclError):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda e: handler(), add="+")
            for child in widget.winfo_children():
                _walk(child)
        _walk(box)

    def goto_task_failed(self) -> None:
        """总览 → 任务页：预置「失败待处理」筛选，并选中第一条失败行。"""
        self.nb.select(self.tab_task)
        with contextlib.suppress(Exception):
            self._task_loaded_once = True
            self._task_filter_state.set("失败待处理")
            self._task_filter_kw.set("")
            self._task_sel = ""          # 清掉旧选择，刷新后自动选中筛出来的第一行
        self.refresh_tasks()

    def goto_library_missing(self) -> None:
        """总览 → 媒体库：切到「缺失文件」视图（那里才有就地修复的入口）。"""
        self.nb.select(self.tab_library)
        with contextlib.suppress(Exception):
            self._lib_loaded_once = True
            self.lib_view.set("缺失文件")
        self.refresh_library()

    def refresh_overview(self) -> None:
        """读一次聚合数据刷新总览。任何异常都只落在本页提示里，不影响其它页。"""
        from engine import overview as ov_mod

        try:
            conn = self._task_conn()
            # 内置来源原本只在「来源」页刷新时 ensure，于是新装机先看总览的人会看到
            # 「还没有片源」，点进「来源」却有三条内置源——同一个库两页说法不一致。
            # ensure 本身幂等（只补缺的内置行），在总览这里补一次，两页就对上了。
            with contextlib.suppress(Exception):
                src_adapters.ensure_builtin_sources(conn)
            data = ov_mod.summarize(conn, self.cfg)
        except Exception as exc:  # noqa: BLE001
            self.ov["library"][1].set(f"读库失败：{type(exc).__name__}: {exc}")
            return

        T = ui_theme
        lib, tasks, wl = data["library"], data["tasks"], data["watchlist"]
        # 失败口径只有一个：按条目去重、以最近一条任务状态为准（engine/status.py）。
        # 这里不再用 task 表的累计失败行数——那是"历史有多少次失败"，不是"现在有几条要处理"。
        try:
            fails = status_mod.failure_summary(conn, self.cfg)
        except Exception:  # noqa: BLE001
            fails = {"count": 0, "items": [], "reasons": {}}
        self._ov_fail_count = int(fails.get("count") or 0)
        self.ov["library"][0].set(f"{lib['assets']} 部 · {lib['files']} 个文件")
        if lib["missing"]:
            self.ov["library"][1].set(f"{lib['missing']} 个文件已找不到 · 点这里查看")
            self.ov["library"][2].configure(foreground=T.DANGER)
        else:
            self.ov["library"][1].set("索引与实际文件一致")
            self.ov["library"][2].configure(foreground=T.INK_DIM)

        self.ov["size"][0].set(ov_mod.human_bytes(lib["bytes"]))
        self.ov["size"][1].set("成片与素材目录里已索引的体积")

        self.ov["watch"][0].set(f"{wl['enabled']}/{wl['total']}")
        self.ov["watch"][1].set(f"其中 {wl['auto_merge']} 部会自动并入成片")

        bad = self._ov_fail_count
        self.ov["task"][0].set(f"{tasks['running']} 在跑 · {tasks['waiting']} 等待")
        self.ov["task"][1].set(f"{bad} 条失败待处理 · 点这里查看" if bad else
                               f"没有失败待处理 · 历史完成 {tasks['completed']} 条")
        self.ov["task"][2].configure(foreground=T.DANGER if bad else T.INK_DIM)

        # 最近入库
        self.ov_recent.delete(*self.ov_recent.get_children())
        for row in data["recent_assets"]:
            self.ov_recent.insert("", "end", values=(
                row.get("title") or "",
                f"第 {row.get('have_upto') or 0} 集",
                row.get("files") or 0,
                str(row.get("created_at") or "")[:10],
            ))
        self._toggle_overlay(self.ov_recent_empty, not data["recent_assets"])

        # 任务一句话 + 最近活动
        self.ov_task_line.set(
            f"正在执行 {tasks['running']} · 等待 {tasks['waiting']}"
            f"　（历史累计 {tasks['total']} 条任务；当前待处理见上面那张卡）")
        # 开跑前预检的结论（引擎写 precheck.json，界面只读）：异常就标「体检异常」并转红
        try:
            from engine import precheck as precheck_mod
            pre_st = precheck_mod.read_status(core.TOOL_DIR)
            pre_line = precheck_mod.status_line(pre_st)
            if pre_line:
                self.ov_task_line.set(f"{self.ov_task_line.get()}　·　{pre_line}")
                bad_pre = bool(pre_st) and not pre_st.get("ok") and not pre_st.get("skipped")
                self.ov_task_label.configure(foreground=T.DANGER if bad_pre else T.INK)
            else:
                self.ov_task_label.configure(foreground=T.INK)
        except Exception:  # noqa: BLE001 —— 预检结论读不出来不该影响总览
            with contextlib.suppress(Exception):
                self.ov_task_label.configure(foreground=T.INK)
        self.ov_activity.delete(*self.ov_activity.get_children())
        for row in data["activity"]:
            level = str(row.get("level") or "")
            tag = {"warn": "warn_row", "error": "bad_row"}.get(level, "")
            self.ov_activity.insert("", "end", values=(
                str(row.get("created_at") or "")[11:19],
                level,
                row.get("message") or "",
            ), tags=(tag,) if tag else ())
        self._toggle_overlay(self.ov_activity_empty, not data["activity"])

        # 片源
        self.ov_sources.delete(*self.ov_sources.get_children())
        for row in data["sources"]:
            note = row["last_error"] or {
                "ok": "正常", "ready": "正常", "unknown": "还没检查过",
                "error": "上次检查失败"}.get(row["status"], row["status"] or "—")
            self.ov_sources.insert("", "end", values=(
                row["name"], row["adapter_id"], "是" if row["enabled"] else "否",
                row["last_check_at"].replace("T", " ") or "—", note,
            ), tags=("bad_row",) if row["last_error"] else ())
        self._toggle_overlay(self.ov_src_empty, not data["sources"])

    # ---------------------------------------------------------------- 清单页
    def _build_list_tab(self) -> None:
        self._list_refresh_job = None
        # 页脚先 pack（固定高度的行要在 expand 容器之前占位），
        # 与媒体库同一套语言：左边说"这份清单多大"，右边说"现在显示什么"
        foot, self.list_hint_var, self.list_shown_var = ui_w.footer(self.tab_list)
        foot.pack(side="bottom", fill="x", pady=(ui_theme.px(self.tab_list, 8), 0))

        # 筛选行：搜索（剧名/片源/频道）+ 状态。134 条靠滚动找一条的成本太高，
        # 而且"这条到底失败没"以前只能自己看"上次结果"那一列
        lbar = ttk.Frame(self.tab_list)
        lbar.pack(fill="x", pady=(0, ui_theme.px(self.tab_list, 8)))
        self.list_search = tk.StringVar()
        ui_w.search_box(lbar, self.list_search, placeholder="搜索剧名、片源、频道",
                        width=26).pack(side="left")
        self.list_search.trace_add("write", lambda *_: self._schedule_list_refresh())
        self.list_state = tk.StringVar(value="全部")
        self.list_state_box = ttk.Combobox(
            lbar, textvariable=self.list_state, width=10, state="readonly",
            values=status_mod.STATE_FILTERS)
        self.list_state_box.pack(side="left", padx=(ui_theme.px(self.tab_list, 8), 0))
        self.list_state_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_table())
        # 失败条数做成可点的快捷键：日常最常做的事就是"先处理坏掉的那几条"
        self.list_fail_btn = ttk.Button(lbar, text="", style="Ghost.TButton",
                                        command=self._only_failed_items)
        self.list_fail_btn.pack(side="right")

        # 整页只有一张表，用无标题边框容器（标签名已经在顶部导航上写过了）
        card, frame = ui_w.section(self.tab_list, padding=(8, 6))
        card.pack(fill="both", expand=True)
        columns = ("enabled", "name", "kind", "have", "latest", "source", "result")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        headings = {
            "enabled": ("启用", 50, "center"),
            "name": ("剧名", 250, "w"),
            "kind": ("来源", 120, "w"),
            "have": ("本地", 62, "center"),
            "latest": ("源最新", 70, "center"),
            "source": ("片源 / 频道", 250, "w"),
            "result": ("上次结果", 270, "w"),
        }
        # 列宽必须走 px()（= 按 DPI 缩放）：以前这里写的是 96dpi 逻辑像素的裸数字，
        # 150% 下字号变大、列宽不变，表头被压成"启 / 本 / 源最"三个半字（实测）。
        ui_w.configure_columns(self.tree, headings,
                               stretch=("name", "source", "result"))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.edit_item())
        # 编辑/移除的正规入口：选中行 → 右键（顶部工具栏不再有这两个按钮）
        self._bind_row_menu(self.tree, "item")
        self.tree.bind("<Return>", lambda e: self.edit_item())
        self.tree.bind("<Delete>", lambda e: self.delete_item())
        # 行色收进 theme 令牌：这两处原来各写一遍裸十六进制，改主题时要满文件找
        self.tree.tag_configure("off", foreground=ui_theme.INK_DIM)
        self.tree.tag_configure("behind", foreground=ui_theme.WARN)
        # 上次跑挂了：整行红字（放在最后，颜色优先于"停用"的灰）
        self.tree.tag_configure("fail", foreground=ui_theme.DANGER)
        # 待跑队列里的条目：品牌浅蓝底，和"落后要更新"的橙色区分开
        self.tree.tag_configure("queued", background=ui_theme.BRAND_SOFT)
        self.list_empty = ui_w.empty_state(
            frame, "追更清单还是空的",
            "点上方「添加」输入剧名，或「自动匹配片源」找本地剧",
            icon=40, bg=ui_theme.SURFACE)

    # ---------------------------------------------------------------- 监控页
    def _build_monitor_tab(self) -> None:
        page = self.tab_monitor
        m = self.m

        card, body = ui_w.section(page, "本次运行")
        card.pack(fill="x")

        # v1.8.2：这块原来有两条水平条（总进度 + 当前条目），都是方头深蓝块，
        # 空着的时候还要占一条空槽，看着像没做完的控件。改成一个"状态头"：
        # 一行状态标题 / 一行副信息 / 一条 6px 圆头进度（右端跟百分比）/ 一行当前动作 / 一排着色计数。
        head = ttk.Frame(body)
        head.pack(fill="x")
        self.cur_dot = tk.Label(head, text="●", background=ui_theme.SURFACE,
                                foreground=ui_theme.INK_DIM,
                                font=(ui_theme.FONT_UI, ui_theme.SIZE_SMALL))
        self.cur_dot.pack(side="left", padx=(0, ui_theme.px(self.root, 5)), pady=(3, 0))
        self.cur_name = ttk.Label(head, text="没有正在运行的任务", style="Name.TLabel")
        self.cur_name.pack(side="left")
        self.cur_clock = ttk.Label(head, text="", style="Meta.TLabel")
        self.cur_clock.pack(side="right", pady=(3, 0))

        self.cur_pos = ttk.Label(body, text="", style="Meta.TLabel")
        self.cur_pos.pack(anchor="w", pady=(2, 0))

        bar_row = ttk.Frame(body)
        bar_row.pack(fill="x", pady=(m.gap_inline, 0))
        self.pb_total = ui_w.Progress(bar_row, height=6, background=ui_theme.SURFACE)
        self.pb_total.pack(side="left", fill="x", expand=True, pady=(3, 0))
        self.pct_var = tk.StringVar(value="")
        ttk.Label(bar_row, textvariable=self.pct_var, style="Pct.TLabel",
                  width=6, anchor="e").pack(side="right", padx=(m.gap_inline, 0))

        act_row = ttk.Frame(body)
        act_row.pack(fill="x", pady=(m.gap_inline - 2, 0))
        self.act_dot = tk.Label(act_row, text="●", background=ui_theme.SURFACE,
                                foreground=ui_theme.INK_DIM,
                                font=(ui_theme.FONT_UI, ui_theme.SIZE_SMALL))
        self.act_dot.pack(side="left", padx=(0, ui_theme.px(self.root, 5)), pady=(2, 0))
        self.action_var = tk.StringVar(value="空闲")
        ttk.Label(act_row, textvariable=self.action_var, style="Meta.TLabel",
                  anchor="w").pack(side="left", fill="x", expand=True)
        # 运行监控也要能问"为什么"：失败那一刻第一反应是点这里，而不是翻下面的日志
        self.mon_detail = tk.Label(act_row, text="看详情 / 日志", background=ui_theme.SURFACE,
                                   foreground=ui_theme.BRAND,
                                   font=(ui_theme.FONT_UI, ui_theme.SIZE_SMALL),
                                   cursor="hand2")
        self.mon_detail.pack(side="right")
        self.mon_detail.bind("<Button-1>", lambda _e: self.detail_current_run())

        # 计数用分段着色代替一整行灰字：更新多少部、新增多少集是这趟唯一要"报功"的数字
        self.stats_row = ttk.Frame(body)
        self.stats_row.pack(anchor="w", pady=(m.gap_inline - 2, 0))
        self.stat_bits: list[tuple[ttk.Label, ttk.Label]] = []
        for _i in range(8):
            lbl = ttk.Label(self.stats_row, text="")
            sep = ttk.Label(self.stats_row, text="·", style="Meta.TLabel")
            self.stat_bits.append((lbl, sep))
        # 纯文本兜底：契约与日志仍按整行读，界面上不再直接显示它
        self.stats_var = tk.StringVar(value="")

        paned = ttk.PanedWindow(page, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(m.gap, 0))

        res_frame, res_body = ui_w.section(paned, "逐部结果", padding=(8, 6))
        columns = ("status", "name", "have", "latest", "new", "message")
        self.res_tree = ttk.Treeview(res_body, columns=columns, show="headings", height=8)
        ui_w.configure_columns(self.res_tree, {
            "status": ("状态", 70, "center"),
            "name": ("剧名", 230, "w"),
            "have": ("本地", 70, "center"),
            "latest": ("源最新", 80, "center"),
            "new": ("新增集", 60, "center"),
            "message": ("说明", 400, "w"),
        }, stretch=("name", "message"))
        res_scroll = ttk.Scrollbar(res_body, orient="vertical", command=self.res_tree.yview)
        self.res_tree.configure(yscrollcommand=res_scroll.set)
        self.res_tree.pack(side="left", fill="both", expand=True)
        res_scroll.pack(side="right", fill="y")
        ui_w.paint_tree_tags(self.res_tree)
        # 空态浮层：开在一趟都没跑过的时候，表格区是一整片白，看着像界面坏了。
        # 用 place 叠在表格上（不占 pack 空间，不影响表格自己的滚动），
        # 底色跟随表格的 SURFACE，避免出现米色补丁。
        self.res_empty = ui_w.empty_state(
            res_body, "这一轮还没有结果",
            "点「开始追更」或「只检查」后，这里会逐部列出结果",
            icon=40, bg=ui_theme.SURFACE)

        log_frame, log_body = ui_w.section(paned, "实时日志", padding=(8, 6))
        self.log_text = ui_theme.text_widget(log_body, height=10, wrap="none",
                                             font=(ui_theme.FONT_MONO, 9))
        log_scroll = ttk.Scrollbar(log_body, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set, state="disabled")
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")
        self.log_empty = ui_w.empty_state(
            log_body, "还没有日志输出", "开始追更后，检查与下载过程会实时出现在这里",
            icon=36, bg=ui_theme.SURFACE)
        # 日志文件已存在就先按"有内容"处理，等 _tail_log 真读到空再放浮层
        if core.latest_log_path() is None:
            self.log_empty.place(relx=0.5, rely=0.45, anchor="center")

        self.mon_paned = paned
        self._mon_log_frame = log_frame
        paned.add(res_frame, weight=3)
        paned.add(log_frame, weight=2)
        # v1.15.6：150% 下两块请求高度都超过可用高度，paned 按比例把"后面那块"
        # 压到只剩两行（实测日志框 45px）。ttk 的 pane 没有 minsize，只能自己算 sash。
        # 三处都绑：paned 自己尺寸变、两块内容变（表格/日志长起来）都会影响比例。
        for _w in (paned, res_frame, log_frame):
            _w.bind("<Configure>", lambda _e: self._fit_monitor_panes(), add="+")
        for _ms in (240, 900, 1800):
            self.root.after(_ms, self._fit_monitor_panes)

    def _fit_monitor_panes(self) -> None:
        """「实时日志」至少留 5 行高，别让它变成一条缝（用户拖过就尊重用户）。"""
        paned = getattr(self, "mon_paned", None)
        logf = getattr(self, "_mon_log_frame", None)
        if paned is None or logf is None:
            return
        try:
            total = int(paned.winfo_height())
            if total <= 60:
                return
            floor = ui_theme.px(self.root, 112)          # 日志至少 4 行
            res_floor = ui_theme.px(self.root, 104)
            if total < floor + res_floor + 16:
                return                                   # 窗口太矮，别硬掰
            if int(logf.winfo_height()) >= floor:
                return
            paned.sashpos(0, max(res_floor, total - floor))
        except Exception:  # noqa: BLE001
            return

    # ---------------------------------------------------------------- 历史页
    def _build_history_tab(self) -> None:
        page = self.tab_history
        paned = ttk.PanedWindow(page, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left_card, left = ui_w.section(paned, padding=(8, 6))
        columns = ("time", "mode", "total", "updated", "new", "failed")
        self.hist_tree = ttk.Treeview(left, columns=columns, show="headings", selectmode="browse")
        ui_w.configure_columns(self.hist_tree, {
            "time": ("开始时间", 150, "w"),
            "mode": ("模式", 90, "w"),
            "total": ("检查", 60, "center"),
            "updated": ("更新", 60, "center"),
            "new": ("新增集", 70, "center"),
            "failed": ("失败", 60, "center"),
        }, stretch=("time",))
        hist_scroll = ttk.Scrollbar(left, orient="vertical", command=self.hist_tree.yview)
        self.hist_tree.configure(yscrollcommand=hist_scroll.set)
        self.hist_tree.pack(side="left", fill="both", expand=True)
        hist_scroll.pack(side="right", fill="y")
        self.hist_tree.bind("<<TreeviewSelect>>", lambda e: self.show_run_detail())
        self.hist_empty = ui_w.empty_state(
            left, "还没有运行记录", "跑过一次「开始追更」或「只检查」后，这里会留下每轮的结果",
            icon=40, bg=ui_theme.SURFACE)

        right_card, right = ui_w.section(paned, "这次运行的明细", padding=(8, 6))
        # 明细正文原来用 ttk.LabelFrame + 手写 #fbfbfd，clam 下标题压边框、
        # 底色也和其它文本区不一致，统一走 theme 的只读文本件
        self.detail_text = ui_theme.text_widget(right, height=10, wrap="word",
                                                font=(ui_theme.FONT_UI, ui_theme.SIZE_SMALL))
        det_scroll = ttk.Scrollbar(right, orient="vertical", command=self.detail_text.yview)
        self.detail_text.configure(yscrollcommand=det_scroll.set, state="disabled")
        self.detail_text.pack(side="left", fill="both", expand=True)
        det_scroll.pack(side="right", fill="y")

        paned.add(left_card, weight=2)
        paned.add(right_card, weight=3)
        self.runs_cache: list[dict] = []

    # ---------------------------------------------------------------- 媒体库
    def _build_library_tab(self) -> None:
        """媒体库页：只读索引 + 手动扫描。任何操作都不改磁盘上的文件。

        版式照设计稿：一条筛选行（内嵌放大镜的搜索框 + 格式 + 视图 + 排序，
        右侧是「共 N 部 · 按…排序」），一整张表，表下一条索引摘要。

        「打开文件 / 打开所在目录」从页面上撤了 —— 它们和编辑删除一样走行右键
        （见 `_bind_row_menu` 的 lib 分支），页面上只留"把索引弄干净"的两件事：
        扫描索引、补齐时长。按钮做成 Ghost 小字，不跟筛选抢位置。
        """
        page = self.tab_library
        self._lib_conn_obj = None
        self._lib_scanning = False
        self._lib_refresh_job = None
        self._lib_loaded_once = False
        # iid → 该行代表的成片路径。表格最后一列只显示目录名（设计稿是「山海烬」
        # 这样的目录，不是一整条 F:\... 路径），所以路径要单独存一份，
        # 右键菜单的"打开/定位/复制"都从这里取。
        self._lib_paths: dict[str, str] = {}

        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, ui_theme.px(page, 8)))

        # 右段先 pack：固定宽度先占位，左段（搜索框）随后占剩余空间
        self.lib_total_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.lib_total_var, style="Hint.TLabel").pack(
            side="right", padx=(ui_theme.px(page, 8), 0))
        self.btn_lib_probe = ttk.Button(bar, text="补齐时长", style="Ghost.TButton",
                                        command=self.probe_library_async)
        self.btn_lib_probe.pack(side="right")
        self.btn_lib_scan = ttk.Button(bar, text="扫描索引", style="Ghost.TButton",
                                       command=self.scan_library_async)
        self.btn_lib_scan.pack(side="right", padx=(0, ui_theme.px(page, 4)))

        # 左段：搜索框（放大镜内嵌，占位文字走 Label，不污染变量）
        self.lib_search = tk.StringVar()
        search = ui_w.search_box(bar, self.lib_search, placeholder="搜索剧名、路径、来源",
                                 width=26)
        search.pack(side="left")
        self.lib_search.trace_add("write", lambda *_: self._schedule_lib_refresh())

        # 格式：值每次刷新时按库里真实出现过的扩展名重填（第一项=不筛）
        self.lib_ext = tk.StringVar(value=ALL_EXT_LABEL)
        self.lib_ext_box = ttk.Combobox(bar, textvariable=self.lib_ext, width=10,
                                        state="readonly", values=(ALL_EXT_LABEL,))
        self.lib_ext_box.pack(side="left", padx=(ui_theme.px(page, 8), 0))
        self.lib_ext_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_library())

        # 状态/视图：全部 / 缺失文件 / 疑似重复
        self.lib_view = tk.StringVar(value=LIB_VIEW_ALL)
        self.lib_view_box = ttk.Combobox(bar, textvariable=self.lib_view, width=9,
                                         state="readonly",
                                         values=(LIB_VIEW_ALL, "缺失文件", "疑似重复"))
        self.lib_view_box.pack(side="left", padx=(ui_theme.px(page, 6), 0))
        self.lib_view_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_library())

        # 排序：设计稿是「… 标题 ↑」一颗下拉；表头也仍可点（老习惯保留，
        # 点表头会把下拉文字同步过去，两处不会各说各话）
        self.lib_sort_var = tk.StringVar(value=LIB_SORT_ITEMS[0][0])
        self.lib_sort_box = ttk.Combobox(bar, textvariable=self.lib_sort_var, width=9,
                                         state="readonly",
                                         values=tuple(k for k, _ in LIB_SORT_ITEMS))
        self.lib_sort_box.pack(side="left", padx=(ui_theme.px(page, 6), 0))
        self.lib_sort_box.bind("<<ComboboxSelected>>", lambda e: self._lib_sort_from_box())

        # 页脚先 pack（固定高度的行要在 expand 容器之前占位）
        foot, self.lib_hint_var, self.lib_shown_var = ui_w.footer(page)
        foot.pack(side="bottom", fill="x", pady=(ui_theme.px(page, 8), 0))
        self.lib_hint_var.set(
            "还没扫描过：点右侧「扫描索引」建立索引（只读磁盘，不改动任何文件）")

        card, frame = ui_w.section(page, padding=(ui_theme.px(page, 8), ui_theme.px(page, 4)))
        card.pack(fill="both", expand=True)
        # 列定义放实例上：排序要在表头文字后面加箭头，得能重画
        self._lib_cols = {
            "title": ("剧名", 250, "w"),
            "season": ("季", 44, "center"),
            "have": ("本地", 60, "center"),
            "files": ("文件", 60, "center"),
            "duration": ("时长", 90, "center"),
            "res": ("分辨率", 92, "center"),
            "state": ("状态", 88, "w"),
            "path": ("目录", 240, "w"),
        }
        self._lib_sort = ("title", False)
        columns = tuple(self._lib_cols)
        self.lib_tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        for key, (text, width, anchor) in self._lib_cols.items():
            # heading 的对齐要跟着列的 anchor 走，否则左对齐的剧名列表头会飘到中间，
            # 和下面的数据错开半个列宽
            self.lib_tree.heading(key, text=text, anchor=anchor,
                                  command=lambda k=key: self.sort_library(k))
            self.lib_tree.column(key, width=ui_theme.px(frame, width), anchor=anchor,
                                 stretch=(key in ("title", "path")))
        lib_scroll = ttk.Scrollbar(frame, orient="vertical", command=self.lib_tree.yview)
        self.lib_tree.configure(yscrollcommand=lib_scroll.set)
        self.lib_tree.pack(side="left", fill="both", expand=True)
        lib_scroll.pack(side="right", fill="y")
        self.lib_tree.tag_configure("missing", foreground=ui_theme.DANGER)
        self.lib_tree.tag_configure("dup", foreground=ui_theme.WARN)
        self.lib_tree.tag_configure("off", foreground=ui_theme.INK_DIM)
        self.lib_tree.bind("<Double-1>", lambda e: self.open_lib_file())
        self._bind_row_menu(self.lib_tree, "lib")
        self.lib_empty = ui_w.empty_state(
            frame, "媒体库里还没有内容",
            "点「扫描索引」建立索引（只读磁盘，不改动任何文件）",
            icon=40, bg=ui_theme.SURFACE)

    # ---------------------------------------------------------- 媒体库：排序小件
    def _lib_sort_from_box(self) -> None:
        """下拉选了「标题 ↓」这种，换成 (列, 是否降序) 再刷新。"""
        text = self.lib_sort_var.get()
        col, desc = LIB_SORT_OF_LABEL.get(text, ("title", False))
        self._lib_sort = (col, desc)
        self.refresh_library()

    def _lib_sort_name(self) -> str:
        col, desc = getattr(self, "_lib_sort", ("title", False))
        name = LIB_COL_NAME.get(col, "标题")
        return f"按{name}{'降序' if desc else '升序'}"

    def _lib_conn(self):
        if self._lib_conn_obj is None:
            self._lib_conn_obj = db_lib.open_db()
        return self._lib_conn_obj

    def _on_tab_changed(self, _event=None) -> None:
        with contextlib.suppress(Exception):
            sel = self.nb.select()
            if sel == str(self.tab_overview):
                # 总览每次切进来都刷（数字变化才是它的意义），不做"只第一次"限制
                self._ov_at = 0.0
                self.refresh_overview()
            elif sel == str(self.tab_library) and not self._lib_loaded_once:
                self._lib_loaded_once = True
                self.refresh_library()
            elif sel == str(self.tab_source) and not self._src_loaded_once:
                self._src_loaded_once = True
                self.refresh_sources()
            elif sel == str(self.tab_rule) and not self._rule_loaded_once:
                self._rule_loaded_once = True
                self.refresh_rules()
            elif sel == str(self.tab_task) and not self._task_loaded_once:
                self._task_loaded_once = True
                self.refresh_tasks()
                self.refresh_activity()

    def _scroll_page(self, outer) -> ttk.Frame:
        """把整页做成纵向可滚，返回承载内容的 Frame。

        为什么要这个：150% 缩放下同一个窗口只相当于 96dpi 的 2/3 逻辑像素，
        而任务页（两行工具栏 + 任务表 + 阶段事件表）固定需求就有 1213px。
        以前是"谁后 pack 谁被压扁"：阶段事件表只剩 45px，150% 下连 1px 都分不到。
        现在每块按自己的高度排，装不下的用滚轮/右侧滚动条看，谁也不压谁。
        """
        canvas = tk.Canvas(outer, background=ui_theme.CANVAS, highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        # 滚动条先 pack：canvas 带 expand 会把剩余空间全吃掉，后 pack 的条宽度变 0
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        # 右侧留一条缝：卡片/表格贴到画布边缘时，右框线正好压在被滚动条吃掉的那 1px 上，
        # 150% 下看着就是"卡片被切了一刀"。留 6px 呼吸位，边框和末列都完整。
        page = ttk.Frame(canvas, padding=(0, 0, ui_theme.px(outer, 6), 0))
        page_win = canvas.create_window((0, 0), window=page, anchor="nw")

        def _sync_bar() -> None:
            """放得下就把滚动条收起来：一屏装得完的页面不该挂条空滚动条。"""
            try:
                need = page.winfo_reqheight() > canvas.winfo_height() + 2
            except tk.TclError:
                return
            if need and not vbar.winfo_ismapped():
                vbar.pack(side="right", fill="y", before=canvas)
            elif not need and vbar.winfo_ismapped():
                vbar.pack_forget()

        def _on_page_conf(_e=None) -> None:
            with contextlib.suppress(tk.TclError):
                canvas.configure(scrollregion=canvas.bbox("all"))
            _sync_bar()

        def _on_canvas_conf(e) -> None:
            with contextlib.suppress(tk.TclError):
                canvas.itemconfigure(page_win, width=e.width)
            _sync_bar()

        page.bind("<Configure>", _on_page_conf)
        canvas.bind("<Configure>", _on_canvas_conf)
        if not hasattr(self, "_scroll_pages"):
            self._scroll_pages: list[tuple] = []
            # 只挂一次：同一个函数 bind_all 多次，一次滚轮会被调用多次、滚两格
            canvas.bind_all("<MouseWheel>", self._on_page_wheel, add="+")
        self._scroll_pages.append((canvas, page))
        return page

    def _on_page_wheel(self, event) -> None:
        """可滚页的滚轮：只有指针真落在这一页里、且这一页确实放不下时才滚。

        指针停在任务表/事件表上时先让表格自己滚（它们各自有滚动条），
        表格到头了才把滚轮交给整页——不然一处滚两处一起动。
        """
        for canvas, page in getattr(self, "_scroll_pages", ()):
            try:
                if not canvas.winfo_ismapped():
                    continue
                if canvas.winfo_height() >= page.winfo_reqheight():
                    continue                # 一屏放得下，不抢滚轮
                cx, cy = canvas.winfo_rootx(), canvas.winfo_rooty()
                mx, my = canvas.winfo_pointerxy()
                if not (cx <= mx <= cx + canvas.winfo_width()
                        and cy <= my <= cy + canvas.winfo_height()):
                    continue
                w = getattr(event, "widget", None)
                if w is not None and str(w.winfo_class()) in ("Treeview", "Text", "Listbox"):
                    first, last = w.yview()
                    if event.delta > 0 and first > 0.0:
                        continue            # 表格还没滚到顶，先让它滚
                    if event.delta < 0 and last < 1.0:
                        continue            # 表格还没滚到底
            except tk.TclError:
                continue
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return

    # ---------------------------------------------------------------- 任务页（P4）
    def _build_task_tab(self) -> None:
        """任务页：一轮追更 = 一个 run 任务，每部剧 = 它的子任务。

        只读索引库（`task` / `task_event` / `activity_log`），不改任何文件。
        """
        page = self._scroll_page(self.tab_task)
        self._task_loaded_once = False
        self._task_rows: dict[str, dict] = {}
        self._task_conn_obj = None
        self._task_sel = ""

        bar, inner = ui_w.toolbar(page)
        bar.pack(fill="x")
        # 这一页有八个按钮，1180 宽一行放不下——v1.9.0 加「库体检」后右侧三个直接被裁掉半个。
        # 拆两行：第一行是"看一眼"的（刷新/人工处理/刷新日志/库体检），
        # 第二行才是"会动东西"的（重试、取消、受管文件、恢复、备份）。功能一个没少，也不藏进下拉。
        self._tool_button(inner, "刷新", "scan", self.refresh_tasks).pack(side="left")
        self._tool_button(inner, "人工处理", "info", self.show_recovery).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        self._tool_button(inner, "刷新日志", "clock", self.refresh_activity).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        # 库体检：拿清单和磁盘上真实成片逐个对一遍。只读，不动文件。
        # 放在任务页是因为它和"需要人工处理"是同一类事——先看清哪里不对，再决定动不动。
        ui_w.group_sep(inner, padx=ui_theme.px(page, 8))
        self.btn_audit = self._tool_button(inner, "库体检", "info", self.audit_library_async)
        self.btn_audit.pack(side="left")
        self._auditing = False
        # P5：备份入口和"需要人工处理的文件"是同一类事（数据安全），放第一行右端
        self._tool_button(inner, "备份索引", "folder", self.backup_index).pack(side="right")
        self._tool_button(inner, "恢复备份", "clock", self.restore_index).pack(
            side="right", padx=(0, ui_theme.px(page, 8)))
        self._tool_button(inner, "受管文件", "folder", self.show_managed).pack(
            side="right", padx=(0, ui_theme.px(page, 8)))

        row2 = tk.Frame(bar, background=ui_theme.SURFACE)
        row2.pack(fill="x", padx=ui_theme.px(page, 16), pady=(0, ui_theme.px(page, 6)))
        # 选中一条子任务 → 只重跑那一部剧；整轮要停就点「取消这轮」（和运行监控的停止是同一动作）
        self.btn_task_retry = self._tool_button(row2, "重试选中", "play",
                                                self.retry_selected_task)
        self.btn_task_retry.pack(side="left")
        # 取消用危险样式：它会让这一轮停下来，不能和"重试"长得一样
        self.btn_task_cancel = self._tool_button(
            row2, "取消这轮", "stop", self.cancel_current_run,
            style="Stop.TButton", color="danger")
        self.btn_task_cancel.pack(side="left", padx=(ui_theme.px(page, 6), 0))
        # 任务页也要有"为什么"：选中一行点这里，看分类 + 原因 + 下一步 + 日志尾巴
        self.btn_task_detail = self._tool_button(row2, "详情 / 日志", "info",
                                                 self.detail_selected_task)
        self.btn_task_detail.pack(side="left", padx=(ui_theme.px(page, 6), 0))

        # 说明文字原来塞在工具栏左段尾巴上，窗口一窄就把按钮挤变形，挪到页脚。
        # 用 side="bottom" 且必须在两个 expand 容器之前 pack：pack 按调用顺序
        # 分配空间，后 pack 的固定高度控件会被 expand 兄弟压成 0~1 像素。
        foot, self.task_hint_var, self.task_shown_var = ui_w.footer(page)
        self.task_hint_var.set(
            "每轮运行、每条剧的状态与阶段都记在这里；任务只描述过程，不替代磁盘上的文件。")
        self._audit_line = ""      # 最近一次体检的结论，任务库刷新时优先显示它
        foot.pack(side="bottom", fill="x", pady=(ui_theme.px(page, 8), 0))

        # 筛选栏：状态 + 剧名。总览卡点进来时会预置成「失败待处理」，
        # 所以这里必须真的能把列表缩到那几条失败上（以前只能滚 200 行自己找）
        fbar = ttk.Frame(page)
        fbar.pack(fill="x", pady=(0, ui_theme.px(page, 6)))
        ttk.Label(fbar, text="状态", style="Hint.TLabel").pack(side="left")
        self._task_filter_state = tk.StringVar(value=TASK_FILTER_ALL)
        self._task_filter_box = ttk.Combobox(
            fbar, textvariable=self._task_filter_state, width=10, state="readonly",
            values=TASK_FILTERS)
        self._task_filter_box.pack(side="left", padx=(4, ui_theme.px(page, 10)))
        self._task_filter_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_tasks())
        ttk.Label(fbar, text="剧名", style="Hint.TLabel").pack(side="left")
        self._task_filter_kw = tk.StringVar()
        tkw = ttk.Entry(fbar, textvariable=self._task_filter_kw, width=18)
        tkw.pack(side="left", padx=(4, 6))
        # 输入即筛（防抖 200ms），不必回车
        self._task_filter_kw.trace_add("write", lambda *_: self._schedule_task_refresh())
        self._task_fail_var = tk.StringVar(value="")
        ttk.Label(fbar, textvariable=self._task_fail_var,
                  style="Hint.TLabel").pack(side="right")

        card, frame = ui_w.section(page, padding=(8, 6))
        # 任务表按"请求高度"占位（8 行），剩下全部给下面的「阶段事件」：
        # 两个都 expand 时各分走一半，事件页只剩 104px（实测被裁 237px）。
        card.pack(fill="both", expand=False, pady=(0, 0))
        columns = ("status", "type", "title", "progress", "started", "note")
        self.task_tree = ttk.Treeview(frame, columns=columns, show="headings",
                                      selectmode="browse", height=8)
        ui_w.configure_columns(self.task_tree, {
            "status": ("状态", 84, "center"),
            "type": ("范围", 58, "center"),
            "title": ("剧名 / 一轮", 250, "w"),
            "progress": ("进度", 60, "center"),
            "started": ("开始", 132, "center"),
            "note": ("说明", 330, "w"),
        }, stretch=("title", "note"))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.task_tree.yview)
        self.task_tree.configure(yscrollcommand=scroll.set)
        self.task_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        # 只有"出错/要人管"才染色，完成行保持墨黑——整屏绿字读不出哪条是问题
        self.task_tree.tag_configure("failed", foreground=ui_theme.DANGER)
        self.task_tree.tag_configure("attention", foreground=ui_theme.WARN)
        self.task_tree.bind("<<TreeviewSelect>>", lambda e: self._show_task_detail())
        self.task_empty = ui_w.empty_state(
            frame, "还没有任务记录", "跑一轮「开始追更」后，每部剧的阶段都会记在这里",
            icon=40, bg=ui_theme.SURFACE)

        self.task_nb = ttk.Notebook(page, style="Sub.TNotebook")
        self.task_nb.pack(fill="both", expand=True, pady=(ui_theme.px(page, 8), 0))

        ev_page = ttk.Frame(self.task_nb, padding=(0, 4))
        self.task_nb.add(ev_page, text="阶段事件")
        ev_card, ev_frame = ui_w.section(ev_page, padding=(8, 6))
        ev_card.pack(fill="both", expand=True)
        self.ev_tree = ttk.Treeview(ev_frame, columns=("seq", "time", "type", "message"),
                                    show="headings", selectmode="browse", height=6)
        ui_w.configure_columns(self.ev_tree, {
            "seq": ("#", 40, "center"),
            "time": ("时间", 132, "center"),
            "type": ("阶段", 120, "w"),
            "message": ("说明", 640, "w"),
        }, stretch=("message",))
        ev_scroll = ttk.Scrollbar(ev_frame, orient="vertical", command=self.ev_tree.yview)
        self.ev_tree.configure(yscrollcommand=ev_scroll.set)
        self.ev_tree.pack(side="left", fill="both", expand=True)
        ev_scroll.pack(side="right", fill="y")
        self.ev_empty = ui_w.empty_state(
            ev_frame, "选中一条任务看它的阶段", "上面表格里点一行，这里会显示它的每次状态变化",
            icon=32, bg=ui_theme.SURFACE)
        self.ev_empty.place(relx=0.5, rely=0.45, anchor="center")

        act_page = ttk.Frame(self.task_nb, padding=(0, 4))
        self.task_nb.add(act_page, text="活动日志")
        # 筛选栏：级别 / 类型 / 关键词。默认全都不筛，行为和以前一样（最近 200 条）
        act_bar = ttk.Frame(act_page)
        act_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(act_bar, text="级别", style="Hint.TLabel").pack(side="left")
        self.act_level = tk.StringVar(value=ACT_LEVEL_ALL)
        ttk.Combobox(act_bar, textvariable=self.act_level, width=8, state="readonly",
                     values=tuple(ACT_LEVELS)).pack(side="left", padx=(4, 10))
        ttk.Label(act_bar, text="类型", style="Hint.TLabel").pack(side="left")
        self.act_type = tk.StringVar(value=ACT_TYPE_ALL)
        self.act_type_box = ttk.Combobox(act_bar, textvariable=self.act_type, width=14,
                                         state="readonly", values=(ACT_TYPE_ALL,))
        self.act_type_box.pack(side="left", padx=(4, 10))
        ttk.Label(act_bar, text="关键词", style="Hint.TLabel").pack(side="left")
        self.act_kw = tk.StringVar()
        kw_entry = ttk.Entry(act_bar, textvariable=self.act_kw, width=16)
        kw_entry.pack(side="left", padx=(4, 6))
        kw_entry.bind("<Return>", lambda e: self.refresh_activity())
        ttk.Button(act_bar, text="筛选", command=self.refresh_activity).pack(side="left")

        # 右侧固定段先 pack（和别处一样：先占位，弹性段后放）
        ttk.Button(act_bar, text="清空", command=self.clear_activity_log).pack(side="right")
        ttk.Button(act_bar, text="导出", command=self.export_activity).pack(
            side="right", padx=(0, 6))

        act_card, act_frame = ui_w.section(act_page, padding=(8, 6))
        act_card.pack(fill="both", expand=True)
        self.act_tree = ttk.Treeview(act_frame, columns=("time", "level", "type", "message"),
                                     show="headings", selectmode="browse", height=6)
        ui_w.configure_columns(self.act_tree, {
            "time": ("时间", 132, "center"),
            "level": ("级别", 56, "center"),
            "type": ("类型", 150, "w"),
            "message": ("内容", 600, "w"),
        }, stretch=("message",))
        act_scroll = ttk.Scrollbar(act_frame, orient="vertical", command=self.act_tree.yview)
        self.act_tree.configure(yscrollcommand=act_scroll.set)
        self.act_tree.pack(side="left", fill="both", expand=True)
        act_scroll.pack(side="right", fill="y")
        self.act_tree.tag_configure("warn", foreground=ui_theme.WARN)
        self.act_tree.tag_configure("error", foreground=ui_theme.DANGER)
        self.act_empty = ui_w.empty_state(
            act_frame, "还没有活动记录", "扫描、移动、备份这些操作会以时间顺序记在这里",
            icon=32, bg=ui_theme.SURFACE)

        self.root.after(3000, self._tasks_tick)

    def _tasks_tick(self) -> None:
        """任务页可见时自己刷新：任务在子进程里跑，界面只读库。"""
        try:
            if str(self.nb.select()) == str(self.tab_task):
                self.refresh_tasks()
                with contextlib.suppress(Exception):
                    if self.task_nb.index("current") == 1:
                        self.refresh_activity()
        except Exception:  # noqa: BLE001
            pass
        with contextlib.suppress(Exception):
            self.root.after(2500, self._tasks_tick)

    def _task_conn(self):
        if self._task_conn_obj is None:
            self._task_conn_obj = db_lib.open_db()
        return self._task_conn_obj

    def _task_conn_close(self) -> None:
        """关掉任务页缓存的连接。恢复索引库前必须先关，否则文件被占用写不进去。"""
        obj, self._task_conn_obj = self._task_conn_obj, None
        if obj is not None:
            with contextlib.suppress(Exception):
                obj.close()

    def audit_library_async(self, probe: bool = True) -> None:
        """库体检：清单记着的集数 vs 磁盘上真实成片，只读。

        为什么要后台线程：133 条要挨个起 ffprobe 读时长，快也要几分钟；
        放在界面线程里窗口会假死。probe_duration 已带 CREATE_NO_WINDOW，
        不会像 v1.8.8 前那样一条闪一下黑框。

        `probe=False` 只查结构与体积（秒回），自动测试走这条路。
        """
        if self._auditing:
            return
        self._auditing = True
        self.btn_audit.configure(state="disabled")
        self.task_hint_var.set("正在体检清单与磁盘上的成片…（逐条读时长，可能要一两分钟）")
        cfg = self.cfg

        def work() -> None:
            res = None
            path = None
            err = ""
            try:
                res = audit_engine.audit(cfg, probe=probe)
                text = audit_engine.render(res)
                core.LOG_DIR.mkdir(parents=True, exist_ok=True)
                path = core.LOG_DIR / f"library-audit-{datetime.now():%Y%m%d-%H%M%S}.md"
                path.write_text(text, encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"
            self.root.after(0, lambda: self._on_audit_done(res, err, path))

        threading.Thread(target=work, daemon=True).start()

    def _on_audit_done(self, res, err: str, path) -> None:
        self._auditing = False
        self.btn_audit.configure(state="normal")
        if err or res is None:
            self.task_hint_var.set(f"体检失败：{err}")
            messagebox.showerror(APP_TITLE, f"体检失败：{err}", parent=self.root)
            return
        line = audit_engine.summary_text(res)
        self._audit_line = f"{line} · 报告已存到 logs\\{Path(path).name}"
        self.task_hint_var.set(self._audit_line)
        # 按类别列个计数，点开就能判断要不要动手
        counts: dict[str, int] = {}
        for p in res["problems"]:
            counts[p["kind"]] = counts.get(p["kind"], 0) + 1
        rows = [f"{audit_engine.TITLES.get(k, k)}：{v} 条"
                for k, v in sorted(counts.items(),
                                   key=lambda kv: audit_engine.ORDER.index(kv[0])
                                   if kv[0] in audit_engine.ORDER else 99)]
        detail = [line, ""]
        detail.extend(rows)
        if res["orphans"]:
            detail.append(f"没人认领的成片：{len(res['orphans'])} 个")
        detail.append("")
        detail.append("只读检查，没有改清单、没有动视频。")
        if messagebox.askyesno(APP_TITLE, "\n".join(detail) + "\n\n打开报告看看？",
                               parent=self.root):
            with contextlib.suppress(Exception):
                os.startfile(str(path))

    def _schedule_task_refresh(self) -> None:
        """任务页筛选输入防抖：每敲一个字就重读库没必要，200ms 后再刷。"""
        job = getattr(self, "_task_refresh_job", None)
        if job:
            with contextlib.suppress(Exception):
                self.root.after_cancel(job)
        self._task_refresh_job = self.root.after(200, self.refresh_tasks)

    def _task_row_match(self, row: dict) -> bool:
        """任务页当前筛选：状态档 + 剧名关键词（都在库里的行上判，不查第二次）。"""
        from engine import overview as ov_mod
        state = self._task_filter_state.get() if hasattr(self, "_task_filter_state") else TASK_FILTER_ALL
        status = str(row.get("status") or "")
        if state == "失败待处理" and status not in ov_mod.FAILED_STATUSES:
            return False
        if state == "正在执行" and status not in ov_mod.RUNNING_STATUSES:
            return False
        if state == "等待处理" and status not in ov_mod.WAITING_STATUSES:
            return False
        if state == "已完成" and status != "COMPLETED":
            return False
        kw = (self._task_filter_kw.get() if hasattr(self, "_task_filter_kw") else "").strip().lower()
        if kw:
            hay = f"{row.get('title') or ''} {row.get('status_note') or ''}".lower()
            if kw not in hay:
                return False
        return True

    def refresh_tasks(self) -> None:
        """从库里读最近的任务，按时间倒序铺到列表里。

        底部的"已完成 / 失败"是**历史任务行**的分布（一轮 134 部就是 134 行），
        和总览卡上的"当前 N 条失败待处理"不是一件事，所以这里明确写"历史"，
        并单独给出同一个当前待处理数——三处界面从此只有一个失败数字。
        """
        self._task_refresh_job = None
        try:
            from domain import task as dom_task
            label = dom_task.label
        except Exception:  # noqa: BLE001
            label = lambda s: str(s or "")  # noqa: E731
        try:
            rows = db_lib.list_tasks(self._task_conn(), limit=200)
        except Exception as exc:  # noqa: BLE001
            self.task_hint_var.set(f"读任务库失败：{type(exc).__name__}: {exc}")
            return

        rows_all = rows
        rows = [row for row in rows_all if self._task_row_match(row)]

        self.task_tree.delete(*self.task_tree.get_children())
        self._task_rows.clear()
        for row in rows:
            tid = row["id"]
            self._task_rows[tid] = row
            status = str(row.get("status") or "")
            try:
                pct = f"{round(float(row.get('progress') or 0) * 100)}%"
            except (TypeError, ValueError):
                pct = "-"
            tag = ""
            if status in ("FAILED", "NEEDS_RECOVERY"):
                tag = "failed"
            elif status in ("NEEDS_ATTENTION", "RETRY_WAIT"):
                tag = "attention"
            # COMPLETED 不再挂 "done"：整屏已完成的行染成绿字之后，
            # 反而看不出哪几条在等人工处理（任务页一屏能到 200 行）
            self.task_tree.insert("", "end", iid=tid, values=(
                label(status),
                "一轮" if row.get("task_type") == "run" else "条目",
                row.get("title") or "",
                pct,
                str(row.get("started_at") or "")[11:19] or str(row.get("created_at") or "")[11:19],
                # 说明列也走人话：技术原文（open bolt: timeout）不该摊在界面上，
                # 原文仍留在任务事件与日志里可查
                status_mod.humanize_note(row.get("status_note") or ""),
            ), tags=(tag,) if tag else ())

        # 唯一口径的当前待处理数：和总览卡、运行监控是同一个数字（按条目去重）
        try:
            fails = status_mod.failure_summary(self._task_conn(), self.cfg)
            fail_n = int(fails.get("count") or 0)
            reasons = fails.get("reasons") or {}
            top = max(reasons.items(), key=lambda kv: kv[1]) if reasons else None
        except Exception:  # noqa: BLE001
            fail_n, top = 0, None

        counts = {}
        for row in rows:
            counts[str(row.get("status"))] = counts.get(str(row.get("status")), 0) + 1
        # 行级失败数 vs 条目级待处理数：一行 = 一次任务（同一条目可能跑过几次、
        # 也可能因为换源各跑一次），所以 8 行「失败」只对应 5 条条目。页脚必须把
        # 这层关系写出来，否则用户会问"到底 5 还是 8"。
        fail_rows = sum(v for k, v in counts.items() if k in status_mod.FAILED_STATUSES)
        if rows:
            bits = "，".join(f"{label(k)} {v}" for k, v in sorted(counts.items()))
            scope = (f"筛出 {len(rows)}/{len(rows_all)}　·　"
                     if len(rows) != len(rows_all) else "")
            with contextlib.suppress(Exception):
                if fail_rows:
                    self.task_shown_var.set(
                        f"{scope}近 200 行：失败 {fail_rows} 行 → 按条目去重 "
                        f"{fail_n} 条待处理（同一条目多次失败算 1 条）")
                else:
                    self.task_shown_var.set(f"{scope}近 200 行：{bits}")
        else:
            with contextlib.suppress(Exception):
                self.task_shown_var.set(
                    f"筛出 0/{len(rows_all)} 条" if rows_all else "")
        with contextlib.suppress(Exception):
            self._task_fail_var.set(
                f"当前 {fail_n} 条失败待处理" + (f"（多为：{top[0]}）" if top and fail_n else "")
                if fail_n else "当前没有失败待处理")
        # 状态栏那一句话是共用的：任务库每隔几秒刷新一次，会把刚跑完的体检结论直接顶掉
        # （实测：点完「库体检」，状态栏闪一下就变回「最近 N 条任务」）。
        # 体检结论比"最近 N 条任务"更该占着，刷新到它时优先写它；体检进行中也不抢。
        if getattr(self, "_auditing", False):
            pass
        elif getattr(self, "_audit_line", ""):
            self.task_hint_var.set(self._audit_line)
        elif rows_all:
            self.task_hint_var.set(
                f"最近 {len(rows_all)} 条任务（历史上限 200）　·　"
                f"当前 {fail_n} 条失败待处理（按条目去重）　·　"
                "任务只描述过程，不替代磁盘上的文件")
        else:
            self.task_hint_var.set("还没有任务记录：跑一次追更（或只检查）就会出现。")
        self._toggle_overlay(getattr(self, "task_empty", None), not rows)
        if self._task_sel and self._task_sel in self._task_rows:
            with contextlib.suppress(Exception):
                self.task_tree.selection_set(self._task_sel)
        elif self.task_tree.get_children():
            # 没有历史选择就默认选最新一条：不然「阶段事件」一直是空的，看不到任何东西
            first = self.task_tree.get_children()[0]
            self.task_tree.selection_set(first)
            self._task_sel = str(first)
        self._show_task_detail()

    def retry_selected_task(self) -> None:
        """只重跑当前选中的那一条（子任务行按它的 item_id 定位）。

        不重跑整轮：一轮 134 部，为了补一部的失败再排一遍没有意义。
        重跑走的是和主界面「开始追更」同一条链路（`--item <id>`），不是另一套逻辑。
        """
        sel = self.task_tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "先在列表里选中一条条目任务。")
            return
        row = self._task_rows.get(str(sel[0])) or {}
        if str(row.get("task_type")) != "item":
            messagebox.showinfo(APP_TITLE, "「一轮」是整轮汇总，不能单条重试。\n"
                                          "请选中标着「条目」的那一行。")
            return
        item_id = str(row.get("item_id") or "")
        if not item_id:
            messagebox.showinfo(APP_TITLE, "这一条没有关联的剧（可能是旧记录），没法重试。")
            return
        item = next((i for i in self.cfg["items"] if str(i.get("id")) == item_id), None)
        if item is None:
            messagebox.showinfo(APP_TITLE, "这部剧已经不在追更清单里了，重试没有目标。")
            return
        name = item.get("name") or item.get("title") or item_id
        if core.running_pid():
            messagebox.showinfo(APP_TITLE, "已经有任务在跑，等它结束再重试。")
            return
        if not messagebox.askyesno(APP_TITLE,
                                   f"只重跑这一部：《{name}》\n\n"
                                   "会先检查、有新集就下载并合并到原成片；"
                                   "没有新集就只更新状态。继续？"):
            return
        self.start_task(check_only=False, only_id=item_id)

    def cancel_current_run(self) -> None:
        """任务页的「取消这轮」：和运行监控里的「停止」是同一个动作，只是入口不同。"""
        self.stop_task()

    def _show_task_detail(self) -> None:
        """把选中任务的阶段事件铺出来。"""
        sel = self.task_tree.selection()
        self.ev_tree.delete(*self.ev_tree.get_children())
        if not sel:
            self._toggle_overlay(getattr(self, "ev_empty", None), True)
            return
        tid = str(sel[0])
        self._task_sel = tid
        try:
            events = db_lib.list_task_events(self._task_conn(), tid, limit=200)
        except Exception as exc:  # noqa: BLE001
            self.task_hint_var.set(f"读任务事件失败：{type(exc).__name__}: {exc}")
            return
        for ev in events:
            self.ev_tree.insert("", "end", values=(
                ev.get("seq"),
                str(ev.get("created_at") or "")[11:19],
                ev.get("event_type") or "",
                ev.get("message") or "",
            ))
        self._toggle_overlay(getattr(self, "ev_empty", None), not events)

    def detail_selected_task(self) -> None:
        """任务页的「详情 / 日志」：选中那条任务为什么失败、下一步干什么、日志在哪。"""
        sel = self.task_tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "先在任务列表里选一行，再看详情。")
            return
        tid = str(sel[0])
        row: dict = {}
        with contextlib.suppress(Exception):
            for r in db_lib.list_tasks(self._task_conn(), limit=200):
                if str(r.get("id") or "") == tid:
                    row = dict(r)
                    break
        raw = str(row.get("status_note") or row.get("status") or "")
        extra_lines = []
        with contextlib.suppress(Exception):
            for ev in db_lib.list_task_events(self._task_conn(), tid, limit=8):
                extra_lines.append(f"{ev.get('event_type') or ''} · {ev.get('message') or ''}")
        self.show_detail(subject=f"任务 · {row.get('title') or tid}", raw=raw,
                         extra="\n".join(extra_lines), title="任务详情 / 日志")

    def refresh_activity(self) -> None:
        self.act_tree.delete(*self.act_tree.get_children())
        try:
            conn = self._task_conn()
        except Exception as exc:  # noqa: BLE001
            self.task_hint_var.set(f"读活动日志失败：{type(exc).__name__}: {exc}")
            return
        level = ACT_LEVELS.get(self.act_level.get(), "")
        # 类型下拉按库里真实出现过的类型重填；选中的类型若已经没了就回落"全部"
        etype = "" if self.act_type.get() == ACT_TYPE_ALL else self.act_type.get()
        try:
            types = db_lib.activity_types(conn)
        except Exception:  # noqa: BLE001
            types = []
        self.act_type_box.configure(values=(ACT_TYPE_ALL,) + tuple(types))
        if etype and etype not in types:
            self.act_type.set(ACT_TYPE_ALL)
            etype = ""
        kw = self.act_kw.get().strip()
        try:
            rows = db_lib.list_activity(conn, limit=ACT_LIMIT, level=level,
                                        event_type=etype, keyword=kw)
        except Exception as exc:  # noqa: BLE001
            self.task_hint_var.set(f"读活动日志失败：{type(exc).__name__}: {exc}")
            return
        for row in rows:
            level_v = str(row.get("level") or "")
            self.act_tree.insert("", "end", values=(
                str(row.get("created_at") or "")[11:19],
                level_v,
                row.get("event_type") or "",
                row.get("message") or "",
            ), tags=(level_v,) if level_v in ("warn", "error") else ())
        self._toggle_overlay(getattr(self, "act_empty", None), not rows)
        if rows and (level or etype or kw):
            self.task_hint_var.set(f"活动日志：按条件筛出 {len(rows)} 条")

    def export_activity(self) -> None:
        """把当前筛选结果导成纯文本。本地写文件，不上传。"""
        try:
            conn = self._task_conn()
            rows = db_lib.list_activity(
                conn, limit=ACT_LIMIT,
                level=ACT_LEVELS.get(self.act_level.get(), ""),
                event_type="" if self.act_type.get() == ACT_TYPE_ALL else self.act_type.get(),
                keyword=self.act_kw.get().strip())
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读活动日志失败：{exc}", parent=self.root)
            return
        if not rows:
            messagebox.showinfo(APP_TITLE, "当前没有可导出的记录。", parent=self.root)
            return
        from engine import activity as act_mod
        init_dir = Path(core.LOG_DIR)
        with contextlib.suppress(OSError):
            init_dir.mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(
            parent=self.root, title="导出活动日志", defaultextension=".txt",
            initialdir=str(init_dir), initialfile=act_mod.default_name(),
            filetypes=[("文本文件", "*.txt"), ("全部文件", "*.*")])
        if not path:
            return
        try:
            info = act_mod.export_text(rows, path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"导出失败：{exc}", parent=self.root)
            return
        self._ui_log(f"[活动] 导出 {info['count']} 条 → {info['path']}")
        messagebox.showinfo(APP_TITLE, f"已导出 {info['count']} 条到：\n{info['path']}",
                            parent=self.root)

    def clear_activity_log(self) -> None:
        """清空活动日志：先把全部记录导出到 logs 再删，保证线索不丢。"""
        try:
            conn = self._task_conn()
            rows = db_lib.list_activity(conn, limit=100000)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读活动日志失败：{exc}", parent=self.root)
            return
        if not rows:
            messagebox.showinfo(APP_TITLE, "活动日志已经是空的。", parent=self.root)
            return
        if not messagebox.askyesno(
                APP_TITLE,
                f"清空库里的 {len(rows)} 条活动记录？\n"
                f"会先把全部记录导出到 logs 目录（activity-before-clear-*.txt），"
                "然后才删。媒体文件、清单、任务记录都不受影响。",
                parent=self.root):
            return
        from engine import activity as act_mod
        path = Path(core.LOG_DIR) / act_mod.default_name("activity-before-clear")
        try:
            info = act_mod.export_text(rows, path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                APP_TITLE, f"先导出失败，为了不丢线索就不清空了：{exc}", parent=self.root)
            return
        try:
            n = db_lib.clear_activity(conn)
            db_lib.append_activity(
                conn, "info", "activity_cleared",
                f"活动日志已清空 {n} 条，清空前已导出到 {Path(info['path']).name}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"清空失败：{exc}", parent=self.root)
            return
        self.refresh_activity()
        self.refresh_tasks()
        self._ui_log(f"[活动] 清空 {n} 条，导出留档 → {info['path']}")
        messagebox.showinfo(
            APP_TITLE,
            f"已清空 {n} 条活动记录。清空前的记录都在：\n{info['path']}",
            parent=self.root)

    def show_recovery(self) -> None:
        """上次没走完的文件替换：在这里看依据、并把每条账落定。"""
        try:
            rows = recovery_mod.listing()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取文件操作记录失败：{exc}", parent=self.root)
            return
        if not rows:
            messagebox.showinfo(APP_TITLE, "没有需要人工确认的文件操作。", parent=self.root)
            return
        RecoveryDialog(self)

    # ---------------------------------------------------------------- 备份（P5）
    def backup_index(self) -> None:
        """备份索引库与清单。媒体文件不在备份范围内，弹窗里写清楚。

        用 SQLite 的 Backup API，不需要先关掉界面或停掉引擎。
        """
        try:
            from engine import backup as bk_mod
            info = bk_mod.backup_database(db_lib.DB_PATH, core.TOOL_DIR)
            json_files = bk_mod.backup_json(core.TOOL_DIR)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"备份失败：{exc}", parent=self.root)
            return
        if not info.get("path"):
            messagebox.showinfo(APP_TITLE, info.get("skipped") or "没有可备份的索引库。",
                                parent=self.root)
            return
        size_mb = float(info.get("bytes") or 0) / 1024 / 1024
        messagebox.showinfo(
            APP_TITLE,
            f"已备份索引库（{size_mb:.2f} MB）与清单 {len(json_files)} 个文件：\n"
            f"{Path(str(info['path'])).parent}\n\n"
            f"现有备份 {info.get('kept', 0)} 份（超过 "
            f"{bk_mod.KEEP_BACKUPS} 份会自动清旧）。\n\n"
            + bk_mod.describe_policy(core.TOOL_DIR),
            parent=self.root)
        self._ui_log(f"[备份] 索引库 → {info['path']}，清单 {len(json_files)} 个")

    # ---------------------------------------------------------------- 受管清单（P5）
    def show_managed(self) -> None:
        """受管文件清单：谁能被覆盖由它决定，所以能看、能摘失效记录，但不能在这里删文件。"""
        try:
            from engine import managed as managed_mod
            info = managed_mod.audit()
            plan = managed_mod.plan_cleanup()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取受管清单失败：{exc}", parent=self.root)
            return

        win = tk.Toplevel(self.root)
        win.title("受管文件清单")
        win.transient(self.root)
        center_window(win, 860, 520, self.root)

        head = ttk.Frame(win, padding=(12, 10))
        head.pack(fill="x")
        kinds = "、".join(f"{k} {v}" for k, v in sorted(info["by_kind"].items())) or "无"
        ttk.Label(head,
                  text=f"共 {info['total']} 条（{kinds}）；失效记录 {len(info['missing'])} 条，"
                       f"临时件超时可清 {len(plan['stale_temp'])} 条",
                  style="Hint.TLabel").pack(anchor="w")
        ttk.Label(head, text="清单里没有的文件，程序一律当作用户自己的，绝不覆盖。",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 0))

        frame = ttk.Frame(win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        columns = ("kind", "path", "state", "last")
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=12)
        for key, (text, width, anchor) in {
            "kind": ("类型", 70, "center"),
            "path": ("文件", 560, "w"),
            "state": ("磁盘", 70, "center"),
            "last": ("最近登记", 150, "center"),
        }.items():
            tree.heading(key, text=text)
            tree.column(key, width=width, anchor=anchor, stretch=(key == "path"))
        missing_paths = {str(row.get("file_path") or "") for row in info["missing"]}
        for row in info["rows"]:
            path = str(row.get("file_path") or "")
            tree.insert("", "end", values=(
                row.get("kind") or "",
                path,
                "已不在" if path in missing_paths else "在",
                row.get("last_seen_at") or "",
            ))
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")

        footer = ttk.Frame(win, padding=(12, 10))
        footer.pack(fill="x")
        ttk.Label(footer, textvariable=tk.StringVar(value=managed_mod.describe_policy()),
                  style="Hint.TLabel", wraplength=700, justify="left").pack(side="left")

        def forget():
            if not info["missing"]:
                messagebox.showinfo(APP_TITLE, "没有失效记录要摘。", parent=win)
                return
            if not messagebox.askyesno(
                    APP_TITLE,
                    f"从清单里摘掉 {len(info['missing'])} 条“文件已不在”的记录？\n"
                    "只改清单，不碰磁盘上的任何文件。",
                    parent=win):
                return
            got = managed_mod.forget_missing()
            self._ui_log(f"[受管] 摘掉 {got} 条失效记录")
            messagebox.showinfo(APP_TITLE, f"已摘掉 {got} 条。", parent=win)
            win.destroy()

        ttk.Button(footer, text="摘掉失效记录", command=forget).pack(side="right")
        ttk.Button(footer, text="关闭", command=win.destroy).pack(side="right", padx=(0, 8))

    def restore_index(self) -> None:
        """从备份恢复索引库。恢复前会先把当前库另存一份，绝不做"唯一副本覆盖"。"""
        try:
            from engine import backup as bk_mod
            rows = bk_mod.list_backups(core.TOOL_DIR)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取备份列表失败：{exc}", parent=self.root)
            return
        if not rows:
            messagebox.showinfo(APP_TITLE, "还没有备份。先用「备份索引与清单」存一份。",
                                parent=self.root)
            return
        lines = [f"· {Path(r['path']).name}（{r['mtime']}，{r['bytes'] / 1024:.0f} KB）"
                 for r in rows[:8]]
        pick = SimpleAsk(
            self.root, APP_TITLE,
            "要恢复哪一份备份？恢复会覆盖当前索引库（当前库会先自动另存一份）。\n"
            + "\n".join(lines) + "\n输入文件名（含 .db），留空取消：",
            initial=Path(rows[0]["path"]).name).value
        if not pick:
            return
        target = next((r for r in rows if Path(r["path"]).name == pick.strip()), None)
        if target is None:
            messagebox.showwarning(APP_TITLE, "没找到这个备份文件。", parent=self.root)
            return
        if not messagebox.askyesno(
                APP_TITLE,
                f"确认用 {Path(target['path']).name} 覆盖当前索引库？\n"
                "当前库会先另存一份，媒体文件不受影响。",
                parent=self.root):
            return
        try:
            with contextlib.suppress(Exception):
                self._task_conn_close()
            out = bk_mod.restore_database(target["path"], db_lib.DB_PATH, core.TOOL_DIR)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"恢复失败：{exc}", parent=self.root)
            return
        messagebox.showinfo(
            APP_TITLE,
            f"已恢复，schema v{out.get('schema_version')}。\n"
            f"恢复前的当前库另存为：{Path(str(out.get('safety_copy') or '')).name}\n"
            "媒体库页刷新一下即可看到新索引。",
            parent=self.root)
        self._ui_log(f"[备份] 已从 {Path(target['path']).name} 恢复索引库")

    # ---------------------------------------------------------------- 来源页（P3）
    def _build_source_tab(self) -> None:
        """来源页：适配器声明的能力、启停、手动检查。

        检查会联网，放在后台线程；结果只写进索引库（`discovered_item` + 来源状态），
        不动追更清单、不动磁盘上的任何文件。
        """
        page = self.tab_source
        self._src_loaded_once = False
        self._src_checking: set[str] = set()
        self._src_rows: dict[str, dict] = {}

        # 顶栏与主界面同一套语言：白底通栏 + 图标按钮，编辑/删除走行右键
        bar, inner = ui_w.toolbar(page)
        bar.pack(fill="x")
        self._tool_button(inner, "新增来源", "plus", self.add_source,
                          style="Accent.TButton", color="white").pack(side="left")
        self._tool_button(inner, "启用 / 停用", "eye", self.toggle_source).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        self._tool_button(inner, "立即检查", "sparkle", self.check_source_now).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        self._tool_button(inner, "检查历史", "clock", self.show_source_history).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        hint = ttk.Label(inner, text="选中一行后右键可编辑 / 移除", style="Hint.TLabel")
        hint.pack(side="right")
        ui_w.group_sep(inner, padx=ui_theme.px(page, 8))
        self._tool_button(inner, "刷新", "scan", self.refresh_sources).pack(side="left")

        foot, self.src_hint_var, self.src_shown_var = ui_w.footer(page)
        foot.pack(side="bottom", fill="x", pady=(ui_theme.px(page, 8), 0))

        card, frame = ui_w.section(page, padding=(8, 6))
        card.pack(fill="both", expand=True, pady=(ui_theme.px(page, 8), 0))
        columns = ("name", "adapter", "enabled", "status", "last", "interval", "next",
                   "note")
        self.src_tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        ui_w.configure_columns(self.src_tree, {
            "name": ("名称", 150, "w"),
            "adapter": ("适配器", 110, "w"),
            "enabled": ("启用", 44, "center"),
            "status": ("状态", 66, "center"),
            "last": ("上次检查", 152, "center"),
            "interval": ("检查间隔", 150, "w"),
            "next": ("下次检查", 100, "center"),
            "note": ("说明 / 错误", 300, "w"),
        }, stretch=("note", "name"))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.src_tree.yview)
        self.src_tree.configure(yscrollcommand=scroll.set)
        self.src_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.src_tree.tag_configure("off", foreground=ui_theme.INK_DIM)
        self.src_tree.tag_configure("bad", foreground=ui_theme.DANGER)
        self.src_tree.bind("<Double-1>", lambda e: self.edit_source())
        self._bind_row_menu(self.src_tree, "source")
        # 能力全文放底部提示行：表格里塞不下，选中一行就能看到（不丢信息）
        self.src_tree.bind("<<TreeviewSelect>>", lambda e: self._show_source_caps())
        self.src_empty = ui_w.empty_state(
            frame, "还没有可用的来源", "点「新增来源」添加站点/频道；内置来源会自动出现",
            icon=40, bg=ui_theme.SURFACE)

    def refresh_sources(self) -> None:
        tree = getattr(self, "src_tree", None)
        if tree is None or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        self._src_rows.clear()
        conn = None
        try:
            conn = db_lib.open_db()
            src_adapters.ensure_builtin_sources(conn)
            rows = src_adapters.describe_sources(conn)
        except Exception as exc:  # noqa: BLE001
            self.src_hint_var.set(f"索引库打不开：{exc}")
            return
        finally:
            with contextlib.suppress(Exception):
                if conn is not None:
                    conn.close()

        for r in rows:
            note = r.get("last_error") or r.get("last_note") or ""
            if r.get("capability_problems"):
                note = "能力声明不完整：" + "；".join(r["capability_problems"])
            iid = tree.insert("", "end", values=(
                r.get("name") or "",
                r.get("display_name") or r.get("adapter_id") or "",
                "是" if r.get("enabled") else "否",
                SRC_STATUS_TEXT.get(r.get("status") or "unknown", r.get("status") or ""),
                r.get("last_check_at") or "-",
                due_mod.interval_text(due_mod.interval_seconds(r)),
                due_mod.next_text(r) if r.get("enabled") else "—",
                note,
            ))
            self._src_rows[iid] = r
            tags = []
            if not r.get("enabled"):
                tags.append("off")
            if r.get("status") in ("error", "invalid"):
                tags.append("bad")
            if tags:
                tree.item(iid, tags=tuple(tags))
        self.src_hint_var.set(
            f"来源 {len(rows)} 个（内置 3 个可停用、不可删）；"
            "「立即检查」按配置里的剧名/频道取一次内容，只写索引库；"
            "「检查间隔」设了就按它自动查（要客户端开着）")
        self._toggle_overlay(getattr(self, "src_empty", None), not rows)
        with contextlib.suppress(Exception):
            self.nb.set_badge(self.tab_source, str(len(rows)))

    def _show_source_caps(self) -> None:
        """把选中来源的能力声明与配置摘要放到提示行（表格里没有能力列了）。"""
        row = self._src_selected()
        if not row:
            return
        caps = row.get("capabilities_text") or "未知适配器"
        cfg = row.get("config") or {}
        bits = [f"{k}={v}" for k, v in cfg.items() if v]
        self.src_hint_var.set(
            f"「{row.get('name')}」能力：{caps}"
            + (("；配置：" + "，".join(bits)) if bits else "；配置还没填"))

    def _src_selected(self) -> dict:
        tree = getattr(self, "src_tree", None)
        if tree is None:
            return {}
        sel = tree.selection()
        if not sel:
            return {}
        return self._src_rows.get(sel[0]) or {}

    def add_source(self) -> None:
        data = SourceDialog(self.root, None).result
        if not data:
            return
        adapter = src_adapters.get_adapter(data["adapter_id"])
        if adapter is None:
            messagebox.showerror(APP_TITLE, "适配器不认识", parent=self.root)
            return
        problems = adapter.validate_config(data["config"])
        if problems:
            messagebox.showwarning(APP_TITLE, "配置有问题：\n" + "\n".join(problems),
                                   parent=self.root)
            return
        from adapters import ids as adapter_ids

        row = {
            "id": adapter_ids.source_row_id(data["name"]),
            "adapter_id": data["adapter_id"],
            "name": data["name"],
            "config_json": json.dumps(data["config"], ensure_ascii=False),
            "enabled": True,
            "status": "unknown",
            "check_interval_seconds": int(data.get("check_interval_seconds") or 0),
        }
        with contextlib.suppress(Exception):
            conn = db_lib.open_db()
            try:
                db_lib.upsert_source(conn, row)
            finally:
                conn.close()
        self.refresh_sources()

    def edit_source(self) -> None:
        row = self._src_selected()
        if not row:
            messagebox.showinfo(APP_TITLE, "先在列表里选一个来源", parent=self.root)
            return
        data = SourceDialog(self.root, row).result
        if not data:
            return
        adapter = src_adapters.get_adapter(data["adapter_id"])
        if adapter is None:
            messagebox.showerror(APP_TITLE, "适配器不认识", parent=self.root)
            return
        problems = adapter.validate_config(data["config"])
        if problems:
            messagebox.showwarning(APP_TITLE, "配置有问题：\n" + "\n".join(problems),
                                   parent=self.root)
            return
        row.update({"adapter_id": data["adapter_id"], "name": data["name"],
                    "config_json": json.dumps(data["config"], ensure_ascii=False),
                    "check_interval_seconds": int(data.get("check_interval_seconds") or 0)})
        with contextlib.suppress(Exception):
            conn = db_lib.open_db()
            try:
                db_lib.upsert_source(conn, row)
            finally:
                conn.close()
        self.refresh_sources()

    def delete_source(self) -> None:
        row = self._src_selected()
        if not row:
            messagebox.showinfo(APP_TITLE, "先在列表里选一个来源", parent=self.root)
            return
        if row.get("id") in src_adapters.BUILTIN_SOURCE_IDS:
            messagebox.showinfo(APP_TITLE, "内置来源不能删，只能停用。", parent=self.root)
            return
        if not messagebox.askyesno(APP_TITLE,
                                   f"删除来源「{row.get('name')}」？\n"
                                   "它抓到的内容记录会一起删掉，追更清单和磁盘文件不受影响。",
                                   parent=self.root):
            return
        with contextlib.suppress(Exception):
            conn = db_lib.open_db()
            try:
                db_lib.delete_source(conn, row["id"])
            finally:
                conn.close()
        self.refresh_sources()

    def toggle_source(self) -> None:
        row = self._src_selected()
        if not row:
            messagebox.showinfo(APP_TITLE, "先在列表里选一个来源", parent=self.root)
            return
        with contextlib.suppress(Exception):
            conn = db_lib.open_db()
            try:
                db_lib.set_source_enabled(conn, row["id"], not bool(row.get("enabled")))
            finally:
                conn.close()
        self.refresh_sources()

    def show_family_tree(self) -> None:
        """选中条目的「同剧多版本」：同基名的其他版本/季各是第几季、本地到第几集。"""
        item = self.selected_item() or {}
        if not item:
            messagebox.showinfo(APP_TITLE, "先在清单里选一条", parent=self.root)
            return
        FamilyDialog(self, item)

    def show_episode_ledger(self) -> None:
        """选中条目的集表：每集在成片里的位置、来源、是否逐集校验过。"""
        item = self.selected_item() or {}
        if not item:
            messagebox.showinfo(APP_TITLE, "先在清单里选一条", parent=self.root)
            return
        EpisodeLedgerDialog(self, item)

    def show_source_history(self) -> None:
        """选中来源的检查流水；一行都没选就列出全部来源（按时间倒序）。"""
        sel = self.src_tree.selection()
        sid, name = "", "全部来源"
        if sel:
            row = (getattr(self, "_src_rows", {}) or {}).get(sel[0]) or {}
            sid = str(row.get("id") or "")
            name = str(row.get("name") or name) or name
        SourceHistoryDialog(self, sid, name)

    def check_source_now(self) -> None:
        """手动检查：按来源配置取一次内容。联网，放后台线程。"""
        row = self._src_selected()
        if not row:
            messagebox.showinfo(APP_TITLE, "先在列表里选一个来源", parent=self.root)
            return
        self._start_source_check(row)

    def _start_source_check(self, row: dict, auto: bool = False) -> bool:
        """一个来源的检查：校验配置 → 后台线程取内容 → 回主线程写库。

        手动「立即检查」和 U2 的到期自动检查共用这一段（只有提示文案不同），
        免得两条路各写一遍线程与写库逻辑。
        """
        sid = row["id"]
        if sid in getattr(self, "_src_checking", set()):
            if not auto:
                self.src_hint_var.set("这个来源正在检查，等它跑完")
            return False
        adapter = src_adapters.get_adapter(row.get("adapter_id") or "")
        if adapter is None:
            if not auto:
                self.src_hint_var.set(f"没有适配器「{row.get('adapter_id')}」，检查不了")
            return False
        config = row.get("config") or {}
        problems = adapter.validate_config(config)
        if problems:
            if auto:
                # 自动检查时配置坏了不要每 60 秒重试一遍：记 invalid，等用户改
                self._on_source_checked(sid, "invalid", "；".join(problems), "", [], auto)
            else:
                self._on_source_checked(sid, "invalid", "；".join(problems), "", [])
            return False
        if not (config.get("query") or config.get("url") or config.get("chat")):
            if not auto:
                self.src_hint_var.set("这个来源还没配剧名/链接/频道，先在「编辑」里填上")
            return False

        self._src_checking.add(sid)
        print_prefix = "自动检查" if auto else "正在检查"
        self.src_hint_var.set(f"{print_prefix}「{row.get('name')}」…（取一次内容，只写索引库）")
        cfg = self.cfg

        def work() -> None:
            status, err, note, items = "ready", "", "", []
            try:
                res = adapter.fetch_items(config, cfg, None, lambda _m: None)
                items = res.get("items") or []
                notes = "；".join(res.get("notes") or [])
                if not items:
                    status = "empty"
                    note = notes or "没取到内容"
                else:
                    note = f"取到 {len(items)} 条" + (f"（{notes}）" if notes else "")
            except Exception as exc:  # noqa: BLE001
                status, err = "error", str(exc)
            self.root.after(0, lambda: self._on_source_checked(
                sid, status, err, note, items, auto))

        threading.Thread(target=work, daemon=True).start()
        return True

    def _auto_source_check_tick(self) -> None:
        """U2：每 60 秒看一次有没有来源到点了，一次只跑一个（不并发打站点）。

        只在客户端开着时生效：没有常驻服务，所以不会在用户不知情时偷偷联网。
        各来源间隔默认 0（不单独检查），因此这条链路默认什么都不做。
        """
        if not (self.cfg.get("settings") or {}).get("auto_source_check", True):
            return
        if getattr(self, "_src_checking", None):
            return                                  # 手上还有检查在跑
        if time.time() - getattr(self, "_auto_src_at", 0.0) < 60:
            return
        self._auto_src_at = time.time()
        try:
            conn = db_lib.open_db()
            try:
                rows = src_adapters.describe_sources(conn)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            return
        picked = due_mod.due_sources(rows)
        if not picked:
            return
        self._start_source_check(picked[0], auto=True)

    def _on_source_checked(self, sid: str, status: str, err: str, note: str,
                           items: list, auto: bool = False) -> None:
        self._src_checking.discard(sid)
        written = 0
        new_count = 0
        src_name = ""
        with contextlib.suppress(Exception):
            conn = db_lib.open_db()
            try:
                before = db_lib.get_source(conn, sid) or {}
                src_name = str(before.get("name") or "")
                rows = []
                for it in items or []:
                    try:
                        rows.append(it.as_row())
                    except Exception:  # noqa: BLE001 - 单条错不影响别的
                        continue
                if rows:
                    new_count = self._count_new_discovered(conn, rows)
                    db_lib.upsert_discovered_many(conn, rows)
                    written = len(rows)
                db_lib.record_source_check(conn, sid, status, err, note,
                                           found=written, new_count=new_count, auto=auto)
                # U3：自动检查只在"状态变了"或"真发现了新内容"时写一条活动。
                # 每 15 分钟一条"检查了没问题"会把总览页的最近活动挤满。
                if auto:
                    ev = src_events.check_event(before.get("status") or "", status,
                                                new_count, src_name, err or note)
                    if ev:
                        db_lib.append_activity(conn, ev["level"], ev["event_type"],
                                               ev["message"], "source", sid,
                                               {"status": status, "new": new_count})
            finally:
                conn.close()
        self.refresh_sources()
        head = SRC_STATUS_TEXT.get(status, status)
        detail = err or note
        self.src_hint_var.set(
            ("自动" if auto else "") + f"检查完成：{head}"
            + (f"（{detail}）" if detail else "")
            + (f"，新内容 {new_count} 条已写进索引库" if new_count
               else (f"，{written} 条已刷新索引库" if written else "")))

    @staticmethod
    def _count_new_discovered(conn, rows: list) -> int:
        """这一批里有多少条是索引库里还没有的（新增，而非更新）。

        `upsert_discovered_many` 只回"写了多少条"，分不出新增/更新；
        这里先查一次已有 id。单次检查的条目数是个位数到几十，一次 IN 就够。
        """
        ids = [str(r.get("id") or "") for r in rows]
        ids = [i for i in ids if i]
        if not ids:
            return 0
        have: set[str] = set()
        for start in range(0, len(ids), 400):        # SQLite 变量上限 999，留点余量
            chunk = ids[start:start + 400]
            marks = ",".join("?" * len(chunk))
            have |= {str(r[0]) for r in conn.execute(
                f"SELECT id FROM discovered_item WHERE id IN ({marks})", chunk)}
        return len([i for i in ids if i not in have])

    # ---------------------------------------------------------------- 规则页（P3）
    def _build_rule_tab(self) -> None:
        """规则页：条件 → 动作。测试模式只判定、不建任务。"""
        page = self.tab_rule
        self._rule_loaded_once = False
        self._rule_rows: list[dict] = []

        bar, inner = ui_w.toolbar(page)
        bar.pack(fill="x")
        self._tool_button(inner, "新增规则", "plus", self.add_rule,
                          style="Accent.TButton", color="white").pack(side="left")
        self._tool_button(inner, "启用 / 停用", "eye", self.toggle_rule).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        self._tool_button(inner, "测试模式", "sparkle", self.test_rules).pack(
            side="left", padx=(ui_theme.px(page, 8), 0))
        hint = ttk.Label(inner, text="选中一行后右键可编辑 / 移除", style="Hint.TLabel")
        hint.pack(side="right")
        ui_w.group_sep(inner, padx=ui_theme.px(page, 8))
        self._tool_button(inner, "刷新", "scan", self.refresh_rules).pack(side="left")

        foot, self.rule_hint_var, self.rule_shown_var = ui_w.footer(page)
        foot.pack(side="bottom", fill="x", pady=(ui_theme.px(page, 8), 0))

        frame_card, frame = ui_w.section(page, padding=(8, 6))
        frame_card.pack(fill="both", expand=True, pady=(ui_theme.px(page, 8), 0))
        columns = ("name", "desc", "state", "kind")
        self.rule_tree = ttk.Treeview(frame, columns=columns, show="headings",
                                      selectmode="browse")
        ui_w.configure_columns(self.rule_tree, {
            "name": ("规则", 220, "w"),
            "desc": ("条件 → 动作", 620, "w"),
            "state": ("状态", 80, "center"),
            "kind": ("类型", 90, "center"),
        }, stretch=("desc", "name"))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.rule_tree.yview)
        self.rule_tree.configure(yscrollcommand=scroll.set)
        self.rule_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.rule_tree.tag_configure("off", foreground=ui_theme.INK_DIM)
        self.rule_tree.bind("<Double-1>", lambda e: self.edit_rule())
        self._bind_row_menu(self.rule_tree, "rule")
        self.rule_empty = ui_w.empty_state(
            frame, "还没有规则", "点「新增规则」按条件决定命名与落盘位置",
            icon=40, bg=ui_theme.SURFACE)

    def _rule_conn_load(self) -> list[dict]:
        conn = db_lib.open_db()
        try:
            return rules_eng.load_rules(conn)
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    def refresh_rules(self) -> None:
        tree = getattr(self, "rule_tree", None)
        if tree is None or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        try:
            self._rule_rows = self._rule_conn_load()
        except Exception as exc:  # noqa: BLE001
            self.rule_hint_var.set(f"规则读不出来：{exc}")
            return
        for idx, rule in enumerate(self._rule_rows):
            iid = tree.insert("", "end", values=(
                rule["name"],
                rules_eng.describe_rule(rule),
                "启用" if rule["enabled"] else "停用",
                "内置" if rule["builtin"] else "自定义",
            ))
            if not rule["enabled"]:
                tree.item(iid, tags=("off",))
        self.rule_hint_var.set(
            f"规则 {len(self._rule_rows)} 条 · 内置规则无条件、动作=建任务，等价于现有行为；"
            "自定义规则先在「测试模式」里验证，暂不影响实际执行")
        builtin_n = sum(1 for r in self._rule_rows if r.get("builtin"))
        with contextlib.suppress(Exception):
            self.rule_shown_var.set(
                f"共 {len(self._rule_rows)} 条 · 内置 {builtin_n} / 自定义 {len(self._rule_rows) - builtin_n}")
        self._toggle_overlay(getattr(self, "rule_empty", None), not self._rule_rows)
        with contextlib.suppress(Exception):
            self.nb.set_badge(self.tab_rule, str(len(self._rule_rows)))

    def _rule_selected(self) -> tuple[int, dict]:
        tree = getattr(self, "rule_tree", None)
        if tree is None:
            return -1, {}
        sel = tree.selection()
        if not sel:
            return -1, {}
        idx = tree.index(sel[0])
        if 0 <= idx < len(self._rule_rows):
            return idx, self._rule_rows[idx]
        return -1, {}

    def _save_rule_rows(self) -> None:
        conn = db_lib.open_db()
        try:
            self._rule_rows = rules_eng.save_rules(conn, self._rule_rows)
        finally:
            with contextlib.suppress(Exception):
                conn.close()
        self.refresh_rules()

    def add_rule(self) -> None:
        data = RuleDialog(self.root, None).result
        if not data:
            return
        problems = rules_eng.validate_rule(data)
        if problems:
            messagebox.showwarning(APP_TITLE, "规则有问题：\n" + "\n".join(problems),
                                   parent=self.root)
            return
        self._rule_rows.append(rules_eng.normalize_rule(data))
        self._save_rule_rows()

    def edit_rule(self) -> None:
        idx, rule = self._rule_selected()
        if idx < 0:
            messagebox.showinfo(APP_TITLE, "先在列表里选一条规则", parent=self.root)
            return
        data = RuleDialog(self.root, rule).result
        if not data:
            return
        problems = rules_eng.validate_rule(data)
        if problems:
            messagebox.showwarning(APP_TITLE, "规则有问题：\n" + "\n".join(problems),
                                   parent=self.root)
            return
        data["id"] = rule["id"]
        data["builtin"] = rule.get("builtin", False)
        self._rule_rows[idx] = rules_eng.normalize_rule(data)
        self._save_rule_rows()

    def delete_rule(self) -> None:
        idx, rule = self._rule_selected()
        if idx < 0:
            messagebox.showinfo(APP_TITLE, "先在列表里选一条规则", parent=self.root)
            return
        if rule.get("builtin"):
            messagebox.showinfo(APP_TITLE, "内置规则不能删，只能停用。", parent=self.root)
            return
        if not messagebox.askyesno(APP_TITLE, f"删除规则「{rule['name']}」？", parent=self.root):
            return
        del self._rule_rows[idx]
        self._save_rule_rows()

    def toggle_rule(self) -> None:
        idx, rule = self._rule_selected()
        if idx < 0:
            messagebox.showinfo(APP_TITLE, "先在列表里选一条规则", parent=self.root)
            return
        rule["enabled"] = not rule["enabled"]
        self._save_rule_rows()

    def test_rules(self) -> None:
        RuleTestDialog(self.root, self._rule_conn_load)

    def _schedule_lib_refresh(self) -> None:
        """搜索框每敲一个字都重排列表太浪费，等 250ms 再刷。"""
        if self._lib_refresh_job:
            with contextlib.suppress(Exception):
                self.root.after_cancel(self._lib_refresh_job)
        self._lib_refresh_job = self.root.after(250, self.refresh_library)

    def sort_library(self, col: str) -> None:
        """点表头换排序：同一列再点一次切升降序，换列从升序开始。

        下拉文字同步过去（`lib_sort_var`），免得表头写着「标题 ▲」、下拉却停在
        「时长 ↓」——两处各说各话时，用户会以为排序没生效。
        """
        cur, desc = self._lib_sort
        self._lib_sort = (col, (not desc) if cur == col else False)
        with contextlib.suppress(Exception):
            for label, value in LIB_SORT_ITEMS:
                if value == self._lib_sort:
                    self.lib_sort_var.set(label)
                    break
        self.refresh_library()

    def _paint_lib_headings(self) -> None:
        """把当前排序列画成「标题 ▲」这种形式，让排序状态看得见。"""
        col, desc = getattr(self, "_lib_sort", ("title", False))
        arrow = " ▼" if desc else " ▲"
        for key, (text, width, anchor) in self._lib_cols.items():
            self.lib_tree.heading(key, text=text + (arrow if key == col else ""),
                                  anchor=anchor,
                                  command=lambda k=key: self.sort_library(k))

    def _lib_reconcile(self, conn) -> dict:
        """按磁盘现状对账索引库（节流），失败不阻断列表。返回本次/上次的对账结果。"""
        now = time.monotonic()
        last = getattr(self, "_lib_reconciled_at", 0.0)
        if now - last < LIB_RECONCILE_EVERY and getattr(self, "_lib_last_rec", None):
            return self._lib_last_rec
        self._lib_reconciled_at = now
        try:
            rec = lib_media.reconcile_files(conn)
        except Exception as exc:  # noqa: BLE001
            rec = {"error": f"{type(exc).__name__}: {exc}"}
        self._lib_last_rec = rec
        return rec

    def refresh_library(self) -> None:
        self._lib_refresh_job = None
        tree = self.lib_tree
        if not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        self._lib_paths.clear()
        try:
            conn = self._lib_conn()
        except Exception as exc:  # noqa: BLE001
            self.lib_hint_var.set(f"索引库打不开：{exc}")
            return

        # 「实时反映真实磁盘」就靠这一步：进页面/每次刷新都按磁盘对账（每条记录一次 stat，
        # 5 秒内只算一次）。不改磁盘，只把库里已经和磁盘对不上的记录改成现状。
        rec = self._lib_reconcile(conn)

        view = self.lib_view.get()
        if view == "疑似重复":
            self._paint_lib_headings()
            groups = lib_media.duplicate_groups(conn)
            for g in groups:
                paths = [p for p in str(g.get("paths") or "").split("|") if p]
                iid = tree.insert("", "end", values=(
                    g.get("filename") or "", "", "", g.get("n") or 0, "", "",
                    "● 疑似重复",
                    Path(paths[0]).parent.name if paths else ""), tags=("dup",))
                if paths:
                    self._lib_paths[iid] = paths[0]
            self.lib_hint_var.set(
                f"疑似重复 {len(groups)} 组 · 同名同大小，仅供核对，不会自动删任何文件")
            self.lib_shown_var.set(f"共 {len(groups)} 组")
            self._toggle_overlay(getattr(self, "lib_empty", None), not groups)
            return

        query = self.lib_search.get().strip()
        # 格式下拉的值每次刷新都按库里真实出现过的扩展名重填；
        # 之前选的格式若已经不在库里（文件被换掉/删掉）就回落成"全部格式"
        ext_value = self.lib_ext.get()
        try:
            exts = lib_media.extensions(conn)
        except Exception:  # noqa: BLE001
            exts = []
        self.lib_ext_box.configure(values=(ALL_EXT_LABEL,) + tuple(exts))
        if ext_value != ALL_EXT_LABEL and ext_value not in exts:
            ext_value = ALL_EXT_LABEL
            self.lib_ext.set(ALL_EXT_LABEL)
        ext = "" if ext_value == ALL_EXT_LABEL else ext_value

        sort_col, sort_desc = self._lib_sort
        rows = lib_media.list_assets(
            conn, query=query, ext=ext,
            status="missing" if view == "缺失文件" else "present",
            sort=LIB_SORT_OF_COLUMN.get(sort_col, sort_col), desc=sort_desc)
        self._paint_lib_headings()
        for r in rows:
            res = f'{r.get("width")}×{r.get("height")}' if r.get("width") and r.get("height") else ""
            missing = (r.get("missing") or 0) > 0
            sample = str(r.get("sample_path") or "")
            iid = tree.insert("", "end", values=(
                r.get("title") or "", r.get("season") or 1,
                int(r.get("have_upto") or 0), int(r.get("files") or 0),
                _duration_text(r.get("duration")),
                res, "● 缺失" if missing else "● 正常",
                Path(sample).parent.name if sample else ""),
                tags=("missing",) if missing else ())
            if sample:
                self._lib_paths[iid] = sample
        counts = db_lib.table_counts(conn)
        lack = len(lib_media.missing_files(conn))
        try:
            on_disk = int(conn.execute(
                "SELECT COUNT(*) FROM file_record WHERE file_status='OK'").fetchone()[0])
        except Exception:  # noqa: BLE001
            on_disk = -1
        stamp = str((rec or {}).get("at") or "")
        self.lib_hint_var.set(
            f"磁盘上 {on_disk} 个成片 · 条目 {counts.get('asset', 0)} 部"
            f" · 缺失 {lack}" + (f" · 只看 {ext}" if ext else "")
            + (f" · 已按磁盘对账 {stamp[11:19]}" if stamp else ""))
        self.lib_shown_var.set(f"共 {len(rows)} 部 · {self._lib_sort_name()}")
        empty = getattr(self, "lib_empty", None)
        if not rows and empty is not None:
            # 空列表也要说清"为什么空"：搜不到 / 没有缺失 / 磁盘上的片子还没进索引
            if query:
                empty.set_text(f"没有标题含「{query}」的条目", "换个关键词，或清空搜索框看全部")
            elif view == "缺失文件":
                empty.set_text("没有缺失的文件", "索引里登记的文件都在磁盘上")
            elif lack:
                empty.set_text("磁盘上的成片还没进索引",
                               f"另有 {lack} 条记录指向的文件已经不在了，切到「缺失文件」可核对")
            else:
                empty.set_text("媒体库里还没有内容", "点「扫描索引」建立索引（只读磁盘，不改动任何文件）")
        self._toggle_overlay(empty, not rows)

    def scan_library_async(self) -> None:
        """扫描放后台线程：界面照常能切页、能操作，完成后回到主线程刷新。"""
        if self._lib_scanning:
            return
        self._lib_scanning = True
        self.btn_lib_scan.configure(state="disabled")
        self.lib_hint_var.set("正在扫描成片库…（不影响其它操作）")
        root_dir = Path(str((self.cfg.get("settings") or {}).get("library_dir") or ""))
        items = list(self.cfg.get("items") or [])
        settings = dict(self.cfg.get("settings") or {})

        def work() -> None:
            rep = None
            err = ""
            try:
                conn = db_lib.open_db()
                try:
                    if db_lib.table_counts(conn).get("asset", 0) == 0 and items:
                        # 第一次扫描顺手把清单迁进索引库，省得再单独跑迁移
                        mig_json.migrate({"items": items, "settings": settings}, conn)
                    rep = lib_media.scan_and_ingest(conn, root_dir)
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"
            self.root.after(0, lambda: self._on_scan_done(rep, err))

        threading.Thread(target=work, daemon=True).start()

    def _on_scan_done(self, rep, err: str) -> None:
        self._lib_scanning = False
        self.btn_lib_scan.configure(state="normal")
        if err:
            self.lib_hint_var.set(f"扫描失败：{err}")
            return
        self.refresh_library()
        self.lib_hint_var.set(
            f"扫描完成：磁盘 {rep['files_on_disk']} 个文件，新增 {rep['files_new']}，"
            f"标缺失 {rep['marked_missing']}，用时 {rep['seconds']}s")

    def probe_library_async(self) -> None:
        if self._lib_scanning:
            return
        self._lib_scanning = True
        self.btn_lib_probe.configure(state="disabled")
        self.lib_hint_var.set("正在补齐时长与分辨率…")

        def work() -> None:
            res = None
            err = ""
            try:
                conn = db_lib.open_db()
                try:
                    res = lib_media.probe_metadata(conn, limit=200)
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"
            self.root.after(0, lambda: self._on_probe_done(res, err))

        threading.Thread(target=work, daemon=True).start()

    def _on_probe_done(self, res, err: str) -> None:
        self._lib_scanning = False
        self.btn_lib_probe.configure(state="normal")
        if err:
            self.lib_hint_var.set(f"补齐失败：{err}")
            return
        self.refresh_library()
        if res.get("skipped_reason"):
            self.lib_hint_var.set(f"没补齐：{res['skipped_reason']}")
        else:
            self.lib_hint_var.set(
                f"补齐完成：成功 {res['probed']} 条，失败 {res['failed']} 条（失败不影响索引）")

    def _lib_selected_path(self) -> str:
        sel = self.lib_tree.selection()
        if not sel:
            self.lib_hint_var.set("先在列表里选一条")
            return ""
        return str(getattr(self, "_lib_paths", {}).get(sel[0]) or "")

    def open_lib_file(self) -> None:
        path = self._lib_selected_path()
        if not path:
            return
        target = Path(path)
        if not target.exists():
            self.lib_hint_var.set(f"文件已经不在了：{path}（重新扫描会标成缺失）")
            return
        with contextlib.suppress(OSError):
            os.startfile(str(target))

    def open_lib_dir(self) -> None:
        path = self._lib_selected_path()
        if not path:
            return
        if not Path(path).parent.exists():
            self.lib_hint_var.set(f"目录已经不在了：{Path(path).parent}")
            return
        with contextlib.suppress(OSError):
            subprocess.Popen(["explorer", "/select,", path])

    def relocate_lib_file(self) -> None:
        """把索引里这一条指到文件现在的位置（缺失行的就地修复入口）。

        只改索引（`file_record` 的路径与状态），不移动、不改名、不删任何文件——
        用户自己在资源管理器里挪过/改过名之后，这是最省事的对账方式。
        """
        sel = self.lib_tree.selection()
        if not sel:
            self.lib_hint_var.set("先在列表里选一条")
            return
        old = str(self._lib_paths.get(sel[0]) or "")
        start_dir = str(Path(old).parent) if old else ""
        if start_dir and not Path(start_dir).is_dir():
            start_dir = ""
        new = filedialog.askopenfilename(
            title="这个文件现在在哪？（只更新索引，不会改动文件）",
            initialdir=start_dir or None,
            filetypes=[("视频文件", "*.mp4 *.mkv *.ts *.avi *.mov *.flv *.wmv *.m4v"),
                       ("所有文件", "*.*")])
        if not new:
            return
        try:
            conn = self._lib_conn()
            res = lib_media.relocate_file(conn, old, new)
        except Exception as exc:  # noqa: BLE001
            self.lib_hint_var.set(f"重新定位失败：{type(exc).__name__}: {exc}")
            return
        if not res.get("ok"):
            self.lib_hint_var.set(f"没定位成：{res.get('detail') or '未知原因'}")
            return
        self.refresh_library()
        self.lib_hint_var.set(
            f"已把索引里的这一条指到 {Path(new).name}（只改索引，没动文件）")

    # ------------------------------------------------------------------ 清单
    @staticmethod
    def _sort_key(item: dict) -> tuple:
        """要更新的排最前，启用为否的一律压到最后。"""
        enabled = 1 if item.get("enabled") else 0
        have = int(item.get("have_upto") or 0)
        latest = int(item.get("source_latest") or 0)
        behind = 1 if (enabled and latest and latest > have) else 0
        gap = (latest - have) if behind else 0
        return (0 if enabled else 1, 0 if behind else 1, -gap,
                (item.get("name") or ""))

    def _schedule_list_refresh(self) -> None:
        """清单搜索输入防抖（输入即筛，不必回车）。"""
        if self._list_refresh_job:
            with contextlib.suppress(Exception):
                self.root.after_cancel(self._list_refresh_job)
        self._list_refresh_job = self.root.after(200, self.refresh_table)

    def _only_failed_items(self) -> None:
        """一键看失败：状态切到「失败待处理」；已经在这个筛选下就切回全部。"""
        self.list_state.set("全部" if self.list_state.get() == "失败待处理" else "失败待处理")
        self.refresh_table()

    def refresh_table(self) -> None:
        self._list_refresh_job = None
        self.tree.delete(*self.tree.get_children())
        behind_n = 0
        fail_n = 0
        keyword = self.list_search.get() if hasattr(self, "list_search") else ""
        state = self.list_state.get() if hasattr(self, "list_state") else "全部"
        all_items = self.cfg["items"]
        shown = status_mod.filter_items(all_items, keyword, state)
        for item in sorted(shown, key=self._sort_key):
            if item.get("kind") == "telegram":
                kind = "Telegram"
            else:
                sid = (item.get("source_id") or "youzi").strip()
                kind = SRC_NAMES.get(sid, sid)
                # 还有同剧的其他源时标出来：检查时会比集数，谁的集数最全用谁
                alts = item.get("sources") or []
                if alts:
                    kind = f"{kind} +{len(alts)}"
            multi = [c for c in (item.get("telegram_chats") or []) if isinstance(c, dict)]
            source = item.get("url") or item.get("telegram_chat") or "（未填来源）"
            if item.get("kind") == "telegram" and not item.get("telegram_chat") and multi:
                # 不限频道：显示合并了几个频道，别显示成「未填来源」
                source = f"不限频道（{len(multi)} 个频道合并）"
            if item.get("kind") == "telegram":
                source = f"{source} · {item.get('match') or '全部视频'}"
            elif source.startswith("http"):
                source = re.sub(r"^https?://", "", source).rstrip("/")
            have = int(item.get("have_upto") or 0)
            latest = int(item.get("source_latest") or 0)
            latest_text = f"{latest} 集" if latest else "未查到"
            st = status_mod.item_state(item)
            behind = st == "behind"
            tags = []
            if not item.get("enabled"):
                tags.append("off")
            if behind:
                tags.append("behind")
                behind_n += 1
            if st == "failure":
                tags.append("fail")
                fail_n += 1
            # 「上次结果」按当下两个集数重算：本地比源多时不允许再写"已是最新"，
            # 技术串（open bolt: timeout / Max retries）也换成人话，原文仍留在日志里
            note_text = status_mod.display_note(item)
            # 队列里的条目在「上次结果」列直接写排队名次：添加完马上能看见"我在后面等"
            if str(item.get("id")) in (self.pending_ids or []):
                tags.append("queued")
                pos = self.pending_ids.index(str(item["id"])) + 1
                note_text = f"排队中（第 {pos} 位）" + (f" · {note_text}" if note_text else "")
            self.tree.insert("", "end", iid=item["id"], values=(
                "是" if item.get("enabled") else "否",
                item.get("name") or "",
                kind,
                f"{have} 集",
                latest_text,
                source,
                # 还没跑过检查时，把备注（比如自动匹配的「疑似…请核对」）显示出来
                note_text,
            ), tags=tuple(tags))
        self._toggle_overlay(getattr(self, "list_empty", None), not shown)
        with contextlib.suppress(Exception):
            self.nb.set_badge(self.tab_list, str(len(all_items)))
            total = len(all_items)
            enabled = sum(1 for i in all_items if i.get("enabled"))
            shown_txt = f"显示 {len(shown)}/{total}" if len(shown) != total else f"共 {total}"
            self.list_hint_var.set(
                f"清单 {total} 条 · 启用 {enabled} · 待更新 {behind_n} · 失败 {fail_n}"
                "　·　选中一行后右键可检查 / 立即追更 / 编辑 / 移除")
            self.list_shown_var.set(shown_txt)
            if hasattr(self, "list_fail_btn"):
                self.list_fail_btn.configure(
                    text=(f"失败待处理 {fail_n} 条 · 点这里只看它们" if fail_n
                          else "没有失败待处理"))

    def selected_item(self):
        sel = self.tree.selection()
        if not sel:
            return None
        for item in self.cfg["items"]:
            if item["id"] == sel[0]:
                return item
        return None

    def _sync_settings(self) -> None:
        self.cfg["settings"]["library_dir"] = self.library_var.get().strip()
        self.cfg["settings"]["material_dir"] = self.material_var.get().strip()
        repo.save_config(self.cfg)

    def pick_library(self) -> None:
        folder = filedialog.askdirectory(title="选择成片目录", initialdir=self.library_var.get() or None)
        if folder:
            self.library_var.set(folder)
            self._sync_settings()

    def pick_material(self) -> None:
        folder = filedialog.askdirectory(title="选择素材目录", initialdir=self.material_var.get() or None)
        if folder:
            self.material_var.set(folder)
            self._sync_settings()

    # ------------------------------------------------------------------ 动作
    def _guard_running(self) -> bool:
        pid = core.running_pid()
        if pid:
            messagebox.showinfo(APP_TITLE,
                                f"任务正在运行（PID {pid}），清单暂时不能改。\n"
                                "在「运行监控」里可以看到它的进度；需要修改清单请先停止任务。")
            self.nb.select(self.tab_monitor)
            return True
        return False

    def scan_library(self) -> None:
        if self._guard_running():
            return
        self._sync_settings()
        library = Path(self.library_var.get())
        if not library.exists():
            messagebox.showerror(APP_TITLE, f"成片目录不存在：\n{library}")
            return
        found = core.scan_library(library)
        # 先把改名/挪动的成片接回原条目，再把改名留下的重复条目合成一条，
        # 否则同一个文件会被记成两条
        merged = core.dedupe_items(self.cfg)
        reconciled = core.reconcile_items(self.cfg, library)
        existing = {(i["name"], int(i.get("season") or 1)): i for i in self.cfg["items"]}
        taken = {str(Path(i["merged_file"]).resolve())
                 for i in self.cfg["items"] if i.get("merged_file")}
        added = 0
        for row in found:
            if str(Path(row["path"]).resolve()) in taken:
                continue
            key = (row["name"], row["season"])
            if key in existing:
                item = existing[key]
                item["merged_file"] = row["path"]
                item["have_upto"] = max(int(item.get("have_upto") or 0), row["end"])
                item["output_dir"] = item.get("output_dir") or str(Path(row["path"]).parent)
                continue
            item = core.new_item(row["name"], merged_file=row["path"], have_upto=row["end"],
                                 output_dir=str(Path(row["path"]).parent), season=row["season"],
                                 note="从成片库扫描生成")
            self.cfg["items"].append(item)
            existing[key] = item
            added += 1
        repo.save_config(self.cfg)
        self.refresh_table()
        tip = f"识别 {len(found)} 部成片，新增 {added} 条。"
        if merged:
            tip += f"\n另外合并了 {len(merged)} 条重复条目（改名前后各一条）。"
        if reconciled:
            tip += f"\n另有 {len(reconciled)} 条按磁盘上的新文件名更新了位置。"
        messagebox.showinfo(APP_TITLE, tip)
        if added and not any(i.get("url") for i in self.cfg["items"] if i.get("kind") != "telegram"):
            if messagebox.askyesno(APP_TITLE, f"新增 {added} 条追更条目。\n现在自动匹配它们的剧集页链接吗？"):
                self.match_sources()

    def match_sources(self) -> None:
        if self._guard_running():
            return
        if not self.cfg["items"]:
            messagebox.showinfo(APP_TITLE, "清单还是空的，先点「扫描成片库」。")
            return
        self._sync_settings()
        self.nb.select(self.tab_monitor)
        self.cur_name.configure(text="自动匹配片源")
        self.pb_total.set(0, sub=0, tone="brand")
        self.pct_var.set("")
        self.action_var.set("准备中…")

        import threading

        def work() -> None:
            try:
                core.match_items(self.cfg, lambda m: None, None)
                self.root.after(0, self._match_done, None)
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, self._match_done, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _match_done(self, error: str | None) -> None:
        self.refresh_table()
        if error:
            messagebox.showerror(APP_TITLE, f"自动匹配失败：{error}")
        else:
            matched = sum(1 for i in self.cfg["items"]
                          if i.get("url") or i.get("telegram_chat") or i.get("telegram_chats"))
            messagebox.showinfo(APP_TITLE, f"自动匹配完成，当前共有 {matched} 条填好片源。")

    def _focus_item(self, item_id: str) -> None:
        """在清单里选中某一条并滚到眼前。

        清单有搜索/筛选之后，"新加的那条"可能被筛掉了——那就先清掉筛选再选，
        否则用户点了添加却看不到刚加的条目（界面上像"没加上"）。
        """
        try:
            if not self.tree.exists(item_id):
                with contextlib.suppress(Exception):
                    self.list_search.set("")
                    self.list_state.set("全部")
                self.refresh_table()
            if self.tree.exists(item_id):
                self.tree.selection_set(item_id)
                self.tree.focus(item_id)
                self.tree.see(item_id)
        except tk.TclError:
            pass

    def add_item(self) -> None:
        """只填剧名：先去聚合影库找，没有再在已追的 Telegram 频道里找。

        加完直接开跑这一条（检查→下载→合并），不用再点「开始追更」；
        清单里已经有同一部剧时不再重复添加，改成追更已有那条。

        任务正在跑的时候也**允许继续添加**：新条目落盘后进待跑队列，
        本轮结束由界面自动接着跑（不另起第二个 worker，避免两个进程抢中间件）。
        """
        dlg = SmartAddDialog(self.root, self.cfg)
        if not dlg.result:
            return
        new = dlg.result
        name = (new.get("name") or "").strip()
        dup, score = core.find_same_item(self.cfg, name, int(new.get("season") or 1))
        running = bool(core.running_pid())
        if dup:
            have = int(dup.get("have_upto") or 0)
            state_text = f"本地已到第 {have} 集" if have else "本地还没有集数"
            self.refresh_table()
            self._focus_item(dup["id"])
            if not running:
                messagebox.showinfo(
                    APP_TITLE,
                    f"「{dup.get('name')}」已经在清单里了（{state_text}），没有重复添加。\n\n"
                    f"要给它加别的片源就点「编辑」在条目里加；\n"
                    f"现在直接开始追更这一条。",
                    parent=self.root)
            self._start_or_queue(dup["id"], str(dup.get("name") or name), state_text)
            return
        self.cfg["items"].append(new)
        repo.save_config(self.cfg, keep_disk_settings=True)
        self.refresh_table()
        self._focus_item(new["id"])
        self._start_or_queue(new["id"], name)

    def _check_one_item(self, item_id) -> None:
        """只检查这一条（不下载、不合并）：出了问题的条目先看清再说。"""
        item_id = str(item_id or "")
        item = next((i for i in self.cfg["items"] if str(i.get("id")) == item_id), None)
        if item is None:
            self.status_var.set("这一条已经不在清单里了")
            return
        pid = core.running_pid()
        if pid:
            messagebox.showinfo(APP_TITLE,
                                f"任务正在运行（PID {pid}），先等它结束再单独检查这一条。")
            return
        self.status_var.set(f"正在检查「{item.get('name')}」…")
        self.start_task(check_only=True, only_id=item_id)

    def _run_one_item(self, item_id) -> None:
        """立即追更这一条：空闲就开跑，正在跑就进待跑队列（和「添加」同一条链路）。"""
        item_id = str(item_id or "")
        item = next((i for i in self.cfg["items"] if str(i.get("id")) == item_id), None)
        if item is None:
            self.status_var.set("这一条已经不在清单里了")
            return
        name = str(item.get("name") or item_id)
        self._start_or_queue(item_id, name)

    def _start_or_queue(self, item_id: str, name: str, extra: str = "") -> None:
        """有空跑就立刻跑这一条；正在跑就排到队尾，本轮结束后自动接上。"""
        item_id = str(item_id or "")
        if not item_id:
            return
        if core.running_pid():
            self.pending_ids = pending_mod.add(self.pending_ids, item_id)
            self.status_var.set(
                f"「{name}」已加入清单{('（' + extra + '）') if extra else ''}，"
                f"排在当前任务之后（{len(self.pending_ids)} 条等待）")
            self._ui_note(f"待跑队列 +1：《{name}》 当前任务结束后自动开始。")
            self.refresh_table()          # 让清单里这一行显示"排队中（第 N 位）"
            self._focus_item(item_id)
            return
        self.status_var.set(f"已添加「{name}」，正在检查并追更…")
        self.start_task(check_only=False, only_id=item_id)

    def _ui_note(self, text: str) -> None:
        """往运行监控的实时日志里补一行界面自己的提示（不落盘、不打断）。"""
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[界面] {text}\n")
            self.log_text.configure(state="disabled")
            self.log_text.see("end")
        except Exception:  # noqa: BLE001
            pass

    def _run_next_pending(self) -> None:
        """上一轮刚结束：把队首那一条接着跑（同一时刻仍然只有一个 worker）。"""
        while self.pending_ids:
            item_id, rest = pending_mod.take(self.pending_ids)
            self.pending_ids = rest
            item = next((i for i in self.cfg["items"] if str(i.get("id") or "") == item_id), None)
            if item is None:
                self._ui_note(f"队列里的条目已经不在清单里，跳过（{len(self.pending_ids)} 条还在等）")
                continue
            name = str(item.get("name") or item_id)
            if not item.get("enabled"):
                self._ui_note(f"《{name}》被停用了，跳过不跑")
                continue
            self._ui_note(f"接着跑队列里的：《{name}》（后面还有 {len(self.pending_ids)} 条）")
            self.status_var.set(f"接着追更「{name}」…")
            self.refresh_table()          # 队首出队后，清单里的"排队中"名次要跟着变
            if self.start_task(check_only=False, only_id=item_id):
                return
            # 起不来（多半是 worker 还没退干净）：放回队首，下一轮再试，别把条目弄丢
            self.pending_ids = pending_mod.add(self.pending_ids, item_id)
            self._ui_note(f"《{name}》这次没起来，留在队列里等下一次")
            return

    def edit_item(self) -> None:
        item = self.selected_item()
        if not item:
            messagebox.showinfo(APP_TITLE, "先在列表里选一条。")
            return
        if self._guard_running():
            return
        dlg = ItemDialog(self.root, item, self.cfg)
        if dlg.result:
            # 改过季号的话，原来那条成片可能已经不是这一季的了，顺手断开
            core.detach_wrong_season_items(self.cfg)
            repo.save_config(self.cfg, keep_disk_settings=True)
            self.refresh_table()

    def delete_item(self) -> None:
        item = self.selected_item()
        if not item:
            return
        if self._guard_running():
            return
        if not messagebox.askyesno(APP_TITLE, f"从清单里删除「{item['name']}」？\n（不会删除任何视频文件）"):
            return
        repo.delete_item(item["id"], self.cfg)
        # 它要是在待跑队列里，一起拿掉，免得排到它时找不到条目
        self.pending_ids = pending_mod.drop(self.pending_ids, str(item.get("id") or ""))
        self.refresh_table()

    # ------------------------------------------------------------ 行右键菜单
    def _bind_row_menu(self, tree: ttk.Treeview, kind: str) -> None:
        """右键出菜单：编辑 / 移除不再放在顶部工具栏，改成先选中、再在行上右键。

        `kind` 只区分是「追更清单」还是「媒体库」，两边菜单项不同——
        媒体库是只读索引，菜单里不出现删除（删索引不等于删文件，容易误解）。
        """
        tree.bind("<Button-3>", lambda e, t=tree, k=kind: self._row_menu(e, t, k))

    def _row_path(self, tree: ttk.Treeview, iid: str, kind: str) -> str:
        """这一行对应的成片路径（清单看 merged_file，媒体库查 iid → 路径表）。"""
        if kind == "lib":
            return str(getattr(self, "_lib_paths", {}).get(iid) or "")
        item = self.selected_item()
        return str((item or {}).get("merged_file") or "")

    def _row_menu(self, event, tree: ttk.Treeview, kind: str) -> None:
        iid = tree.identify_row(event.y)
        if not iid:
            return                      # 点在空白处：不弹菜单，避免"删错行"
        tree.selection_set(iid)
        tree.focus(iid)
        path = self._row_path(tree, iid, kind)
        locked = bool(core.running_pid())
        menu = tk.Menu(self.root, tearoff=0,
                       font=(ui_theme.FONT_UI, ui_theme.SIZE_BODY),
                       background=ui_theme.SURFACE, foreground=ui_theme.INK,
                       activebackground=ui_theme.BRAND_SOFT,
                       activeforeground=ui_theme.INK,
                       bd=0, relief="flat", activeborderwidth=0)
        if kind == "item":
            item = self.selected_item() or {}
            menu.add_command(label=str(item.get("name") or "—"), state="disabled")
            menu.add_separator()
            # 就地处理：不用开任务页跑整轮，也不用删了重加
            menu.add_command(label="检查这一条",
                             command=lambda i=item.get("id"): self._check_one_item(i))
            menu.add_command(label="立即追更",
                             command=lambda i=item.get("id"): self._run_one_item(i))
            menu.add_separator()
            menu.add_command(label="看集表…", command=self.show_episode_ledger)
            menu.add_command(label="同剧多版本…", command=self.show_family_tree)
            # 失败时先看这里：一句人话 + 下一步 + 当日日志尾巴
            menu.add_command(label="详情 / 日志", command=self.detail_selected_item)
            menu.add_command(label="编辑…", state="disabled" if locked else "normal",
                             command=self.edit_item)
            menu.add_command(label="在资源管理器中显示",
                             command=lambda p=path: self._reveal_path(p))
            menu.add_command(label="复制路径", command=lambda p=path: self._copy_path(p))
            menu.add_separator()
            menu.add_command(label="从清单移除…", foreground=ui_theme.DANGER,
                             state="disabled" if locked else "normal",
                             command=self.delete_item)
        elif kind == "source":
            row = getattr(self, "_src_rows", {}).get(iid) or {}
            menu.add_command(label=str(row.get("name") or "—"), state="disabled")
            menu.add_separator()
            menu.add_command(label="编辑…", command=self.edit_source)
            menu.add_command(label="立即检查这个来源", command=self.check_source_now)
            menu.add_command(label="启用 / 停用", command=self.toggle_source)
            menu.add_command(label="检查历史…", command=self.show_source_history)
            menu.add_command(label="详情 / 日志",
                             command=lambda r=row: self.show_detail(
                                 subject=f"来源 · {r.get('display_name') or r.get('name') or '—'}",
                                 raw=str(r.get("status_note") or r.get("status") or "")))
            menu.add_separator()
            # 内置来源由适配器声明，删不掉（delete_source 里也会再拦一次）：
            # 菜单项灰着比"点了才弹一句不能删"更省一步
            builtin_src = row.get("id") in src_adapters.BUILTIN_SOURCE_IDS
            menu.add_command(label="删除来源…", foreground=ui_theme.DANGER,
                             state="disabled" if builtin_src else "normal",
                             command=self.delete_source)
        elif kind == "rule":
            rows = getattr(self, "_rule_rows", [])
            sel = self.rule_tree.selection()
            rule = {}
            if sel and rows:
                with contextlib.suppress(IndexError, ValueError):
                    rule = rows[self.rule_tree.index(sel[0])]
            menu.add_command(label=str(rule.get("name") or "—"), state="disabled")
            menu.add_separator()
            menu.add_command(label="编辑…", command=self.edit_rule)
            menu.add_command(label="启用 / 停用", command=self.toggle_rule)
            menu.add_command(label="在测试模式里试一下", command=self.test_rules)
            menu.add_separator()
            menu.add_command(label="删除规则…", foreground=ui_theme.DANGER,
                             state="disabled" if rule.get("builtin") else "normal",
                             command=self.delete_rule)
        else:
            menu.add_command(label="打开文件", command=self.open_lib_file)
            menu.add_command(label="在资源管理器中显示", command=self.open_lib_dir)
            menu.add_command(label="复制路径", command=lambda p=path: self._copy_path(p))
            # 缺失行原来只能标红、没有任何补救入口：点这里直接指到"文件现在在哪"
            menu.add_command(label="重新定位文件…", command=self.relocate_lib_file)
            menu.add_separator()
            menu.add_command(label="加入追更清单", command=self.add_lib_to_list)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            # 菜单关闭期间窗口可能已经被销毁（截图脚本就是），这里不该抛
            with contextlib.suppress(tk.TclError):
                menu.grab_release()

    def _reveal_path(self, path: str) -> None:
        """在资源管理器里定位到这个文件（选中它，而不是只打开目录）。"""
        if not path:
            self.status_var.set("这一条还没有成片路径（源里还没查到文件）")
            return
        if not Path(path).exists():
            self.status_var.set(f"文件已经不在了：{path}")
            return
        with contextlib.suppress(OSError):
            subprocess.Popen(["explorer", "/select,", str(path)])

    def _copy_path(self, path: str) -> None:
        if not path:
            self.status_var.set("这一条没有可复制的路径")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(str(path))
        self.status_var.set(f"已复制路径：{path}")

    def add_lib_to_list(self) -> None:
        """把媒体库里选中的那一行加成追更条目（只写清单，不动磁盘上的任何文件）。"""
        sel = self.lib_tree.selection()
        if not sel:
            return
        values = ui_w.tree_values(self.lib_tree, sel[0])
        if not values:
            return
        title = str(values[0]).strip()
        if not title:
            return
        # 这里只往清单里加一条，不启动任务：运行中也可以加（写盘有跨进程锁与 id 并集）
        try:
            season = int(values[1] or 1)
        except (TypeError, ValueError):
            season = 1
        path = str(values[-1])
        dup, _score = core.find_same_item(self.cfg, title, season)
        if dup:
            self.refresh_table()
            self._focus_item(dup["id"])
            self.status_var.set(f"「{title}」已经在追更清单里了，没有重复添加")
            return
        try:
            have = int(values[3] or 0)
        except (TypeError, ValueError):
            have = 0
        item = core.new_item(title, merged_file=path, have_upto=have,
                             output_dir=str(Path(path).parent) if path else "",
                             season=season, note="从媒体库添加到追更清单")
        self.cfg["items"].append(item)
        repo.save_config(self.cfg, keep_disk_settings=True)
        self.refresh_table()
        self.status_var.set(f"已把「{title}」加入追更清单")

    # ------------------------------------------------------------ 启动/停止
    def start_task(self, check_only: bool, only_id: str = "") -> bool:
        pid = core.running_pid()
        if pid:
            messagebox.showinfo(APP_TITLE, f"已经有一个任务在跑（PID {pid}）。\n在「运行监控」里能看到它。")
            self.nb.select(self.tab_monitor)
            return False
        enabled = [i for i in self.cfg["items"] if i.get("enabled")]
        if only_id:
            enabled = [i for i in self.cfg["items"] if i["id"] == only_id] or enabled
        if not enabled:
            messagebox.showinfo(APP_TITLE, "没有启用的条目。先编辑条目并勾选「启用」。")
            return False
        self._sync_settings()

        # 文件名在资源管理器里改过的话，先对账再跑，否则会守着不存在的旧路径
        try:
            merged = core.dedupe_items(self.cfg)
            changed = core.reconcile_items(self.cfg)
            if merged or changed:
                repo.save_config(self.cfg, keep_disk_settings=True)
                self.refresh_table()
        except Exception:  # noqa: BLE001
            pass

        # exe 版自己就是解释器 + 脚本；源码版起 pythonw 跑 video_updater.py
        args = core.engine_cmd()
        if only_id:
            args += ["--item", only_id]
        if check_only:
            args.append("--check")
        try:
            subprocess.Popen(args, cwd=str(core.TOOL_DIR),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             close_fds=True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"启动失败：{exc}")
            return False

        self.nb.select(self.tab_monitor)
        if not check_only:
            reusable = sum(1 for i in enabled
                           if core.cached_check_result(i, self.cfg) is not None)
            if reusable:
                self.status_var.set(
                    f"刚查过，{reusable} 条直接用上次结果（{core.reuse_minutes(self.cfg)} 分钟内有效），"
                    f"不再重新检查，只把有新集的下载合并")
        self.action_var.set("正在启动…")
        self.cur_name.configure(text="正在启动任务")
        self.pb_total.set(0, sub=0, tone="brand")
        self.pct_var.set("0%")
        self.stats_var.set("")
        self._paint_stats([])
        self.last_items_sig = ""
        self.root.after(800, self.poll_once_soon)
        return True

    def poll_once_soon(self) -> None:
        self._tail_log()

    def stop_task(self) -> None:
        pid = core.running_pid()
        if not pid:
            messagebox.showinfo(APP_TITLE, "现在没有正在运行的任务。")
            return
        if not messagebox.askyesno(APP_TITLE,
                                   "停止会中断当前的下载或合并。\n"
                                   "已下载的素材和旧成片都会保留，下次运行会继续补做。\n\n确定停止？"):
            return
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # 停了就顺手清掉成片旁边写了一半的临时件：任务管理器里看不到的"半个文件"
        # 用户会当成本片，媒体库/资源管理器里也分不清。断点分片缓存不受影响。
        cleaned = core.clean_partial_files(self.cfg)
        if cleaned.get("removed"):
            self._ui_note(
                f"已停止；顺手清掉 {cleaned['removed']} 个半截文件"
                f"（{core.human_size(cleaned.get('freed') or 0)}），续传分片保留")
        self.stop_requested_at = time.time()
        # 主动停止 = 不想再跑了：排队中的条目一起取消（否则停完又自己开跑，吓人）
        if self.pending_ids:
            gone = len(self.pending_ids)
            self.pending_ids = pending_mod.clear()
            self._ui_note(f"已停止，排队中的 {gone} 条一并取消（还可以再点「开始追更」）")
        self.action_var.set("正在停止…")

    def setup_daily(self) -> None:
        # 计划任务实际在跑的时间才是真相：设置被旧进程盖回去过，这里也自愈回真实时间
        current = query_task_time(force=True) or self.cfg["settings"].get("daily_time") or "09:00"
        # `SimpleAsk` 的构造返回的是对话框对象本身（值在 `.value` 上），
        # 原来这里直接拿对象去 `.strip()`，抛 AttributeError 被 Tk 吞掉 —— 点「更改」等于没反应
        value = SimpleAsk(self.root, "每日定时",
                          "每天几点自动检查？（24 小时制，例如 09:00）", current).value
        if value is None:
            return
        value = value.strip()
        if not re_time(value):
            messagebox.showerror(APP_TITLE, "时间格式不对，请填 09:00 这种。")
            return
        ok, message = register_task(value)
        if not ok:
            messagebox.showerror(APP_TITLE, f"定时任务创建失败：\n{message}")
            return
        # 先落磁盘再回读确认：引擎收尾写回会保留磁盘 settings，不会再把它盖回旧值
        self.cfg["settings"]["daily_time"] = value
        repo.save_config(self.cfg)
        self.cfg = repo.load_config()
        real = query_task_time(force=True)
        if real and real != value:
            messagebox.showwarning(
                APP_TITLE,
                f"设置已保存为 {value}，但计划任务实际是 {real}。\n"
                f"多半是任务被别的脚本改过，再用「设置每日定时」设一次即可。")
        else:
            messagebox.showinfo(APP_TITLE, f"已设置每天 {value} 自动检查并追更。")
        self._update_status_bar()

    def open_log_dir(self) -> None:
        core.LOG_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(core.LOG_DIR))

    # ------------------------------------------------------------ 详情 / 日志
    def show_detail(self, subject: str = "", raw: str = "", extra: str = "",
                    title: str = "详情 / 日志") -> "DetailDialog":
        """统一入口：任何"失败"都能落到这一个窗口里说清楚。"""
        return DetailDialog(self.root, subject=subject, raw=raw, extra=extra,
                            title=title, on_open_dir=self.open_log_dir)

    def detail_selected_item(self) -> None:
        """看当前选中条目的详情：任务表里最近一条备注优先，其次清单的 last_result。"""
        item = self.selected_item() or {}
        item_id = str(item.get("id") or "")
        note = ""
        if item_id:
            conn = None
            try:
                conn = db_lib.open_db()
                info = status_mod.latest_item_tasks(conn).get(item_id) or {}
                note = str(info.get("note") or "")
            except Exception as exc:  # noqa: BLE001 —— 库打不开也要能看详情
                note = f"{type(exc).__name__}: {exc}"
            finally:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        conn.close()
        raw = note or str(item.get("last_result") or "") or "（这一条还没有失败记录）"
        # v1.15.15：这一轮影库和 Telegram 各到第几集、为什么用了这一侧，摆在这句话后面
        race = core.race_line(item)
        if race:
            raw = f"{raw}\n\n{race}"
        self.show_detail(subject=str(item.get("name") or "（未选中条目）"), raw=raw)

    def detail_precheck(self) -> None:
        """总览那句「体检异常」点开就是这里：分类计数 + 报告路径。"""
        pre_st = precheck_mod.read_status(core.TOOL_DIR) or {}
        kinds = pre_st.get("hard_kinds") or pre_st.get("kinds") or {}
        parts = [f"{k} × {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])]
        extra = "\n".join(filter(None, [
            f"硬性问题 {pre_st.get('hard', '—')} 处，提示 {pre_st.get('info', '—')} 处，"
            f"没人认领的成片 {pre_st.get('orphans', '—')} 个",
            "分类：" + ("；".join(parts) if parts else "（无）"),
            f"结论时间：{pre_st.get('checked_at', '—')}（文件：{core.TOOL_DIR / 'precheck.json'}）",
            "完整报告：logs\\library-audit-*.md（命令行 `tools\\audit_library.py --json` 可拿机读版）",
        ]))
        self.show_detail(subject=f"库体检 · {pre_st.get('summary') or '没有结论'}",
                         raw="硬性问题或没人认领的成片不为 0 → 体检异常",
                         extra=extra, title="体检详情")

    def detail_current_run(self) -> None:
        """运行监控的「看详情 / 日志」：这一轮有没有失败、为什么、日志在哪。"""
        note = ""
        conn = None
        try:
            conn = db_lib.open_db()
            entries = status_mod.failure_entries(conn, self.cfg) or []
            if entries:
                first = entries[0]
                note = str(first.get("note") or first.get("reason") or first.get("message") or "")
                if first.get("name"):
                    note = f"{first.get('name')}：{note}"
        except Exception as exc:  # noqa: BLE001
            note = f"{type(exc).__name__}: {exc}"
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
        self.show_detail(subject="本次运行",
                         raw=note or "（本轮还没有失败结论；完整过程见下方实时日志）")

    def show_about(self) -> None:
        AboutDialog(self)

    def show_settings(self) -> None:
        SettingsDialog(self)

    # ------------------------------------------------------------ 自动垃圾回收
    def _silent_gc(self) -> None:
        """启动即自动清一次：上一轮残留的中间件、过期日志，有权时再清回收站。

        全程不弹窗、不需要点按钮——垃圾回收是后台行为，不是用户任务。
        """
        parts = []
        try:
            res = core.gc_work_dir(self.cfg, max_age_hours=0)
            core.gc_logs(self.cfg)
        except Exception:  # noqa: BLE001
            return
        if res.get("removed"):
            parts.append(f"中间件 {res['removed']} 个（{core.human_size(res['freed'])}）")
        try:
            if self.cfg["settings"].get("purge_recycle_bin", True):
                if core.is_elevated():
                    own = (core._own_output_dirs(self.cfg)
                           if self.cfg["settings"].get("purge_own_videos", True) else None)
                    info = core.scan_recycle_bin(own_dirs=own)
                    if info["kill"]:
                        res2 = core.purge_recycle_bin(None, own_dirs=own)
                        if res2.get("deleted"):
                            parts.append(f"回收站 {res2['deleted']} 项"
                                         f"（{core.human_size(res2['freed'])}）")
                elif core.run_purge_task():
                    # 普通权限动不了 $Recycle.Bin：踢一下后台任务（它以最高权限跑），一样不用手动
                    parts.append("回收站交给后台清理任务")
                elif not core.purge_task_exists():
                    self.root.after(0, self._offer_purge_task)
        except Exception:  # noqa: BLE001
            pass
        if parts:
            self.status_var.set("已自动清理：" + "、".join(parts))

    def _offer_purge_task(self) -> None:
        """回收站清理由独立的后台任务负责；任务没装时问一次要不要装（只是安装，不是手动清理）。"""
        if self.cfg["settings"].get("purge_task_offered"):
            return
        self.cfg["settings"]["purge_task_offered"] = True
        with contextlib.suppress(Exception):
            repo.save_config(self.cfg)
        if not messagebox.askyesno(
                "装一次自动清理",
                "回收站里堆的垃圾（每次检查/追更产生的临时文件、豆包客户端丢进去的 json）\n"
                "会由系统后台任务自动清空，不需要你点任何按钮。\n\n"
                "这一步只是把那个后台任务装上，Windows 会弹一次管理员授权，装完就再也不用管了。\n\n"
                "现在装吗？", parent=self.root):
            return
        try:
            cmd = core.engine_cmd("--install-purge-task")
            exe = cmd[0]
            if not core.FROZEN:
                py = Path(exe)
                if py.name.lower() == "python.exe":
                    pw = py.with_name("pythonw.exe")
                    if pw.exists():
                        py = pw
                exe = str(py)
            arg_list = ",".join(f"'{a}'" for a in cmd[1:])
            subprocess.Popen(
                ["pwsh.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                 f"Start-Process -FilePath '{exe}' -ArgumentList {arg_list} "
                 f"-Verb RunAs -WindowStyle Hidden -Wait"],
                creationflags=core._no_window())
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("装不上", f"安装自动清理失败：{exc}", parent=self.root)
            return
        self.status_var.set("后台清理任务已安装（之后回收站自动清空，不用再管）")

    # -------------------------------------------------------------- 刷新循环
    def _reload_if_changed(self) -> bool:
        """追更/只检查是独立进程写的清单，磁盘变了界面就得跟着变。"""
        changed = False
        try:
            st_state = core.STATE_FILE.stat()
            state_sig = (round(st_state.st_mtime, 3), st_state.st_size)
        except OSError:
            state_sig = None
        if state_sig and state_sig != getattr(self, "state_sig", None):
            first_state = getattr(self, "state_sig", None) is None
            self.state_sig = state_sig
            if not first_state:
                self.state = repo.load_state()
                changed = True
        for w in self.root.winfo_children():
            if isinstance(w, tk.Toplevel):   # 有对话框开着，先别换数据
                return changed
        try:
            st = core.CONFIG_FILE.stat()
        except OSError:
            return changed
        sig = (round(st.st_mtime, 3), st.st_size)
        if sig == getattr(self, "cfg_sig", None):
            return changed
        first = getattr(self, "cfg_sig", None) is None
        self.cfg_sig = sig
        if first:
            return changed
        old_settings = self.cfg.get("settings") or {}
        self.cfg = repo.load_config()
        new_settings = self.cfg.get("settings") or {}
        # 用户正在输入框里改的路径不覆盖
        if self.library_var.get().strip() in ("", str(old_settings.get("library_dir") or "")):
            self.library_var.set(str(new_settings.get("library_dir") or ""))
        if self.material_var.get().strip() in ("", str(old_settings.get("material_dir") or "")):
            self.material_var.set(str(new_settings.get("material_dir") or ""))
        self.refresh_table()
        return True

    def poll(self) -> None:
        try:
            self._refresh_monitor()
            self._tail_log()
            self._update_status_bar()
            # 按 widget 身份判断，不按顺序号：总览插在第 1 位之后，
            # 任何"index == N"的写法都会静默指向别的页
            current = str(self.nb.select())
            if current == str(self.tab_history):
                self.refresh_history()
            elif current == str(self.tab_overview):
                self._refresh_overview_throttled()
            self._reload_if_changed()
            self._auto_reconcile()
            self._auto_source_check_tick()
        except Exception:  # noqa: BLE001
            pass
        self.root.after(800, self.poll)

    def _refresh_overview_throttled(self) -> None:
        """总览要查 6~8 条 SQL，按 800ms 轮询会太频；同一页 5 秒最多刷一次。"""
        now = time.time()
        if now - getattr(self, "_ov_at", 0.0) < 5.0:
            return
        self._ov_at = now
        self.refresh_overview()

    def _auto_reconcile(self) -> None:
        """定时跟磁盘对账：成片在文件管理器里被改名后，界面上跟着更新。"""
        self._reconcile_tick = getattr(self, "_reconcile_tick", 0) + 1
        if self._reconcile_tick % 20:          # 大约每 16 秒看一次
            return
        missing = [i for i in self.cfg["items"]
                   if i.get("kind") != "telegram" and i.get("merged_file")
                   and not Path(i["merged_file"]).exists()]
        if not missing:
            return
        merged = core.dedupe_items(self.cfg)
        changes = core.reconcile_items(self.cfg)
        if not changes and not merged:
            return
        repo.save_config(self.cfg, keep_disk_settings=True)
        self.refresh_table()
        bits = []
        if changes:
            names = "、".join(Path(c["new"]).name for c in changes[:2])
            bits.append(f"成片位置已更新（{names}{' 等' + str(len(changes)) + ' 条' if len(changes) > 2 else ''}）")
        if merged:
            bits.append(f"合并了 {len(merged)} 条重复条目")
        self.status_var.set("；".join(bits))

    def _warn_progress_schema(self, reason: str) -> None:
        """进度版本不匹配时，在实时日志里提示一次（不弹窗、不每 800ms 刷屏）。"""
        if getattr(self, "_prog_warn_shown", False):
            return
        self._prog_warn_shown = True
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[进度] 引擎与界面的进度版本对不上（{reason}），本次按日志推断显示。\n")
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

    def _refresh_monitor(self) -> None:
        pid = core.running_pid()
        prog = core.load_progress()
        running = pid > 0
        self._sync_buttons(running)
        # 排队接续：上一轮刚结束、队列里还有条目 → 立刻开下一条（同一个 worker 位置）
        if self._was_running and not running and self.pending_ids:
            self._run_next_pending()
            pid = core.running_pid()
            running = pid > 0
        self._was_running = running

        if running:
            self.badge.configure(text=f"● 运行中 · {pid}", foreground="#9CC3E8")
        elif self.stop_requested_at:
            self.badge.configure(text="● 已停止", foreground="#D9B27A")
        else:
            self.badge.configure(text="● 空闲", foreground="#8FA2BE")

        use_prog = bool(prog.get("total")) and (not running or prog.get("pid") == pid)
        if use_prog:
            ok_prog, why = schema.validate_progress(prog)
            if not ok_prog:
                # 版本对不上时不要硬解释这份进度（否则界面会莫名其妙一片空白），
                # 退回"从日志推断"，并只提示一次。
                use_prog = False
                self._warn_progress_schema(why)
        started = None
        if use_prog:
            total = int(prog.get("total") or 0)
            index = int(prog.get("index") or 0)
            done = int(prog.get("done") or 0)
            global_pct = float(prog.get("global_pct") or 0)
            stats = prog.get("stats") or {}
            items = list(prog.get("items") or [])
            current = prog.get("current") or {}
            mode = "只检查" if prog.get("dry_run") else "追更"
            started = parse_time(str(prog.get("started_at") or ""))
        else:
            tail = core.read_log_tail(core.latest_log_path(), 160_000)
            info = core.parse_log_progress(tail)
            total = int(info["total"] or 0)
            index = int(info["index"] or 0)
            done = max(0, index - 1) if total else 0
            global_pct = (done / total) if total else 0.0
            stats = {}
            current = {"name": info["name"], "text": info["detail"], "pct": 0.0}
            mode = "追更"
            run_since = self._run_start_from_log(tail)
            started = parse_time(run_since) if run_since else None
            items = self._items_from_watchlist(run_since) if running else []
            stats = {
                "ok": sum(1 for i in items if i.get("status") == "ok"),
                "updated": sum(1 for i in items if i.get("status") in ("updated", "pending")),
                "skipped": sum(1 for i in items if i.get("status") == "skip"),
                "failed": sum(1 for i in items if i.get("status") == "error"),
                "new_episodes": None,
            }

        # 名称与位置
        if running:
            name = current.get("name") or "准备中…"
            self.cur_name.configure(text=name)
            pos = f"第 {index}/{total} 部" if total else ""
            self.cur_pos.configure(text=pos)
            self.cur_dot.configure(foreground=ui_theme.BRAND)
            cur_pct = float(current.get("pct") or 0)
            # 主条画"整趟"的进度，后面接一小截更亮的"当前这部走到哪"，
            # 所以页面上只有一条进度，但能同时看出两件事
            step = (1.0 / total * 1000) if total else 0
            self.pb_total.set(global_pct * 1000, sub=step * cur_pct, tone="brand")
            self.pct_var.set(f"{global_pct * 100:.0f}%")
            self.action_var.set(current.get("text") or "运行中…")
            self.act_dot.configure(foreground=ui_theme.BAR_CURRENT)
            if started:
                used = (datetime.now() - started).total_seconds()
                eta = ""
                if 0.02 < global_pct < 1:
                    remain = used * (1 - global_pct) / global_pct
                    eta = f" · 预计还需 {core.human_duration(remain)}"
                self.cur_clock.configure(text=f"{mode} · 已用 {core.human_duration(used)}{eta}")
            else:
                self.cur_clock.configure(text=f"{mode} · 运行中")
        else:
            if prog.get("finished"):
                self.cur_name.configure(text=prog.get("summary") or "上次运行已完成")
                self.cur_pos.configure(text=f"上次运行 {prog.get('finished_at') or ''}")
                self.cur_dot.configure(foreground=ui_theme.OK)
                self.pb_total.set(1000, tone="done")
                self.pct_var.set("100%")
                self.action_var.set("空闲：等待下一次运行")
                self.act_dot.configure(foreground=ui_theme.INK_DIM)
                self.cur_clock.configure(text=f"{mode} · 已完成")
            elif prog.get("started_at"):
                g = float(prog.get("global_pct") or 0)
                self.cur_name.configure(text="上次运行被中断")
                self.cur_pos.configure(text=f"开始于 {prog.get('started_at') or ''}")
                self.cur_dot.configure(foreground=ui_theme.WARN)
                self.pb_total.set(g * 1000, tone="warn")
                self.pct_var.set(f"{g * 100:.0f}%")
                self.action_var.set("任务没有正常结束，下次运行会从断点继续")
                self.act_dot.configure(foreground=ui_theme.WARN)
                self.cur_clock.configure(text="")
            else:
                self.cur_name.configure(text="没有运行记录")
                self.cur_pos.configure(text="")
                self.cur_dot.configure(foreground=ui_theme.INK_DIM)
                self.pb_total.set(0, sub=0, tone="idle")
                self.pct_var.set("")
                self.action_var.set("点「开始追更」或等每日定时")
                self.act_dot.configure(foreground=ui_theme.INK_DIM)
                self.cur_clock.configure(text="")

        # 统计
        if running or (stats and any(stats.values())):
            parts = [f"已检查 {done}/{total or '?'}"]
            bits = [(f"已检查 {done}/{total or '?'}", ui_theme.INK_MID)]
            bits.append((f"更新 {stats.get('updated', 0)} 部",
                         ui_theme.WARN if stats.get("updated") else ui_theme.INK_DIM))
            if stats.get("new_episodes") is not None:
                parts.append(f"新增 {stats['new_episodes']} 集")
                bits.append((f"新增 {stats['new_episodes']} 集",
                             ui_theme.BRAND if stats["new_episodes"] else ui_theme.INK_DIM))
            parts.append(f"已最新 {stats.get('ok', 0)} 部")
            bits.append((f"已最新 {stats.get('ok', 0)} 部", ui_theme.INK_DIM))
            if stats.get("ahead"):
                # 本地比源多集的那几条：既不是"已最新"也不是失败，单独报出来
                parts.append(f"本地领先 {stats['ahead']} 部")
                bits.append((f"本地领先 {stats['ahead']} 部", ui_theme.WARN))
            if stats.get("skipped"):
                parts.append(f"跳过 {stats['skipped']} 部")
                bits.append((f"跳过 {stats['skipped']} 部", ui_theme.INK_DIM))
            if stats.get("failed"):
                parts.append(f"本次失败 {stats['failed']} 部")
                bits.append((f"本次失败 {stats['failed']} 部", ui_theme.DANGER))
            # 当前待处理（按条目去重）：跑完才显示，和总览卡、任务页是同一个数字
            if not running:
                try:
                    pending_n = int(status_mod.failure_summary(
                        self._task_conn(), self.cfg).get("count") or 0)
                except Exception:  # noqa: BLE001
                    pending_n = 0
                parts.append(f"当前待处理 {pending_n} 条")
                bits.append((f"当前待处理 {pending_n} 条",
                             ui_theme.DANGER if pending_n else ui_theme.OK))
            self.stats_var.set("　·　".join(parts))
            self._paint_stats([(t, c) for t, c in bits])
        else:
            self.stats_var.set("")
            self._paint_stats([])

        self._set_results_empty(running)
        self._refresh_results(items)

    def _set_results_empty(self, running: bool) -> None:
        """空态文案随状态换：正在跑时不该叫用户去点「开始追更」。"""
        box = getattr(self, "res_empty", None)
        if box is None or not hasattr(box, "set_text"):
            return
        if running:
            box.set_text("正在逐个检查", "每查完一部，结果就会出现在这里")
        else:
            box.set_text("这一轮还没有结果",
                         "点「开始追更」或「只检查」，这里会逐部列出结果")

    def _paint_stats(self, items: list[tuple[str, str]]) -> None:
        """把这一趟的计数按"数字着色"排开：改了几部是暖色，新增几集是品牌蓝，其余退灰。"""
        for idx, (lbl, sep) in enumerate(self.stat_bits):
            if idx < len(items):
                text, color = items[idx]
                lbl.configure(text=text, foreground=color)
                lbl.grid(row=0, column=idx * 2, sticky="w")
                sep.grid(row=0, column=idx * 2 + 1, sticky="w",
                         padx=ui_theme.px(self.root, 6))
            else:
                lbl.grid_remove()
                sep.grid_remove()
        # 末尾那个分隔点不该露出来
        if items:
            self.stat_bits[len(items) - 1][1].grid_remove()

    def _run_start_from_log(self, tail: str) -> str:
        """从日志里找本轮第一条的时间，用来算已用时长和筛本轮结果。"""
        path = self.log_path or core.latest_log_path()
        if not path:
            return ""
        found = re.findall(r"^\[(\d{2}:\d{2}:\d{2})\] 【1/\d+】", tail, re.M)
        if not found:
            return ""
        return f"{path.stem} {found[-1]}"

    def _items_from_watchlist(self, since: str) -> list[dict]:
        """没有 progress.json 时，用清单里「本轮已检查」的条目补出逐部结果。"""
        if not since:
            return []
        cfg = repo.load_config()
        out: list[dict] = []
        for it in cfg.get("items") or []:
            if not it.get("enabled"):
                continue
            checked = str(it.get("last_check") or "")
            if checked < since:
                continue
            text = str(it.get("last_result") or "")
            if "失败" in text:
                status = "error"
            elif "已更新到" in text:
                status = "updated"
            elif "试运行" in text and "发现" in text:
                status = "pending"
            elif "跳过" in text or "锁定" in text:
                status = "skip"
            else:
                status = "ok"
            out.append({"name": it.get("name"), "status": status,
                        "message": text, "new": 0,
                        "have": int(it.get("have_upto") or 0),
                        "latest": int(it.get("source_latest") or 0)})
        return out

    def _toggle_overlay(self, widget, show: bool) -> None:
        """空态浮层的显隐（place 上去的东西，不能按 pack 的方式收拾）。

        每 800ms 的轮询都会走到这里，所以必须先查 `place_info()`，
        已经是目标状态就什么都不做，免得反复 place_forget 引起闪烁。
        """
        if widget is None:
            return
        try:
            shown = bool(widget.place_info())
        except tk.TclError:
            return
        if show and not shown:
            # 铺满内容区，而不是在中间叠一小块：只盖住表体、把表头晾在外面，
            # 会读成"半张坏掉的表"。空态整块盖住，才像"这里暂时没有内容"。
            widget.place(x=0, y=0, relwidth=1, relheight=1)
        elif not show and shown:
            widget.place_forget()

    def _refresh_results(self, items: list[dict]) -> None:
        # 空态显隐放在去重判断之前：它跟数据签名无关，只看"有没有行"
        has_rows = bool(items)
        self._toggle_overlay(getattr(self, "res_empty", None), not has_rows)
        # 没有行时连表头一起收起来：留着表头、底下再盖一块空态，像界面坏了一半
        tree = getattr(self, "res_tree", None)
        if tree is not None:
            try:
                # ttk 的 cget("show") 回的是 tuple（(<index object: 'headings'>,)），
                # 直接比字符串永远不等；也正因为不等，"是否显表头"要按布尔比
                wants_head = bool(has_rows)
                has_head = "headings" in str(tree.cget("show"))
                if has_head != wants_head:
                    tree.configure(show="headings" if wants_head else "")
            except tk.TclError:
                pass
        sig = f"{len(items)}|" + "|".join(
            f"{i.get('status')}{i.get('new')}{i.get('have')}{i.get('latest')}{i.get('message')}"
            for i in items)
        if sig == self.last_items_sig:
            return
        self.last_items_sig = sig
        self.res_tree.delete(*self.res_tree.get_children())
        for row in items:
            status = str(row.get("status") or "ok")
            latest = int(row.get("latest") or 0)
            tag = STATUS_TAG.get(status)
            # 出错行不能只写「失败」：把原文过一遍分类，变成「片源失效 · …」「磁盘写满 · …」，
            # 用户扫一眼就知道下一步该干什么；完整原因和日志在「看详情 / 日志」里。
            msg = row.get("message") or ""
            if msg and status in ("error", "pending"):
                msg = errinfo_mod.explain(msg)
            self.res_tree.insert("", "end", values=(
                STATUS_TEXT.get(status, status),
                row.get("name") or "",
                f"{int(row.get('have') or 0)} 集" if row.get("have") else "—",
                f"{latest} 集" if latest else "—",
                row.get("new") or "",
                msg,
            ), tags=(tag,) if tag else ())
        children = self.res_tree.get_children()
        if children:
            self.res_tree.see(children[-1])

    def _sync_buttons(self, running: bool) -> None:
        edit_state = "disabled" if running else "normal"
        # 编辑/删除已不在工具栏，这两个按钮对象也随之取消（改走行右键菜单）
        for btn in (self.btn_scan, self.btn_match):
            btn.configure(state=edit_state)
        # 「添加」运行中也保持可用：新增的条目进待跑队列，本轮结束自动接上
        self.btn_add.configure(state="normal")
        self.btn_run.configure(state=edit_state)
        self.btn_check.configure(state=edit_state)
        self.btn_stop.configure(state="normal" if running else "disabled")
        with contextlib.suppress(Exception):
            # 停止按钮禁用时换成灰图标（PhotoImage 不能染色）
            self.btn_stop.configure(
                image=self._btn_stop_img_on if running else self._btn_stop_img_off)
        # 运行中清单不能改：右键菜单弹出时会按 running_pid 再判一次（菜单项直接灰掉），
        # 不需要再额外写一行提示——工具栏那句已按用户要求撤掉。

    # ------------------------------------------------------------------ 日志
    def _tail_log(self, first: bool = False) -> None:
        path = core.latest_log_path()
        if path is None:
            return
        try:
            size = path.stat().st_size
        except OSError:
            return
        if path != self.log_path:
            self.log_path = path
            self.log_offset = max(0, size - 80_000) if (first or size > 80_000) else 0
        if size < self.log_offset:
            self.log_offset = 0
        if size == self.log_offset:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self.log_offset)
                chunk = fh.read()
                self.log_offset = fh.tell()
        except OSError:
            return
        chunk = chunk.strip("\n")
        if not chunk:
            return
        at_bottom = self.log_text.yview()[1] > 0.97
        self.log_text.configure(state="normal")
        self.log_text.insert("end", chunk + "\n")
        self.log_lines += chunk.count("\n") + 1
        if self.log_lines > 2500:
            self.log_text.delete("1.0", "800.0")
            self.log_lines -= 799
        if at_bottom or first:
            self.log_text.see("end")
        self.log_text.configure(state="disabled")
        self._toggle_overlay(getattr(self, "log_empty", None), False)

    # ------------------------------------------------------------------ 历史
    def refresh_history(self) -> None:
        try:
            sig = str(core.RUNS_FILE.stat().st_mtime) if core.RUNS_FILE.exists() else "0"
        except OSError:
            sig = "0"
        if sig == self.last_runs_sig:
            return
        self.last_runs_sig = sig
        self.runs_cache = core.load_runs()
        self.hist_tree.delete(*self.hist_tree.get_children())
        for idx, run in enumerate(self.runs_cache):
            stats = run.get("stats") or {}
            self.hist_tree.insert("", "end", iid=str(idx), values=(
                run.get("started_at") or "",
                "只检查" if run.get("dry_run") else "追更",
                run.get("total") or 0,
                stats.get("updated", 0),
                stats.get("new_episodes", 0),
                stats.get("failed", 0),
            ))
        children = self.hist_tree.get_children()
        self._toggle_overlay(getattr(self, "hist_empty", None), not children)
        if children:
            self.hist_tree.selection_set(children[0])
            self.show_run_detail()
        elif not self.runs_cache:
            self.detail_text.configure(state="normal")
            self.detail_text.delete("1.0", "end")
            self.detail_text.insert(
                "end",
                "还没有完整运行的记录。\n\n"
                "点「开始追更」或等每日定时跑完一次，这里会留下：开始/结束时间、\n"
                "检查了多少部、更新了几部、新增几集、失败几部，以及每一部的结果。\n\n"
                "（当前正在跑的那一次，过程在「运行监控」里看。）")
            self.detail_text.configure(state="disabled")

    def show_run_detail(self) -> None:
        sel = self.hist_tree.selection()
        if not sel:
            return
        try:
            run = self.runs_cache[int(sel[0])]
        except (IndexError, ValueError):
            return
        stats = run.get("stats") or {}
        lines = [
            f"开始：{run.get('started_at') or '-'}",
            f"结束：{run.get('finished_at') or '-'}",
            f"模式：{'只检查' if run.get('dry_run') else '追更（下载 + 合并）'}",
            f"结果：{run.get('summary') or '-'}",
            f"统计：检查 {run.get('total') or 0} 部 · 更新 {stats.get('updated', 0)} 部 · "
            f"新增 {stats.get('new_episodes', 0)} 集 · 已最新 {stats.get('ok', 0)} 部 · "
            f"失败 {stats.get('failed', 0)} 部",
            "",
        ]
        items = run.get("items") or []
        if not items:
            lines.append("（这次没有留下逐部明细）")
        for row in items:
            status = str(row.get("status") or "ok")
            mark = STATUS_TEXT.get(status, status)
            extra = f"（+{row['new']} 集）" if row.get("new") else ""
            lines.append(f"[{mark}]{extra} {row.get('name') or ''}：{row.get('message') or ''}")
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("end", "\n".join(lines))
        self.detail_text.configure(state="disabled")

    # ------------------------------------------------------------------ 状态栏
    def _rule_count_text(self) -> str:
        """状态栏里的「启用规则 N 条」。

        10 秒缓存：状态栏每 800ms 刷一次，每次都开库读规则等于给主线程添
        每秒一次的无谓 IO；规则数变化本来也不频繁。
        """
        now = time.time()
        cached = getattr(self, "_rule_cnt_text", "")
        if cached and now - getattr(self, "_rule_cnt_at", 0.0) < 10.0:
            return cached
        try:
            rules = self._rule_conn_load()
            text = f"规则 {sum(1 for r in rules if r.get('enabled'))}"
        except Exception:  # noqa: BLE001
            text = "规则 —"
        self._rule_cnt_text, self._rule_cnt_at = text, now
        return text

    def _refit_status(self) -> None:
        """状态栏两段按实际行宽截断：右段保盘符与末级目录（中间打 …），左段砍尾巴。

        为什么两段都自己算上限：pack 的 side=right 那段只认"请求宽度"，
        路径长过整行时它不会变窄，只会把左端推出左边、右端仍按请求宽画，
        于是末尾压在窗口右沿上被切掉。这里把宽度分成两份（右段最多 46%），
        两边都留在窗口里；被截的那一段鼠标停上去给全文。
        """
        row = getattr(self, "_sbrow", None)
        if row is None:
            return
        try:
            total = int(row.winfo_width()) - 2
        except tk.TclError:
            return
        if total <= 80:
            return
        tail_full = self.status_tail_var.get()
        left_full = self.status_var.get()
        tail_cap = max(120, int(total * 0.46))
        keep = 6 if tail_full.startswith("日志 ") else 0   # "日志 C:\" 保住盘符
        tail = ui_w.elide_text(self.status_tail_label, tail_full, tail_cap,
                               mode="middle", keep_head=keep)
        tail_px = ui_w.measure_text(self.status_tail_label, tail)
        # 左段的上限按"右段真实占了多少"来算，而不是 54% 这种拍脑袋比例：
        # 右段短的时候左段就能整句显示，不用为了分账白白省略。
        left_max = max(80, total - tail_px - ui_theme.px(self.root, 8))
        left = ui_w.elide_text(self.status_label, left_full, left_max, mode="tail")
        with contextlib.suppress(tk.TclError):
            self.status_tail_label.configure(text=tail)
            self.status_label.configure(text=left)

    def _update_status_bar(self) -> None:
        """左段：上次运行 + 清单/规则/定时；右段：进度文件与日志目录。

        为什么分两段：日志目录是个长路径，和前面四项挤在一行时，窗口一窄
        就把「上次运行」挤出去。右段独立贴右，窄窗时先牺牲右段。
        """
        last_run = (self.state.get("last_run") or "").strip()
        summary = (self.state.get("last_summary") or "").strip()
        # 从没跑过时不要出现"上次 从未运行 · -"这种半句话
        last_text = f"上次 {last_run} · {summary}" if last_run and summary else (
            f"上次 {last_run}" if last_run else "本机还没跑过，首次点「只检查」")
        daily = self.cfg["settings"].get("daily_time") or "09:00"
        real = query_task_time()
        if real and real != daily:
            # 设置和计划任务实际跑的时间不一致时把两个都摆出来，别让人以为设置没生效
            daily_text = f"每日 {daily} 自动（实际 {real}）"
            head_text = f"每日 {daily} · 实际 {real}"
        else:
            daily_text = f"每日 {daily} 自动"
            head_text = f"每日 {daily} · 已启用" if real else f"每日 {daily} · 未启用"
        with contextlib.suppress(Exception):
            self.head_daily_var.set(head_text)
        enabled = sum(1 for i in self.cfg["items"] if i.get("enabled"))
        total = len(self.cfg["items"])
        # 文案按"上次 → 清单/规则 → 定时 → 排队 → 进度文件"排，括号与冒号一律省掉：
        # 状态栏只有 9pt，字符越少越不会在窄窗下被截断
        bits = [last_text, f"清单 {enabled}/{total}", self._rule_count_text(), daily_text]
        queue_text = pending_mod.label(self.pending_ids, self.cfg["items"], limit=1)
        if queue_text:
            bits.append(queue_text)          # 运行中排着的条目要一直看得见
        bits.append("进度 progress.json")
        self.status_var.set(" · ".join(bits))
        self.status_tail_var.set(f"日志 {core.LOG_DIR}")

    def first_run(self) -> None:
        library = Path(self.cfg["settings"]["library_dir"])
        if not library.exists():
            return
        found = core.scan_library(library)
        if not found:
            return
        if messagebox.askyesno(
                APP_TITLE,
                f"识别到 {len(found)} 部成片。\n是否现在建立追更清单并自动匹配片源？\n"
                "（匹配只在柚子短剧里按剧名搜索，不会改动任何视频文件）"):
            self.scan_library()

    # ------------------------------------------------------------------ P4 对账
    def reconcile_fileops(self) -> None:
        """启动时把上次没走完的文件替换判一遍。（只判断，不动任何文件）"""
        try:
            from engine import fileops as fileops_mod
        except Exception:  # noqa: BLE001
            return
        try:
            got = fileops_mod.reconcile()
        except Exception as exc:  # noqa: BLE001
            self._ui_log(f"启动对账跳过（{type(exc).__name__}: {exc}）")
            return
        if not got["scanned"]:
            return
        self._ui_log(f"启动对账：检查了 {got['scanned']} 条未收尾的文件操作，"
                     f"{len(got['resolved_by_disk'])} 条按磁盘状态判定为已完成，"
                     f"{len(got['recovered'])} 条需要人工确认。")
        if not got["recovered"]:
            return
        lines = []
        for op in got["recovered"][:5]:
            name = Path(str(op.get("target_path") or "")).name or "（无目标路径）"
            lines.append(f"· {name}：{op.get('reason') or ''}")
        more = len(got["recovered"]) - len(lines)
        if more > 0:
            lines.append(f"……另有 {more} 条")
        messagebox.showwarning(
            APP_TITLE,
            "上次有文件替换没能确认结果，程序不会替你动这些文件，请自己核对：\n\n"
            + "\n".join(lines)
            + "\n\n详情见活动日志（任务页）。",
            parent=self.root)

    def _ui_log(self, text: str) -> None:
        """往界面下方的运行日志里追一行（不影响正在跑的进程日志）。"""
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[{datetime.now():%H:%M:%S}] {text}\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass

    def on_close(self) -> None:
        if core.running_pid():
            if not messagebox.askyesno(
                    APP_TITLE,
                    "任务正在后台运行，关闭窗口不会中断它。\n"
                    "下次打开窗口还能继续看这次的过程和结果。\n\n确定关闭？"):
                return
        self.root.destroy()


# ---------------------------------------------------------------------- 编辑对话框
class ItemDialog:
    def __init__(self, parent: tk.Tk, item: dict | None, cfg: dict) -> None:
        self.result = None
        self.item = item or core.new_item("")
        self.cfg = cfg
        self.win = tk.Toplevel(parent)
        self.win.title("编辑追更条目" if item else "添加追更条目")
        self.win.transient(parent)
        center_window(self.win, 640, 640, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)

        pad = {"padx": 12, "pady": 6}
        # footer 先 pack 到底部：表单 16 行在 580 高里已经放不下，
        # 原先把 footer 放在 body 的 grid 末尾，按钮会被整体裁到窗口外
        footer = ttk.Frame(self.win, padding=(14, 0, 14, 12))
        footer.pack(side="bottom", fill="x")
        # 主操作贴最右（Windows 惯例）：先 pack 的贴边，所以保存先 pack
        ttk.Button(footer, text="保存", width=9, style="Accent.TButton",
                   command=self._save).pack(side="right")
        ttk.Button(footer, text="取消", width=9,
                   command=self.win.destroy).pack(side="right", padx=(0, 8))
        body = ttk.Frame(self.win, padding=14)
        body.pack(fill="both", expand=True)

        self.name_var = tk.StringVar(value=self.item.get("name") or "")
        self.kind_var = tk.StringVar(value=self.item.get("kind") or "youzi")
        self.url_var = tk.StringVar(value=self.item.get("url") or "")
        self.chat_var = tk.StringVar(value=self.item.get("telegram_chat") or "")
        self.match_var = tk.StringVar(value=self.item.get("match") or "")
        self.season_var = tk.StringVar(value=str(self.item.get("season") or 1))
        self.file_var = tk.StringVar(value=self.item.get("merged_file") or "")
        self.upto_var = tk.StringVar(value=str(self.item.get("have_upto") or 0))
        self.material_var = tk.StringVar(value=self.item.get("material_dir") or "")
        self.enabled_var = tk.BooleanVar(value=bool(self.item.get("enabled")))
        self.automerge_var = tk.BooleanVar(value=bool(self.item.get("auto_merge", True)))
        self.note_var = tk.StringVar(value=self.item.get("note") or "")

        ttk.Label(body, text="剧名").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.name_var, width=44).grid(row=0, column=1, columnspan=3,
                                                                   sticky="we", **pad)

        ttk.Label(body, text="来源类型").grid(row=1, column=0, sticky="w", **pad)
        kind_box = ttk.Combobox(body, textvariable=self.kind_var, state="readonly",
                                values=("youzi", "telegram"), width=14)
        kind_box.grid(row=1, column=1, sticky="w", **pad)
        kind_box.bind("<<ComboboxSelected>>", lambda e: self._toggle())

        self.lbl_url = ttk.Label(body, text="剧集页链接")
        self.lbl_url.grid(row=2, column=0, sticky="nw", **pad)
        self.ent_url = ttk.Entry(body, textvariable=self.url_var, width=44)
        self.ent_url.grid(row=2, column=1, columnspan=3, sticky="we", **pad)
        ttk.Label(body, text="例：https://youzidj.com/dramas/xxx/",
                  style="Hint.TLabel").grid(row=3, column=1, columnspan=3, sticky="w", padx=12)

        self.lbl_chat = ttk.Label(body, text="Telegram 频道")
        self.lbl_chat.grid(row=4, column=0, sticky="nw", **pad)
        self.ent_chat = ttk.Entry(body, textvariable=self.chat_var, width=44)
        self.ent_chat.grid(row=4, column=1, columnspan=3, sticky="we", **pad)
        ttk.Label(body, text="可留空：留空则首次检查时在全部已加入的频道里按剧名找，找到就记住那个频道",
                  style="Hint.TLabel").grid(row=5, column=1, columnspan=3, sticky="w", padx=12)

        self.lbl_match = ttk.Label(body, text="文件名关键字")
        self.lbl_match.grid(row=6, column=0, sticky="w", **pad)
        self.ent_match = ttk.Entry(body, textvariable=self.match_var, width=24)
        self.ent_match.grid(row=6, column=1, sticky="w", **pad)
        ttk.Label(body, text="只追文件名包含这个词的视频（留空=全部）",
                  style="Hint.TLabel").grid(row=6, column=2, columnspan=2, sticky="w")

        ttk.Separator(body, orient="horizontal").grid(row=7, column=0, columnspan=4,
                                                      sticky="we", pady=10)

        ttk.Label(body, text="季号").grid(row=8, column=0, sticky="w", **pad)
        ttk.Spinbox(body, from_=0, to=99, textvariable=self.season_var, width=6).grid(
            row=8, column=1, sticky="w", **pad)

        ttk.Label(body, text="已收录到第几集").grid(row=9, column=0, sticky="w", **pad)
        ttk.Spinbox(body, from_=0, to=9999, textvariable=self.upto_var, width=8).grid(
            row=9, column=1, sticky="w", **pad)

        ttk.Label(body, text="现有成片").grid(row=10, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.file_var, width=34).grid(row=10, column=1, columnspan=2,
                                                                   sticky="we", **pad)
        ttk.Button(body, text="浏览", width=6, command=self._pick_file).grid(row=10, column=3, **pad)

        ttk.Label(body, text="素材目录").grid(row=11, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.material_var, width=34).grid(row=11, column=1, columnspan=2,
                                                                       sticky="we", **pad)
        ttk.Button(body, text="浏览", width=6, command=self._pick_material).grid(row=11, column=3, **pad)
        ttk.Label(body, text="留空=用全局素材目录", style="Hint.TLabel").grid(
            row=12, column=1, columnspan=3, sticky="w", padx=12)

        ttk.Checkbutton(body, text="启用（参与每天自动检查）", variable=self.enabled_var).grid(
            row=13, column=1, sticky="w", **pad)
        self.chk_auto = ttk.Checkbutton(body, text="下载后自动并入现有成片",
                                        variable=self.automerge_var)
        self.chk_auto.grid(row=14, column=1, sticky="w", **pad)

        ttk.Label(body, text="备注").grid(row=15, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.note_var, width=44).grid(row=15, column=1, columnspan=3,
                                                                   sticky="we", **pad)

        body.columnconfigure(1, weight=1)
        self._toggle()
        self.win.wait_window()

    def _toggle(self) -> None:
        telegram = self.kind_var.get() == "telegram"
        for widget in (self.lbl_url, self.ent_url):
            widget.configure(state="disabled" if telegram else "normal")
        for widget in (self.lbl_chat, self.ent_chat, self.lbl_match, self.ent_match):
            widget.configure(state="normal" if telegram else "disabled")
        self.chk_auto.configure(state="normal")

    def _pick_file(self) -> None:
        path = filedialog.askopenfilename(
            title="选择现有成片",
            initialdir=str(Path(self.file_var.get()).parent) if self.file_var.get() else None,
            filetypes=[("视频", "*.mp4 *.mkv *.mov"), ("全部", "*.*")])
        if path:
            self.file_var.set(path)
            parsed = core.parse_merged_file(Path(path))
            if parsed:
                self.upto_var.set(str(parsed["end"]))
                if not self.name_var.get().strip():
                    self.name_var.set(parsed["name"])
                self.season_var.set(str(parsed["season"]))

    def _pick_material(self) -> None:
        folder = filedialog.askdirectory(title="选择素材目录")
        if folder:
            self.material_var.set(folder)

    def _save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror(APP_TITLE, "剧名不能为空。", parent=self.win)
            return
        kind = self.kind_var.get()
        if kind == "youzi" and not self.url_var.get().strip():
            messagebox.showerror(APP_TITLE, "柚子短剧条目需要填剧集页链接。", parent=self.win)
            return
        try:
            season = int(self.season_var.get() or 0)
            upto = int(self.upto_var.get() or 0)
        except ValueError:
            messagebox.showerror(APP_TITLE, "季号和集数要填数字。", parent=self.win)
            return
        merged = self.file_var.get().strip()
        if merged and not Path(merged).exists():
            if not messagebox.askyesno(APP_TITLE, "这个成片文件现在不存在，仍然保存吗？", parent=self.win):
                return
        url = core.normalize_series_url(self.url_var.get().strip()) if kind == "youzi" else ""
        guess = core.source_id_of_url(url)
        if guess and guess != self.item.get("source_id"):
            # 粘贴的是野果的链接、来源还留着柚子，就会「一集都解析不出来」
            self.item["sources"] = []
            self.item["sources_at"] = ""
            self.win.bell()
            messagebox.showinfo(
                APP_TITLE,
                f"这个链接是{core.SRC_LABELS.get(guess, guess)}的，"
                f"来源已自动改成{core.SRC_LABELS.get(guess, guess)}。",
                parent=self.win)
        typed_chat = self.chat_var.get().strip() if kind == "telegram" else ""
        self.item.update({
            "name": name,
            "kind": kind,
            "url": url,
            "source_id": guess or self.item.get("source_id") or "youzi",
            "telegram_chat": typed_chat,
            # 手动填了频道 = 锁定这一个频道，之前「不限频道」的合并清单要清掉；
            # 留空则继续按「全部来源频道合并」去追（检查时会重新核实各频道）。
            "telegram_chats": [] if typed_chat else (self.item.get("telegram_chats") or []),
            "match": self.match_var.get().strip() if kind == "telegram" else "",
            "season": season,
            "merged_file": merged,
            "have_upto": upto,
            "material_dir": self.material_var.get().strip(),
            "enabled": bool(self.enabled_var.get()),
            "auto_merge": bool(self.automerge_var.get()),
            "note": self.note_var.get().strip(),
        })
        self.result = self.item
        self.win.destroy()


class SmartAddDialog:
    """添加条目：只填一个剧名。

    先去聚合影库搜（1 秒级、命中率高），影库里没有才去清单里已经在追的 Telegram 频道搜。
    搜到的候选列出来选一条；「旧成片 / 已经到第几集」自动从成片库认，认不到就从 0 开始。
    """

    ADD_DIALOG_W = 820       # 默认宽；候选多、名字长时 `_fit_cols()` 会按内容撑宽

    def __init__(self, parent: tk.Tk, cfg: dict, on_built=None) -> None:
        self.result: dict | None = None
        self.cfg = cfg
        self.alive = True
        self.hits: list[dict] = []
        self.local: dict | None = None
        self._rows: list[tuple] = []
        self.col_fit: dict = {}
        # 搜索跑在后台线程，线程里只往队列丢消息，Tk 控件一律在主线程改
        # （子线程直接调 after 会报 "main thread is not in main loop"）
        self._queue: queue.Queue = queue.Queue()

        self.win = tk.Toplevel(parent)
        self.win.title("添加追更条目")
        self.win.transient(parent)
        center_window(self.win, self.ADD_DIALOG_W, 540, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        # 表格是弹性区，footer 必须在它之前 pack 到底部，否则会被表格挤成 0 高
        footer = ttk.Frame(self.win, padding=(14, 0, 14, 12))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="添加选中", width=10, style="Accent.TButton",
                   command=self._add).pack(side="right")
        ttk.Button(footer, text="取消", width=9, command=self._close).pack(side="right", padx=(0, 8))

        body = ttk.Frame(self.win, padding=14)
        body.pack(fill="both", expand=True)

        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="剧名").pack(side="left")
        self.name_var = tk.StringVar(value="")
        self.ent = ttk.Entry(top, textvariable=self.name_var, width=40)
        self.ent.pack(side="left", padx=(8, 8), fill="x", expand=True)
        self.ent.focus_set()
        self.btn_search = ttk.Button(top, text="搜索", width=8, command=self._search)
        self.btn_search.pack(side="left")
        self.win.bind("<Return>", lambda e: self._search())

        # 资源库：默认聚合影库；选 Telegram 就自己指定频道，不去影库
        row2 = ttk.Frame(body)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Label(row2, text="资源库").pack(side="left")
        self.res_var = tk.StringVar(value=RES_JUHE)
        self.cbo_res = ttk.Combobox(row2, textvariable=self.res_var, width=18,
                                    state="readonly",
                                    values=(RES_JUHE, RES_TG, RES_AUTO))
        self.cbo_res.pack(side="left", padx=(8, 12))
        self.cbo_res.bind("<<ComboboxSelected>>", lambda e: self._on_res_change())
        self.lbl_chat = ttk.Label(row2, text="频道（留空=所有频道合并）")
        self.var_chat = tk.StringVar(value="")
        self.ent_chat = ttk.Entry(row2, textvariable=self.var_chat)

        self.hint = ttk.Label(body, text="在聚合影库的所有片源里搜（柚子、野果等）。",
                              style="Hint.TLabel")
        self.hint.pack(anchor="w", pady=(6, 0))

        self.status = ttk.Label(body, text="填剧名，回车搜索", style="Hint.TLabel")
        self.status.pack(anchor="w", pady=(6, 6))

        cols = ("source", "title", "ep", "detail", "score")
        # 底部这行是固定高度，必须在弹性表格之前 pack：Tk 的 pack 先到先得，
        # 反过来时 expand 的表格会把这一行压成十几像素，字被上下裁掉半截。
        self.local_var = tk.BooleanVar(value=False)
        loc = ttk.Frame(body)
        loc.pack(side="bottom", fill="x", pady=(10, 0))
        # 信息在左、开关在右，用 grid 让左边的 label 只拿"剩下的宽度"：
        # 以前两边都 pack，左侧"成片库里有：<长文件名>"一长就把右边的
        # 「接着往后续集」整个挤出窗口，只剩半个字露在外面。
        loc.columnconfigure(0, weight=1)
        self.local_lbl = ttk.Label(loc, text="还没搜索", style="Hint.TLabel",
                                   justify="left", wraplength=560)
        self.local_lbl.grid(row=0, column=0, sticky="w")
        self.chk_local = ttk.Checkbutton(loc, text="接着往后续集", variable=self.local_var,
                                         state="disabled")
        self.chk_local.grid(row=0, column=1, sticky="e", padx=(12, 0))

        def _wrap(_event=None) -> None:
            """换行宽度按"这一行的实际宽度减掉开关的宽度"来定，文字长就折行而不是被裁。"""
            avail = loc.winfo_width() - self.chk_local.winfo_reqwidth() - 16
            if avail > 120:
                self.local_lbl.configure(wraplength=avail)

        loc.bind("<Configure>", _wrap)

        # 树单独放进一层：空态要铺满整块（含表头），挂在树自己身上只能盖中间一小块
        self.tv_box = ttk.Frame(body)
        self.tv_box.pack(fill="both", expand=True)
        self.tv = ttk.Treeview(self.tv_box, columns=cols, show="headings", height=8,
                               selectmode="browse")
        # 列的初值只当"最小值"用；真正宽度每轮由 `_fit_cols()` 按内容算
        # （写死的 220px 会把「我在修仙世界当咸鱼的那些年第二季（黄果版）」切成半句）
        self.specs = {"source": ("来源", 96, "w"), "title": ("搜到的剧名", 220, "w"),
                      "ep": ("集数", 92, "center"), "detail": ("站点 / 频道", 240, "w"),
                      "score": ("相似度", 64, "center")}
        ui_w.configure_columns(
            self.tv, self.specs, stretch=("title", "detail"))
        self.tv.pack(fill="both", expand=True)
        # 放不下时显示 …（全文悬停可见），别让 Tk 把中文字硬切成半截
        ui_w.attach_tree_elide(self.tv)
        ui_w.attach_cell_tips(self.tv)
        self.tv.bind("<Double-1>", lambda e: self._add())
        # 空表格先给一句人话：不然一进来就是一片白，像界面没加载完
        self.tv_empty = ui_w.empty_state(
            self.tv_box, "还没有候选", "填剧名回车，搜到的剧会列在这里", icon=36,
            bg=ui_theme.SURFACE)
        self.tv_empty.place(x=0, y=0, relwidth=1, relheight=1)
        self.tv.configure(show="")      # 还没有行，表头也别亮着

        if on_built:                    # 取证钩子：窗口建好、还没进模态循环前回调一次
            on_built(self)
        self.win.wait_window()

    # ------------------------------------------------------------------ 资源库
    def _mode(self) -> str:
        return RES_MODES.get(self.res_var.get(), "juhe")

    def _on_res_change(self) -> None:
        """选 Telegram 才露出频道输入框，并说清要填什么。"""
        if self._mode() == "telegram":
            self.lbl_chat.pack(side="left")
            self.ent_chat.pack(side="left", padx=(8, 0), fill="x", expand=True)
            self.ent_chat.focus_set()
            self.hint.configure(
                text="在 Telegram 里搜：可留空，留空就在全部已加入的频道里按剧名搜；"
                     "也可以填 @用户名、t.me/xxx 或 -100 开头的频道 ID 只搜一个频道。")
        else:
            self.lbl_chat.pack_forget()
            self.ent_chat.pack_forget()
            if self._mode() == "juhe":
                self.hint.configure(text="在聚合影库的所有片源里搜（柚子、野果等）。")
            else:
                self.hint.configure(
                    text="先在聚合影库所有片源里搜；一条像的都没有，再去清单里已在追的 Telegram 频道找。")

    # ------------------------------------------------------------------ 搜索
    def _show_empty(self, show: bool, title: str | None = None,
                    sub: str | None = None) -> None:
        """空态显隐 + 表头开关，和主窗口监控页同一套口径（没行就不该亮表头）。"""
        box = getattr(self, "tv_empty", None)
        if box is None:
            return
        if title is not None or sub is not None:
            box.set_text(title, sub)
        shown = bool(box.place_info())
        if show and not shown:
            box.place(x=0, y=0, relwidth=1, relheight=1)
        elif not show and shown:
            box.place_forget()
        try:
            wants_head = not show
            has_head = "headings" in str(self.tv.cget("show"))
            if has_head != wants_head:
                self.tv.configure(show="headings" if wants_head else "")
        except tk.TclError:
            pass

    def _search(self) -> None:
        title = self.name_var.get().strip()
        if not title:
            messagebox.showinfo(APP_TITLE, "先填剧名。", parent=self.win)
            return
        mode = self._mode()
        chat = self.var_chat.get().strip()
        self.btn_search.configure(state="disabled")
        self._show_empty(True, "正在搜索…", "搜到后会一条条列在这里")
        self.tv.delete(*self.tv.get_children())
        self.hits = []
        self.local = None
        self.local_var.set(False)
        self.chk_local.configure(state="disabled")
        self.local_lbl.configure(text="搜索中…")
        if mode == "telegram":
            self.status.configure(text=f"正在 {chat} 里搜…" if chat else "正在全部 Telegram 会话里搜…")
        elif mode == "juhe":
            self.status.configure(text="正在聚合影库搜…")
        else:
            self.status.configure(text="正在聚合影库搜（没有再去已追频道）…")

        def log(msg: str) -> None:
            text = str(msg).strip()
            if text and self.alive:
                self._queue.put(("log", text, ""))

        def work() -> None:
            try:
                res = core.smart_search(title, self.cfg, log, mode=mode, chat=chat)
                self._queue.put(("done", res, ""))
            except Exception as exc:      # noqa: BLE001
                self._queue.put(("done", None, str(exc)))

        import threading
        threading.Thread(target=work, daemon=True).start()
        self._poll()

    def _poll(self) -> None:
        """主线程这边不停地从队列取消息，再改界面。"""
        if not self.alive:
            return
        try:
            while True:
                kind, payload, extra = self._queue.get_nowait()
                if kind == "log":
                    self.status.configure(text=payload)
                elif kind == "done":
                    self._done(payload, extra)
                    return
        except queue.Empty:
            pass
        self.win.after(120, self._poll)

    def _done(self, res: dict | None, error: str) -> None:
        if not self.alive:
            return
        self.btn_search.configure(state="normal")
        if error or res is None:
            self.status.configure(text=f"搜索失败：{error or '没有结果'}")
            self.local_lbl.configure(text="没搜到，旧成片也没法认")
            self._show_empty(True, "没搜到", "换个更短的剧名再试，或改资源库")
            return
        self.hits = list(res.get("candidates") or [])
        self.local = res.get("local")
        self._rows = [(
            cand.get("source_label") or cand.get("source") or "",
            cand.get("title") or "",
            self._episode_text(cand),
            cand.get("detail") or "",
            f"{float(cand.get('score') or 0):.2f}",
        ) for cand in self.hits]
        for values in self._rows:
            self.tv.insert("", "end", values=values)
        self.tv.after_idle(self._fit_cols)
        if self.hits:
            self._show_empty(False)
            first = self.tv.get_children()[0]
            self.tv.selection_set(first)
            self.tv.focus(first)
            self.status.configure(text=f"找到 {len(self.hits)} 条，选一条双击或点「添加选中」")
        else:
            note = "；".join(res.get("notes") or []) or "哪里都没搜到"
            self.status.configure(text=f"没找到（{note}）")
            self._show_empty(True, "没搜到", note)
        typed = self.name_var.get().strip()
        typed_season = core.season_from_name(typed) or 1
        file_season = int((self.local or {}).get("season") or 1)
        if self.local and file_season == typed_season:
            # 两边版本写法不一致（一边写了 2048版/51版，一边没写）时给一句提醒：
            # 可能是同一部，也可能是同名另一版，勾之前自己确认一下。
            _fbase, file_tag = core.split_title_tag(str(self.local.get("name") or ""))
            _tbase, typed_tag = core.split_title_tag(typed)
            hint = " · 版本写法不同，确认是同一部再勾" if bool(file_tag) != bool(typed_tag) else ""
            self.local_lbl.configure(
                text=f"成片库里有：{_mid_ellipsis(Path(self.local['path']).name, 34)}"
                     f"（到第 {self.local['end']} 集）{hint}")
            self.chk_local.configure(state="normal")
            self.local_var.set(True)
        elif self.local:
            # 成片库里只有别的季的成片：第 1 季的 15 集不是第 2 季的进度，不能勾
            self.local_lbl.configure(
                state="normal",
                text=f"成片库里只有第 {file_season} 季的："
                     f"{_mid_ellipsis(Path(self.local['path']).name, 28)}"
                     f"（到第 {self.local['end']} 集）—— 不是这一季，不沿用")
            self.chk_local.configure(state="disabled")
            self.local_var.set(False)
        else:
            self.local_lbl.configure(text="成片库里没找到同名旧成片，将从第 0 集开始新建")
        # 清单里已经有的，搜出来就说清楚，别让人加完才被拦
        dup, _score = core.find_same_item(self.cfg, typed)
        if dup:
            have = int(dup.get("have_upto") or 0)
            state_text = f"本地已到第 {have} 集" if have else "本地还没有集数"
            self.status.configure(
                text=f"⚠ 清单里已经有「{dup.get('name')}」（{state_text}），"
                     f"添加会直接追更这一条，不会重复建")
        else:
            near, near_score = core.find_similar_item(self.cfg, typed)
            if near:
                # 走到这里的只剩「同一季、版本写法不同或一方没写版本」那种（不同版、
                # 不同季在 find_similar_item 里就已经出局），所以说「相近」而不是「同一部」。
                self.status.configure(
                    text=f"清单里有相近的「{near.get('name')}」（相似度 {near_score:.2f}）。"
                         f"要接着它追就在清单里编辑那一条；确认是另一部再添加")

    def _fit_cols(self) -> None:
        """按内容算列宽：整列读得完就整列读完，读不完才让「…」收尾。

        以前列宽写死（剧名 220 / 站点 230），长剧名和长站点路径都被 Tk 从中间切掉，
        连"是不是同一部"都看不全。现在先量「表头 + 每一格」要多宽：
        1) 内容总量超过当前窗口就从 820 撑宽（最多到屏幕 92%，再把窗口收在屏内）；
        2) 撑完还够就把余量按 45/55 分给剧名和站点；
        3) 实在不够（超长剧名）才按比例摊，每列不低于需求的 55%，
           摊完仍放不下的列记进 `col_fit["cut"]`（悬停能看到全文）。
        """
        cols = ("source", "title", "ep", "detail", "score")
        head = {c: self.specs[c][0] for c in cols}
        pad = ui_theme.px(self.tv, 22)
        cell_pad = ui_theme.px(self.tv, 14)
        need = {c: ui_w.measure_text(self.tv, head[c]) + pad for c in cols}
        for row in self._rows:
            for c, text in zip(cols, row):
                need[c] = max(need[c], ui_w.measure_text(self.tv, str(text)) + cell_pad)

        # 1) 内容比窗口宽：先把窗口撑到刚好放得下（不超过屏幕 92%）
        want = int(sum(need.values())) + ui_theme.px(self.win, 64)
        try:
            cap = int(self.win.winfo_screenwidth() * 0.92)
            cur = int(self.win.winfo_width())
            target = min(max(want, self.ADD_DIALOG_W), cap)
            if target > cur:
                self.win.geometry(f"{target}x{max(int(self.win.winfo_height()), 420)}")
                self.win.update_idletasks()
        except Exception:      # noqa: BLE001 - 撑不动就按当前宽度摊，不影响出图
            pass

        avail = max(320, self.tv.winfo_width() - ui_theme.px(self.tv, 20))
        fixed = {"ep": need["ep"], "score": need["score"]}
        flex = ["source", "title", "detail"]
        left = max(120, avail - sum(fixed.values()))
        flex_need = sum(need[c] for c in flex)
        widths = dict(fixed)
        if flex_need <= left:
            extra = left - flex_need
            widths.update({c: need[c] for c in flex})
            widths["title"] += int(extra * 0.45)
            widths["detail"] += int(extra * 0.55)
        else:
            k = left / flex_need
            for c in flex:
                widths[c] = max(need[c] * 0.55, need[c] * k)   # 不许缩到半句以下
        for c in cols:
            self.tv.column(c, width=int(widths[c]),
                           minwidth=int(min(widths[c], need[c] * 0.55)))
        self.col_fit = {
            "avail": int(avail),
            "need": {c: int(need[c]) for c in cols},
            "width": {c: int(self.tv.column(c, "width")) for c in cols},
            "cut": [c for c in cols if self.tv.column(c, "width") < need[c]],
        }

    @staticmethod
    def _episode_text(cand: dict) -> str:
        """集数一列：影库候选报「共 N 集」，Telegram 候选报「第 N 集」（区间在旁列）。

        影库的集数要额外读一次剧集页，读不到时留空显示「—」——不拿别的数字顶上。
        """
        total = int(cand.get("episodes") or 0)
        latest = int(cand.get("latest") or 0)
        if str(cand.get("kind") or "") != "telegram" and total:
            return f"共 {total} 集"
        return f"第 {latest} 集" if latest else "—"

    # ------------------------------------------------------------------ 添加
    def _add(self) -> None:
        sel = self.tv.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "先在上面选一条结果。", parent=self.win)
            return
        cand = self.hits[self.tv.index(sel[0])]
        title = self.name_var.get().strip()
        item = core.new_item(title, enabled=True)
        if cand.get("kind") == "telegram":
            item["kind"] = "telegram"
            chats = [c for c in (cand.get("chats") or []) if isinstance(c, dict)]
            if chats and not str(cand.get("chat") or "").strip():
                # 不限频道：条目只记「这部剧的全部来源频道」，不锁死某一个频道。
                # 集数按并集算，下载时每一集回它自己的频道去取。
                item["telegram_chat"] = ""
                item["telegram_chats"] = [{"chat": core.normalize_chat_ref(c["chat"]),
                                           "chat_id": int(c.get("chat_id") or 0),
                                           "title": str(c.get("title") or c["chat"])}
                                          for c in chats]
                names = "、".join(str(c.get("title") or c.get("chat")) for c in chats)
                origin = f"不限频道（{len(chats)} 个频道合并）"
                item["note"] = f"{origin}：{names}｜频道里的标题：{cand.get('title')}"
            else:
                item["telegram_chat"] = core.normalize_chat_ref(str(cand.get("chat") or ""))
                origin = ("自选频道" if self.var_chat.get().strip() else "全部会话里搜到") \
                    if self._mode() == "telegram" else "已追频道里搜到"
                item["note"] = (f"{origin}：{cand.get('chat_title') or cand.get('chat')}"
                                f"｜频道里的标题：{cand.get('title')}")
        else:
            item["kind"] = "youzi"
            item["source_id"] = cand.get("source") or "youzi"
            item["url"] = cand.get("url") or ""
            item["note"] = "从聚合影库搜到"
        want_season = core.season_from_name(title) or 1
        item["season"] = want_season
        if self.local_var.get() and self.local:
            file_season = int(self.local.get("season") or 1)
            if file_season == want_season:
                item["merged_file"] = self.local["path"]
                item["have_upto"] = int(self.local.get("end") or 0)
                item["output_dir"] = str(Path(self.local["path"]).parent)
            else:
                # 季号对不上的旧成片绝不能当本条进度：第 1 季的 15 集不是第 2 季的
                # 15 集，认了就会被源上只有 12 集的第 2 季判成「已最新」，永远不更新。
                item["note"] = (f"{item.get('note') or ''}｜成片库里的旧成片是第 "
                                f"{file_season} 季，未沿用，从第 0 集开始")
        self.result = item
        self._close()

    def _close(self) -> None:
        self.alive = False
        self.win.destroy()


class EpisodeLedgerDialog:
    """集表：这条剧的每一集在成片里的位置。

    水位（第 N 集）回答"追到哪了"，这张表回答"1..N 里到底缺不缺、每集多长"。
    来源分三级：合并时记账（最准）、从日志回溯、按集数均分（只当参考）。
    """

    SOURCE_TEXT = {"merge": "合并记账", "log": "日志回溯", "estimate": "按集数均分"}

    def __init__(self, app: "App", item: dict) -> None:
        self.app = app
        self.item = item
        self.asset_id = str(item.get("id") or "")
        path = Path(str(item.get("merged_file") or ""))

        self.win = tk.Toplevel(app.root)
        self.win.title(f"集表 · {item.get('name') or '—'}")
        self.win.transient(app.root)
        center_window(self.win, 720, 520, app.root)
        ui_theme.style_dialog(self.win)

        head = ttk.Frame(self.win, padding=(12, 10))
        head.pack(fill="x")
        self.head_var = tk.StringVar()
        ttk.Label(head, textvariable=self.head_var, style="Hint.TLabel").pack(anchor="w")
        ttk.Label(head, text=f"成片：{path.name}",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 0))
        # P1（v1.15.13）：缺集清单**常驻**在这里，不跟着日志滚走。
        # 数据只有一个来源：最近一次统一搜索的覆盖情况（core.tg_coverage_of），
        # 界面不再按水位自己另算一遍，免得日志、状态栏、这张表三个数字。
        self.miss_var = tk.StringVar(value="缺集清单：还没检查过（点「检查」后这里会常驻）")
        ttk.Label(head, textvariable=self.miss_var, style="Hint.TLabel",
                  justify="left", anchor="w", wraplength=680).pack(anchor="w", pady=(4, 0))

        footer = ttk.Frame(self.win, padding=(12, 10))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="刷新", command=self.refresh).pack(side="left")
        self.btn_estimate = ttk.Button(footer, text="按集数估算…", command=self.estimate)
        self.btn_estimate.pack(side="left", padx=(8, 0))
        ttk.Button(footer, text="关闭", command=self.win.destroy).pack(side="right")

        frame = ttk.Frame(self.win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        columns = ("no", "dur", "start", "end", "source", "verified", "note")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=14)
        for key, (text, width, anchor) in {
            "no": ("集", 46, "center"),
            "dur": ("时长", 82, "center"),
            "start": ("起点", 78, "center"),
            "end": ("终点", 78, "center"),
            "source": ("来源", 84, "center"),
            "verified": ("逐集校验", 70, "center"),
            "note": ("备注", 200, "w"),
        }.items():
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "note"))
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.tag_configure("weak", foreground=ui_theme.INK_DIM)
        self.empty = ui_w.empty_state(
            frame, "这条还没有集表", "跑一轮追更时会自动记下来；"
                                     "也可以先按集数估算一个（只说明有几集，不说明每集边界）",
            icon=32, bg=ui_theme.SURFACE)

        self.refresh()

    def refresh(self) -> None:
        self._show_coverage()
        rows = ep_engine.load(self.asset_id)
        self.tree.delete(*self.tree.get_children())
        have = int(self.item.get("have_upto") or 0)
        if not rows:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
            self.head_var.set(f"水位：第 {have} 集 · 还没有集表")
            self.btn_estimate.configure(state="normal")
            return
        self.empty.place_forget()
        for r in rows:
            dur = r.get("duration")
            weak = str(r.get("source") or "") != "merge" or not int(r.get("verified") or 0)
            self.tree.insert("", "end", values=(
                r.get("episode_no"),
                core.human_duration(dur) if dur else "—",
                core.human_duration(r.get("start_sec")) if r.get("start_sec") is not None else "—",
                core.human_duration(r.get("end_sec")) if r.get("end_sec") is not None else "—",
                self.SOURCE_TEXT.get(str(r.get("source") or ""), str(r.get("source") or "")),
                "是" if int(r.get("verified") or 0) else "否",
                r.get("note") or "",
            ), tags=("weak",) if weak else ())
        info = ep_engine.summary(rows)
        lack = ep_engine.missing(rows, have)
        tail = f"；1..{have} 里缺第 {'、'.join(str(n) for n in lack[:10])} 集" if lack else \
            ("；1..%d 没有缺号" % have if have else "")
        self.head_var.set(
            f"水位：第 {have} 集 · 账本 {info['count']} 集（{info['first']}–{info['last']}）"
            f"，总长 {core.human_duration(info['duration'])}"
            f"，逐集校验 {info['verified']} 条{tail}")
        self.btn_estimate.configure(state="normal" if info["verified"] < info["count"] else "disabled")

    def _show_coverage(self) -> None:
        """缺集清单（常驻行）：只读最近一次统一搜索的结论，这里绝不另算一遍。"""
        cov = core.tg_coverage_of(self.item)
        if not cov:
            self.miss_var.set("缺集清单：还没检查过（点一次「检查」，这里就会常驻显示）")
            return
        miss = cov.get("missing") or []
        txt = (f"缺集清单（统一搜索 {cov.get('at') or '—'}）：到第 {cov.get('latest')} 集、"
               f"见到 {cov.get('episodes')} 集")
        if miss:
            head = "、".join(str(n) for n in miss[:12]) + ("…" if len(miss) > 12 else "")
            txt += f"；缺 {len(miss)} 集：第 {head}"
        else:
            txt += f"；1..{cov.get('latest')} 没有缺号"
        if int(cov.get("pending") or 0):
            txt += f"；{int(cov['pending'])} 条集号冲突挂「待人工」，原成片未动"
        self.miss_var.set(txt)

    def estimate(self) -> None:
        """按集数把成片总时长均分，先给一条能用的账本（明确标成估算）。"""
        path = Path(str(self.item.get("merged_file") or ""))
        have = int(self.item.get("have_upto") or 0)
        if not path.is_file():
            messagebox.showwarning(APP_TITLE, f"成片不在了，没法量时长：\n{path}", parent=self.win)
            return
        if have <= 0:
            messagebox.showinfo(APP_TITLE, "这条还没记到第几集，先确认水位再估算", parent=self.win)
            return
        try:
            ffprobe = str(core.ffmpeg_paths(self.app.cfg)[1] or "")
        except Exception:      # noqa: BLE001
            ffprobe = ""
        dur, err = verify_mod.probe_duration(path, ffprobe)
        if not dur:
            messagebox.showwarning(APP_TITLE, f"读不出时长：{err}", parent=self.win)
            return
        n = ep_engine.estimate_from_duration(self.asset_id, path, dur, have)
        if n:
            self.app.status_var.set(
                f"已按集数估算「{self.item.get('name')}」：{n} 集，每集约 "
                f"{core.human_duration(dur / have)}（估算，不是逐集校验）")
        self.refresh()


class FamilyDialog:
    """同剧多版本：同一个基名下的所有版本与季（各自独立追更，但同属一部）。

    原来叫「版本族谱」——"族谱"是内部概念，用户看不出它是"同一部剧的
    各种写法/季各追到第几集"，所以界面上一律改成「同剧多版本」。
    """

    def __init__(self, app: "App", item: dict) -> None:
        self.app = app
        self.item = item
        self.win = tk.Toplevel(app.root)
        self.win.title(f"同剧多版本 · {item.get('name') or '—'}")
        self.win.transient(app.root)

        # 高度跟着条目数走：只有两条的小族不该撑出大半屏空白
        rows = 1
        fam = family_mod.family_of(list((app.cfg or {}).get("items") or []),
                                   str(item.get("id") or ""))
        if fam:
            rows = len(fam["members"])
        h = max(300, min(640, 232 + rows * 26))
        center_window(self.win, 760, h, app.root)
        ui_theme.style_dialog(self.win)

        head = ttk.Frame(self.win, padding=(12, 10, 12, 4))
        head.pack(fill="x")
        self.head_var = tk.StringVar()
        ttk.Label(head, textvariable=self.head_var, style="Bold.TLabel").pack(anchor="w")
        self.warn_var = tk.StringVar()
        self.warn_label = ttk.Label(head, textvariable=self.warn_var, style="Warn.TLabel")
        self.warn_label.pack(anchor="w", pady=(3, 0))
        ttk.Label(head, text="同名不同写法算同一部；版本或季不同就是各自独立的一条，"
                            "集数各算各的。",
                  style="Hint.TLabel").pack(anchor="w", pady=(3, 0))

        footer = ttk.Frame(self.win, padding=(12, 10))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="刷新", command=self.refresh).pack(side="left")
        ttk.Button(footer, text="关闭", command=self.win.destroy).pack(side="right")

        frame = ttk.Frame(self.win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        columns = ("mark", "name", "season", "tag", "have", "file", "enabled")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings",
                                 height=max(3, rows))
        for key, (text, width, anchor) in {
            "mark": ("", 30, "center"),
            "name": ("剧名", 210, "w"),
            "season": ("季", 64, "center"),
            "tag": ("版本标记", 74, "center"),
            "have": ("本地集数", 70, "center"),
            "file": ("成片", 190, "w"),
            "enabled": ("启用", 40, "center"),
        }.items():
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key in ("name", "file")))
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.tag_configure("me", background=ui_theme.BRAND_SOFT)
        self.tree.tag_configure("off", foreground=ui_theme.INK_DIM)
        self.empty = ui_w.empty_state(
            frame, "这一条还没进任何族", "名字里既没有同基名的其他版本，也没有其他季",
            icon=32, bg=ui_theme.SURFACE)

        self.refresh()

    def refresh(self) -> None:
        self.items = list((self.app.cfg or {}).get("items") or [])
        fam = family_mod.family_of(self.items, str(self.item.get("id") or ""))
        self.tree.delete(*self.tree.get_children())
        if not fam:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
            self.head_var.set("没有同一部剧的其它版本或季")
            return
        self.empty.place_forget()
        me = str(self.item.get("id") or "")
        for m in fam["members"]:
            tags: list[str] = []
            if m["id"] == me:
                tags.append("me")
            if not m["enabled"]:
                tags.append("off")
            self.tree.insert("", "end", values=(
                "◀ 这条" if m["id"] == me else "",
                m["name"],
                f"第 {m['season']} 季",
                m["tag"] or "—",
                m["have"] or "—",
                Path(m["file"]).name if m["file"] else "（还没有成片）",
                "是" if m["enabled"] else "否",
            ), tags=tuple(tags))
        seasons = "、".join(f"第 {s} 季" for s in fam["seasons"])
        tags_txt = "、".join(fam["tags"]) if fam["tags"] else "无（同名不同季）"
        self.head_var.set(f"「{fam['base']}」同一部共 {len(fam['members'])} 条　·　"
                          f"季：{seasons}　·　版本：{tags_txt}")
        dupes = fam["dupes"]
        if dupes:
            n = sum(len(g["members"]) - 1 for g in dupes)
            self.warn_var.set(f"注意：有 {n} 条和别的条目同季又同版本，可能是重复条目，值得核对")
        else:
            self.warn_var.set("")


class SourceHistoryDialog:
    """来源检查历史（v1.6）：`source` 表只留最近一次，这里看流水。"""

    def __init__(self, app: "App", source_id: str = "", source_name: str = "") -> None:
        self.app = app
        self.source_id = source_id
        self.win = tk.Toplevel(app.root)
        self.win.title(f"检查历史 · {source_name or '全部来源'}")
        self.win.transient(app.root)
        center_window(self.win, 780, 500, app.root)
        ui_theme.style_dialog(self.win)

        head = ttk.Frame(self.win, padding=(12, 10))
        head.pack(fill="x")
        self.head_var = tk.StringVar()
        ttk.Label(head, textvariable=self.head_var, style="Hint.TLabel").pack(anchor="w")
        ttk.Label(head, text="只记客户端真的检查过的每一次；流水只增不删，方便回头查"
                            "『这个源过去几天失败过几次』。",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 0))

        # 页脚固定高度必须先 pack：后 pack 的固定行会被 expand 的表格压成 0~1 像素
        footer = ttk.Frame(self.win, padding=(12, 10))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="刷新", command=self.refresh).pack(side="left")
        ttk.Button(footer, text="关闭", command=self.win.destroy).pack(side="right")

        frame = ttk.Frame(self.win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        columns = ("time", "source", "status", "found", "new", "mode", "note")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=13)
        for key, (text, width, anchor) in {
            "time": ("时间", 150, "center"),
            "source": ("来源", 130, "w"),
            "status": ("结果", 90, "center"),
            "found": ("取到", 54, "center"),
            "new": ("新增", 54, "center"),
            "mode": ("方式", 54, "center"),
            "note": ("说明 / 错误", 240, "w"),
        }.items():
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "note"))
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.tag_configure("bad", foreground=ui_theme.DANGER)
        self.empty = ui_w.empty_state(
            frame, "还没有检查记录", "点「立即检查」或在设置里开着按间隔自动检查，"
                                     "每次结果都会记在这里", icon=32, bg=ui_theme.SURFACE)

        self.refresh()

    def refresh(self) -> None:
        try:
            conn = db_lib.open_db()
            try:
                rows = db_lib.list_source_checks(conn, self.source_id, limit=300)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            self.head_var.set(f"读检查流水失败：{type(exc).__name__}: {exc}")
            return
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            status = str(row.get("status") or "")
            self.tree.insert("", "end", values=(
                str(row.get("checked_at") or "").replace("T", " "),
                row.get("source_name") or row.get("source_id") or "",
                SRC_STATUS_TEXT.get(status, status),
                row.get("found") or 0,
                row.get("new_count") or 0,
                "自动" if row.get("auto") else "手动",
                row.get("error") or row.get("note") or "",
            ), tags=("bad",) if status in ("error", "invalid") else ())
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        fails = sum(1 for r in rows if (r.get("status") or "") in ("error", "invalid"))
        self.head_var.set(f"共 {len(rows)} 次检查（最近 300 次），其中失败 {fails} 次。")


class RecoveryDialog:
    """文件操作收尾（v1.6）：把 NEEDS_RECOVERY 的账一条条落定。

    依据来自磁盘实况 + 记录里的预期大小；四个动作里只有「把临时文件放回目标」会动磁盘，
    而且**只在目标不存在时**执行，永远不会覆盖已有文件。
    """

    def __init__(self, app: "App") -> None:
        self.app = app
        self.rows: dict[str, dict] = {}
        self.win = tk.Toplevel(app.root)
        self.win.title("需要人工处理的文件操作")
        self.win.transient(app.root)
        center_window(self.win, 900, 540, app.root)
        ui_theme.style_dialog(self.win)

        head = ttk.Frame(self.win, padding=(12, 10))
        head.pack(fill="x")
        self.head_var = tk.StringVar()
        ttk.Label(head, textvariable=self.head_var, style="Hint.TLabel").pack(anchor="w")
        ttk.Label(head, text="「一键落定」只收已能确认完成的那批，不碰任何文件；"
                            "要动磁盘的动作必须你自己点。",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 0))

        # 页脚固定高度必须先 pack：后 pack 的固定行会被 expand 的表格压成 0~1 像素
        footer = ttk.Frame(self.win, padding=(12, 10))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="关闭", command=self.win.destroy).pack(side="right")
        ttk.Button(footer, text="一键落定", style="Accent.TButton",
                   command=self.auto_fix).pack(side="right", padx=(0, 8))

        ttk.Label(footer, text="选中一行 → 手动处理：", style="Hint.TLabel").pack(side="left")
        self.action_var = tk.StringVar(value=recovery_mod.ACTION_LABELS["confirm_done"])
        ttk.Combobox(footer, textvariable=self.action_var, width=16, state="readonly",
                     values=tuple(recovery_mod.ACTION_LABELS[a] for a in recovery_mod.ACTIONS)
                     ).pack(side="left", padx=(6, 4))
        ttk.Button(footer, text="执行", command=self.apply_selected).pack(side="left")

        frame = ttk.Frame(self.win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        columns = ("target", "disk", "suggest", "why")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=12,
                                 selectmode="browse")
        for key, (text, width, anchor) in {
            "target": ("目标文件", 330, "w"),
            "disk": ("磁盘现状", 150, "w"),
            "suggest": ("建议", 110, "center"),
            "why": ("依据", 280, "w"),
        }.items():
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key in ("target", "why")))
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.empty = ui_w.empty_state(
            frame, "没有待处理的记录", "都收干净了。关掉这个窗口就行",
            icon=32, bg=ui_theme.SURFACE)

        self.refresh()

    # ---------------------------------------------------------------- 读
    def refresh(self) -> None:
        try:
            rows = recovery_mod.listing()
        except Exception as exc:  # noqa: BLE001
            self.head_var.set(f"读记录失败：{type(exc).__name__}: {exc}")
            return
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            iid = str(row.get("id") or "")
            self.rows[iid] = row
            if row["target_exists"]:
                disk = f"目标在 {_mb(row['target_size'])}"
            elif row["temp_exists"]:
                disk = f"目标不在，临时在 {_mb(row['temp_size'])}"
            else:
                disk = "都不在"
            self.tree.insert("", "end", iid=iid, values=(
                row.get("target_path") or "（无路径）",
                disk,
                recovery_mod.SUGGEST_TEXT.get(row["suggest"], row["suggest"]),
                row.get("why") or "",
            ))
        self._toggle_empty(not rows)
        self.head_var.set(f"共 {len(rows)} 条没能确认结果的文件替换。")

    def _toggle_empty(self, show: bool) -> None:
        if show:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty.place_forget()

    # ---------------------------------------------------------------- 写
    def auto_fix(self) -> None:
        try:
            res = recovery_mod.auto_resolve()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"一键落定失败：{exc}", parent=self.win)
            return
        self.app._ui_log(f"[文件收尾] 一键落定 {res['done']} 条，剩 {len(res['left'])} 条待人工")
        self.refresh()
        if res["done"]:
            messagebox.showinfo(
                APP_TITLE, f"已落定 {res['done']} 条（只写记录，没动任何文件）。\n"
                           f"还剩 {len(res['left'])} 条需要你看依据后手动处理。",
                parent=self.win)
        else:
            messagebox.showinfo(
                APP_TITLE, "没有能自动落定的：剩下的都要看依据后手动处理。", parent=self.win)

    def apply_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "先在表格里选一条。", parent=self.win)
            return
        op = self.rows.get(sel[0])
        if not op:
            return
        label = self.action_var.get()
        action = next((a for a, l in recovery_mod.ACTION_LABELS.items() if l == label), "")
        if not action:
            return
        if action == "restore_temp" and not op.get("can_restore"):
            messagebox.showwarning(
                APP_TITLE, "按当前磁盘状态不能放回：目标文件已存在，或临时文件大小对不上。",
                parent=self.win)
            return
        if action == "restore_temp":
            ok = messagebox.askyesno(
                APP_TITLE,
                f"把临时文件放回目标？\n\n临时：{op.get('temp_path')}\n目标：{op.get('target_path')}\n\n"
                "目标文件现在不存在，这一步不会覆盖任何已有文件。",
                parent=self.win)
            if not ok:
                return
        try:
            res = recovery_mod.apply(op=op, action=action)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"处理失败：{exc}", parent=self.win)
            return
        if not res["ok"]:
            messagebox.showwarning(APP_TITLE, res["message"], parent=self.win)
            return
        self.app._ui_log(f"[文件收尾] {res['message']}")
        self.refresh()
        if not self.rows:
            self.win.destroy()


def _mb(size: int) -> str:
    """字节数 → 人看的大小（收尾对话框里只用来给人比一眼，不参与判断）。"""
    if size is None or size < 0:
        return "—"
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    return f"{size / 1024:.0f} KB" if size >= 1024 else f"{size} B"


class AboutDialog:
    """关于页：说清这是什么、什么版本、数据在哪、出问题该带上哪三个文件。

    刻意只读：不提供"一键上传日志"这类会把本地数据送出去的东西。
    """

    def __init__(self, app: "App") -> None:
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title(f"关于 · {brand.APP_NAME}")
        self.win.transient(app.root)
        center_window(self.win, 620, 460, app.root)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)
        frame = ttk.Frame(self.win, padding=20)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=brand.APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text=f"{brand.SLOGAN}  {brand.SLOGAN_EN}",
                  style="Sub.TLabel").pack(anchor="w", pady=(2, 0))
        ttk.Label(frame, text=f"版本 {brand.VERSION}",
                  style="Hint.TLabel").pack(anchor="w", pady=(6, 14))

        ttk.Label(frame, text="本地优先的追更客户端：每天看各路片源有没有新集，"
                              "下载后并回原来那个成片——位置、命名、集数顺序都不变。",
                  wraplength=560).pack(anchor="w")

        info = ttk.Frame(frame)
        info.pack(fill="x", pady=(14, 0))
        rows = [
            ("数据目录", str(core.TOOL_DIR)),
            ("日志目录", str(core.LOG_DIR)),
            ("清单条目", f"{len(self.app.cfg.get('items') or [])} 条"),
        ]
        for i, (k, v) in enumerate(rows):
            ttk.Label(info, text=k, style="Hint.TLabel", width=10).grid(row=i, column=0, sticky="w")
            ttk.Label(info, text=v, wraplength=470).grid(row=i, column=1, sticky="w")

        ttk.Label(frame, text="出问题请带上这三样，基本不用猜：",
                  style="Hint.TLabel").pack(anchor="w", pady=(14, 2))
        ttk.Label(frame, text="① OMIYRA.exe --diag → diag.txt　"
                              "② OMIYRA.exe --preflight → preflight.txt　"
                              "③ logs\\ 里当次运行的日志",
                  wraplength=560).pack(anchor="w")
        ttk.Label(frame, text="本软件为个人自用作品，保留所有权利；随包组件与外部工具许可见 "
                              "THIRD_PARTY_LICENSES.md。不收集、不上传任何清单、日志或媒体文件。",
                  style="Hint.TLabel", wraplength=560).pack(anchor="w", pady=(12, 0))

        row = ttk.Frame(frame)
        row.pack(fill="x", side="bottom", pady=(14, 0))
        ttk.Button(row, text="打开数据目录",
                   command=self._open_dir).pack(side="left")
        ttk.Button(row, text="关闭", command=self.win.destroy).pack(side="right")

    def _open_dir(self) -> None:
        try:
            os.startfile(str(core.TOOL_DIR))  # noqa: S606 —— 本地目录，不是外部输入
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning(brand.APP_NAME, f"打不开目录：{exc}", parent=self.win)


class SettingsDialog:
    """设置页：把过去只写在配置文件里的开关摆到界面上。

    约束（来自 `docs/03` 配置口径）：
    - 只改 `settings` 这一段，不碰 items；
    - 保存前逐项校验，任何一项不合法就整体不落盘，界面保持打开并给出原因；
    - 目录必须是已存在的目录——写一个不存在的路径，下一轮追更扫目录会静默变成 0 条。

    「每日定时」在这里只做入口、不另存值：点「更改」直接走 `setup_daily`
    （注册 Windows 计划任务 + 回读校验），所以不会出现"界面看着改了、任务没改"。
    主界面上不再显示目录与定时——它们都是设一次就不用再管的东西。
    """

    QUALITY_CHOICES = [("最高（不设上限）", ""), ("1080p", "1080"), ("720p", "720")]
    TRASH_CHOICES = [("直接删除（不进回收站）", "delete"), ("丢进回收站", "recycle")]

    # key: (标签, 下限, 上限, 说明)
    NUM_SPECS = {
        "check_workers": ("同时检查几部", 1, 8,
                          "「只检查」时并行处理几部。同一片源会排队，不压同一个站。"),
        "detail_workers": ("剧集页并发", 1, 32, "解析剧集列表的并发请求数。"),
        "episode_parallel": ("单剧下载并发", 1, 8,
                             "一部剧里同时下载几集。默认 3；集数很多时调大更快，"
                             "但站点会有压力。所有集下完才开始合并。"),
        "episode_jobs": ("每集分片并发", 1, 32,
                         "一集内部同时拉几个分片。多集并行时自动均分，"
                         "保证总连接数大致不变（8 ÷ 3 集 = 每集 2 路）。"),
        "telegram_download_tasks": ("频道下载并发", 1, 8,
                                    "Telegram 一次补多集时同时下几个文件"
                                    "（tdl 的 -l，tdl 自己默认只有 2）。"),
        "telegram_max_per_run": ("每轮最多补几集", 0, 99,
                                 "频道一次放出几十集时别拉满带宽；0 = 不限。"),
        "item_retries": ("条目失败重试", 0, 5,
                         "单条失败后自动重试次数，退避 30/60/120 秒。默认 2；写 0 = 不重试。"),
        "min_output_bytes": ("最小成片字节数", 1048576, 52428800,
                             "低于它视为坏片，不替换旧片。默认 5242880（约 5 MB）；"
                             "下限 1 MB，防止把损坏的半截文件当成品。"),
    }

    def __init__(self, app: "App") -> None:
        self.app = app
        self.cfg = app.cfg
        s = self.cfg.setdefault("settings", {})
        self.win = tk.Toplevel(app.root)
        self.win.title(f"设置 · {brand.APP_NAME}")
        self.win.transient(app.root)
        center_window(self.win, 860, 620, app.root)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)

        body = ttk.Frame(self.win, padding=16)
        body.pack(fill="both", expand=True)
        # clam 下 LabelFrame 的标题会压着边框线，换成自绘 section（同主界面卡片）
        left_card, left = ui_w.section(body, "目录与清理", padding=(12, 10))
        left_card.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right_card, right = ui_w.section(body, "性能与可靠性", padding=(12, 10))
        right_card.pack(side="left", fill="both", expand=True)

        # ---- 左栏：目录、画质、清理
        self.lib_var = tk.StringVar(value=s.get("library_dir") or "")
        self.mat_var = tk.StringVar(value=s.get("material_dir") or "")
        for i, (label, var, picker) in enumerate((
                ("成片目录", self.lib_var, app.pick_library),
                ("素材目录", self.mat_var, app.pick_material))):
            ttk.Label(left, text=label).grid(row=i, column=0, sticky="w", pady=(0 if i else 0, 4))
            row = ttk.Frame(left)
            row.grid(row=i, column=1, sticky="we", pady=(0, 4))
            ttk.Entry(row, textvariable=var, width=34).pack(side="left", fill="x", expand=True)
            ttk.Button(row, text="浏览…", width=7,
                       command=lambda v=var, p=picker: self._pick(v, p)).pack(side="left", padx=(4, 0))
        left.columnconfigure(1, weight=1)

        ttk.Label(left, text="画质上限").grid(row=2, column=0, sticky="w", pady=(6, 4))
        q_now = str(s.get("quality") or "")
        self.quality_var = tk.StringVar(
            value=next((lab for lab, val in self.QUALITY_CHOICES if val == q_now),
                       self.QUALITY_CHOICES[0][0]))
        ttk.Combobox(left, textvariable=self.quality_var, state="readonly", width=32,
                     values=[lab for lab, _ in self.QUALITY_CHOICES]).grid(
            row=2, column=1, sticky="we", pady=(6, 4))

        ttk.Label(left, text="旧文件处理").grid(row=3, column=0, sticky="w", pady=(6, 4))
        t_now = str(s.get("trash_mode") or "delete")
        self.trash_var = tk.StringVar(
            value=next((lab for lab, val in self.TRASH_CHOICES if val == t_now),
                       self.TRASH_CHOICES[0][0]))
        ttk.Combobox(left, textvariable=self.trash_var, state="readonly", width=32,
                     values=[lab for lab, _ in self.TRASH_CHOICES]).grid(
            row=3, column=1, sticky="we", pady=(6, 4))

        self.purge_bin_var = tk.BooleanVar(value=bool(s.get("purge_recycle_bin")))
        ttk.Checkbutton(left, text="每小时清回收站（视频留着，其余删除）",
                        variable=self.purge_bin_var).grid(row=4, column=0, columnspan=2,
                                                          sticky="w", pady=(10, 2))
        self.purge_own_var = tk.BooleanVar(value=bool(s.get("purge_own_videos")))
        ttk.Checkbutton(left, text="同时清掉本工具丢进回收站的旧成片",
                        variable=self.purge_own_var).grid(row=5, column=0, columnspan=2, sticky="w")
        ttk.Label(left, text="别人放进回收站的视频永远不会被删。",
                  style="Hint.TLabel").grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 10))

        ttk.Separator(left, orient="horizontal").grid(row=7, column=0, columnspan=2,
                                                     sticky="we", pady=(6, 8))
        ttk.Label(left, text="成片目录：追更后的视频放在这里；程序也在这里找已有的成片，"
                             "按集数把新集并回原文件。\n"
                             "素材目录：下载回来的新集先落在这里，合并完成后即清空。\n"
                             "改了目录只写配置，不会搬动任何已有文件。",
                  style="Hint.TLabel", wraplength=360).grid(row=8, column=0, columnspan=2,
                                                             sticky="w")

        # 每日定时：值必须和 Windows 计划任务一致，所以这里不放输入框，
        # 只显示"任务实际跑的时间"+ 一个「更改」，点了走 setup_daily
        # （注册任务 + 回读校验），不会出现"界面看着改了、任务没改"。
        ttk.Separator(left, orient="horizontal").grid(row=9, column=0, columnspan=2,
                                                     sticky="we", pady=(12, 8))
        ttk.Label(left, text="每日检查").grid(row=10, column=0, sticky="w")
        self.daily_var = tk.StringVar(value=self._daily_text())
        daily_row = ttk.Frame(left)
        daily_row.grid(row=10, column=1, sticky="we")
        ttk.Label(daily_row, textvariable=self.daily_var,
                  style="Meta.TLabel").pack(side="left")
        ttk.Button(daily_row, text="更改", width=7,
                   command=self._change_daily).pack(side="left", padx=(6, 0))

        self.num_vars: dict[str, tk.StringVar] = {}
        r = 0
        for key, (label, lo, hi, desc) in self.NUM_SPECS.items():
            ttk.Label(right, text=label).grid(row=r, column=0, sticky="w", pady=(0, 2))
            # 老配置里根本没有这些键（引擎靠 `or 默认` 兜底），所以缺省就显示生效值，不显示 0
            raw = s.get(key)
            if raw is None or raw == "":
                raw = lo
            # 手改过 json 的值可能已经落在下限外（例如 min_output_bytes 还写着 1024）：
            # 显示时夹回区间，否则一打开设置就是红字，用户不动这一项也存不下去。
            try:
                raw = min(max(int(raw), lo), hi)
            except (TypeError, ValueError):
                raw = lo
            var = tk.StringVar(value=str(raw))
            self.num_vars[key] = var
            ttk.Spinbox(right, textvariable=var, from_=lo, to=hi, width=8).grid(
                row=r, column=1, sticky="w", padx=(8, 0), pady=(0, 2))
            ttk.Label(right, text=desc, style="Hint.TLabel", wraplength=300).grid(
                row=r + 1, column=0, columnspan=2, sticky="w", pady=(0, 8))
            r += 2
        self.checksum_var = tk.BooleanVar(value=bool(s.get("checksum_output")))
        ttk.Checkbutton(right, text="计算新成片的 SHA256（更稳，但每集要多读一遍）",
                        variable=self.checksum_var).grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1
        # U3：U2 加的自动检查原来是只写配置文件的总开关，摆到界面上
        self.auto_src_var = tk.BooleanVar(value=bool(s.get("auto_source_check", True)))
        ttk.Checkbutton(right, text="按来源间隔自动检查（客户端开着才生效）",
                        variable=self.auto_src_var).grid(row=r, column=0, columnspan=2,
                                                         sticky="w", pady=(6, 2))
        ttk.Label(right, text="只查「来源」页里设了间隔的；间隔默认「不单独检查」，所以勾着也"
                             "不会多联网。发现新内容或状态变了才记一条活动。",
                  style="Hint.TLabel", wraplength=300).grid(row=r + 1, column=0,
                                                            columnspan=2, sticky="w")

        # ---- 底部
        foot = ttk.Frame(self.win, padding=(16, 0, 16, 14))
        foot.pack(fill="x")
        self.err_var = tk.StringVar(value="")
        ttk.Label(foot, textvariable=self.err_var, foreground=ui_theme.DANGER,
                  wraplength=560).pack(side="left")
        ttk.Button(foot, text="保存", style="Accent.TButton",
                   command=self.save).pack(side="right")
        ttk.Button(foot, text="取消", command=self.win.destroy).pack(side="right", padx=(0, 6))
        ttk.Button(foot, text="关于", command=lambda: AboutDialog(self.app)).pack(side="right", padx=(0, 12))

    def _pick(self, var: tk.StringVar, picker) -> None:
        """借用主界面的目录选择：它选完就写进主界面的变量，这里再取回来。"""
        picker()
        source = self.app.library_var if picker == self.app.pick_library else self.app.material_var
        var.set(source.get())

    def _daily_text(self) -> str:
        """计划任务实际跑的时间才是真相（设置被旧进程盖回去过，这里以任务为准）。"""
        real = query_task_time()
        cfg_time = str((self.app.cfg.get("settings") or {}).get("daily_time") or "09:00")
        if real and real != cfg_time:
            return f"每天 {real}（配置写的是 {cfg_time}）"
        return f"每天 {real or cfg_time}"

    def _change_daily(self) -> None:
        """改每日定时：交给 `setup_daily`（注册任务 + 回读校验），本窗口不另存一份。"""
        with contextlib.suppress(tk.TclError):
            self.win.grab_release()
        try:
            self.app.setup_daily()
        finally:
            with contextlib.suppress(tk.TclError):
                self.win.grab_set()
        # setup_daily 会 repo.load_config() 换掉 app.cfg：
        # 这里必须跟着换成最新引用，否则本窗口保存时会把旧的 daily_time 写回去。
        self.cfg = self.app.cfg
        self.daily_var.set(self._daily_text())

    def _collect(self) -> tuple[list[str], dict]:
        errs: list[str] = []
        for label, var in (("成片目录", self.lib_var), ("素材目录", self.mat_var)):
            val = var.get().strip()
            if not val:
                errs.append(f"{label}不能为空")
            elif not Path(val).is_dir():
                errs.append(f"{label}不存在：{val}")
        nums: dict[str, int] = {}
        for key, (label, lo, hi, _desc) in self.NUM_SPECS.items():
            raw = self.num_vars[key].get().strip()
            if not raw:
                errs.append(f"{label}不能为空")
                continue
            try:
                val = int(raw)
            except ValueError:
                errs.append(f"{label}要填整数")
                continue
            if not lo <= val <= hi:
                errs.append(f"{label}要在 {lo}–{hi} 之间")
                continue
            nums[key] = val
        return errs, nums

    def save(self) -> None:
        # 期间可能被「每日检查」的 setup_daily 换过 app.cfg，
        # 整份写回必须基于磁盘上最新那一份，否则会把刚设的定时盖回去。
        self.cfg = self.app.cfg
        errs, nums = self._collect()
        if errs:
            shown = "；".join(errs[:3]) + ("…" if len(errs) > 3 else "")
            self.err_var.set(shown)
            return
        s = self.cfg["settings"]
        s["library_dir"] = self.lib_var.get().strip()
        s["material_dir"] = self.mat_var.get().strip()
        s["quality"] = dict((lab, val) for lab, val in self.QUALITY_CHOICES)[self.quality_var.get()]
        s["trash_mode"] = dict((lab, val) for lab, val in self.TRASH_CHOICES)[self.trash_var.get()]
        s["purge_recycle_bin"] = bool(self.purge_bin_var.get())
        s["purge_own_videos"] = bool(self.purge_own_var.get())
        s["checksum_output"] = bool(self.checksum_var.get())
        s["auto_source_check"] = bool(self.auto_src_var.get())
        s.update(nums)
        try:
            repo.save_config(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self.err_var.set(f"写配置失败：{type(exc).__name__}: {exc}")
            return
        # 主界面顶部那两个目录框也要跟着变：否则下次 _sync_settings 会把旧值写回去
        self.app.library_var.set(s["library_dir"])
        self.app.material_var.set(s["material_dir"])
        self.win.destroy()
        self.app.status_var.set("设置已保存")


class WelcomeWizard:
    """首次启动的环境向导。

    只解决一件事：把「这套东西要放哪」一次说清，并把成片目录、素材目录定下来。
    它不阻断启动——缺工具照样能进主界面干活，只是表里标出来、并写明怎么补。
    关闭本窗口不会反复弹：无论点「完成」还是直接关，都记下 wizard_done。
    """

    def __init__(self, app: "App") -> None:
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title(f"开始使用 · {brand.APP_NAME}")
        self.win.transient(app.root)
        center_window(self.win, 780, 600, app.root)
        frame = ttk.Frame(self.win, padding=18)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=f"欢迎使用{brand.APP_NAME}", style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text=f"{brand.SLOGAN} 这台机器上要用的东西，先对一遍。",
                  style="Sub.TLabel").pack(anchor="w", pady=(4, 12))

        cols = ("state", "path")
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=cols, show="tree headings", height=8)
        self.tree.heading("#0", text="要用的东西")
        self.tree.heading("state", text="状态")
        self.tree.heading("path", text="现在指到哪")
        self.tree.column("#0", width=180, stretch=False)
        self.tree.column("state", width=80, stretch=False)
        self.tree.column("path", width=440)
        self.tree.tag_configure("bad", foreground=ui_theme.DANGER)
        # 找到的项不再染绿：整屏绿字之后，"缺（必需）"那几行就不显眼了
        sb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.sum_var = tk.StringVar()
        ttk.Label(frame, textvariable=self.sum_var, style="Hint.TLabel").pack(
            anchor="w", pady=(6, 10))

        dirs = ttk.Frame(frame)
        dirs.pack(fill="x")
        ttk.Label(dirs, text="成片目录", width=8).grid(row=0, column=0, sticky="w")
        self.lib_var = tk.StringVar(value=app.cfg["settings"].get("library_dir", ""))
        ttk.Entry(dirs, textvariable=self.lib_var, width=58).grid(row=0, column=1, sticky="we")
        ttk.Button(dirs, text="选择", width=6,
                   command=lambda: self._pick(self.lib_var)).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(dirs, text="素材目录", width=8).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.mat_var = tk.StringVar(value=app.cfg["settings"].get("material_dir", ""))
        ttk.Entry(dirs, textvariable=self.mat_var, width=58).grid(row=1, column=1, sticky="we", pady=(6, 0))
        ttk.Button(dirs, text="选择", width=6,
                   command=lambda: self._pick(self.mat_var)).grid(row=1, column=2, padx=(6, 0), pady=(6, 0))
        dirs.columnconfigure(1, weight=1)

        ttk.Label(frame, text="缺的东西不必现在补齐：点「重新检查」看清单，"
                              "按每行「←」后面的说明放到位再来一遍即可。",
                  style="Hint.TLabel", wraplength=740).pack(anchor="w", pady=(10, 0))

        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="重新检查", command=self._refresh).pack(side="left")
        ttk.Button(row, text="完成", style="Accent.TButton",
                   command=lambda: self._finish(then_scan=True)).pack(side="right")
        self.win.protocol("WM_DELETE_WINDOW", lambda: self._finish(then_scan=False))
        self.win.grab_set()
        ui_theme.style_dialog(self.win)
        self._refresh()

    def _pick(self, var: tk.StringVar) -> None:
        got = filedialog.askdirectory(parent=self.win, initialdir=var.get() or str(Path.home()))
        if got:
            var.set(got)

    def _refresh(self) -> None:
        from engine import preflight

        try:
            rows = preflight.probe(self.app.cfg)
            summary = preflight.summary(self.app.cfg)
        except Exception as exc:  # noqa: BLE001
            # windowed 下没有 stderr，体检本身出问题必须留个文件，否则就是"窗口一片空白"
            try:
                (core.TOOL_DIR / "wizard_error.txt").write_text(
                    f"{type(exc).__name__}: {exc}", encoding="utf-8")
            except Exception:
                pass
            self.tree.delete(*self.tree.get_children())
            self.sum_var.set(f"体检没跑起来：{type(exc).__name__}: {exc}")
            return

        self.tree.delete(*self.tree.get_children())
        for r in rows:
            if r["exists"]:
                state, tag, extra = "已找到", "ok", ""
            elif r["required"]:
                state, tag, extra = "缺（必需）", "bad", f"  ← {r['hint']}"
            else:
                state, tag, extra = "缺（可选）", "", f"  ← {r['hint']}"
            self.tree.insert("", "end", text=r["label"],
                             values=(state, (r["path"] or "（未配置）") + extra), tags=(tag,))
        self.sum_var.set(summary)

    def _finish(self, then_scan: bool = False) -> None:
        s = self.app.cfg["settings"]
        for key, var in (("library_dir", self.lib_var), ("material_dir", self.mat_var)):
            val = (var.get() or "").strip()
            if val:
                s[key] = val
        s["wizard_done"] = True
        try:
            repo.save_config(self.app.cfg)
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning(brand.APP_NAME, f"目录没保存下来：{exc}", parent=self.win)
        self.app.library_var.set(s.get("library_dir", ""))
        self.app.material_var.set(s.get("material_dir", ""))
        self.win.destroy()
        # 只有点「完成」才接着问"要不要扫描成片库"；直接关掉窗口就不打扰
        if then_scan and not self.app.cfg["items"]:
            self.app.root.after(200, self.app.first_run)


class SimpleAsk:
    """一个极简输入框，避免依赖 simpledialog 的字体问题。"""

    def __init__(self, parent: tk.Tk, title: str, prompt: str, initial: str = "") -> None:
        self.value = None
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.transient(parent)
        center_window(self.win, 380, 160, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)
        frame = ttk.Frame(self.win, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=prompt).pack(anchor="w")
        self.var = tk.StringVar(value=initial)
        entry = ttk.Entry(frame, textvariable=self.var)
        entry.pack(fill="x", pady=(8, 12))
        entry.focus_set()
        row = ttk.Frame(frame)
        row.pack(fill="x")
        ttk.Button(row, text="确定", style="Accent.TButton",
                   command=self._ok).pack(side="right")
        ttk.Button(row, text="取消", command=self.win.destroy).pack(side="right", padx=(0, 8))
        self.win.bind("<Return>", lambda e: self._ok())
        self.win.wait_window()

    def _ok(self) -> None:
        self.value = self.var.get()
        self.win.destroy()


def re_time(text: str) -> bool:
    return bool(re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", text or ""))


# ---------------------------------------------------------------------- 计划任务
_TASK_TIME_CACHE: dict = {"at": 0.0, "value": ""}


def query_task_time(force: bool = False, ttl: float = 60.0) -> str:
    """计划任务「OMIYRA」实际每天几点跑（读不到返回空串）。

    状态栏每次刷新都会问一次，而刷新是 800ms 一轮——每次都起一个 schtasks 进程
    太浪费，所以缓存 60 秒；`force=True` 用于刚注册/改完任务之后立刻回读。
    查不到（没建任务）也缓存，免得没装任务的人每 800ms 都去起进程。
    """
    if os.name != "nt":
        return ""
    now = time.monotonic()
    if not force and _TASK_TIME_CACHE["at"] and now - _TASK_TIME_CACHE["at"] < ttl:
        return _TASK_TIME_CACHE["value"]
    try:
        proc = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"],
                              capture_output=True, text=True, encoding="mbcs",
                              errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:      # noqa: BLE001
        text = ""
    else:
        text = proc.stdout or ""
    value = ""
    for pat in (r"开始时间:\s*(\d{1,2}:\d{2})", r"Start Time:\s*(\d{1,2}:\d{2})"):
        found = re.search(pat, text)
        if found:
            hh, mm = found.group(1).split(":")
            value = f"{int(hh):02d}:{mm}"
            break
    _TASK_TIME_CACHE["at"] = now
    _TASK_TIME_CACHE["value"] = value
    return value


def sync_daily_time_from_task(cfg: dict, getter=None) -> bool:
    """把设置里的每日时间对齐到计划任务实际跑的时间。

    计划任务的时间是用户真设的那个（可能在外部改过）；设置里那个值是历史遗留，
    老版本安装器/后台写回曾把它冲回 09:00，顶栏就长期挂着「每日 09:00 · 实际 18:00」。
    以任务为准对齐，顶栏只显示一个时间。返回是否真的改了。
    """
    if getter is None:
        def getter() -> str:              # noqa: F811 - 默认读任务，绕过缓存
            return query_task_time(force=True)
    real = str(getter() or "")
    settings = cfg.setdefault("settings", {})
    daily = str(settings.get("daily_time") or "")
    if not real or real == daily:
        return False
    settings["daily_time"] = real
    return True


def _register_task_elevated(daily_time: str) -> tuple[bool, str]:
    """提权重注册计划任务。

    已有的每日任务是按最高权限建的，普通权限 `schtasks /Create /F` 覆盖不了它
    （「拒绝访问」），所以这一步会弹一次 UAC。任务建好后仍然每天自动跑、不用再授权。
    """
    script = core.TOOL_DIR / ".work" / "set_daily_time.ps1"
    script.parent.mkdir(parents=True, exist_ok=True)
    cmd = core.engine_cmd("--quiet")
    action = (f'"{cmd[0]}" '
              + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
    script.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        f"$action = '{action}'\n"
        f"schtasks /Create /TN '{TASK_NAME}' /TR $action /SC DAILY /ST '{daily_time}' "
        "/F /RL HIGHEST | Out-Null\n"
        "exit $LASTEXITCODE\n", encoding="utf-8-sig")
    inner = (f"$p = Start-Process pwsh.exe -Verb RunAs -WindowStyle Hidden -PassThru -Wait "
             f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','{script}'; "
             f"exit $p.ExitCode")
    try:
        proc = subprocess.run(["pwsh.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                               "-Command", inner],
                              capture_output=True, text=True, encoding="mbcs",
                              errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:      # noqa: BLE001
        return False, f"提权失败：{exc}"
    if proc.returncode == 0:
        return True, ""
    detail = (proc.stderr or proc.stdout or "").strip()[-300:]
    return False, detail or "管理员授权被取消"


def register_task(daily_time: str) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "只有 Windows 支持计划任务"
    argv = core.engine_cmd("--quiet")
    command = (f'"{argv[0]}" '
               + " ".join(f'"{a}"' if " " in a else a for a in argv[1:]))
    cmd = ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", command,
           "/SC", "DAILY", "/ST", daily_time, "/F", "/RL", "LIMITED"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="mbcs", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode == 0:
        return True, "已注册到 Windows 计划任务"
    # 已有的任务是最高权限建的，普通权限覆盖不了：提权再来一次（只弹这一次 UAC）
    ok, detail = _register_task_elevated(daily_time)
    if ok:
        return True, "已以管理员身份更新计划任务（每天按新时间跑，之后不用再授权）"
    first = (proc.stderr or proc.stdout or "").strip()[-200:]
    return False, f"{first}\n提权重试：{detail}"


# ---------------------------------------------------------------------- 来源对话框（P3）
class SourceDialog:
    """新增 / 编辑来源。

    适配器下拉只列已实现的三个（youzi / yeguo / telegram）；
    没有实测过的平台不进这个列表，避免"界面说支持、实际跑不通"。
    """

    def __init__(self, parent: tk.Tk, row: dict | None) -> None:
        self.result = None
        row = row or {}
        self.win = tk.Toplevel(parent)
        self.win.title("编辑来源" if row else "新增来源")
        self.win.transient(parent)
        center_window(self.win, 640, 460, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)

        body = ttk.Frame(self.win, padding=14)
        body.pack(fill="both", expand=True)
        pad = {"padx": 10, "pady": 6}

        self.adapters = src_adapters.list_adapters()
        self._labels = [f"{a.display_name}（{a.adapter_id}）" for a in self.adapters]
        cfg = src_adapters.source_config(row) if row else {}
        cur_adapter = str(row.get("adapter_id") or self.adapters[0].adapter_id)
        cur_label = self._labels[next((i for i, a in enumerate(self.adapters)
                                       if a.adapter_id == cur_adapter), 0)]

        self.name_var = tk.StringVar(value=str(row.get("name") or ""))
        self.adapter_var = tk.StringVar(value=cur_label)
        self.query_var = tk.StringVar(value=str(cfg.get("query") or ""))
        self.url_var = tk.StringVar(value=str(cfg.get("url") or ""))
        self.chat_var = tk.StringVar(value=str(cfg.get("chat") or ""))
        # U2：来源级检查间隔。0 是默认值（不单独检查），老来源打开也是这一项。
        cur_interval = due_mod.interval_seconds(row) if row else 0
        cur_iv_label = next((label for value, label in due_mod.INTERVAL_CHOICES
                             if value == cur_interval),
                            due_mod.interval_text(cur_interval))
        self.interval_var = tk.StringVar(value=cur_iv_label)

        ttk.Label(body, text="名称").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.name_var, width=40).grid(
            row=0, column=1, columnspan=2, sticky="we", **pad)

        ttk.Label(body, text="适配器").grid(row=1, column=0, sticky="w", **pad)
        box = ttk.Combobox(body, textvariable=self.adapter_var, state="readonly",
                           values=self._labels, width=30)
        box.grid(row=1, column=1, sticky="w", **pad)
        box.bind("<<ComboboxSelected>>", lambda e: self._sync_fields())

        ttk.Label(body, text="搜索词（剧名）").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.query_var, width=40).grid(
            row=2, column=1, columnspan=2, sticky="we", **pad)
        ttk.Label(body, text="「立即检查」就按这个词取一次内容",
                  style="Hint.TLabel").grid(row=3, column=1, columnspan=2, sticky="w", padx=10)

        self.lbl_url = ttk.Label(body, text="剧集页链接")
        self.lbl_url.grid(row=4, column=0, sticky="w", **pad)
        self.ent_url = ttk.Entry(body, textvariable=self.url_var, width=40)
        self.ent_url.grid(row=4, column=1, columnspan=2, sticky="we", **pad)

        self.lbl_chat = ttk.Label(body, text="频道")
        self.lbl_chat.grid(row=6, column=0, sticky="w", **pad)
        self.ent_chat = ttk.Entry(body, textvariable=self.chat_var, width=40)
        self.ent_chat.grid(row=6, column=1, columnspan=2, sticky="we", **pad)

        ttk.Label(body, text="能力声明").grid(row=8, column=0, sticky="nw", **pad)
        self.caps_var = tk.StringVar(value="")
        ttk.Label(body, textvariable=self.caps_var, style="Hint.TLabel", wraplength=460,
                  justify="left").grid(row=8, column=1, columnspan=2, sticky="w", **pad)

        # U2：检查间隔（放在能力声明之后：先看能做什么，再决定多久查一次）
        ttk.Label(body, text="检查间隔").grid(row=7, column=0, sticky="w", **pad)
        iv_box = ttk.Combobox(body, textvariable=self.interval_var, state="readonly",
                              values=[label for _value, label in due_mod.INTERVAL_CHOICES],
                              width=34)
        iv_box.grid(row=7, column=1, sticky="w", **pad)
        ttk.Label(body, text="只在客户端开着时按这个间隔自动检查；每日定时那轮不受影响",
                  style="Hint.TLabel").grid(row=10, column=0, columnspan=3, sticky="w",
                                            padx=10, pady=(2, 0))

        footer = ttk.Frame(body)
        footer.grid(row=11, column=0, columnspan=3, sticky="we", pady=(14, 0))
        ttk.Button(footer, text="保存", width=9, style="Accent.TButton",
                   command=self._save).pack(side="right")
        ttk.Button(footer, text="取消", width=9, command=self._close).pack(side="right", padx=(0, 8))

        body.columnconfigure(1, weight=1)
        self._sync_fields()
        self.win.wait_window()

    def _adapter(self):
        label = self.adapter_var.get()
        for idx, text in enumerate(self._labels):
            if text == label:
                return self.adapters[idx]
        return self.adapters[0]

    def _sync_fields(self) -> None:
        adapter = self._adapter()
        if adapter.adapter_id == "telegram":
            self.lbl_url.grid_remove()
            self.ent_url.grid_remove()
            self.lbl_chat.grid()
            self.ent_chat.grid()
        else:
            self.lbl_url.grid()
            self.ent_url.grid()
            self.lbl_chat.grid_remove()
            self.ent_chat.grid_remove()
        self.caps_var.set(adapter.describe_capabilities())

    def _save(self) -> None:
        adapter = self._adapter()
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning(APP_TITLE, "名称不能空", parent=self.win)
            return
        config = {"query": self.query_var.get().strip()}
        if adapter.adapter_id == "telegram":
            config["chat"] = self.chat_var.get().strip()
        else:
            config["url"] = self.url_var.get().strip()
        interval = next((value for value, label in due_mod.INTERVAL_CHOICES
                         if label == self.interval_var.get()), 0)
        self.result = {"name": name, "adapter_id": adapter.adapter_id, "config": config,
                       "check_interval_seconds": interval}
        self.win.destroy()

    def _close(self) -> None:
        self.result = None
        self.win.destroy()


# ---------------------------------------------------------------------- 规则对话框（P3）
class RuleDialog:
    """新增 / 编辑规则。条件用固定字段，不搞表达式语言——写错一个符号就该报错，而不是静默不匹配。"""

    def __init__(self, parent: tk.Tk, rule: dict | None) -> None:
        self.result = None
        rule = rules_eng.normalize_rule(rule) if rule else None
        self.win = tk.Toplevel(parent)
        self.win.title("编辑规则" if rule else "新增规则")
        self.win.transient(parent)
        center_window(self.win, 680, 580, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)

        # 同 ItemDialog：footer 固定底部，避免行数一多按钮被裁出窗口
        footer = ttk.Frame(self.win, padding=(14, 0, 14, 12))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="保存", width=9, style="Accent.TButton",
                   command=self._save).pack(side="right")
        ttk.Button(footer, text="取消", width=9, command=self._close).pack(side="right", padx=(0, 8))
        body = ttk.Frame(self.win, padding=14)
        body.pack(fill="both", expand=True)
        pad = {"padx": 10, "pady": 5}

        conds: dict[str, str] = {}
        for cond in (rule or {}).get("conditions") or []:
            conds[str(cond.get("type"))] = str(cond.get("value") or "")
        actions = (rule or {}).get("actions") or {}

        self.name_var = tk.StringVar(value=(rule or {}).get("name") or "")
        self.logic_var = tk.StringVar(value="全部满足（AND）" if (rule or {}).get("logic", "and") == "and"
                                               else "任一满足（OR）")
        self.title_in = tk.StringVar(value=conds.get("title_contains", ""))
        self.title_out = tk.StringVar(value=conds.get("title_not_contains", ""))
        self.ext_var = tk.StringVar(value=conds.get("ext_in", ""))
        self.size_min = tk.StringVar(value=conds.get("size_min", ""))
        self.size_max = tk.StringVar(value=conds.get("size_max", ""))
        self.source_in = tk.StringVar(value=conds.get("source_in", ""))
        self.create_task = tk.BooleanVar(value=bool(actions.get("create_task", True)))
        self.target_dir = tk.StringVar(value=str(actions.get("target_dir") or ""))
        self.naming = tk.StringVar(value=str(actions.get("naming") or ""))

        ttk.Label(body, text="规则名").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(body, textvariable=self.name_var, width=40).grid(
            row=0, column=1, columnspan=2, sticky="we", **pad)

        ttk.Label(body, text="条件关系").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(body, textvariable=self.logic_var, state="readonly", width=16,
                     values=("全部满足（AND）", "任一满足（OR）")).grid(
            row=1, column=1, sticky="w", **pad)

        ttk.Separator(body, orient="horizontal").grid(row=2, column=0, columnspan=3,
                                                      sticky="we", pady=8)

        rows = (
            ("标题包含", self.title_in, "多个词用逗号分隔，命中任一即可"),
            ("标题不含", self.title_out, "命中任一词就排除这条"),
            ("扩展名", self.ext_var, "例：mp4,mkv（不带点也行）"),
            ("大小不小于(MB)", self.size_min, "留空表示不限"),
            ("大小不超过(MB)", self.size_max, "没有大小信息的内容按不通过"),
            ("来源", self.source_in, "youzi / yeguo / telegram，逗号分隔"),
        )
        for i, (label, var, hint) in enumerate(rows, start=3):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", **pad)
            ttk.Entry(body, textvariable=var, width=28).grid(row=i, column=1, sticky="w", **pad)
            ttk.Label(body, text=hint, style="Hint.TLabel").grid(
                row=i, column=2, sticky="w", padx=(4, 10))

        base = 3 + len(rows)
        ttk.Separator(body, orient="horizontal").grid(row=base, column=0, columnspan=3,
                                                      sticky="we", pady=8)
        ttk.Label(body, text="动作").grid(row=base + 1, column=0, sticky="nw", **pad)
        act = ttk.Frame(body)
        act.grid(row=base + 1, column=1, columnspan=2, sticky="we", **pad)
        ttk.Checkbutton(act, text="匹配后建任务", variable=self.create_task).pack(anchor="w")
        row_dir = ttk.Frame(act)
        row_dir.pack(fill="x", pady=(4, 0))
        ttk.Label(row_dir, text="目标目录").pack(side="left")
        ttk.Entry(row_dir, textvariable=self.target_dir, width=30).pack(side="left", padx=(6, 0))
        row_name = ttk.Frame(act)
        row_name.pack(fill="x", pady=(4, 0))
        ttk.Label(row_name, text="命名模板").pack(side="left")
        ttk.Entry(row_name, textvariable=self.naming, width=30).pack(side="left", padx=(6, 0))
        # P5：模板从"只保存"变成真正生效，输入时就把问题指出来
        self.naming_hint = tk.StringVar()
        ttk.Label(act, textvariable=self.naming_hint, style="Hint.TLabel").pack(
            anchor="w", pady=(4, 0))
        self.naming.trace_add("write", lambda *_: self._refresh_naming_hint())
        self._refresh_naming_hint()

        body.columnconfigure(1, weight=1)
        self.win.wait_window()

    def _refresh_naming_hint(self) -> None:
        """模板可用性提示：空=沿用原命名；有错=直接说错在哪；可用=给个示例。"""
        try:
            from engine import naming as naming_mod
            text = naming_mod.describe(self.naming.get())
        except Exception:  # noqa: BLE001
            text = "模板模块不可用，将沿用现有命名"
        self.naming_hint.set(text)

    def _save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning(APP_TITLE, "规则名不能空", parent=self.win)
            return
        try:
            from engine import naming as naming_mod
            problems = naming_mod.validate(self.naming.get())
        except Exception:  # noqa: BLE001
            problems = []
        if problems:
            messagebox.showwarning(APP_TITLE, "命名模板有问题：\n" + "\n".join(problems),
                                   parent=self.win)
            return
        conditions = []
        for ctype, var in (("title_contains", self.title_in),
                           ("title_not_contains", self.title_out),
                           ("ext_in", self.ext_var),
                           ("size_min", self.size_min),
                           ("size_max", self.size_max),
                           ("source_in", self.source_in)):
            value = var.get().strip()
            if value:
                conditions.append({"type": ctype, "value": value})
        for ctype, var in (("size_min", self.size_min), ("size_max", self.size_max)):
            value = var.get().strip()
            if value:
                try:
                    float(value)
                except ValueError:
                    messagebox.showwarning(APP_TITLE, f"{ctype} 要填数字（MB）", parent=self.win)
                    return
        self.result = {
            "id": rules_eng.rule_row_id(name),
            "name": name,
            "logic": "and" if self.logic_var.get().startswith("全部") else "or",
            "conditions": conditions,
            "actions": {
                "create_task": bool(self.create_task.get()),
                "target_dir": self.target_dir.get().strip(),
                "naming": self.naming.get().strip(),
            },
        }
        self.win.destroy()

    def _close(self) -> None:
        self.result = None
        self.win.destroy()


# ---------------------------------------------------------------------- 规则测试模式（P3）
class RuleTestDialog:
    """规则测试：只判定、只解释原因，不建任务、不写库。"""

    def __init__(self, parent: tk.Tk, loader) -> None:
        self.loader = loader
        self.win = tk.Toplevel(parent)
        self.win.title("规则测试（不建任务）")
        self.win.transient(parent)
        # 720 宽装不下「标题/文件名/大小/来源」这一行（来源下拉被切到窗口外），放到 820
        center_window(self.win, 820, 560, parent)
        self.win.grab_set()
        ui_theme.style_dialog(self.win)

        body = ttk.Frame(self.win, padding=14)
        body.pack(fill="both", expand=True)

        form = ttk.Frame(body)
        form.pack(fill="x")
        self.title_var = tk.StringVar(value="修仙狂徒1-10.mp4")
        self.file_var = tk.StringVar(value="修仙狂徒1-10.mp4")
        self.size_var = tk.StringVar(value="350")
        self.source_var = tk.StringVar(value="youzi")

        ttk.Label(form, text="标题").pack(side="left")
        ttk.Entry(form, textvariable=self.title_var, width=24).pack(side="left", padx=(4, 10))
        ttk.Label(form, text="文件名").pack(side="left")
        ttk.Entry(form, textvariable=self.file_var, width=22).pack(side="left", padx=(4, 10))
        ttk.Label(form, text="大小(MB)").pack(side="left")
        ttk.Entry(form, textvariable=self.size_var, width=7).pack(side="left", padx=(4, 10))
        ttk.Label(form, text="来源").pack(side="left")
        ttk.Combobox(form, textvariable=self.source_var, width=9, state="readonly",
                     values=("youzi", "yeguo", "telegram", "")).pack(side="left", padx=(4, 0))

        ttk.Button(body, text="判定", style="Accent.TButton",
                   command=self._run).pack(anchor="w", pady=(8, 4))
        ttk.Label(body, text="只比较条件、给出原因；不会创建任务、不会改追更清单。",
                  style="Hint.TLabel").pack(anchor="w")

        frame = ttk.Frame(body)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        self.out = ui_theme.text_widget(frame, wrap="word", font=("Consolas", 9), height=18)
        out_scroll = ttk.Scrollbar(frame, orient="vertical", command=self.out.yview)
        self.out.configure(yscrollcommand=out_scroll.set)
        self.out.pack(side="left", fill="both", expand=True)
        out_scroll.pack(side="right", fill="y")

        ttk.Button(body, text="关闭", width=9, command=self.win.destroy).pack(
            anchor="e", pady=(8, 0))
        self._run()
        self.win.wait_window()

    def _run(self) -> None:
        size_mb = self.size_var.get().strip()
        try:
            size_bytes = int(float(size_mb) * 1024 * 1024) if size_mb else None
        except ValueError:
            size_bytes = None
        ctx = {
            "title": self.title_var.get(),
            "filename": self.file_var.get(),
            "size_bytes": size_bytes,
            "source_id": self.source_var.get(),
        }
        try:
            rules = self.loader()
        except Exception as exc:  # noqa: BLE001
            self._write(f"规则读不出来：{exc}\n")
            return
        results = rules_eng.evaluate(rules, ctx)
        lines = [f"输入：{ctx['title']}｜{ctx['filename']}｜"
                 f"{'-' if size_bytes is None else f'{size_bytes / 1024 / 1024:.1f}MB'}｜"
                 f"{ctx['source_id'] or '(无来源)'}", ""]
        hit = 0
        for res in results:
            mark = "命中" if res["matched"] else "不命中"
            lines.append(f"[{mark}] {res['name']}（{res['summary']}）")
            for cond in res["conditions"]:
                lines.append(f"    - {cond['why']}")
            if res["matched"]:
                hit += 1
                act = res["actions"]
                lines.append(f"    → 动作：{'建任务' if act['create_task'] else '只记录'}"
                             + (f"，目录 {act['target_dir']}" if act["target_dir"] else ""))
            lines.append("")
        lines.append(f"共 {len(results)} 条规则，命中 {hit} 条。测试模式不产生任何任务。")
        self._write("\n".join(lines) + "\n")

    def _write(self, text: str) -> None:
        self.out.configure(state="normal")
        self.out.delete("1.0", "end")
        self.out.insert("1.0", text)
        self.out.configure(state="disabled")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="己间 OMIYRA · 客户端")
    parser.add_argument("--tab", default="monitor",
                        choices=("overview", "list", "monitor", "history", "library",
                                 "source", "rule", "task"),
                        help="打开时显示哪个标签页，默认运行监控")
    parser.add_argument("--diag", action="store_true",
                        help="只打印任务栏身份和路径就退出，用于排查图标/分组问题")
    parser.add_argument("--wizard", action="store_true",
                        help="强制打开首次启动向导（不看是否已经看过）")
    parser.add_argument("--settings", action="store_true",
                        help="打开时直接弹出设置窗口")
    parser.add_argument("--about", action="store_true",
                        help="打开时直接弹出关于窗口")
    # ── 以下四个只给界面取证/回归用（不改任何数据，不为日常使用设计）
    parser.add_argument("--root", default="",
                        help="数据目录沙箱：把 library.db/清单/日志全指到这个临时目录"
                             "（取证与回归必须用它，真实库一律拒绝写入）")
    parser.add_argument("--dpi-scale", type=float, default=0.0,
                        help="按 96dpi 的 N 倍设 tk scaling，模拟 100%%/125%%/150%% 屏")
    parser.add_argument("--shot", default="",
                        help="布局稳定后把本窗口存成 PNG（本进程 PrintWindow）再退出")
    parser.add_argument("--shot-add", default="",
                        help="把「添加追更条目」候选表用固定假候选画出来存成 PNG"
                             "（取证用：不联网、不写库），再退出")
    parser.add_argument("--shot-delay", type=int, default=1500,
                        help="等多久再抓图/自检（毫秒），默认 1500")
    parser.add_argument("--ui-selftest", default="",
                        help="量一遍控件有没有被裁/互相压住/越界，写 JSON 再退出")
    parser.add_argument("--ui-assert", action="store_true",
                        help="越界断言：任何可见控件跑出可见框就退出码 4（命令行可直接判）")
    parser.add_argument("--quit-after", type=float, default=0.0,
                        help="N 秒后自动关窗退出（启停回归用，不等用户点）")
    parser.add_argument("--invisible", action="store_true",
                        help="把窗口设成全透明（回归/取证用：用户正在用电脑时不抢屏幕）")
    args, _unknown = parser.parse_known_args()

    enable_aumid()
    if args.diag:
        print(f"AUMID={current_aumid()}")
        print(f"frozen={core.FROZEN}")
        print(f"APP_EXE={core.APP_EXE}")
        print(f"TOOL_DIR={core.TOOL_DIR}")
        print(f"RES_DIR={core.RES_DIR}")
        print(f"CONFIG_FILE={core.CONFIG_FILE} exists={core.CONFIG_FILE.exists()}")
        print(f"LOG_DIR={core.LOG_DIR} exists={core.LOG_DIR.exists()}")
        print(f"icon.ico={(core.TOOL_DIR / 'icon.ico').exists()}")
        print(f"assets/omiyra.ico={(core.TOOL_DIR / 'assets' / 'omiyra.ico').exists()} "
              f"{(core.RES_DIR / 'assets' / 'omiyra.ico').exists()}")
        return

    enable_dpi()
    # v1.15.7：取证/回归开关一律要求沙箱。没给 `--root` 就直跑，等于拿真实库做实验
    # （第 8 轮 6 条假条目就是这么进去的），这里直接拒绝，不给"忘了加"的机会。
    evidence = (args.shot or args.shot_add or args.ui_selftest or args.ui_assert
                or args.invisible or args.quit_after or args.dpi_scale)
    if evidence and not _SANDBOX_ROOT:
        print(json.dumps({
            "guard": "sandbox-required",
            "message": "取证/回归开关（--shot/--shot-add/--ui-selftest/--ui-assert/"
                       "--invisible/--quit-after/--dpi-scale）必须配合 --root <临时目录> 使用，"
                       "否则会写进真实 library.db",
            "db_path": str(db_lib.DB_PATH),
        }, ensure_ascii=False))
        sys.stdout.flush()
        raise SystemExit(3)
    db_lib.dbguard.enforce_cli(db_lib.DB_PATH)
    root = tk.Tk()
    if args.dpi_scale and args.dpi_scale > 0:
        # 真机换系统 DPI 要注销，取证没法这么做：直接按 96dpi × N 设 tk scaling，
        # 这正是 fit_scaling() 在 125%/150% 屏上会算出来的那个值，字体度量等价。
        with contextlib.suppress(Exception):
            root.tk.call("tk", "scaling", round(1.3333 * args.dpi_scale, 4))
    app = App(root, initial_tab=args.tab)
    if args.invisible:
        # 取证/回归专用：透明窗口仍然正常画、正常轮询，只是不占用户的屏幕
        with contextlib.suppress(tk.TclError):
            root.attributes("-alpha", 0.0)
    if args.wizard:
        root.after(200, lambda: WelcomeWizard(app))
    if args.settings:
        root.after(250, lambda: SettingsDialog(app))
    if args.about:
        root.after(250, lambda: AboutDialog(app))

    if args.shot_add:
        # 候选表取证：固定假候选、走真实 SmartAddDialog（不联网、不写库），抓图后退出。
        # 假候选里的分数/站点一律**调真函数**算（`score_candidate` / `site_of_url`），
        # 所以改前/改后两张图只差代码本身，不差我手写的数字。
        def _demo_res() -> dict:
            typed = "爱情公寓"
            score_fn = getattr(core, "score_candidate", core.score_title)
            site_fn = getattr(core, "site_of_url", None)

            def juhe(title: str, src: str, url: str, total: int) -> dict:
                label = core.SRC_LABELS.get(src, src)
                return {"kind": "youzi", "source": src, "source_label": label,
                        "title": title, "url": url, "episodes": total,
                        "score": round(float(score_fn(typed, title)), 4),
                        # 老代码没有 site_of_url，退回老口径（detail = 来源名）
                        "detail": (site_fn(url) if site_fn else label)}

            cands = [
                juhe("爱情公寓", "youzi", "https://youzidj.com/dramas/ipartment/", 36),
                juhe("爱情公寓 第三季", "yeguo", "https://yeguodj.com/drama/detail/4775/", 24),
                juhe("爱情公寓 第二季", "youzi", "https://youzidj.com/dramas/ipartment-s2/", 20),
                juhe("爱情公寓 特别篇（未删减版）", "youzi",
                     "https://youzidj.com/dramas/ipartment-special/", 4),
                juhe("我在修仙世界当咸鱼的那些年第二季（黄果版）", "yeguo",
                     "https://yeguodj.com/drama/detail/5177/", 60),
                juhe("武林外传", "youzi", "https://youzidj.com/dramas/mylove/", 80),
            ]
            tg = "琼明神女录暗黑版"
            cands.append({
                "kind": "telegram", "source_label": "Telegram", "title": tg,
                "chat": "t.me/huangguo", "chat_title": "AI短剧|黄果|红果|AI成人短剧",
                "latest": 3, "episodes": 3,
                "score": round(float(score_fn(typed, tg)), 4),
                "detail": "AI短剧|黄果|红果|AI成人短剧（t.me/huangguo）｜命中 12 条",
            })
            return {"title": typed, "candidates": cands, "local": None, "notes": []}

        def _open_add() -> None:
            def _built(dlg) -> None:
                dlg.name_var.set("爱情公寓")
                dlg._done(_demo_res(), "")

                def _grab() -> None:
                    dlg.tv.update_idletasks()
                    cap = ui_selftest.capture(dlg.win, args.shot_add)
                    print(json.dumps({
                        "shot_add": args.shot_add, "capture": cap,
                        "cols": getattr(dlg, "col_fit", {}),
                        "rows": [[str(v) for v in row] for row in dlg._rows],
                    }, ensure_ascii=False))
                    sys.stdout.flush()
                    dlg._close()

                dlg.win.after(max(400, int(args.shot_delay)), _grab)
            SmartAddDialog(app.root, core.load_config(), on_built=_built)
            app.on_close()

        if args.invisible:
            # 取证不抢屏幕：对话框也设成透明（PrintWindow 仍按内容画）
            pass
        root.after(260, _open_add)
        root.after(max(900, int(args.shot_delay)) * 2 + 8000, app.on_close)
        root.mainloop()
        return

    if args.ui_selftest or args.shot or args.ui_assert:
        def _finish() -> None:
            report = ui_selftest.scan(root) if (args.ui_selftest or args.ui_assert) else None
            if report is not None:
                report.update({"dpi_scale": args.dpi_scale or 1.0, "tab": args.tab,
                               "scaling": ui_theme.scaling(root),
                               "root_size": [root.winfo_width(), root.winfo_height()]})
                if args.ui_selftest:
                    ui_selftest.dump(report, args.ui_selftest)
            if args.shot:
                print(json.dumps(ui_selftest.capture(root, args.shot), ensure_ascii=False))
            if report is not None:
                # 一行给脚本读：越界/被裁/重叠各几条 + 硬失败明细
                print(json.dumps({
                    "tab": args.tab, "dpi_scale": args.dpi_scale or 1.0,
                    "overflow": report["overflow_count"],
                    "overflow_h": report["overflow_h_count"],
                    "overflow_v": report["overflow_v_count"],
                    "scrolled_ok": report["overflow_scroll_count"],
                    "clipped": report["clipped_count"], "overlap": report["overlap_count"],
                    "hard": [{"path": o["path"], "class": o["class"], "axis": o["axis"],
                              "over_px": o["over_px"]}
                             for o in report["overflow"] if not o["scroll"]][:12]},
                    ensure_ascii=False))
            code = 0
            if args.ui_assert and report is not None and report["overflow_count"] > 0:
                code = 4
            app.on_close()
            if code:
                # 窗口已经关了，用 os._exit 让退出码确定（mainloop 已结束，析构不必要）
                sys.stdout.flush()
                os._exit(int(code))
        root.after(max(300, int(args.shot_delay)), _finish)
    if args.quit_after and args.quit_after > 0:
        root.after(int(args.quit_after * 1000), app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
