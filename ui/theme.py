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
  对按钮/进度条/表头完全无效——品牌主色根本画不出来；clam 是 ttk 自带的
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
# 深蓝主色 + 冷灰白底（用户明确否决了深绿）。所有前景/背景配对按 WCAG AA
# （≥4.5:1）选值，状态色沿用 `04-UX与界面设计规范` §4「只用三档」的原则。
#
# 语义约定：**蓝 = 正常**。换色时最容易漏的就是"正常状态还留着绿底"，
# 整屏看着仍是绿的——所以 OK / STATUS_BG["ok"] 一起改蓝，不是只改品牌色。
DEEP = "#17233B"           # 品牌条底：整屏唯一的大深色块
DEEP_2 = "#0C1524"         # 品牌条下沿压深一档（分隔线）
BRAND = "#2A4C86"          # 强调：主按钮底、选中强调、标签选中字
BRAND_HOVER = "#33599A"
BRAND_PRESS = "#1F3A6B"
BRAND_SOFT = "#E6ECF7"     # 浅蓝底：悬停底、徽标
# 表格选中行要一眼看出来：BRAND_SOFT 在近白底上太淡（用户反馈"列表没有选中状态"），
# 单独给一档更实的蓝，只用于 Treeview 的 selected 与 sel tag
SELECT_BG = "#C9DAF0"

CANVAS = "#EEF1F6"         # 窗口背景（冷灰白）
SURFACE = "#FAFBFD"        # 内容面：表格、日志、输入框
SURFACE_ALT = "#F3F5F9"    # 表头、次级面
STATUS_BAR = "#EAEDF3"     # 底部状态栏、标签栏未选中
LINE = "#E1E5EC"           # 1px 分割线
LINE_STRONG = "#CBD2DE"    # 滚动条拇指
EMPTY_INK = "#B4BFD2"      # 空态小线描：比分割线深一点、比正文浅很多，30px 上才立得住

INK = "#16203A"            # 正文
INK_MID = "#3A4459"        # 次级文字、表头
INK_DIM = "#6B7484"        # 提示、占位（9pt 下仍达到 4.5:1）

OK = "#3C6188"             # 正常 = 蓝
WARN = "#B7761C"
DANGER = "#A63F35"

# 进度条三档蓝（v1.8.2 自绘圆角条用）。
# 不用 ttk.Progressbar：clam 下它只能是方头方块，10px 粗的一条深蓝横杠压在浅卡上
# 像"没做完的控件"。自绘一条 6px 圆头线，同色系分三段表达"已完成 / 正在做 / 收尾"。
BAR_BRAND = BRAND          # 本次运行已完成的部分
BAR_CURRENT = "#4E77BF"    # 正在处理的那一部（比主色亮一档，表示"还在长"）
BAR_DONE = "#8AA5C9"      # 跑完了：整条收敛成低饱和，不再抢注意力
BAR_TRACK = "#E4E9F1"      # 空槽

