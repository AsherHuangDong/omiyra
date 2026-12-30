# -*- coding: utf-8 -*-
"""v1.15.6：界面不许"越出可见框"，长文字必须"…"收尾而不是硬裁。

背景（2026-12-31 用户实机看 150% 截图）：总览第 4 张指标卡被顶到画布右边、
最近入库右列被切、状态栏日志路径压在窗口右沿、清单页表头缩成"启 / 本 / 源最"。
根因是三条：卡片/表格只靠实际内容定宽（没有 minsize，不会缩）、状态栏右段
pack(side=right) 只认请求宽度（比整行长就顶出去）、表格列宽写的是 96dpi 裸数字
（150% 下字号变大列宽不变，表头被裁）。

这组断言盯四件事：
1. `elide_text` 尾部截断 / 中间截断（路径保盘符 + 末级目录）都真的短于给定宽度；
2. `ClipLabel` 显示的是截断版，但变量/`full_text()` 里始终是全文；
3. `configure_columns` 的 minwidth 不会小于表头文字宽度（表头不许被裁）；
4. `ui.selftest.scan()` 真的能抓到越界（放一个故意超出窗口的控件，必须报 1 条）。
"""
import sys
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gui                                  # noqa: E402
from tkinter import ttk                     # noqa: E402
from ui import selftest as ui_selftest      # noqa: E402
from ui import theme as ui_theme            # noqa: E402
from ui import widgets as ui_w              # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def main() -> int:
    gui.enable_dpi()
    root = tk.Tk()
    root.geometry("420x240+1600+700")
    with_tip = ui_w._Tip.get()
    root.update_idletasks()

    # ── 1. 纯文本截断
    f = tk.Label(root, text="x", font=(ui_theme.FONT_UI, ui_theme.SIZE_BODY))
    long_cn = "非常非常长的一句副标题，用来测试省略号到底加上去没有，还是一刀切掉"
    cut = ui_w.elide_text(f, long_cn, 180)
    check(cut != long_cn, "尾部截断没有生效")
    check(cut.endswith("…"), f"尾部截断应以 … 结尾，实际 {cut!r}")
    check(ui_w.measure_text(f, cut) <= 180, f"截断后仍超宽：{ui_w.measure_text(f, cut)}")

    path = r"C:\Users\Somebody\AppData\Local\Programs\OMIYRA\logs"
    mid = ui_w.elide_text(f, path, 120, mode="middle", keep_head=3)
    check("…" in mid, f"中间截断没有省略号：{mid!r}")
    check(mid.startswith(path[:3]), f"盘符没保住：{mid!r}")
    check(mid.endswith("logs"), f"末级目录没保住：{mid!r}")
    check(ui_w.measure_text(f, mid) <= 120, f"中间截断后仍超宽：{ui_w.measure_text(f, mid)}")
    # 放得下就一个字都不许动
    check(ui_w.elide_text(f, "短文本", 400) == "短文本", "放得下时不该改字")

    # ── 2. ClipLabel：显示截断、数据全文
    var = tk.StringVar(value="—")
    lbl = ui_w.ClipLabel(root, textvariable=var, background="#FFFFFF", anchor="w")
    lbl.place(x=4, y=4, width=120, height=28)
    var.set(long_cn)
    root.update_idletasks()
    root.update()
    shown = str(lbl.cget("text"))
    check(lbl.full_text() == long_cn, f"full_text 丢了全文：{lbl.full_text()!r}")
    check(shown != long_cn and shown.endswith("…"), f"标签没有省略号收尾：{shown!r}")
    check(ui_w.measure_text(lbl, shown) <= lbl.winfo_width() + 2,
          f"标签文字仍比控件宽：{ui_w.measure_text(lbl, shown)} > {lbl.winfo_width()}")
    check(var.get() == long_cn, "变量不该被改写")

    # ── 3. 表头宽度：minwidth 不得小于表头文字宽
    tree = ttk.Treeview(root, columns=("a", "b"), show="headings")
    tree.place(x=4, y=40, width=300, height=80)
    ui_w.configure_columns(tree, {"a": ("源最新", 10, "center"), "b": ("说明", 60, "w")})
    for key, text in (("a", "源最新"), ("b", "说明")):
        mn = int(tree.column(key, "minwidth"))
        need = ui_w.measure_text(tree, text + "  ")
        check(mn >= need, f"列 {key} 的 minwidth={mn} 放不下表头（{need}）")
        check(int(tree.column(key, "width")) >= mn, f"列 {key} 的初始宽小于 minwidth")

    # ── 4. 越界断言本身要有效：故意放一个超出窗口的控件
    root.update_idletasks()
    root.update()
    base = ui_selftest.scan(root)
    check(base["overflow_count"] == 0,
          f"干净窗口不该有越界：{base['overflow'][:2]}")
    wide = tk.Label(root, text="故意越界", background="#FF0000")
    wide.place(x=root.winfo_width() - 30, y=100, width=200, height=40)
    root.update_idletasks()
    root.update()
    hit = ui_selftest.scan(root)
    check(hit["overflow_count"] >= 1, "越界断言没抓到故意超出的控件（断言形同虚设）")
    check(any(o["axis"] == "h" for o in hit["overflow"]),
          f"横向越界没报出来：{hit['overflow'][:2]}")
    wide.destroy()

    # ── 5. 表格单元格：显示层截断带 …，数据层仍是全文
    el_tree = ttk.Treeview(root, columns=("name", "path"), show="headings")
    el_tree.place(x=4, y=130, width=260, height=90)
    ui_w.configure_columns(el_tree, {"name": ("剧名", 90, "w"),
                                     "path": ("路径", 300, "w")})
    ui_w.attach_tree_elide(el_tree)
    long_name = "有五个姐姐的我第一二季（超长剧名用来撑爆这一列）"
    long_path = r"C:\Users\Somebody\Videos\成片库\有五个姐姐的我第一二季\第01集.mp4"
    iid = el_tree.insert("", "end", values=(long_name, long_path))
    el_tree.update_idletasks()
    el_tree.update()
    el = getattr(el_tree, "_omiyra_elide")
    el.apply()
    shown_name = str(el_tree.set(iid, "name") or "")
    shown_path = str(el_tree.set(iid, "path") or "")
    check(shown_name != long_name, "过宽单元格没有截断")
    check(shown_name.endswith("…"), f"单元格截断没有 …：{shown_name!r}")
    check(ui_w.measure_text(el_tree, shown_name) <= int(el_tree.column("name", "width")) - 12,
          f"截断后仍超列宽：{ui_w.measure_text(el_tree, shown_name)}")
    check(shown_path.endswith("…") or shown_path == long_path,
          f"路径格显示异常：{shown_path!r}")
    full = ui_w.tree_values(el_tree, iid)
    check(full[0] == long_name, f"tree_values 丢了剧名全文：{full[0]!r}")
    check(full[1] == long_path, f"tree_values 丢了路径全文：{full[1]!r}")
    # 放得下的短值一个都不许改
    short = el_tree.insert("", "end", values=("短剧名", r"D:\a.mp4"))
    el.apply()
    check(str(el_tree.set(short, "name")) == "短剧名", "放得下的单元格被改了")
    # 窗口拉宽后应该恢复全文
    el_tree.column("name", width=600)
    el.apply()
    check(str(el_tree.set(iid, "name")) == long_name, f"列拉宽后没恢复全文：{el_tree.set(iid, 'name')!r}")

    with_tip.hide()
    root.destroy()

    print(f"通过 {ok} 项，失败 {len(bad)} 项")
    for b in bad:
        print("  ✗", b)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
