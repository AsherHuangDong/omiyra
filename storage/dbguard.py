# -*- coding: utf-8 -*-
"""索引库路径守门（v1.15.7）。

为什么要有它：第 8 轮的界面取证/回归进程直接打开了程序目录里的**真实** library.db，
把 6 条测试条目（还有 6 条受管清单行）写了进去。根因不是某一行代码写错，而是
"测试进程和真实进程用同一个默认路径"，只要忘了设环境变量就会再犯一次。

这里的规矩只有三条：
1. 只要进程处于测试模式（`OMIYRA_TEST_MODE=1`，由取证开关自动置位），
   索引库**只能**落在沙箱根（`OMIYRA_SANDBOX_ROOT`）或系统临时目录里；
2. 测试模式下，目标是真实库（装机目录 / 程序目录下的 library.db）一律拒绝——
   那是用户的数据，测试没有资格碰；日常运行（非测试模式）不受影响；
3. 拒绝就要硬失败：抛 `DbGuardError`，CLI 侧直接退出码 3 并打一行 JSON，
   绝不"记个日志继续跑"。

判定只看路径，不看内容；允许清单是"白名单根目录"，不做任何例外。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

TEST_MODE_ENV = "OMIYRA_TEST_MODE"
SANDBOX_ENV = "OMIYRA_SANDBOX_ROOT"
DB_NAME = "library.db"

_FALSY = {"", "0", "false", "no", "off"}


class DbGuardError(RuntimeError):
    """测试/取证进程试图打开真实索引库。"""


def _norm(path) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def test_mode() -> bool:
    """测试模式：显式置位才算数，`0/false/off/<空>` 一律当没开。"""
    return str(os.environ.get(TEST_MODE_ENV, "")).strip().lower() not in _FALSY


def sandbox_root() -> str:
    """沙箱根（规范化后的绝对路径）；没设就是空串。"""
    raw = str(os.environ.get(SANDBOX_ENV, "")).strip()
    return _norm(raw) if raw else ""


def tool_dir() -> Path:
    """程序目录：源码跑是仓库根，exe 跑是程序所在目录。

    注意**故意不用** `updater_core.TOOL_DIR`：`--root`/`OMIYRA_ROOT` 会把它指到沙箱，
    而"受保护的真实库"必须是装在那里的那份，不能跟着沙箱一起漂。
    """
    try:
        import updater_core as core                  # 延迟导入，避免 storage ←→ core 循环
        if getattr(core, "FROZEN", False) and getattr(core, "APP_EXE", None):
            return Path(core.APP_EXE).resolve().parent
        return Path(core.__file__).resolve().parent
    except Exception:                                # noqa: BLE001 —— 单独用 storage 跑脚本时
        return Path(__file__).resolve().parent.parent


def protected_paths() -> list[str]:
    """真实库路径清单：装机目录 + 程序目录（不受 OMIYRA_ROOT 影响）。"""
    out: list[str] = []
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    if local:
        out.append(_norm(Path(local) / "Programs" / "OMIYRA" / DB_NAME))
    out.append(_norm(tool_dir() / DB_NAME))
    return out


def allowed_roots() -> list[str]:
    """测试模式下允许写库的根目录：沙箱根 + 系统临时目录。"""
    roots: list[str] = []
    sb = sandbox_root()
    if sb:
        roots.append(sb)
    for key in ("TEMP", "TMP", "TMPDIR"):
        val = str(os.environ.get(key, "")).strip()
        if val:
            roots.append(_norm(val))
    seen: list[str] = []
    for r in roots:                              # 去重且保序
        if r and r not in seen:
            seen.append(r)
    return seen


def _under(path: str, root: str) -> bool:
    if not root:
        return False
    root = root.rstrip("\\/")
    return path == root or path.startswith(root + os.sep)


def evaluate(path) -> dict:
    """判定一个库路径能不能用。返回结构化结论（不抛异常，给界面/自检用）。"""
    target = _norm(path)
    prot = protected_paths()
    verdict = {
        "db_path": target,
        "test_mode": test_mode(),
        "sandbox_root": sandbox_root(),
        "allowed_roots": allowed_roots(),
        "protected": prot,
        "ok": True,
        "reason": "",
    }
    if not verdict["test_mode"]:
        return verdict
    if target in prot:
        verdict.update(ok=False, reason="protected-db",
                       message="目标是真实索引库（用户数据），测试模式一律拒绝写入")
        return verdict
    roots = verdict["allowed_roots"]
    if any(_under(target, r) for r in roots):
        return verdict
    verdict.update(ok=False, reason="outside-sandbox",
                   message="测试模式下索引库必须落在沙箱根或临时目录里")
    return verdict


def guard(path) -> str:
    """守门（供 storage.database.connect 调用）：不合格直接抛 DbGuardError。"""
    verdict = evaluate(path)
    if not verdict["ok"]:
        raise DbGuardError(json.dumps(verdict, ensure_ascii=False))
    return verdict["db_path"]


def enforce_cli(path, *, exit_code: int = 3) -> None:
    """命令行入口用：不合格就打一行 JSON 并立刻退出，不留继续跑的余地。"""
    verdict = evaluate(path)
    if verdict["ok"]:
        return
    print(json.dumps({"guard": "db-path", **verdict}, ensure_ascii=False))
    sys.stdout.flush()
    raise SystemExit(int(exit_code))


def main(argv: list[str] | None = None) -> int:
    """自检入口：`py -3.12 -m storage.dbguard [路径...]`。

    给脚本和人工排查用——打印当前模式、允许根、受保护路径，以及每个入参路径的结论。
    """
    paths = list(argv if argv is not None else sys.argv[1:])
    rows = [evaluate(p) for p in paths] if paths else []
    print(json.dumps({
        "test_mode": test_mode(), "sandbox_root": sandbox_root(),
        "allowed_roots": allowed_roots(), "protected": protected_paths(),
        "verdicts": rows,
    }, ensure_ascii=False, indent=2))
    return 0 if all(r["ok"] for r in rows) else 3


if __name__ == "__main__":
    raise SystemExit(main())
