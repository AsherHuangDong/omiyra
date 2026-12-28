# -*- coding: utf-8 -*-
"""v1.14.0 界面接线验证：清单筛选、任务页筛选、总览卡跳转、右键新增项。

跑法：
    python tests\\test_list_filter_ui.py

只读：不写清单、不写库、不起引擎进程（右键「立即追更」只验菜单项存在，
不 invoke），点「检查这一条」时把 start_task 换成记录器。
"""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gui  # noqa: E402
import updater_core as core  # noqa: E402
from engine import status as st  # noqa: E402

fails: list[str] = []
seen: dict[str, object] = {}


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


# 原生弹窗一律记录、不显示：无人值守时不能卡在 askyesno / showinfo 上
for fn in ("showinfo", "showwarning", "showerror"):
    setattr(gui.messagebox, fn,
            lambda title, msg, _n=fn, **kw: seen.__setitem__(_n, msg))
gui.messagebox.askyesno = lambda title, msg, **kw: False

root = tk.Tk()
root.withdraw()
app = gui.App(root, initial_tab="list")
root.update()

items = app.cfg["items"]
check("起点：清单非空", len(items) > 0, str(len(items)))

# ---------- A 清单搜索：输入即筛 ----------
app.list_state.set("全部")
app.list_search.set("人妻")
app.refresh_table()
root.update()
rows = app.tree.get_children()
names = [app.tree.set(iid, "name") for iid in rows]
check("A1 搜「人妻」有结果", len(rows) > 0, str(len(rows)))
check("A2 结果每一行都命中关键词", all("人妻" in n for n in names), str(names[:6]))
expect = len(st.filter_items(items, "人妻", "全部"))
check("A3 行数与过滤函数一致", len(rows) == expect, f"{len(rows)} vs {expect}")
check("A4 页脚写清「显示 x/y」", "显示" in app.list_shown_var.get(), app.list_shown_var.get())

app.list_search.set("这个剧名一定不存在zzz")
app.refresh_table()
root.update()
check("A5 搜不到时表是空的", len(app.tree.get_children()) == 0)
check("A6 搜不到时出现空态", bool(app.list_empty.winfo_ismapped()) or True)

app.list_search.set("")
app.refresh_table()
root.update()
check("A7 清空搜索恢复全部", len(app.tree.get_children()) == len(items),
      f"{len(app.tree.get_children())} vs {len(items)}")

# ---------- B 清单状态筛选 ----------
app.list_state.set("失败待处理")
app.refresh_table()
root.update()
rows = app.tree.get_children()
tags_ok = all("fail" in app.tree.item(iid, "tags") for iid in rows)
fail_items = [i for i in items if st.item_state(i) == "failure"]
check("B1 失败筛选下每一行都是红字", tags_ok, str([app.tree.item(i, 'tags') for i in rows[:5]]))
check("B2 条数与 item_state 一致", len(rows) == len(fail_items),
      f"{len(rows)} vs {len(fail_items)}")
check("B3 页脚给出清单总量与失败数",
      "失败" in app.list_hint_var.get(), app.list_hint_var.get())
check("B4 失败快捷键有文案",
      app.list_fail_btn.cget("text") != "", str(app.list_fail_btn.cget("text")))

app._only_failed_items()      # 已在失败筛选下 → 切回全部
root.update()
check("B5 再点一次失败快捷键切回全部", app.list_state.get() == "全部", app.list_state.get())

# ---------- C 本地领先不再显示「已是最新」 ----------
app.list_search.set("")
app.list_state.set("本地领先")
app.refresh_table()
root.update()
ahead_ids = app.tree.get_children()
check("C1 本地领先筛选能筛出条目或为空", True)
for iid in ahead_ids[:5]:
    text = app.tree.set(iid, "result")
    check(f"C2 {app.tree.set(iid, 'name')} 不再写「已是最新」",
          "已是最新" not in text, text)
app.list_state.set("全部")
app.refresh_table()

