# -*- coding: utf-8 -*-
"""己间 OMIYRA · 自绘标签栏（下划线式）

为什么不用 `ttk.Notebook`：clam 下的 tab 是"带底色的方块"，选中项只能换底色，
而设计稿要的是**无底色、选中项一条 2px 蓝下划线**，并且标题后面要跟一个灰色的
数量角标（清单 134 / 来源 3 / 规则 1）。这两件事 Notebook 的 tab 元素做不到
（tab 只能设一张 image，没法放第二个 Label），所以这里用一个薄薄的容器自绘。

对外接口刻意保持和 Notebook 一致的最小面（gui.py 里其余逻辑不用改）：
`add(page, text, badge=)` / `select([page])` / `tab(page, "text")` / `tabs()` /
`bind("<<NotebookTabChanged>>", cb)`。

页面切换用"全部 pack 到同一容器 + tkraise"，和 Notebook 内部做法一样，
不会因为反复 forget/pack 让页面状态（滚动位置、选中行）丢失。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T


class TabBar(tk.Frame):
    """顶部标签导航 + 内容容器。标签只负责"显示哪一页"，不承载业务。"""

    def __init__(self, parent: tk.Misc, **kw) -> None:
        bg = T.CANVAS
        super().__init__(parent, background=bg, borderwidth=0, highlightthickness=0, **kw)
        self.head = tk.Frame(self, background=bg)
        self.head.pack(fill="x")
        # 不再单独留一个 body 容器：它会和页面一起分剩余空间（多出几十像素空白），
        # 页面直接 pack 到 TabBar 自己身上，排在 head 之后占满剩余高度。

        self._pages: list[tk.Widget] = []
        self._items: dict[str, dict] = {}
        self._current: tk.Widget | None = None
        self._callbacks: list = []

    # ------------------------------------------------------------ 构成
    def add(self, page: tk.Widget, text: str, badge: str | None = None) -> None:
        """加一页。`badge` 是标题右侧的灰色计数（可见时才有意义）。"""
        key = str(page)
        item = tk.Frame(self.head, background=T.CANVAS, cursor="hand2")
        item.pack(side="left")
        row = tk.Frame(item, background=T.CANVAS)
        row.pack(padx=(T.px(self, 10), T.px(self, 10)), pady=(T.px(self, 8), T.px(self, 6)))
        name = tk.Label(row, text=text, background=T.CANVAS, foreground=T.INK_MID,
                        font=(T.FONT_UI, T.SIZE_BODY))
        name.pack(side="left")
        badge_label = tk.Label(row, text="", background=T.CANVAS, foreground=T.INK_DIM,
                               font=(T.FONT_UI, T.SIZE_SMALL))
        if badge:
            badge_label.configure(text=str(badge))
        badge_label.pack(side="left", padx=(T.px(self, 5), 0))
        # 下划线：高度固定 2px，靠换底色表达"选中"
        ind = tk.Frame(item, background=T.CANVAS, height=T.px(self, 2))
        ind.pack(fill="x")

        self._items[key] = {"item": item, "row": row, "name": name,
                            "badge": badge_label, "ind": ind, "text": text}
        self._pages.append(page)
        # 页面不在这里 pack：多个 fill="both", expand=True 的兄弟会平分空间，
        # 结果是"每页各占一半"或者互相覆盖成花屏。统一由 select() 决定
        # 谁显示（forget 其它、pack 当前），这也是 Notebook 内部的做法。
        for w in (item, row, name, badge_label):
            w.bind("<Button-1>", lambda e, p=page: self.select(p))
        name.bind("<Enter>", lambda e, k=key: self._hover(k, True))
        name.bind("<Leave>", lambda e, k=key: self._hover(k, False))

    def _hover(self, key: str, on: bool) -> None:
        if self._current is not None and key == str(self._current):
            return
        it = self._items.get(key)
        if it:
            it["name"].configure(foreground=T.INK if on else T.INK_MID)

    # ------------------------------------------------------------ 切换
    def select(self, page: tk.Widget | None = None) -> str:
        """无参返回当前页的控件路径（同 Notebook）；有参切到该页并回调。"""
        if page is None:
            return str(self._current) if self._current is not None else ""
        key = str(page)
        if key not in self._items:
            return self.select()
        self._current = page
        for k, it in self._items.items():
            on = (k == key)
            it["name"].configure(foreground=T.INK if on else T.INK_MID,
                                 font=(T.FONT_UI, T.SIZE_BODY, "bold") if on
                                 else (T.FONT_UI, T.SIZE_BODY))
            it["badge"].configure(foreground=T.INK_MID if on else T.INK_DIM)
            it["ind"].configure(background=T.BRAND if on else T.CANVAS)
        # 只显示当前页：其它页 forget（控件不销毁，内部状态还在）
        for p in self._pages:
            if p is page:
                p.pack(fill="both", expand=True)
            else:
                p.pack_forget()
        for cb in list(self._callbacks):
            try:
                cb(None)
            except Exception:  # noqa: BLE001
                pass
        return key

    # ------------------------------------------------------------ 查询
    def tabs(self) -> tuple[str, ...]:
        return tuple(str(p) for p in self._pages)

    def index(self, page) -> int:
        key = str(page)
        paths = [str(p) for p in self._pages]
        return paths.index(key) if key in paths else -1

    def tab(self, page, option: str = "text"):
        it = self._items.get(str(page))
        if not it:
            return "" if option != "badge" else ""
        if option == "text":
            return it["text"]
        if option == "badge":
            return it["badge"].cget("text")
        return ""

    def set_badge(self, page, text: str) -> None:
        """更新计数角标：空串等于不显示（标签宽度随之收缩）。"""
        it = self._items.get(str(page))
        if it:
            it["badge"].configure(text="" if text is None else str(text))

    # ------------------------------------------------------------ 事件
    def bind(self, sequence: str | None = None, func=None, add: str | None = None):  # noqa: A003
        """兼容 Notebook 的 `bind("<<NotebookTabChanged>>", cb)`。"""
        if sequence and "NotebookTabChanged" in sequence:
            if func is not None:
                self._callbacks.append(func)
            return ""
        return super().bind(sequence, func, add) if sequence else ""
