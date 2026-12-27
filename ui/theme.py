# -*- coding: utf-8 -*-
"""己间 OMIYRA · UI 主题（A 方案：渐进换皮）

这一层只做两件事：
1. 把颜色、字号、间距、控件高度收成**唯一一份令牌**（此前散落在 gui.py 的
   52 处 `style=`、25 处 `foreground=`、18 处 `tag_configure` 里）；
2. `apply()` 一次性把全部 ttk 样式配好，`gui.py` 只调它一次。

为什么不换框架、也不用 PIL：
- 仍然只用标准库 tkinter；图标用 `tk.PhotoImage`（Tk 8.6 原生支持 PNG）。
  `packaging/build_icon.py` 里的 PIL 是**构建期**依赖，运行时不引入。
- 为什么从 `vista` 换成 `clam`：vista 是系统原生绘制，`configure(background=…)`
  对按钮/进度条/表头完全无效——深绿主色根本画不出来；clam 是 ttk 自带的
  可配置主题，能着色且不依赖任何第三方包。代价是滚动条外观需要手工收敛。

硬约束（踩过的坑，别回退）：
- 资源路径必须走 `updater_core.RES_DIR / "assets"`，**不能用 `__file__` 相对路径**：
  onedir 打包后本文件在 `_internal\\ui\\`，路径会整体错位（P7 的 library.db 就是这么挂的）。
"""

from __future__ import annotations

import contextlib
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

# ---------------------------------------------------------------- 颜色令牌
# 深绿主色 + 暖米白底。所有前景/背景配对按 WCAG AA（≥4.5:1）选值，
# 状态色沿用 `04-UX与界面设计规范` §4「只用三档」的原则，不按状态刷七种颜色。
BRAND = "#1F3A32"          # 主色：主按钮底、选中强调、品牌字
BRAND_HOVER = "#2A4E42"
BRAND_PRESS = "#17302A"
BRAND_SOFT = "#E7EDE8"     # 浅绿底：选中行、徽标

CANVAS = "#F7F6F2"         # 窗口背景（暖米白）
SURFACE = "#FFFFFF"        # 内容面：表格、日志、输入框
SURFACE_ALT = "#F4F2EC"    # 表头、次级面
STATUS_BAR = "#F1EFE9"     # 底部状态栏、标签栏未选中
LINE = "#E3E1DA"           # 1px 分割线
LINE_STRONG = "#CFCCC3"    # 滚动条拇指

INK = "#1B1D1B"            # 正文
INK_MID = "#5A605A"        # 次级文字、表头
INK_DIM = "#767B74"        # 提示、占位（9pt 下仍达到 4.5:1）

OK = "#2F6B4F"
WARN = "#B26B14"
DANGER = "#A33A32"

# 状态 → (行底色, 文字色)。
# 底色负责表达状态，正常行文字保持 INK —— 整行染成绿/黄会让人读不清剧名；
# 只有"失败"才把字也染红（那一行本来就该被一眼抓住）。
# 另外 `ok`（已最新）不给底色：一趟 134 部里绝大多数都是它，整屏浅绿反而盖住重点。
STATUS_BG = {
    "ok": "#F1F6F2",
    "warn": "#FDF6EC",
    "bad": "#FBF1F0",
    "skip": "#FBF8EC",
}
STATUS_FG = {"ok": INK, "warn": INK, "bad": DANGER, "skip": INK_MID}

FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

# 字号（pt）：Tk 的 point 会随 tk scaling 自动放大，所以这里写固定值，
# 只有"像素"度量（高度/行高/内边距）才走 `px()` 缩放。
SIZE_H1 = 15
SIZE_H2 = 11
SIZE_BODY = 10
SIZE_SMALL = 9


@dataclass(frozen=True)
class Metrics:
    """主窗口的像素度量（96dpi 下的设计值，运行时按 DPI 放大）。

    只放**需要显式写像素**的量。标题栏/工具栏/状态栏的高度不在这里——
    它们由"内容 + 内边距"自然撑开，换字号或上高 DPI 都不会把按钮裁掉。
    """

    page_pad: int = 16
    gap: int = 12
    gap_inline: int = 8
    row_h: int = 28
    field_h: int = 26


BASE_SCALING = 1.3333


def scaling(root: tk.Misc) -> float:
    """当前 tk scaling（pixels per point）。96dpi 的标准值就是 1.3333。"""
    try:
        return float(root.tk.call("tk", "scaling"))
    except Exception:  # noqa: BLE001
        return BASE_SCALING


def px(root: tk.Misc, value: int) -> int:
    """把 96dpi 的设计像素换算成本机像素（96dpi 下原样返回）。"""
    return max(1, int(round(value * scaling(root) / BASE_SCALING)))


