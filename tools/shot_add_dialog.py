"""把「添加追更条目」候选表画出来存 PNG——对**任意一个版本**的仓库都能跑。

为什么不用 `gui.py --shot-add`：改前那张图必须由**改之前的代码**画出来（分数走老的
`score_title`、第 4 列还是品牌名、列宽还是写死的 100/220/96/230/60）。所以这里换一种
更土但更诚实的办法：把 `--repo` 指向哪个版本的树，就用哪个版本的 `gui.py` 开真对话框，
用 `core.smart_search` 塞一份固定假候选（不联网），再往输入框里打回车走它自己的
`_search → 轮询 → _done` 真路径，最后 PrintWindow 抓客户区。

用法：
    py -3.12 tools/shot_add_dialog.py --repo <仓库根> --out <png> [--typed 爱情公寓]

只读不写：所有数据都在临时目录（OMIYRA_ROOT 指向 mkdtemp），跑完打印一行 JSON
（列宽、每行文字），不做任何网络请求。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True, help="要拍照的那份仓库根目录")
ap.add_argument("--out", required=True, help="PNG 输出路径")
ap.add_argument("--typed", default="爱情公寓", help="输入框里打的字")
ap.add_argument("--wait", type=float, default=25.0, help="最长等待秒数")
ap.add_argument("--dpi-scale", type=float, default=0.0, help="模拟 DPI 缩放（0=用系统值）")
args = ap.parse_args()

repo = Path(args.repo).resolve()
tmp = Path(tempfile.mkdtemp(prefix="shot-add-"))
os.environ["OMIYRA_ROOT"] = str(tmp)
os.environ["OMIYRA_TEST_MODE"] = "1"
os.environ["OMIYRA_SANDBOX_ROOT"] = str(tmp)
os.environ["OMIYRA_NO_UPDATE_CHECK"] = "1"
sys.path.insert(0, str(repo))

import tkinter as tk  # noqa: E402

import gui  # noqa: E402
import updater_core as core  # noqa: E402
from ui import selftest as ui_selftest  # noqa: E402
from ui import theme as ui_theme  # noqa: E402

TYPED = args.typed
# 老版本没有 score_candidate / site_of_url，退回老口径（这正是"改前"要展示的样子）
SCORE = getattr(core, "score_candidate", core.score_title)
SITE = getattr(core, "site_of_url", None)
LABELS = getattr(core, "SRC_LABELS", {"youzi": "柚子短剧", "yeguo": "野果短剧"})


def _juhe(title: str, src: str, url: str, total: int) -> dict:
    label = LABELS.get(src, src)
    return {"kind": "youzi", "source": src, "source_label": label, "title": title,
            "url": url, "episodes": total, "score": round(float(SCORE(TYPED, title)), 4),
            "detail": (SITE(url) if SITE else label)}


FIXTURE = {
    "title": TYPED,
    "local": None,
    "notes": [],
    "candidates": [
        _juhe("爱情公寓", "youzi", "https://youzidj.com/dramas/ipartment/", 36),
        _juhe("爱情公寓 第三季", "yeguo", "https://yeguodj.com/drama/detail/4775/", 24),
        _juhe("爱情公寓 第二季", "youzi", "https://youzidj.com/dramas/ipartment-s2/", 20),
        _juhe("爱情公寓 特别篇（未删减版）", "youzi",
              "https://youzidj.com/dramas/ipartment-special/", 4),
        _juhe("我在修仙世界当咸鱼的那些年第二季（黄果版）", "yeguo",
              "https://yeguodj.com/drama/detail/5177/", 60),
        _juhe("武林外传", "youzi", "https://youzidj.com/dramas/mylove/", 80),
        {"kind": "telegram", "source_label": "Telegram", "title": "琼明神女录暗黑版",
         "chat": "t.me/huangguo", "chat_title": "AI短剧|黄果|红果|AI成人短剧",
         "latest": 3, "episodes": 3,
         "score": round(float(SCORE(TYPED, "琼明神女录暗黑版")), 4),
         "detail": "AI短剧|黄果|红果|AI成人短剧（t.me/huangguo）｜命中 12 条"},
    ],
}


def _fake_search(*_a, **_k):
    """替掉 real 的联网搜索：直接回固定的候选（真 `_done` 会照常排序/插入/算列宽）。"""
    time.sleep(0.15)
    return dict(FIXTURE)


core.smart_search = _fake_search

root = tk.Tk()
ui_theme.apply(root)
if args.dpi_scale:
    with __import__("contextlib").suppress(Exception):
        root.tk.call("tk", "scaling", float(args.dpi_scale) * ui_theme.scaling(root))
root.geometry("300x200+-3000+-3000")     # 放到屏幕外，不抢桌面
root.attributes("-alpha", 0.0)           # PrintWindow 照样按内容画

state = {"start": time.time(), "typed": False}
failed = {"why": ""}


def _toplevels(win=None):
    win = win or root
    out = []
    for child in win.winfo_children():
        if isinstance(child, tk.Toplevel):
            out.append(child)
        out.extend(_toplevels(child))
    return out


def _walk(win):
    for child in win.winfo_children():
        yield child
        yield from _walk(child)


def _find_dialog():
    for w in _toplevels():
        with __import__("contextlib").suppress(Exception):
            if w.title() == "添加追更条目":
                return w
    return None


def _poll():
    if time.time() - state["start"] > args.wait:
        failed["why"] = "timeout"
        _finish(None)
        return
    dlg = _find_dialog()
    if dlg is None:
        root.after(200, _poll)
        return
    if not state["typed"]:
        entry = next((w for w in _walk(dlg) if w.winfo_class() in ("TEntry", "Entry")), None)
        if entry is None:
            root.after(200, _poll)
            return
        state["typed"] = True
        entry.delete(0, "end")
        entry.insert(0, TYPED)
        entry.event_generate("<Return>")     # 走真实的 _search
        root.after(1400, lambda: _finish(dlg))
        return
    root.after(200, _poll)


def _finish(dlg) -> None:
    try:
        if dlg is None:
            print(json.dumps({"ok": False, "error": failed["why"]}, ensure_ascii=False))
        else:
            trees = [w for w in _walk(dlg) if w.winfo_class() == "Treeview"]
            tree = trees[0] if trees else None
            rows = []
            if tree is not None:
                cols = tree["columns"]
                for iid in tree.get_children():
                    rows.append({c: tree.set(iid, c) for c in cols})
            cap = ui_selftest.capture(dlg, args.out)
            status = ""
            with __import__("contextlib").suppress(Exception):
                status = next((w.cget("text") for w in _walk(dlg)
                               if w.winfo_class() == "TLabel"
                               and "候选" in str(w.cget("text"))), "")
            print(json.dumps({
                "ok": True, "repo": str(repo), "out": str(args.out), "capture": cap,
                "status": status,
                "geometry": [dlg.winfo_width(), dlg.winfo_height()],
                "toplevels": [[w.title(), w.winfo_width(), w.winfo_height()]
                              for w in _toplevels()],
                "columns": {c: int(tree.column(c, "width")) for c in tree["columns"]}
                if tree is not None else {},
                "rows": rows,
            }, ensure_ascii=False))
    finally:
        sys.stdout.flush()
        with __import__("contextlib").suppress(Exception):
            root.destroy()


def _open() -> None:
    cfg = {"settings": {}, "items": [], "dirs": {}}
    try:
        gui.SmartAddDialog(root, cfg)
    except Exception as exc:      # pragma: no cover - 只为取证时不至于静默退出
        failed["why"] = f"{type(exc).__name__}: {exc}"
    root.after(10, lambda: _finish(_find_dialog()))


root.after(300, _open)
root.after(400, _poll)
root.mainloop()
sys.exit(0)