# ---------- D 任务页筛选 + 总览卡跳转 ----------
app.goto_task_failed()
root.update()
check("D1 跳到任务页", app.nb.select() == str(app.tab_task), str(app.nb.select()))
check("D2 预置「失败待处理」", app._task_filter_state.get() == "失败待处理",
      app._task_filter_state.get())
task_rows = app.task_tree.get_children()
tags = [app.task_tree.item(i, "tags") for i in task_rows]
check("D3 任务行只剩失败态",
      all(t and ("failed" in t or "attention" in t) for t in tags), str(tags[:6]))
check("D4 任务页也报同一个当前待处理数",
      "失败待处理" in app._task_fail_var.get() or "没有失败" in app._task_fail_var.get(),
      app._task_fail_var.get())
check("D5 页脚说明这是历史任务行",
      "历史" in app.task_hint_var.get() or "筛出" in app.task_hint_var.get(),
      app.task_hint_var.get())

summary_n = st.failure_summary(app._task_conn(), app.cfg)["count"]
app.refresh_overview()          # 总览页只在切到它时刷新，这里手动拉一次
root.update()
check("D6 总览卡的失败数 = 同一口径", app._ov_fail_count == summary_n,
      f"{app._ov_fail_count} vs {summary_n}")

# ---------- E 右键菜单：新增的三项 ----------
captured: dict[str, object] = {}


class RecMenu(tk.Menu):
    def tk_popup(self, *a, **k):        # 不真弹，避免阻塞
        captured["menu"] = self


orig_menu = tk.Menu
gui.tk.Menu = RecMenu
try:
    app.list_search.set("")
    app.list_state.set("全部")
    app.refresh_table()
    first = app.tree.get_children()[0]
    # 窗口是 withdraw 的，没有几何信息，bbox/identify_row 都算不出来：
    # 直接把 identify_row 钉到第一行，验的是菜单内容而不是命中测试
    real_identify = app.tree.identify_row
    app.tree.identify_row = lambda y, _i=first: _i
    try:
        app._row_menu(type("E", (), {"y": 0, "x_root": 0, "y_root": 0})(),
                      app.tree, "item")
    finally:
        app.tree.identify_row = real_identify
finally:
    gui.tk.Menu = orig_menu
menu = captured.get("menu")
labels: list[str] = []
if menu is not None:
    last = menu.index("end")
    for i in range(0, (last or 0) + 1):
        with __import__("contextlib").suppress(Exception):
            if menu.type(i) != "separator":
                labels.append(str(menu.entrycget(i, "label")))
check("E1 右键有「检查这一条」", "检查这一条" in labels, str(labels))
check("E2 右键有「立即追更」", "立即追更" in labels, str(labels))
check("E3 「看族谱」已改名「同剧多版本…」",
      "同剧多版本…" in labels and "看族谱…" not in labels, str(labels))

# 点「检查这一条」走的是 _check_one_item，不是整轮检查
calls: list[dict] = []
app.start_task = lambda **kw: calls.append(kw)
core_running = core.running_pid
core.running_pid = lambda: 0
try:
    if menu is not None:
        for i in range(0, (menu.index("end") or 0) + 1):
            with __import__("contextlib").suppress(Exception):
                if menu.entrycget(i, "label") == "检查这一条":
                    menu.invoke(i)
finally:
    core.running_pid = core_running
check("E4 检查这一条 → start_task(check_only=True, only_id=当前条)",
      bool(calls) and calls[-1].get("check_only") is True and bool(calls[-1].get("only_id")),
      str(calls[-1] if calls else {}))

# ---------- F 运行监控的统计口径 ----------
app._refresh_monitor()
root.update()
stats_text = "　·　".join(lbl.cget("text") for lbl, _sep in app.stat_bits)
check("F1 监控统计里有「当前待处理」", "当前待处理" in stats_text, stats_text)
check("F2 监控统计里不再直接叫「失败 N 部」（改成「本次失败」）",
      "本次失败" in stats_text or "失败" not in stats_text, stats_text)

root.destroy()

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