def _system_dpi() -> int:
    """读系统 DPI（Windows）；失败返回 0，调用方按 96 处理。"""
    import sys

    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        user32 = ctypes.windll.user32
        try:
            return int(user32.GetDpiForSystem())
        except Exception:  # noqa: BLE001
            hdc = user32.GetDC(0)
            dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSY
            user32.ReleaseDC(0, hdc)
            return dpi
    except Exception:  # noqa: BLE001
        return 0


def fit_scaling(root: tk.Misc) -> None:
    """高 DPI 屏上补齐 tk scaling。

    Tk 8.6 在 Windows 上不会自己读 DPI：125%/150% 屏上 `tk scaling` 仍是 1.3333，
    于是 10pt 字在物理像素里显得很小、而固定的 52px 高度又没变。这里只在
    "系统 DPI 明显高于 96 且 tk 还没跟上"时补一次；96dpi 下完全不动（零行为变化）。
    """
    dpi = _system_dpi()
    if dpi <= 100:
        return
    want = dpi / 72.0
    if scaling(root) + 0.02 >= want:
        return
    with contextlib.suppress(Exception):
        root.tk.call("tk", "scaling", want)


def _asset_dirs() -> list[Path]:
    """品牌资源的候选目录（存在的全部，按优先级排）。"""
    dirs: list[Path] = []
    try:
        import updater_core as core

        dirs.extend([core.RES_DIR / "assets", core.TOOL_DIR / "assets"])
    except Exception:  # noqa: BLE001
        pass
    dirs.append(Path(__file__).resolve().parent.parent / "assets")
    return [d for d in dirs if d.is_dir()]


def asset_dir() -> Path | None:
    """品牌资源目录：优先跟工具箱目录走，最后才回落源码相对路径。"""
    dirs = _asset_dirs()
    return dirs[0] if dirs else None


_MARK_CACHE: dict[tuple[str, int], tk.PhotoImage] = {}


