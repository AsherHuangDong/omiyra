"""v1.14.3 修「本地领先」假警报：素材名里的「第3期」被当成集数。

现场：抖阴旅行性爱大比拼第3期，本地只有 2 集（成片 1-2），下载的新素材叫
`抖阴旅行性爱大比拼第3期-2.mp4`。merge_core.parse_episode_number 先认到剧名里的
「第3期」，把这一集记成第 3 集 → 成片名 1-2、账本 1/3、have_upto=3，
于是每次检查都报「本地领先 1 集（源只到第 2 集）」。

跑法：
    python tests\\test_episode_numbering.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="vu_epno_"))
os.environ["OMIYRA_DB"] = str(TMP / "epno.db")     # 必须先设，episodes._conn 每次调用都读

import updater_core as core                          # noqa: E402
from engine import episodes as ep                     # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


NAME = "抖阴旅行性爱大比拼第3期"


def seed(asset_id: str, nos: list[int]) -> None:
    ep.ensure_schema()
    rows = []
    cursor = 0.0
    for i, no in enumerate(nos):
        dur = 900.0 + i * 100
        rows.append({"episode_no": no, "duration": dur,
                     "start_sec": cursor, "end_sec": cursor + dur,
                     "source": "estimate" if no == 1 else "merge",
                     "verified": 0 if no == 1 else 1, "note": None})
        cursor += dur
    ep.write(asset_id, ep.rows_from_segments(f"F:\\girls\\{NAME}1-{len(nos)}.mp4", rows))


def test_episode_no_from_tail() -> None:
    # E1：剧名里的「第3期」不许当成集数，末尾 -2 才是第 2 集（本次故障现场）
    got = core.new_episode_no(Path(f"{NAME}-2.mp4"), {"name": NAME})
    check("E1 第3期-2 认成第 2 集", got == 2, f"got={got}")
    # E2：普通「剧名-3」不变
    got = core.new_episode_no(Path("修仙-3.mp4"), {"name": "修仙"})
    check("E2 修仙-3 认成第 3 集", got == 3, f"got={got}")
    # E3：名字不是自己前缀时退回通用解析，不认识就 0
    got = core.new_episode_no(Path("别人的片子第2季-5.mp4"), {"name": "我的剧"})
    check("E3 非本条目前缀走通用解析（第2季-5→5）", got == 5, f"got={got}")
    got = core.new_episode_no(Path("无数字.mp4"), {"name": "我的剧"})
    check("E4 认不出集数回 0", got == 0, f"got={got}")


def test_span_from_file_name() -> None:
    span = core.merged_file_span({"name": NAME, "merged_file": rf"F:\girls\{NAME}1-2.mp4"})
    check("E5 成片 1-2 读出 2 集", span == 2, f"span={span}")
    span = core.merged_file_span({"name": NAME, "merged_file": rf"F:\girls\{NAME}1-15.mp4"})
    check("E6 成片 1-15 读出 15 集", span == 15, f"span={span}")
    span = core.merged_file_span({"name": "别的剧", "merged_file": rf"F:\girls\{NAME}1-2.mp4"})
    check("E7 名字对不上就不猜", span == 0, f"span={span}")
    span = core.merged_file_span({"name": NAME, "merged_file": rf"F:\girls\{NAME}第2季.mp4"})
    check("E8 非 1-N 命名不算集数", span == 0, f"span={span}")


def test_reconcile() -> None:
    # E9：本次故障数据——have 3、成片 1-2、账本 2 行（1 与 3）→ 修成 2 集、账本 1/2
    item = {"id": "a-bug", "name": NAME, "have_upto": 3,
            "merged_file": rf"F:\girls\{NAME}1-2.mp4"}
    seed("a-bug", [1, 3])
    fixed = core.reconcile_have_upto(item)
    nos = [int(r["episode_no"]) for r in ep.load("a-bug")]
    check("E9 集数修回 2", fixed == 2 and int(item["have_upto"]) == 2, f"fixed={fixed}")
    check("E10 账本压成连续 1/2", nos == [1, 2], f"nos={nos}")

    # E11：账本行数与成片集数不符（真缺集）时不许硬压
    item2 = {"id": "a-gap", "name": NAME, "have_upto": 5,
             "merged_file": rf"F:\girls\{NAME}1-4.mp4"}
    seed("a-gap", [1, 2, 3, 5])
    fixed = core.reconcile_have_upto(item2)
    check("E11 真缺集（4 行/1-4）不修", fixed == 5 and int(item2["have_upto"]) == 5, f"fixed={fixed}")
    nos = [int(r["episode_no"]) for r in ep.load("a-gap")]
    check("E12 真缺集账本原样保留", nos == [1, 2, 3, 5], f"nos={nos}")

    # E13：没有账本时以成片名为准
    item3 = {"id": "a-empty", "name": NAME, "have_upto": 3,
             "merged_file": rf"F:\girls\{NAME}1-2.mp4"}
    ep.clear("a-empty")
    fixed = core.reconcile_have_upto(item3)
    check("E13 无账本按成片名修回 2", fixed == 2, f"fixed={fixed}")

    # E14：记录比成片少（正常缺集/未合并）时绝不往上抬
    item4 = {"id": "a-low", "name": NAME, "have_upto": 1,
             "merged_file": rf"F:\girls\{NAME}1-2.mp4"}
    fixed = core.reconcile_have_upto(item4)
    check("E14 记录比成片少不往上抬", fixed == 1, f"fixed={fixed}")


def test_renumber_idempotent() -> None:
    seed("a-ok", [1, 2, 3])
    got = ep.renumber_dense("a-ok", 3)
    check("E15 已连续时什么都不改", got == 0, f"got={got}")
    got = ep.renumber_dense("a-ok", 4)      # 行数 3 ≠ 4：当成真缺集，不动
    check("E16 行数不足时不当缺集乱改", got == 0, f"got={got}")


def main() -> int:
    test_episode_no_from_tail()
    test_span_from_file_name()
    test_reconcile()
    test_renumber_idempotent()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n共 {len(RESULTS)} 项断言，通过 {len(RESULTS) - len(bad)}，失败 {len(bad)}")
    for name, _ok, detail in bad:
        print(f"  FAILED {name}  {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
