# -*- coding: utf-8 -*-
"""v1.14.4：清单与索引库的集数口径必须一致。

背景（2026-12-29 真机取证发现）：同一个条目在清单里写 `have_upto=16`，
索引库 `asset.have_upto` 还是 15——扫描路径用的是 `MAX(have_upto, ?)`（只升不降），
而清单会被逐集对齐往下修，两边就各说各话；另有手动添加的条目压根没进库。
这组断言盯住「按清单整条覆盖 + 补缺失 + 不碰扫描资产」三件事。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from storage import database as db      # noqa: E402
from storage import library as lib      # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def main() -> int:
    tmp = Path(ROOT) / ".work" / "v1144_sync_tmp"
    if tmp.exists():
        for f in tmp.glob("*"):
            f.unlink()
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / "library.db"
    if path.exists():
        path.unlink()
    conn = db.connect(path)
    db.init_db(conn)
    # 预置：一条集数偏小的业务条目、一条扫描出来的散文件资产、一条 broken 状态的条目
    db.upsert_asset(conn, {"id": "w1", "title": "甲剧", "season": 1, "kind": "youzi",
                          "have_upto": 15, "enabled": True, "status": "active"})
    db.upsert_asset(conn, {"id": "w2", "title": "乙剧", "season": 2, "kind": "youzi",
                          "have_upto": 8, "enabled": True, "status": "broken"})
    db.upsert_asset(conn, {"id": "file-abc123", "title": "散文件", "season": 1,
                          "kind": "local", "have_upto": 1, "enabled": True})
    conn.close()

    items = [
        {"id": "w1", "name": "甲剧", "season": 1, "kind": "youzi", "have_upto": 16, "enabled": True},
        {"id": "w2", "name": "乙剧", "season": 2, "kind": "youzi", "have_upto": 2, "enabled": False},
        {"id": "w3", "name": "丙剧", "season": 1, "kind": "youzi", "have_upto": 5, "enabled": True},
    ]
    rep = lib.sync_assets_from_watchlist(items, db_path=path)

    conn = db.connect(path)
    rows = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, title, season, have_upto, enabled, status, kind FROM asset")}
    conn.close()

    # 1. 清单往上修（15→16）要写进库
    check(rows["w1"]["have_upto"] == 16, f"w1 have_upto={rows['w1']['have_upto']} 应为 16")
    # 2. 清单往下修（8→2）也要写进去（库原来只升不降，这里必须能降）
    check(rows["w2"]["have_upto"] == 2, f"w2 have_upto={rows['w2']['have_upto']} 应为 2")
    # 3. 清单里停用的条目，库里也要停用
    check(int(rows["w2"]["enabled"]) == 0, "w2 enabled 应为 0")
    # 4. 清单里有、库里没有的条目要补上
    check("w3" in rows and rows["w3"]["have_upto"] == 5, f"w3 缺失或集数不对：{rows.get('w3')}")
    # 5. 扫描出来的散文件资产不许被碰，也不许被删
    check("file-abc123" in rows, "扫描资产 file-abc123 被删了")
    check(rows["file-abc123"]["have_upto"] == 1, "扫描资产的集数被改了")
    # 6. 已有状态（broken）不能被同步冲成 active
    check(rows["w2"]["status"] == "broken", f"w2 状态被冲成 {rows['w2']['status']}")
    # 7. 汇报数字要对得上（2 改 + 1 补）
    check(rep["updated"] == 2 and rep["inserted"] == 1, f"汇报不对：{rep}")
    # 8. 再跑一次必须幂等：没有可改的了
    rep2 = lib.sync_assets_from_watchlist(items, db_path=path)
    check(rep2["updated"] == 0 and rep2["inserted"] == 0, f"第二次不应再改：{rep2}")

    print(f"通过 {ok} 项，失败 {len(bad)} 项")
    for b in bad:
        print("  ✗", b)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
