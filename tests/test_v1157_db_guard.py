# -*- coding: utf-8 -*-
"""v1.15.7：测试与取证进程必须落在沙箱库上，真实 library.db 一行都不许动。

背景（2026-12-31，第 8 轮）：界面取证进程和真实客户端共用同一个默认库路径，
6 条测试条目 + 6 条受管清单行被写进了用户的 library.db。根因不是某处写错，
而是"默认路径 = 真实库，忘了设环境变量就又写一次"。

这组断言盯五件事：
1. 测试模式判定：`0/false/off/空` 一律不算开；
2. 测试模式下真实库路径被判不合格（protected-db），沙箱/临时目录合格；
3. 非测试模式（日常使用）不受影响，真实库照常合格；
4. `storage.database.connect()` 真的会抛 DbGuardError，且测试模式下
   `default_db_path()` 直接指向沙箱库（不设任何变量也拿不到真实库）；
5. `tools.evidence_sandbox.build()` 复制出来的库与清单副本可用、路径已平移。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import storage.database as db_lib          # noqa: E402
import storage.dbguard as dbguard          # noqa: E402
import tools.evidence_sandbox as evsb      # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


class env:                                  # noqa: N801
    """临时改环境变量，退出时精确还原（不污染别的测试）。"""

    def __init__(self, **kv):
        self.kv = kv
        self.old = {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        return self

    def __exit__(self, *exc):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="omiyra_guard_"))
    sandbox = tmp / "sbx"
    sandbox.mkdir()
    real_db = dbguard.protected_paths()[0]
    check(len(dbguard.protected_paths()) >= 2, "受保护路径清单少于 2 条")
    check(Path(real_db).name == "library.db", "第一个受保护路径不是 library.db")

    # 1. 测试模式判定
    for off in ("", "0", "false", "no", "off"):
        with env(OMIYRA_TEST_MODE=off):
            check(not dbguard.test_mode(), "test_mode 把 %r 当成了开" % off)
    with env(OMIYRA_TEST_MODE="1"):
        check(dbguard.test_mode(), "test_mode 没识别 1")

    # 2/3. 路径判定
    with env(OMIYRA_TEST_MODE="1", OMIYRA_SANDBOX_ROOT=str(sandbox), TEMP=str(tmp)):
        v = dbguard.evaluate(real_db)
        check(not v["ok"] and v["reason"] == "protected-db",
              "测试模式下真实库竟然合格：%s" % v)
        v = dbguard.evaluate(sandbox / "library.db")
        check(v["ok"], "测试模式下沙箱库被判不合格：%s" % v)
        v = dbguard.evaluate(tmp / "other" / "library.db")
        check(v["ok"], "测试模式下临时目录库被判不合格：%s" % v)
        v = dbguard.evaluate(Path("C:/Windows/Temp_not_allowed/library.db"))
        check(not v["ok"] and v["reason"] == "outside-sandbox",
              "沙箱外的路径竟然合格：%s" % v)
        try:
            db_lib.connect(real_db)
            check(False, "connect() 打开了真实库，守门没生效")
        except dbguard.DbGuardError as exc:
            check("protected-db" in str(exc), "DbGuardError 里没有 protected-db：%s" % exc)
        check(os.path.normcase(str(db_lib.default_db_path())).startswith(
                  os.path.normcase(str(sandbox))),
              "测试模式下默认库没落到沙箱：%s" % db_lib.default_db_path())
        # 走真实入口建一个沙箱库，schema 必须是当前版本
        conn = db_lib.open_db(sandbox / "library.db")
        try:
            check(db_lib.schema_version(conn) == db_lib.SCHEMA_VERSION,
                  "沙箱库 schema 版本不对")
        finally:
            conn.close()

    with env(OMIYRA_TEST_MODE=None, OMIYRA_SANDBOX_ROOT=None):
        check(dbguard.evaluate(real_db)["ok"], "日常模式下真实库被判不合格（会挡住正常使用）")
        check(not dbguard.evaluate(real_db)["test_mode"], "日常模式被误判成测试模式")

    # 命令行守门：不合格必须退出码 3
    with env(OMIYRA_TEST_MODE="1", OMIYRA_SANDBOX_ROOT=str(sandbox), TEMP=str(tmp)):
        code = dbguard.main([real_db])
        check(code == 3, "dbguard CLI 对真实库没返回 3：%r" % code)
        code = dbguard.main([str(sandbox / "library.db")])
        check(code == 0, "dbguard CLI 对沙箱库返回了非 0：%r" % code)

    # 5. 沙箱构建
    src_db = Path(ROOT) / "library.db"
    if src_db.exists():
        info = evsb.build(sandbox / "built", from_db=src_db)
        check(Path(info["db"]).exists(), "沙箱库没生成")
        check(Path(info["db"]).parent == sandbox / "built", "沙箱库没落在指定根目录")
        check(info["assets"] >= 0, "沙箱库条目数读不出来")
        wl = Path(sandbox / "built" / "watchlist.json")
        check(wl.exists(), "沙箱清单没生成")
        data = json.loads(wl.read_text(encoding="utf-8"))
        lib_dir = data["settings"]["library_dir"]
        check(str(sandbox / "built") in lib_dir, "清单 library_dir 没指到沙箱：%s" % lib_dir)
        left = [i for i in data["items"]
                if str(i.get("merged_file") or "").startswith(("F:", "F:\\"))]
        check(not left, "清单里还有 %d 条成片路径指向真实的 F: 盘" % len(left))
    else:
        bad.append("仓库里没有 library.db，跳过沙箱复制断言")

    shutil.rmtree(tmp, ignore_errors=True)
    print("dpi-free guard ok=%d bad=%d" % (ok, len(bad)))
    if bad:
        for b in bad:
            print("FAILED", b)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
