# -*- coding: utf-8 -*-
"""真机验证「库体检」按钮：走界面自己的调用链（含后台线程 + after 回主线程），
只是把最后的原生弹窗换成一个记录器，免得无人值守时卡在 askyesno 上。

不截图（messagebox 是原生窗口，PrintWindow 抓不到）；验的是：
  1. 按钮点下去 → 状态栏变「正在体检」、按钮置灰；
  2. 跑完 → 报告真的写进 logs\ 且内容完整；
  3. 回主线程后状态栏给出一行结论、按钮恢复可点。
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gui  # noqa: E402
import updater_core as core  # noqa: E402

fails: list[str] = []
seen: dict[str, object] = {}


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


def state_of(w) -> str:
    """ttk 的 cget("state") 有时返回 Tcl_Obj，直接 == 字符串比不出来，统一转成 str。"""
    return str(w.cget("state")).strip()


# 弹窗：记录问了什么，直接答"不打开"
def fake_askyesno(title, msg, **kw):
    seen["dialog"] = msg
    return False


gui.messagebox.askyesno = fake_askyesno
gui.messagebox.showerror = lambda title, msg, **kw: seen.__setitem__("error", msg)

root = tk.Tk()
root.withdraw()          # 不显示窗口，避免抢焦点
app = gui.App(root, initial_tab="task")
root.update()

check("按钮存在且可点", state_of(app.btn_audit) == "normal", state_of(app.btn_audit))

before = set(p.name for p in core.LOG_DIR.glob("library-audit-*.md")) if core.LOG_DIR.exists() else set()

app.audit_library_async(probe=False)   # 结构+体积，秒回；逐条读时长的路径由真实报表取证
root.update()
check("点下去立刻置灰（防重复点）", state_of(app.btn_audit) == "disabled",
      state_of(app.btn_audit))
check("状态栏提示正在体检", "正在体检" in app.task_hint_var.get(), app.task_hint_var.get())

# 等它跑完：必须真的进 mainloop——工作线程用 root.after 回主线程，
# 如果只靠 update() 轮询，Tk 不在 mainloop 里，after 注册会抛
# "main thread is not in main loop"（第一版测试就是这么踩的）。
t0 = time.time()


def poll() -> None:
    if state_of(app.btn_audit) == "normal":
        root.quit()
    else:
        root.after(200, poll)


root.after(200, poll)
root.after(600_000, root.quit)   # 兜底：最多等 10 分钟
root.mainloop()
elapsed = time.time() - t0
print(f"（体检用时 {elapsed:.0f}s）", flush=True)

check("跑完按钮恢复", state_of(app.btn_audit) == "normal",
      state_of(app.btn_audit))
check("没有报错弹窗", "error" not in seen, str(seen.get("error")))

after = set(p.name for p in core.LOG_DIR.glob("library-audit-*.md"))
new = after - before
check("logs\\ 里多了一份报告", len(new) == 1, f"新增 {sorted(new)}")

if new:
    path = core.LOG_DIR / sorted(new)[0]
    text = path.read_text(encoding="utf-8")
    check("报告含结论段", "## 结论" in text)
    check("报告写明条目数", "清单条目：" in text)
    check("报告写明只读", "没有改清单" in text)
    check("报告有生成时间", "生成时间：" in text)
    print(f"报告：{path.name}")

hint = app.task_hint_var.get()
check("状态栏给出结论与报告名", "体检了" in hint and "library-audit" in hint, hint)
check("状态栏不再说'正在'", "正在体检" not in hint, hint)

dlg = str(seen.get("dialog") or "")
check("弹窗里给了分类计数", "条" in dlg and "只读检查" in dlg, dlg)

root.destroy()

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