def brand_mark(root: tk.Misc, size: int = 32) -> tk.PhotoImage | None:
    """标题行用的品牌标记（512→整数倍缩小，避免糊边；无 PIL 依赖）。

    `omiyra-256.png` 是深墨黑底 + 暖白角线的那张（即应用图标本体）：
    放在标题行左侧当 app mark，任何壁纸/浅底上都清晰。

    按"哪个目录真的有这张 PNG"来选：只认第一个存在的目录会在打包版踩坑——
    `_internal\\assets` 里可能只有 ico（旧构建），真正的 PNG 在同级 `assets`。
    """
    key = ("mark", size)
    if key in _MARK_CACHE:
        return _MARK_CACHE[key]
    path = None
    for folder in _asset_dirs():
        cand = folder / "omiyra-256.png"
        if cand.exists():
            path = cand
            break
    if path is None:
        return None
    try:
        img = tk.PhotoImage(master=root, file=str(path))
    except Exception:  # noqa: BLE001
        return None
    factor = max(1, img.width() // max(8, size))
    small = img.subsample(factor, factor) if factor > 1 else img
    _MARK_CACHE[key] = small
    return small


def draw_mark(canvas: tk.Canvas, size: int, color: str = BRAND) -> None:
    """在 Canvas 上画品牌角线（四边中点留空）+ 中心方块 —— 与图标同一构型。

    纯几何、无图片：空状态、占位上用，任何 DPI 下都不糊。
    """
    canvas.delete("all")
    pad = max(2, int(size * 0.10))
    arm = max(4, int(size * 0.22))
    w = max(1, int(size * 0.045))
    left, top = pad, pad
    right, bottom = size - pad, size - pad
    # 四段角线：起点留空，边界存在但不封闭
    canvas.create_line(left, top + arm, left, top, left + arm, top, fill=color, width=w)
    canvas.create_line(right - arm, top, right, top, right, top + arm, fill=color, width=w)
    canvas.create_line(right, bottom - arm, right, bottom, right - arm, bottom, fill=color, width=w)
    canvas.create_line(left + arm, bottom, left, bottom, left, bottom - arm, fill=color, width=w)
    core = int(size * 0.14)
    mid = size // 2
    canvas.create_rectangle(mid - core, mid - core, mid + core, mid + core,
                            fill=color, outline="")


# ---------------------------------------------------------------- 样式
def apply(root: tk.Misc) -> Metrics:
    """装主题、配全部 ttk 样式，返回像素度量。改动 UI 只需改这一个函数。"""
    fit_scaling(root)
    m = Metrics()
    body = (FONT_UI, SIZE_BODY)
    small = (FONT_UI, SIZE_SMALL)
    bold = (FONT_UI, SIZE_BODY, "bold")

    style = ttk.Style(root)
    with contextlib.suppress(Exception):
        style.theme_use("clam")

    # 基础：所有控件继承字体；Frame 背景统一走画布色（卡片不再用白底，
    # 免得卡片里的子 Frame 露灰——这样模板改动面最小）。
    style.configure(".", font=body, background=CANVAS, foreground=INK,
                    bordercolor=LINE, lightcolor=SURFACE, darkcolor=SURFACE,
                    troughcolor=CANVAS, focuscolor=BRAND)
    style.configure("TFrame", background=CANVAS, borderwidth=0)
    style.configure("TLabel", background=CANVAS, foreground=INK)
    style.configure("TSeparator", background=LINE)

    # 文字层级
    style.configure("Title.TLabel", font=(FONT_UI, SIZE_H1, "bold"), foreground=INK)
    style.configure("H2.TLabel", font=(FONT_UI, SIZE_H2, "bold"), foreground=INK)
    style.configure("Name.TLabel", font=(FONT_UI, SIZE_H2, "bold"), foreground=INK)
    style.configure("Sub.TLabel", font=small, foreground=INK_DIM)
    style.configure("Hint.TLabel", font=small, foreground=INK_DIM)
    style.configure("Meta.TLabel", font=small, foreground=INK_MID)
    style.configure("Badge.TLabel", font=(FONT_UI, SIZE_SMALL, "bold"), foreground=INK_MID)

    # 按钮：默认=次按钮（白底细边）；Accent=主按钮；Stop=危险；Ghost=纯文字
    style.configure("TButton", font=body, background=SURFACE, foreground=INK,
                    bordercolor=LINE_STRONG, padding=(px(root, 12), px(root, 5)),
                    relief="solid", borderwidth=1, focusthickness=0,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("TButton",
              background=[("disabled", CANVAS), ("pressed", BRAND_SOFT), ("active", SURFACE_ALT)],
              foreground=[("disabled", INK_DIM)],
              bordercolor=[("disabled", LINE), ("active", "#B9C6BE")])

    style.configure("Accent.TButton", font=bold, background=BRAND, foreground="#FFFFFF",
                    bordercolor=BRAND, padding=(px(root, 14), px(root, 6)),
                    relief="solid", borderwidth=1, focusthickness=0,
                    lightcolor=BRAND, darkcolor=BRAND)
    style.map("Accent.TButton",
              background=[("disabled", "#CBD3CB"), ("pressed", BRAND_PRESS), ("active", BRAND_HOVER)],
              foreground=[("disabled", "#F2F4F2")],
              bordercolor=[("disabled", "#CBD3CB")])

    style.configure("Stop.TButton", font=body, background=SURFACE, foreground=DANGER,
                    bordercolor="#DCC3BF", padding=(px(root, 12), px(root, 5)),
                    relief="solid", borderwidth=1, focusthickness=0,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("Stop.TButton",
              background=[("disabled", CANVAS), ("active", "#FBF1F0")],
              foreground=[("disabled", INK_DIM)],
              bordercolor=[("disabled", LINE)])

    style.configure("Ghost.TButton", font=small, background=CANVAS, foreground=INK_MID,
                    bordercolor=CANVAS, padding=(px(root, 9), px(root, 4)),
                    relief="flat", borderwidth=0, focusthickness=0,
                    lightcolor=CANVAS, darkcolor=CANVAS)
    style.map("Ghost.TButton",
              background=[("active", BRAND_SOFT), ("pressed", "#DCE7DF")],
              foreground=[("active", BRAND)],
              bordercolor=[("active", BRAND_SOFT)])

    # 品牌条上的「关于 / 设置」：底色必须是白的（父容器是白条），
    # 用 Ghost 的暖灰底会露出一块灰斑。
    style.configure("HeadG.TButton", font=small, background=SURFACE, foreground=INK_MID,
                    bordercolor=SURFACE, padding=(px(root, 9), px(root, 4)),
                    relief="flat", borderwidth=0, focusthickness=0,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("HeadG.TButton",
              background=[("active", BRAND_SOFT), ("pressed", "#DCE7DF")],
              foreground=[("active", BRAND)],
              bordercolor=[("active", BRAND_SOFT)])

    # 输入
    style.configure("TEntry", fieldbackground=SURFACE, foreground=INK,
                    bordercolor=LINE, insertcolor=INK, padding=(px(root, 7), px(root, 4)),
                    relief="solid", borderwidth=1,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("TEntry", bordercolor=[("focus", BRAND)])
    style.configure("TCombobox", fieldbackground=SURFACE, background=SURFACE,
                    foreground=INK, bordercolor=LINE, arrowcolor=INK_MID,
                    padding=(px(root, 6), px(root, 3)), relief="solid", borderwidth=1,
                    lightcolor=SURFACE, darkcolor=SURFACE, arrowsize=px(root, 14))
    style.map("TCombobox",
              fieldbackground=[("readonly", SURFACE)],
              bordercolor=[("focus", BRAND), ("active", LINE_STRONG)],
              foreground=[("readonly", INK)])
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", BRAND_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", INK)
    root.option_add("*TCombobox*Listbox.font", FONT_UI + " " + str(SIZE_BODY))

    # 滚动条：clam 的默认方块太重，收成细杆 + 低对比拇指
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", background=LINE_STRONG, troughcolor=CANVAS,
                        bordercolor=CANVAS, arrowcolor=INK_MID, relief="flat",
                        borderwidth=0, arrowsize=px(root, 13), width=px(root, 11))
        style.map(f"{orient}.TScrollbar",
                  background=[("active", "#B9B6AC"), ("pressed", "#A9A69C")])

    # 表格
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE,
                    foreground=INK, rowheight=px(root, m.row_h), borderwidth=0,
                    relief="flat", font=body)
    style.map("Treeview",
              background=[("selected", BRAND_SOFT)],
              foreground=[("selected", INK)])
    style.configure("Treeview.Heading", background=SURFACE_ALT, foreground=INK_MID,
                    relief="flat", borderwidth=0,
                    padding=(px(root, 8), px(root, 6)), font=(FONT_UI, SIZE_SMALL, "bold"))
    style.map("Treeview.Heading", background=[("active", "#EDEAE2")], relief=[("active", "flat")])

    # 标签栏：未选中"沉下去"，选中与内容区同色 → 视觉上与页面连成一片
    style.configure("TNotebook", background=CANVAS, borderwidth=0,
                    tabmargins=(px(root, 2), px(root, 4), px(root, 2), 0))
    style.configure("TNotebook.Tab", background="#EAE7DE", foreground=INK_MID,
                    padding=(px(root, 14), px(root, 6)), borderwidth=0,
                    focusthickness=0, font=body)
    style.map("TNotebook.Tab",
              background=[("selected", CANVAS)],
              foreground=[("selected", BRAND)],
              font=[("selected", (FONT_UI, SIZE_BODY, "bold"))],
              expand=[("selected", (0, 0, 0, 0))])

    # 进度条：vista 下没法着色，clam 下可以给品牌色。
    # thickness 必须 ≥8：clam 的 bar 元素在 6 及以下会被压成 0 高，只剩一条灰槽
    # （T1 实测：Thin 6 在"已完成"状态下完全看不到绿色填充）。
    for name, thick in (("Brand.Horizontal.TProgressbar", 10), ("Thin.Horizontal.TProgressbar", 8)):
        style.configure(name, background=BRAND, troughcolor="#E7E4DB",
                        bordercolor="#E7E4DB", lightcolor=BRAND, darkcolor=BRAND,
                        relief="flat", borderwidth=0, thickness=px(root, thick))
    return m


def text_widget(parent: tk.Misc, **kw) -> tk.Text:
    """统一配色的只读文本区（实时日志、运行明细）。"""
    opts = dict(wrap="none", relief="flat", borderwidth=0,
                background=SURFACE, foreground=INK_MID,
                insertbackground=INK, selectbackground=BRAND_SOFT,
                selectforeground=INK, highlightthickness=1,
                highlightbackground=LINE, highlightcolor=BRAND,
                # 日志行距：默认行高挤成一片灰墙，1/2 像素上下留白就够透气了
                spacing1=px(parent, 1), spacing3=px(parent, 2),
                padx=px(parent, 8), pady=px(parent, 6))
    opts.update(kw)
    return tk.Text(parent, **opts)


def canvas(parent: tk.Misc, width: int, height: int, **kw) -> tk.Canvas:
    return tk.Canvas(parent, width=width, height=height, background=CANVAS,
                     highlightthickness=0, borderwidth=0, **kw)


def style_dialog(win: tk.Toplevel) -> tk.Toplevel:
    """给 Toplevel 套统一底色。

    ttk 控件（Frame/Label/Entry/Button）在 `apply()` 之后已经自动跟随主题，
    所以这里只需要处理 tk 这一层：默认 Toplevel 是系统灰白，放在米白界面
    旁边会显得像另一个软件。图标交给 `transient()` 继承父窗口，不单独设。
    """
    try:
        win.configure(background=CANVAS)
    except tk.TclError:
        pass
    return win
