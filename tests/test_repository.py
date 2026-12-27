"""Phase 1 / T1.3 + T1.4 + T1.5 的验证：Repository 边界、进度契约、错误码。

跑法：
    python tests\test_repository.py

三组：
A. Repository：五个读写动作、按 id 精确删除、重复新增、patch 找不到、describe
B. 进度契约：空数据 / 版本过高 / 缺字段 / 缺 schema_version 的旧文件兼容
C. 错误码：8 类关键词归类 + 成功无更新

所有读写都在 %TEMP% 下的临时目录里做，不碰真实 watchlist.json 与用户视频。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core  # noqa: E402
from shared import errors as errcodes  # noqa: E402
import shared.schema as schema  # noqa: E402
import storage.repository as repo  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_repo_"))
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


# ---------------------------------------------------------------- 隔离到临时目录
core.CONFIG_FILE = TMP / "watchlist.json"
core.CONFIG_LOCK = TMP / "watchlist.json.lock"
core.LOG_DIR = TMP / "logs"
core.STATE_FILE = TMP / "state.json"
core.RUNS_FILE = TMP / "runs.json"
core.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)


def disk() -> dict:
    return json.loads(core.CONFIG_FILE.read_text(encoding="utf-8"))


def item(i: str, name: str, **kw) -> dict:
    base = {
        "id": i,
        "name": name,
        "kind": "youzi",
        "enabled": True,
        "have_upto": 0,
        "sources": [],
    }
    base.update(kw)
    return base


# ==========================================================================
# A. Repository
# ==========================================================================
def test_repository() -> None:
    # A1 首次写入：从空配置开始
    cfg = repo.load_config()
    cfg["items"] = []
    repo.save_config(cfg)
    d = disk()
    check("A1 首次写入落盘且带 rev", int(d.get("rev") or 0) >= 1 and d.get("items") == [],
          f"rev={d.get('rev')}")

    # A2 add_item
    ok = repo.add_item(item("a1", "测试剧一"))
    check("A2 add_item 成功", ok and len(repo.load_items()) == 1, f"items={len(repo.load_items())}")

    # A3 重复 add 同 id 不插入
    dup = repo.add_item(item("a1", "重复"))
    check("A3 同 id 不重复插入", dup is False and len(repo.load_items()) == 1)

    # A4 get_item
    got = repo.get_item("a1")
    check("A4 get_item 命中", bool(got) and got["name"] == "测试剧一")

    # A5 patch_item
    ok = repo.patch_item("a1", {"have_upto": 7, "note": "补到 7 集"})
    got = repo.get_item("a1") or {}
    check("A5 patch_item 生效", ok and got.get("have_upto") == 7 and got.get("note") == "补到 7 集")

    # A6 patch 找不到
    check("A6 patch_item 未命中返回 False", repo.patch_item("nope", {"have_upto": 1}) is False)

    # A7 精确删除，不影响别的条目
    repo.add_item(item("a2", "测试剧二"))
    ok = repo.delete_item("a1")
    ids = [i["id"] for i in repo.load_items()]
    check("A7 delete_item 只删指定 id", ok and ids == ["a2"], f"ids={ids}")

    # A8 save_settings 只改设置段，不动条目
    cfg = repo.save_settings({"daily_time": "08:30"})
    s = repo.load_settings()
    check("A8 save_settings 只改设置", s.get("daily_time") == "08:30" and len(repo.load_items()) == 1,
          f"daily_time={s.get('daily_time')}")

    # A9 旧快照写回：磁盘独有条目不能被抹掉（并集）
    snap = repo.load_config()             # 拿到快照
    repo.add_item(item("a9", "别处新增的剧"))   # 另一路写入
    repo.save_config(snap)                # 用旧快照写回
    ids = [i["id"] for i in repo.load_items()]
    check("A9 旧快照写回不抹掉新条目", "a9" in ids and "a2" in ids, f"ids={ids}")

    # A10 state
    repo.save_state({"a2": {"have": 3}})
    check("A10 state 读写", (repo.load_state() or {}).get("a2", {}).get("have") == 3)

    # A11 describe
    info = repo.describe()
    check("A11 describe 报后端与条目数",
          info.get("backend") == "json" and info.get("items") == len(repo.load_items()),
          str(info))

    # A12 缺 id 的 item 必须被拒
    try:
        repo.add_item({"name": "没有 id"})
        bad = False
    except ValueError:
        bad = True
    check("A12 无 id 的 item 抛 ValueError", bad)


# ==========================================================================
# B. 进度契约
# ==========================================================================
def test_schema() -> None:
    check("B1 空进度判为不可用", schema.validate_progress({})[0] is False)
    check("B2 非 dict 判为不可用", schema.validate_progress("x")[0] is False)  # type: ignore[arg-type]

    good = {
        "schema_version": schema.PROGRESS_SCHEMA_VERSION,
        "mode": "full", "total": 3, "done": 1, "finished": False, "items": [],
    }
    check("B3 正常进度通过", schema.validate_progress(good)[0] is True)

    newer = dict(good, schema_version=schema.PROGRESS_SCHEMA_VERSION + 1)
    ok, why = schema.validate_progress(newer)
    check("B4 更高版本被拒绝并说明原因", ok is False and "比程序支持" in why, why)

    missing = dict(good)
    missing.pop("done")
    ok, why = schema.validate_progress(missing)
    check("B5 缺必填字段被拒绝", ok is False and "缺字段" in why, why)

    legacy = dict(good)
    legacy.pop("schema_version")
    check("B6 无版本号的旧进度按 v1 兼容", schema.validate_progress(legacy)[0] is True)

    broken = dict(good, schema_version="abc")
    check("B7 非整数版本号被拒绝", schema.validate_progress(broken)[0] is False)


# ==========================================================================
# C. 错误码
# ==========================================================================
def test_errors() -> None:
    cases = [
        ("ok", "已是最新", 0, "NO_UPDATE"),
        ("ok", "更新 2 集", 2, ""),
        ("error", "站点页面解析失败：找不到播放列表", 0, "SOURCE_PARSE_FAILED"),
        ("error", "全部候选不可用", 0, "SOURCE_UNAVAILABLE"),
        ("error", "Connection reset by peer", 0, "SOURCE_UNAVAILABLE"),
        ("error", "PermissionError: 拒绝访问", 0, "DISK_OR_PERMISSION"),
        ("error", "磁盘空间不足", 0, "DISK_OR_PERMISSION"),
        ("error", "下载失败：HTTP 404", 0, "DOWNLOAD_FAILED"),
        ("error", "合并自检未通过：新片比旧片小", 0, "MERGE_REJECTED"),
        ("error", "匹配不到归属", 0, "MATCH_UNRESOLVED"),
        ("error", "说不清的异常 xyz", 0, "UNKNOWN"),
    ]
    for status, msg, new, want in cases:
        got = errcodes.classify(status, msg, new)
        check(f"C·{want or '无码'} ← {status}/{msg[:16]}", got == want, f"got={got} want={want}")

    check("C·8 个码都有中文文案",
          all(errcodes.text_of(c.value) for c in errcodes.ErrorCode)
          and errcodes.text_of("NOT_A_CODE") == "其他失败")


def main() -> int:
    test_repository()
    test_schema()
    test_errors()
    failed = [r for r in RESULTS if not r[1]]
    print()
    print(f"共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _, detail in failed:
            print(f"  失败：{name}  {detail}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
