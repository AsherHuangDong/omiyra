# -*- coding: utf-8 -*-
"""门禁：界面型程序里不许出现"会弹出控制台窗口"的子进程调用。

这件事的真实症状：追更每完成一集就闪一下黑框（像弹了个窗），
根因是某处 `subprocess.run(["ffprobe", ...])` 没带 CREATE_NO_WINDOW——
ffprobe 是控制台程序，从无控制台的 GUI 进程里启动，Windows 会临时给它
建一个控制台窗口。v1.8.8 又出现了一次（engine/verify.py、storage/library.py 两处漏了）。

规则：对这些命令（ffmpeg / ffprobe / schtasks / taskkill / pwsh / powershell / tdl /
tgsearch 等控制台程序）的 subprocess 调用必须带 creationflags；explorer 例外
（它本身就是个 GUI 程序，也不需要 console）。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SKIP_DIRS = {".git", ".work", "dist", "build", "ui-design-runs", "__pycache__", ".venv",
             "tests", "node_modules", "packaging"}
CONSOLE_TOOLS = {
    "ffmpeg", "ffprobe", "schtasks", "taskkill", "pwsh", "pwsh.exe", "powershell",
    "powershell.exe", "tdl", "tgsearch", "python", "python.exe",
}

fails: list[str] = []


def args_head(node: ast.Call) -> str:
    if not node.args:
        return ""
    first = node.args[0]
    if isinstance(first, ast.List) and first.elts:
        e = first.elts[0]
        return str(getattr(e, "value", "")) if isinstance(e, ast.Constant) else ast.unparse(e)
    if isinstance(first, ast.Constant):
        return str(first.value)
    return ast.unparse(first)[:60]


def is_console_tool(head: str) -> bool:
    low = head.replace("\\", "/").split("/")[-1].lower()
    if low.endswith(".exe"):
        low = low[:-4]
    return low in {t.replace(".exe", "") for t in CONSOLE_TOOLS} or head.lower() in CONSOLE_TOOLS


def scan(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = ""
        if isinstance(fn, ast.Attribute):
            base = fn.value
            name = f"{getattr(base, 'id', getattr(base, 'attr', ''))}.{fn.attr}"
        elif isinstance(fn, ast.Name):
            name = fn.id
        if name not in {"subprocess.run", "subprocess.Popen", "subprocess.call",
                        "subprocess.check_output", "run", "Popen", "call", "check_output"}:
            continue
        head = args_head(node)
        if not is_console_tool(head):
            continue
        kw = {k.arg for k in node.keywords if k.arg}
        where = f"{path.relative_to(ROOT)}:{node.lineno}"
        if "creationflags" not in kw:
            fails.append(f"{where} {name}({head}) 没带 creationflags")


for p in sorted(ROOT.rglob("*.py")):
    if any(part in SKIP_DIRS for part in p.parts):
        continue
    try:
        scan(p)
    except SyntaxError as exc:
        fails.append(f"{p.relative_to(ROOT)} 语法错：{exc}")


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


# 那两处真实踩坑点，直接点名（防止有人把 flag 又删了）
for rel, marker in (("engine/verify.py", '"ffprobe"'),
                    ("storage/library.py", '"ffprobe"')):
    src = (ROOT / rel).read_text(encoding="utf-8")
    check(f"{rel} 的 ffprobe 调用带 creationflags",
          "creationflags=getattr(subprocess, \"CREATE_NO_WINDOW\", 0)" in src
          or "creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)" in src)

print()
if fails:
    print(f"发现 {len(fails)} 处会弹控制台窗口的调用：")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("没有会弹控制台窗口的子进程调用")