# 状态 → (行底色, 文字色)。
# 底色负责表达状态，正常行文字保持 INK —— 整行染成蓝/黄会让人读不清剧名；
# 只有"失败"才把字也染红（那一行本来就该被一眼抓住）。
# 另外 `ok`（已最新）不给底色：一趟 134 部里绝大多数都是它，整屏浅蓝反而盖住重点。
STATUS_BG = {
    "ok": "#E7EDF5",
    "warn": "#F7EBD8",
    "bad": "#F6E3DF",
    "skip": "#F2F3F7",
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
    # 表格行高：设计稿是"一行一句话"的疏朗版式，28 太挤（13 行挤成一堵墙）
    row_h: int = 34
    field_h: int = 28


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
    # 页脚说明（ui_w.footer 里那两段）：底色跟画布走，字号比正文小一档
    style.configure("FooterHint.TLabel", font=small, foreground=INK_DIM,
                    background=CANVAS)
    style.configure("Meta.TLabel", font=small, foreground=INK_MID)
    # 次强调：对话框头部那一行统计（不是标题，但要比说明亮一档）
    style.configure("Bold.TLabel", font=(FONT_UI, SIZE_BODY, "bold"), foreground=INK)
    # 需要用户留意但不算错误的一行提示（重复条目、同族冲突之类）
    style.configure("Warn.TLabel", font=small, foreground=WARN)
    # 进度百分比：等宽数字，位宽固定，数字跳变时不会把进度条挤得左右晃
    style.configure("Pct.TLabel", font=(FONT_MONO, SIZE_SMALL), foreground=INK_MID)
    style.configure("Badge.TLabel", font=(FONT_UI, SIZE_SMALL, "bold"), foreground=INK_MID)

    # 按钮：默认=次按钮（白底细边）；Accent=主按钮；Stop=危险；Ghost=纯文字
    style.configure("TButton", font=body, background=SURFACE, foreground=INK,
                    bordercolor=LINE_STRONG, padding=(px(root, 12), px(root, 5)),
                    relief="solid", borderwidth=1, focusthickness=0,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("TButton",
              background=[("disabled", CANVAS), ("pressed", BRAND_SOFT), ("active", SURFACE_ALT)],
              foreground=[("disabled", INK_DIM)],
              bordercolor=[("disabled", LINE), ("active", "#B9C6DE")])

    style.configure("Accent.TButton", font=bold, background=BRAND, foreground="#FFFFFF",
                    bordercolor=BRAND, padding=(px(root, 14), px(root, 6)),
                    relief="solid", borderwidth=1, focusthickness=0,
                    lightcolor=BRAND, darkcolor=BRAND)
    style.map("Accent.TButton",
              background=[("disabled", "#C9D2E2"), ("pressed", BRAND_PRESS), ("active", BRAND_HOVER)],
              foreground=[("disabled", "#F1F5FC")],
              bordercolor=[("disabled", "#C9D2E2")])

    style.configure("Stop.TButton", font=body, background=SURFACE, foreground=DANGER,
                    bordercolor="#E0C6C2", padding=(px(root, 12), px(root, 5)),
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
              background=[("active", BRAND_SOFT), ("pressed", "#D6E1F2")],
              foreground=[("active", BRAND)],
              bordercolor=[("active", BRAND_SOFT)])

    # 品牌条上的标题与口号：条本身是深蓝，字必须是浅色，且底色要跟着条走
    # （ttk.Label 的背景来自 style，不传 background 就会在深条上留一块浅灰板）
    style.configure("HeadTitle.TLabel", font=(FONT_UI, SIZE_H1, "bold"),
                    background=DEEP, foreground="#F1F5FC")
    style.configure("HeadSub.TLabel", font=small, background=DEEP, foreground="#A7B7CE")
    style.configure("HeadBadge.TLabel", font=(FONT_UI, SIZE_SMALL, "bold"),
                    background=DEEP, foreground="#A7B7CE")

    # 品牌条上的「关于 / 设置」：底色必须与深蓝条同色，用 Ghost 的浅底会露白斑。
    style.configure("HeadG.TButton", font=small, background=DEEP, foreground="#C6D3E4",
                    bordercolor=DEEP, padding=(px(root, 9), px(root, 4)),
                    relief="flat", borderwidth=0, focusthickness=0,
                    lightcolor=DEEP, darkcolor=DEEP)
    style.map("HeadG.TButton",
              background=[("active", "#22304E"), ("pressed", "#101A2C")],
              foreground=[("active", "#FFFFFF")],
              bordercolor=[("active", "#22304E")])

    # 输入
    style.configure("TEntry", fieldbackground=SURFACE, foreground=INK,
                    bordercolor=LINE, insertcolor=INK, padding=(px(root, 7), px(root, 4)),
                    relief="solid", borderwidth=1,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("TEntry", bordercolor=[("focus", BRAND)])

    # 勾选框：clam 的 indicator 由 `Checkbutton.indicator` 元素自绘，
    # 实测不认 `indicatorcolor`（设了也不变色），所以这里只调内边距与焦点色，
    # 不硬造"蓝方块"——做不到的事不写在注释里当已完成。
    style.configure("TCheckbutton", background=CANVAS, foreground=INK,
                    focuscolor=CANVAS, padding=(px(root, 2), px(root, 3)))
    style.map("TCheckbutton",
              foreground=[("active", INK)],
              background=[("active", CANVAS)])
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
    # 字体名带空格必须用花括号包住，否则 Tcl 会把 "Microsoft" 当字体族、
    # "YaHei" 当字号，popdown 的 Listbox 一创建就抛
    # `expected integer but got "YaHei"` —— 表现就是"所有下拉都点不开"。
    root.option_add("*TCombobox*Listbox.font", "{%s} %d" % (FONT_UI, SIZE_BODY))

    # 滚动条：clam 的默认方块太重，收成细杆 + 低对比拇指
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", background=LINE_STRONG, troughcolor=CANVAS,
                        bordercolor=CANVAS, arrowcolor=INK_MID, relief="flat",
                        borderwidth=0, arrowsize=px(root, 13), width=px(root, 11))
        style.map(f"{orient}.TScrollbar",
                  background=[("active", "#AFB9CB"), ("pressed", "#9EA9BE")])

    # 表格：表头不铺底色（设计稿里表头与表体同一张白纸，只靠灰字与留白分层），
    # 行高 34 让 13 行不再挤成一堵墙。
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE,
                    foreground=INK, rowheight=px(root, m.row_h), borderwidth=0,
                    relief="flat", font=body)
    style.map("Treeview",
              background=[("selected", SELECT_BG)],
              foreground=[("selected", INK)])
    style.configure("Treeview.Heading", background=SURFACE, foreground=INK_DIM,
                    relief="flat", borderwidth=0,
                    padding=(px(root, 10), px(root, 9)), font=(FONT_UI, SIZE_SMALL))
    style.map("Treeview.Heading", background=[("active", SURFACE_ALT)],
              relief=[("active", "flat")])

    # 标签栏：未选中"沉下去"，选中与内容区同色 → 视觉上与页面连成一片
    style.configure("TNotebook", background=CANVAS, borderwidth=0,
                    tabmargins=(px(root, 2), px(root, 4), px(root, 2), 0))
    style.configure("TNotebook.Tab", background="#E4E9F1", foreground=INK_MID,
                    padding=(px(root, 14), px(root, 6)), borderwidth=0,
                    focusthickness=0, font=body)
    style.map("TNotebook.Tab",
              background=[("selected", CANVAS)],
              foreground=[("selected", BRAND)],
              font=[("selected", (FONT_UI, SIZE_BODY, "bold"))],
              expand=[("selected", (0, 0, 0, 0))])

    # 子标签（任务页底部「阶段事件 / 活动日志」）：字号小一号、没有块状底色，
    # 视觉上比主标签栏轻一档，避免两排"块"抢视线。主标签栏已由 ui/tabs.py 自绘。
    style.configure("Sub.TNotebook", background=CANVAS, borderwidth=0,
                    tabmargins=(px(root, 0), px(root, 2), px(root, 0), px(root, 4)))
    style.configure("Sub.TNotebook.Tab", background=CANVAS, foreground=INK_DIM,
                    padding=(px(root, 10), px(root, 4)), borderwidth=0,
                    focusthickness=0, font=(FONT_UI, SIZE_SMALL))
    style.map("Sub.TNotebook.Tab",
              background=[("selected", CANVAS), ("active", SURFACE_ALT)],
              foreground=[("selected", INK), ("active", INK)],
              font=[("selected", (FONT_UI, SIZE_SMALL, "bold"))])

    # 进度条：vista 下没法着色，clam 下可以给品牌色。
    # thickness 必须 ≥8：clam 的 bar 元素在 6 及以下会被压成 0 高，只剩一条灰槽
    # （T1 实测：Thin 6 在"已完成"状态下完全看不到品牌色填充）。
    for name, thick in (("Brand.Horizontal.TProgressbar", 10), ("Thin.Horizontal.TProgressbar", 8)):
        style.configure(name, background=BRAND, troughcolor="#E3E8F1",
                        bordercolor="#E3E8F1", lightcolor=BRAND, darkcolor=BRAND,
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
    所以这里只需要处理 tk 这一层：默认 Toplevel 是系统灰白，放在冷灰白界面
    旁边会显得像另一个软件。图标交给 `transient()` 继承父窗口，不单独设。
    """
    try:
        win.configure(background=CANVAS)
    except tk.TclError:
        pass
    return win
