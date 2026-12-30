# -*- coding: utf-8 -*-
"""己间 OMIYRA · 可复用小组件（A 方案）

只放"多页重复、且与业务无关"的视觉件。刻意保持薄：一个函数 ≤ 20 行，
返回的都是标准 ttk/tk 控件，业务代码照旧 `pack`/`grid`/`config`，
不引入自定义控件类、不藏事件绑定——这样任何一页出问题都能就地改回来。

`04-UX与界面设计规范` §6 要求的那批组件里，这里只落地真正用得上的：
Header（在 gui 里组装）、DataTable（表头/行高由 theme 统一）、EmptyState、
FilterBar（各页工具栏用 group_sep 分隔）、StatusBadge（theme 的 Badge 样式）。
Sidebar / Toast / LoadingIndicator 不做，理由见 docs/UI_UPGRADE_A.md §2.6。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as T


def section(parent: tk.Misc, title: str | None = None,
            padding: tuple[int, int] | None = None
            ) -> tuple[tk.Frame, tk.Frame]:
    """带 1px 暖灰边（可选标题）的区块，返回 `(外框, 内容区)`。

    为什么不用 `ttk.LabelFrame`：clam 的 LabelFrame 把标题嵌在边框线上，
    实测标题会压住边框、内容顶到上沿（`labelmargins` 又不可靠）。
    这里改成"外框 + 独立标题行"，视觉可控且不需要图片。

    `title=None` 时只留边框与内边距 —— 给"整页只有一张表"的页面用，
    免得标签名已经在导航上写了一遍、卡片再喊一遍。

    用法：
        card, body = section(page, "本次运行")
        card.pack(fill="x")          # 外框负责边框与定位
        ttk.Label(body, text="…").pack()   # 子控件全部放进 body
    """
    padx, pady = padding if padding is not None else (T.px(parent, 14), T.px(parent, 10))
    box = tk.Frame(parent, background=T.CANVAS, borderwidth=0,
                   highlightthickness=1, highlightbackground=T.LINE,
                   highlightcolor=T.LINE)
    body = tk.Frame(box, background=T.CANVAS)
    if title:
        head = tk.Frame(box, background=T.CANVAS)
        head.pack(fill="x", padx=padx, pady=(T.px(parent, 8), 0))
        tk.Label(head, text=title, background=T.CANVAS, foreground=T.INK_MID,
                 font=(T.FONT_UI, T.SIZE_SMALL, "bold"), anchor="w").pack(fill="x")
        body.pack(fill="both", expand=True, padx=padx,
                  pady=(T.px(parent, 6), pady))
    else:
        body.pack(fill="both", expand=True, padx=padx, pady=pady)
    return box, body


def hairline(parent: tk.Misc, pady: tuple[int, int] = (0, 0)) -> tk.Frame:
    """1px 水平分割线（ttk 的 Separator 在 clam 下高度不可控，用 tk.Frame 更稳）。"""
    line = tk.Frame(parent, height=1, background=T.LINE, borderwidth=0,
                    highlightthickness=0)
    line.pack(fill="x", pady=pady)
    return line


def group_sep(parent: tk.Misc, padx: int = 12) -> ttk.Separator:
    """工具栏里的竖分割线：用来表达"功能分组"，不占横向文字宽度。"""
    sep = ttk.Separator(parent, orient="vertical")
    sep.pack(side="left", fill="y", padx=(padx, padx - 2))
    return sep


def _empty_rule(parent: tk.Misc, color: str) -> tk.Frame:
    """空态上方那道短横：只做视觉落点，不做插画。

    换掉应用图标的原因：`omiyra-256.png` 是深墨底图标，缩到 30px 摆在白表里
    就是一块黑补丁；而人手画的"列表符号"在 30px 上又会糊成噪音。
    空态要比数据更安静，所以这里只留一道 1px 短线（LINE_STRONG 的深一号色），
    让视线有个落点，其余交给文字。
    """
    return tk.Frame(parent, width=T.px(parent, 40), height=1,
                    background=T.EMPTY_INK, borderwidth=0, highlightthickness=0)


def empty_state(parent: tk.Misc, title: str, subtitle: str = "",
                icon: int = 44, height: int = 0, bg: str | None = None) -> tk.Frame:
    """空状态：一道短线 + 一句主文案 + 一句次文案。

    调用方负责 `pack`/`place`/`pack_forget`；本函数不接管父容器布局，
    也不碰任何业务变量（安全地叠在表格或卡片上）。

    `bg` 用来贴合所在容器底色：叠在白色表格上就传 SURFACE，
    否则会出现一块突兀的米色补丁。

    `icon` 是旧接口（原先按它缩放品牌图标），现在不画图标、只按容器缩放进距；
    保留形参是为了不动 15 个调用点。

    返回的 frame 带 `set_text(title, subtitle)`：同一块空态可以随状态换文案
    （例如"从没跑过"与"这一趟正在跑"要说不同的话）。
    """
    color = bg or T.CANVAS
    box = tk.Frame(parent, background=color, borderwidth=0, highlightthickness=0)
    inner = tk.Frame(box, background=color)
    inner.place(relx=0.5, rely=0.5, anchor="center")

    _empty_rule(inner, color).pack(pady=(0, T.px(parent, 12)))
    title_lbl = tk.Label(inner, text=title, background=color, foreground=T.INK_MID,
                         font=(T.FONT_UI, 11, "bold"))
    title_lbl.pack()
    sub_lbl = tk.Label(inner, text=subtitle, background=color,
                       foreground=T.INK_DIM, font=(T.FONT_UI, T.SIZE_SMALL),
                       justify="center", wraplength=T.px(parent, 300))
    if subtitle:
        sub_lbl.pack(pady=(T.px(parent, 4), 0))

    def set_text(new_title: str | None = None, new_sub: str | None = None) -> None:
        if new_title is not None:
            title_lbl.configure(text=new_title)
        if new_sub is not None:
            sub_lbl.configure(text=new_sub)
            if new_sub and not sub_lbl.winfo_manager():
                sub_lbl.pack(pady=(T.px(parent, 4), 0))
            elif not new_sub:
                sub_lbl.pack_forget()

    box.set_text = set_text  # type: ignore[attr-defined]
    box.title_label = title_lbl  # type: ignore[attr-defined]  契约要读回文案
    box.sub_label = sub_lbl      # type: ignore[attr-defined]
    if height:
        box.configure(height=T.px(parent, height))
        box.pack_propagate(False)
    return box


def brand_label(parent: tk.Misc, size: int = 32, bg: str | None = None) -> tk.Label | None:
    """标题行左侧的品牌标记；素材缺失时返回 None（调用方跳过即可，不报错）。

    `bg` 必须跟着所在容器走：品牌条是深蓝的，默认用画布色会在深条上留一块
    浅灰方板（换深蓝配色时就是这么露出来的）。
    """
    img = T.brand_mark(parent, size)
    if img is None:
        return None
    label = tk.Label(parent, image=img, background=bg or T.CANVAS, borderwidth=0,
                     highlightthickness=0)
    label.image = img            # 必须保引用，否则被 GC 成空白
    return label


def kbd(parent: tk.Misc, text: str, bg: str | None = None) -> tk.Label:
    """键帽样式小标签：把"右键"这种操作词从正文里拎出来。

    正文写「选中一行后 右键 可编辑」读起来像一句话，右键两个字混在灰字里
    根本不会被注意到；做成浅底细边的小方块，用户一眼就知道那是个操作。
    """
    base = bg or T.CANVAS
    label = tk.Label(parent, text=text, background=T.SURFACE_ALT if base == T.CANVAS else base,
                     foreground=T.INK_MID, font=(T.FONT_UI, T.SIZE_SMALL),
                     borderwidth=0, highlightthickness=1,
                     highlightbackground=T.LINE_STRONG, highlightcolor=T.LINE_STRONG,
                     padx=T.px(parent, 5), pady=0)
    return label


def toolbar(parent: tk.Misc, pady: tuple[int, int] = (6, 6)) -> tuple[tk.Frame, tk.Frame]:
    """通栏白色工具条（设计稿里工具栏是整条白带，与浅灰画布分开）。

    返回 `(bar, row)`：`bar` 负责白底与下沿 1px 线，`row` 是带左右页边距的内层，
    按钮都 pack 进 `row`（这样页边距不会把底线打断）。
    """
    bar = tk.Frame(parent, background=T.SURFACE, borderwidth=0, highlightthickness=0)
    inner = tk.Frame(bar, background=T.SURFACE)
    inner.pack(fill="x", padx=T.px(parent, 16), pady=(T.px(parent, pady[0]), T.px(parent, pady[1])))
    tk.Frame(bar, height=1, background=T.LINE, borderwidth=0).pack(side="bottom", fill="x")
    return bar, inner


def search_box(parent: tk.Misc, var: tk.StringVar, placeholder: str = "",
               width: int = 26, bg: str | None = None) -> tk.Frame:
    """搜索框：放大镜内嵌在左侧、占位文字在中间、有内容时右侧出现清空按钮。

    占位文字用 `place` 叠在 Entry 上（不塞进变量），所以搜索词永远是用户的输入，
    不会被 "搜索…" 这类占位词污染；Entry 一聚焦或一有内容，占位就消失。

    v1.8.2 修：占位 Label 是"盖在 Entry 上面"的另一个控件，点它不会把光标送进 Entry，
    所以"点搜索框前面点不动"（尤其空白时点放大镜或占位文字那一段，等于点在 Label 上）。
    这里把放大镜、占位、外框都转成"点了就把焦点交给 Entry"，光标也统一成文本光标。
    """
    color = bg or T.SURFACE
    box = tk.Frame(parent, background=color, borderwidth=0,
                   highlightthickness=1, highlightbackground=T.LINE_STRONG,
                   highlightcolor=T.BRAND, cursor="xterm")
    glass = _icon(parent, "search", "dim")
    if glass is not None:
        lab = tk.Label(box, image=glass, background=color, borderwidth=0, cursor="xterm")
        lab.image = glass
        lab.pack(side="left", padx=(T.px(parent, 7), T.px(parent, 4)))
    entry = tk.Entry(box, textvariable=var, relief="flat", borderwidth=0, background=color,
                     foreground=T.INK, insertbackground=T.INK, width=width, cursor="xterm",
                     font=(T.FONT_UI, T.SIZE_BODY), highlightthickness=0)
    entry.pack(side="left", fill="x", expand=True, pady=T.px(parent, 5))

    ghost = tk.Label(entry, text=placeholder, background=color, foreground=T.INK_DIM,
                     font=(T.FONT_UI, T.SIZE_BODY), anchor="w", borderwidth=0, cursor="xterm")
    if placeholder:
        ghost.place(x=T.px(parent, 1), rely=0.5, anchor="w")

    clear_img = _icon(parent, "close", "dim")
    clear = tk.Label(box, image=clear_img, background=color, cursor="hand2",
                     borderwidth=0) if clear_img is not None else None
    if clear is not None:
        clear.image = clear_img
        clear.bind("<Button-1>", lambda e: (var.set(""), entry.focus_set()))

    # 点哪儿都进输入框：放大镜、占位文字、外框空白（含左侧内边距那一段）
    def focus_entry(_e=None):
        entry.focus_set()
        entry.icursor("end")
        return "break"

    entry.bind("<Button-1>", lambda e: entry.focus_set())
    for w in (ghost,) + ((lab,) if glass is not None else ()):
        w.bind("<Button-1>", focus_entry)
    # 外框只补焦点，不动光标位置——否则点输入框正中间会被冒泡到父级的处理拽到末尾
    box.bind("<Button-1>", lambda e: entry.focus_set())

    def sync(*_a) -> None:
        has = bool(var.get())
        ghost.place_forget() if has else ghost.place(x=T.px(parent, 1), rely=0.5, anchor="w")
        if clear is not None:
            if has:
                clear.pack(side="right", padx=(0, T.px(parent, 6)))
            else:
                clear.pack_forget()

    entry.bind("<FocusIn>", lambda e: ghost.place_forget())
    entry.bind("<FocusOut>", lambda e: sync())
    var.trace_add("write", sync)
    sync()
    return box


def footer(parent: tk.Misc) -> tuple[tk.Frame, tk.StringVar, tk.StringVar]:
    """表格下方那条索引摘要：左段说"这份索引有多大、上次什么时候扫的"，
    右段说"当前显示了哪些"。两个都是只读文字，不承载操作。"""
    bar = tk.Frame(parent, background=T.CANVAS, borderwidth=0)
    left, right = tk.StringVar(value=""), tk.StringVar(value="")
    # 用专门的样式名（FooterHint）而不是裸 font 参数：契约测试要能认出"这是页脚"，
    # 主题里也只需改一处就能同时影响所有页的下沿说明
    right_label = ttk.Label(bar, textvariable=right, style="FooterHint.TLabel", anchor="e")
    right_label.pack(side="right")
    left_label = ttk.Label(bar, textvariable=left, style="FooterHint.TLabel", anchor="w")
    left_label.pack(side="left", fill="x", expand=True)
    return bar, left, right


def _icon(parent: tk.Misc, name: str, color: str = "ink"):
    """小工具：拿一枚图标，拿不到就返回 None（调用方自行决定退化成什么）。"""
    try:
        from . import icons

        return icons.get(parent, name, color)
    except Exception:  # noqa: BLE001
        return None


def watch_selection(tree: ttk.Treeview, bg: str | None = None) -> None:
    """给表格的选中行加一层"看得见"的高亮。

    为什么不能只靠 `style.map("Treeview", background=[("selected", ...)])`：
    行上一旦挂了带 `background` 的 tag（`ok_row` / `bad_row` 这类状态色），
    整行底色就被 tag 吃掉，`selected` 状态色根本显示不出来——用户看到的就是
    "列表点了没有选中状态"。这里在选中的那一行**追加**一个 `sel` tag
    （Tk 里 tags 越靠后优先级越高），用它盖住状态底色。
    """
    key = "sel"
    color = bg or T.SELECT_BG
    tree.tag_configure(key, background=color, foreground=T.INK)
    prev = {"iid": ""}

    def _restore(iid: str) -> None:
        if not iid:
            return
        try:
            tags = [t for t in tree.item(iid, "tags") if t != key]
            tree.item(iid, tags=tuple(tags))
        except Exception:  # noqa: BLE001
            pass

    def _sync(_event=None) -> None:
        sel = tree.selection()
        cur = sel[0] if sel else ""
        old = prev["iid"]
        if old and old != cur:
            _restore(old)
        if cur:
            try:
                tags = [t for t in tree.item(cur, "tags") if t != key]
                tree.item(cur, tags=tuple(tags) + (key,))
            except Exception:  # noqa: BLE001
                pass
        prev["iid"] = cur

    tree.bind("<<TreeviewSelect>>", _sync, add="+")
    tree.bind("<ButtonRelease-1>", _sync, add="+")
    for seq in ("<KeyRelease-Up>", "<KeyRelease-Down>", "<KeyRelease-Home>",
                "<KeyRelease-End>", "<KeyRelease-Prior>", "<KeyRelease-Next>"):
        tree.bind(seq, _sync, add="+")


def paint_tree_tags(tree: ttk.Treeview) -> None:
    """统一表格的状态着色：浅底 + 深字（不再整行改字色）。"""
    for key, bg in T.STATUS_BG.items():
        tree.tag_configure(f"{key}_row", background=bg, foreground=T.STATUS_FG[key])
    tree.tag_configure("off", foreground=T.INK_DIM)
    tree.tag_configure("behind", foreground=T.WARN)


def configure_columns(tree: ttk.Treeview, spec: dict[str, tuple[str, int, str]],
                      stretch: tuple[str, ...] = (),
                      minwidth: int = 44) -> None:
    """按 `{key: (表头, 宽度, 对齐)}` 一次性配列（各页原来的 for 循环写法）。

    两个"别写死"的地方：
    - 每列都带 `minwidth`（默认 44px）：表格比列宽之和窄的时候，只有
      stretch 列能收缩，且收缩到 minwidth 就打住——不给 minwidth 的话
      Tk 用默认 20，中文字会被缩成一个字宽的碎条。
    - 一个 stretch 列都没有时，把最后一列设为 stretch：否则窄窗里
      表格宁可让最后一列被裁掉，也不会让任何一列让位。
    """
    keys = list(spec.keys())
    stretch = tuple(stretch) or ((keys[-1],) if keys else ())
    floor = T.px(tree, minwidth)
    for key in keys:
        text, width, anchor = spec[key]
        tree.heading(key, text=text)
        # 表头也算"内容"：窄列在 150% 下会被缩成"启用"只剩"启"（实测清单页 3 列），
        # 所以每列的 minwidth 至少放得下表头文字，宽度也不小于这个下限。
        head_px = measure_text(tree, text) + T.px(tree, 22)
        mn = max(floor, head_px)
        tree.column(key, width=max(T.px(tree, width), mn), anchor=anchor,
                    minwidth=mn, stretch=(key in stretch))


class Progress(tk.Canvas):
    """一条 6px 圆头的进度线（自绘，替掉 ttk.Progressbar）。

    为什么不用 ttk：clam 下的 bar 只能是方头方块，改 thickness 也还是方块；
    10px 粗的深蓝横杠压在浅色卡上，像"没做完的控件"，而用户嫌的正是这个。

    三段语义（同一个横条的三种画法，不是三个控件）：
    - `value`  0..1000，与 ttk.Progressbar 的 maximum=1000 完全一致，
      所以老代码 `pb.configure(value=int(pct * 1000))` 一行都不用改；
    - `sub`    0..1000，正在处理的那一部在自身内的完成度。它接在主填充后面、
      用更亮的一档蓝画，于是"条在长"这件事是看得出方向的，
      但不占第二条轨道——页面上永远只有一条进度。
    - `tone`   brand（跑着）/ done（跑完，整条收成低饱和）/ warn（中断）/ idle（空槽）。

    只在标尺安全的情况下自绘：宽度取自 `<Configure>`，窗口缩放会重算。
    """

    TONES = {"brand": T.BAR_BRAND, "done": T.BAR_DONE, "warn": T.WARN, "idle": T.BAR_TRACK}

    def __init__(self, parent: tk.Misc, *, height: int = 6,
                 track: str | None = None, background: str | None = None) -> None:
        self._thick = T.px(parent, height)
        pad = T.px(parent, 4)          # 上下各留一点，圆头才不会被画布边缘切掉
        super().__init__(parent, height=self._thick + pad, background=background or T.SURFACE,
                         highlightthickness=0, borderwidth=0, takefocus=0)
        self._value = 0.0
        self._sub = 0.0
        self._tone = "idle"
        self._track = super().create_line(0, 0, -10, 0, width=self._thick,
                                          capstyle="round", fill=track or T.BAR_TRACK)
        self._main = super().create_line(0, 0, -10, 0, width=self._thick,
                                         capstyle="round", fill=T.BAR_BRAND, state="hidden")
        self._cur = super().create_line(0, 0, -10, 0, width=self._thick,
                                        capstyle="round", fill=T.BAR_CURRENT, state="hidden")
        self.bind("<Configure>", lambda e: self._redraw())

    # ---- ttk.Progressbar 兼容接口 -------------------------------------
    def configure(self, cnf=None, **kw):  # noqa: A003 - 故意覆写，保持老调用不变
        got = {}
        for key in ("value", "sub", "tone"):
            if key in kw:
                got[key] = kw.pop(key)
        if kw or cnf:
            super().configure(cnf, **kw)
        if got:
            self.set(**got)
        else:
            self._redraw()

    config = configure

    def cget(self, key):
        if key == "value":
            return self._value
        if key == "sub":
            return self._sub
        if key == "tone":
            return self._tone
        return super().cget(key)

    def set(self, value: float | None = None, *, sub: float | None = None,
            tone: str | None = None) -> None:
        """一次性把三件事都写进去（业务侧推荐用它，意图比 configure 清楚）。"""
        if value is not None:
            self._value = max(0.0, min(1000.0, float(value)))
        if sub is not None:
            self._sub = max(0.0, min(1000.0, float(sub)))
        if tone:
            self._tone = tone
        self._redraw()

    # ---- 画 -----------------------------------------------------------
    def _redraw(self) -> None:
        w = self.winfo_width()
        if w <= 1:
            return
        half = self._thick / 2
        y = self.winfo_height() / 2
        left, right = half, max(w - half, half + 1)
        span = right - left
        super().coords(self._track, left, y, right, y)

        ratio = self._value / 1000.0
        x = left + span * ratio
        color = self.TONES.get(self._tone, T.BAR_BRAND)
        if x - left > 1.2:
            super().coords(self._main, left, y, x, y)
            super().itemconfigure(self._main, fill=color, state="normal")
        else:
            super().itemconfigure(self._main, state="hidden")

        sub = self._sub / 1000.0
        x2 = min(right, x + span * sub)
        if self._tone == "brand" and x2 - x > 1.2:
            super().coords(self._cur, x, y, x2, y)
            super().itemconfigure(self._cur, fill=T.BAR_CURRENT, state="normal")
        else:
            super().itemconfigure(self._cur, state="hidden")

# ─────────────────────────────── 长文本：省略号 + tooltip
# 为什么要有这一组：高 DPI 下同一个窗口只相当于 96dpi 的 2/3 逻辑像素，
# 卡片副标题、表格右列、状态栏路径都会比可用宽度长。Tk 的做法是直接裁掉
# （右边一刀切，看不出被裁），用户看到的是"字断了"。这里统一改成
# "截断处一定有 …，鼠标停上去给全文"，并且宽度变化会自己重算。

_FONT_OBJ: dict = {}
_MEASURED: dict = {}
_MEASURED_LIMIT = 30000


def _font_spec(widget: tk.Misc, font=None) -> str:
    """控件用的是哪个字体：Tk 控件看 -font，ttk 表格看主题里给 Treeview 的字体。"""
    if font is not None:
        return str(font)
    try:
        spec = widget.cget("font")
        if spec:
            return str(spec)
    except Exception:  # noqa: BLE001
        pass
    try:
        from tkinter import ttk
        style = ttk.Style(widget)
        for cls in (str(widget.winfo_class()), "Treeview", "TFrame"):
            got = style.lookup(cls, "font")
            if got:
                return str(got)
    except Exception:  # noqa: BLE001
        pass
    return "TkDefaultFont"


def measure_text(widget: tk.Misc, text: str, font=None) -> int:
    """用控件自己的字体量一串字的像素宽（量不出来就按 8px/字估）。

    带缓存：一次刷新要对十几张表的每一格量宽度，重复量同一串字会很慢
    （`tkfont.Font()` 每次新建都要问一次 Tcl）。字体对象与量过的宽度都缓存。
    """
    if not text:
        return 0
    spec = _font_spec(widget, font)
    try:
        key = (id(widget.tk), spec, text)
    except Exception:  # noqa: BLE001
        key = None
    if key is not None:
        hit = _MEASURED.get(key)
        if hit is not None:
            return hit

    px = None
    try:
        import tkinter.font as tkfont
        fkey = (id(widget.tk), spec)
        f = _FONT_OBJ.get(fkey)
        if f is None:
            if len(_FONT_OBJ) > 64:
                _FONT_OBJ.clear()
            f = tkfont.Font(root=widget, font=spec or "TkDefaultFont")
            _FONT_OBJ[fkey] = f
        px = int(f.measure(text))
    except Exception:  # noqa: BLE001
        px = None
    if px is None:
        try:
            px = int(widget.tk.call("font", "measure", spec, text))
        except Exception:  # noqa: BLE001
            px = len(text) * 8
    if key is not None:
        if len(_MEASURED) > _MEASURED_LIMIT:
            _MEASURED.clear()
        _MEASURED[key] = px
    return px


def tip_if_clipped(widget: tk.Misc, full: str) -> None:
    """鼠标停在只读文字上：只有真被截断才弹全文，没截断就什么都不做。"""
    try:
        full = str(full or "")
        if not full:
            return
        if measure_text(widget, full) <= max(8, int(widget.winfo_width()) - 4):
            return
        _Tip.get().show(widget, full, widget.winfo_pointerx(), widget.winfo_pointery())
    except Exception:  # noqa: BLE001
        return


def hide_tip() -> None:
    _Tip.get().hide()


def elide_text(widget: tk.Misc, text: str, max_px: int, mode: str = "tail",
               keep_head: int = 0, font=None) -> str:
    """把 text 压到 max_px 以内：超了加 …。

    mode="tail"   ：砍尾巴（"很长很长的剧名…"）
    mode="middle" ：保头保尾、中间打 …（状态栏路径就靠它：保留盘符与末级目录）
    """
    text = str(text or "")
    max_px = int(max_px)
    if max_px <= 6 or not text:
        return ""
    if measure_text(widget, text, font) <= max_px:
        return text
    ell = "…"
    if mode == "middle" and keep_head > 0 and len(text) > keep_head + 4:
        head = text[:keep_head]
        # 尾巴从最后一段开始找：`…\logs`、`…\成片库`
        cut = max(text.rfind("\\"), text.rfind("/"))
        tail = text[cut:] if cut > keep_head else text[-8:]
        while tail and measure_text(widget, head + ell + tail, font) > max_px:
            # 先缩尾巴（末级名字比盘符更重要，但太长也要缩）
            if len(tail) > 3:
                tail = "\\" + tail[2:] if tail.startswith("\\") else tail[1:]
                continue
            break
        out = head + ell + tail
        if measure_text(widget, out, font) <= max_px:
            return out
    # 头 + …：二分找最长能放下的前缀
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure_text(widget, text[:mid] + ell, font) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo] + ell) if lo > 0 else ell


class _Tip:
    """一行小提示（tooltip）。全局只有一个实例，跟着鼠标走，不抢焦点。"""

    _inst = None

    def __init__(self) -> None:
        self.win: tk.Toplevel | None = None
        self.label: tk.Label | None = None

    @classmethod
    def get(cls) -> "_Tip":
        if cls._inst is None:
            cls._inst = _Tip()
        return cls._inst

    def show(self, widget: tk.Misc, text: str, x: int, y: int) -> None:
        text = str(text or "")
        if not text:
            return
        if self.win is None or not self.win.winfo_exists():
            self.win = tk.Toplevel(widget)
            self.win.wm_overrideredirect(True)
            self.win.attributes("-topmost", True)
            self.label = tk.Label(self.win, justify="left", anchor="w",
                                  background="#20304A", foreground="#FFFFFF",
                                  borderwidth=0, relief="flat",
                                  font=(T.FONT_UI, T.SIZE_SMALL), padx=8, pady=4)
            self.label.pack()
        self.label.configure(text=text)
        self.win.wm_geometry(f"+{int(x) + 12}+{int(y) + 18}")
        self.win.deiconify()

    def hide(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()


class ClipLabel(tk.Label):
    """会自己上省略号的 Label。

    传入的仍是 StringVar（业务侧 `.set()` 照旧），但**不再**挂 textvariable：
    显示文字由这里按实际宽度裁。变量里始终是全文，tooltip 也是全文，
    所以"界面上看不见全文"不等于"信息丢了"。
    """

    def __init__(self, parent: tk.Misc, *, textvariable: tk.StringVar | None = None,
                 mode: str = "tail", keep_head: int = 0, pad: int = 2,
                 tip: bool = True, **kw) -> None:
        super().__init__(parent, **kw)
        self._var = textvariable
        self._mode = mode
        self._keep_head = keep_head
        self._pad = int(pad)
        self._tip_on = tip
        self._full = ""
        self._shown = ""
        self._pending = False
        if textvariable is not None:
            # 变量变了才重裁；用 after_idle 合并连续 set（刷新总览会连设十几条），
            # 也避免"布局还没完成就先量宽度"——量出来是 1px 时重裁会被跳过，
            # 之后若文字不再引起 <Configure>，界面就停在占位符上（实测过）。
            textvariable.trace_add("write", lambda *_: self._schedule())
            self._full = str(textvariable.get())
        elif "text" in kw:
            self._full = str(kw.get("text") or "")
        self.bind("<Configure>", lambda _e: self._schedule(), add="+")
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", lambda _e: _Tip.get().hide(), add="+")
        self.bind("<Destroy>", lambda _e: _Tip.get().hide(), add="+")
        self.after_idle(self.refit)

    # -- 对外 ---------------------------------------------------------
    def _schedule(self) -> None:
        """把"重裁"塞到空闲队列里，连设十几次变量只排一次。"""
        if getattr(self, "_pending", False):
            return
        self._pending = True

        def _run() -> None:
            self._pending = False
            self.refit()

        try:
            self.after_idle(_run)
        except tk.TclError:
            self._pending = False

    def full_text(self) -> str:
        return self._full

    def set_full(self, text: str) -> None:
        self._full = str(text or "")
        self.refit()

    def elided(self) -> bool:
        return self._shown != self._full

    def refit(self) -> None:
        if self._var is not None:
            self._full = str(self._var.get())      # 变量永远是真源，标签只是它的投影
        try:
            avail = int(self.winfo_width()) - 2
        except Exception:  # noqa: BLE001
            return
        if avail <= 6:
            return                      # 还没布局，等 <Configure>
        shown = elide_text(self, self._full, avail - self._pad, mode=self._mode,
                           keep_head=self._keep_head)
        if shown == self._shown:
            return
        self._shown = shown
        try:
            self.configure(text=shown)
        except tk.TclError:
            return

    def _on_enter(self, e=None) -> None:
        if not self._tip_on or not self.elided():
            return
        try:
            x = self.winfo_pointerx()
            y = self.winfo_pointery()
        except Exception:  # noqa: BLE001
            return
        _Tip.get().show(self, self._full, x, y)


class CellTip:
    """表格单元格 tooltip：列宽比内容窄时，鼠标停在格子上给出全文。

    Treeview 没有"单元格 hover"事件，只能自己 identify_row/column；
    为了不抖，同一格只在换了格子之后才重新判断，且只在真的被截断时弹。
    单元格显示的是带上"…"的截断版（见 TreeElide），所以这里取的是全文。
    """

    def __init__(self, tree: ttk.Treeview) -> None:
        self.tree = tree
        self._cell: tuple[str, str] | None = None
        self._cur: str = ""
        tree.bind("<Motion>", self._on_motion, add="+")
        tree.bind("<Leave>", lambda _e: self._reset(), add="+")

    def _reset(self) -> None:
        self._cell = None
        self._cur = ""
        _Tip.get().hide()

    def _on_motion(self, e) -> None:
        try:
            row = self.tree.identify_row(e.y)
            col = self.tree.identify_column(e.x)
        except tk.TclError:
            return
        if (row, col) != self._cell:
            self._cell, self._cur = (row, col), ""
            _Tip.get().hide()
        if not row or not col:
            return
        try:
            key = str(self.tree["columns"][int(col[1:]) - 1])
            col_px = int(self.tree.column(key, "width"))
            el = getattr(self.tree, "_omiyra_elide", None)
            value = el.full(row, key) if el is not None else str(self.tree.set(row, key) or "")
        except Exception:  # noqa: BLE001
            return
        if not value:
            return
        # 列宽 - 两侧内边距(约 12px) - 展开图标位；放不下才算被截
        if measure_text(self.tree, value) <= max(8, col_px - 14):
            if self._cur:
                self._cur = ""
                _Tip.get().hide()
            return
        if self._cur == value:
            return
        self._cur = value
        with_wrap = value if len(value) <= 60 else value[:60] + "…"
        _Tip.get().show(self.tree, with_wrap, e.x_root, e.y_root)


class TreeElide:
    """给 ttk.Treeview 的单元格也上省略号，但**数据源始终是全文**。

    为什么不能只靠 tooltip：Tk 的表格是没有"裁剪提示"的——文字比列宽长就
    一刀切掉，看截图的人分不清"这一格就这么多字"还是"后面还有"。所以显示
    层改成"放不下就 … 收尾"，同时把全文留在 `self._full` 里：

    * 别处 `tree.set(iid, col, 新值)` / `tree.insert(...)` 之后自动重裁；
    * 列宽变了（拉窗口、换 DPI）由 `<Configure>` 触发重裁；
    * 需要全文的地方（复制路径、打开文件、加成清单）用 `tree_values()` 取。
    """

    def __init__(self, tree: ttk.Treeview) -> None:
        self.tree = tree
        self._full: dict = {}
        self._shown: dict = {}
        self._busy = False
        self._pending = False
        self._set = tree.set
        self._insert = tree.insert
        tree.set = self._wrapped_set
        tree.insert = self._wrapped_insert
        setattr(tree, "_omiyra_elide", self)
        tree.bind("<Configure>", lambda _e: self.schedule(80), add="+")
        self.schedule()

    # -- 拦一层，改完自动重裁 -----------------------------------------
    def _wrapped_set(self, *a, **k):
        out = self._set(*a, **k)
        self.schedule()
        return out

    def _wrapped_insert(self, *a, **k):
        out = self._insert(*a, **k)
        self.schedule()
        return out

    def full(self, iid, key) -> str:
        """这一格没被裁之前的原文。"""
        k = (str(iid), str(key))
        if k in self._full:
            return self._full[k]
        try:
            return str(self._set(iid, key) or "")
        except Exception:  # noqa: BLE001
            return ""

    def schedule(self, delay: int = 0) -> None:
        if self._pending or self._busy:
            return
        self._pending = True

        def _run() -> None:
            self._pending = False
            self.apply()

        try:
            if delay:
                self.tree.after(int(delay), _run)      # 拉窗口时 <Configure> 会连发
            else:
                self.tree.after_idle(_run)
        except tk.TclError:
            self._pending = False

    def apply(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            cols = [str(c) for c in self.tree["columns"]]
            widths = {}
            for c in cols:
                try:
                    widths[c] = int(self.tree.column(c, "width"))
                except Exception:  # noqa: BLE001
                    widths[c] = 0
            alive = set()
            for iid in self.tree.get_children(""):
                iid = str(iid)
                alive.add(iid)
                for c in cols:
                    try:
                        cur = str(self._set(iid, c) or "")
                    except Exception:  # noqa: BLE001
                        continue
                    k = (iid, c)
                    if k not in self._shown or self._shown[k] != cur:
                        full = cur            # 内容被别处改过：当前值就是新的全文
                    else:
                        full = self._full.get(k, cur)
                    self._full[k] = full
                    avail = widths.get(c, 0) - 14
                    shown = full if avail < 28 else elide_text(self.tree, full, avail)
                    if shown != cur:
                        try:
                            self._set(iid, c, shown)
                        except Exception:  # noqa: BLE001
                            shown = cur
                    self._shown[k] = shown
            for k in [k for k in self._full if k[0] not in alive]:
                self._full.pop(k, None)
            for k in [k for k in self._shown if k[0] not in alive]:
                self._shown.pop(k, None)
        finally:
            self._busy = False


def tree_values(tree: ttk.Treeview, iid) -> tuple:
    """按列顺序取一行的**全文**（显示层可能已被省略号截断）。"""
    el = getattr(tree, "_omiyra_elide", None)
    out = []
    for c in [str(c) for c in tree["columns"]]:
        if el is not None:
            out.append(el.full(iid, c))
        else:
            try:
                out.append(str(tree.set(iid, c) or ""))
            except Exception:  # noqa: BLE001
                out.append("")
    return tuple(out)


def attach_cell_tips(*trees: ttk.Treeview) -> None:
    for tree in trees:
        if isinstance(tree, ttk.Treeview):
            CellTip(tree)


def attach_tree_elide(*trees: ttk.Treeview) -> list:
    made = []
    for tree in trees:
        if isinstance(tree, ttk.Treeview) and getattr(tree, "_omiyra_elide", None) is None:
            made.append(TreeElide(tree))
    return made
