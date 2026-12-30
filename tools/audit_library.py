# -*- coding: utf-8 -*-
"""库体检的命令行壳。真正的检查逻辑在 `engine/audit.py`（界面上的按钮也调它）。

用法：
    python tools\\audit_library.py                  # 体检已安装的那份数据
    python tools\\audit_library.py --root <目录>     # 体检指定数据目录
    python tools\\audit_library.py --out 报告.md     # 指定输出
    python tools\\audit_library.py --no-probe        # 跳过 ffprobe 时长体检
    python tools\\audit_library.py --rebuild-ledger  # 先用合并日志回填集级账本，再体检
    python tools\\audit_library.py --diff            # 加一节「账本 ↔ 磁盘双向差集」（只读）
    python tools\\audit_library.py --checksum-missing --batch 5
        # 补算缺失 checksum（写在 sqlite backup 工作副本上，不碰装机库）；
        # --batch N 分批，中断后重跑只补剩余，已算过的绝不重算
    python tools\\audit_library.py --diff --evidence-out evidence.json
        # 把 L1/L2/L3 三层证据落成机读 JSON（schema 见 docs/evidence-schema.md）

只读：不改清单、不动视频、不写装机库（`--rebuild-ledger` 只写 `episode` 表，
`--checksum-missing` 只写工作副本里 `file_record` 的 checksum 空值，两处都要显式
加参数才会执行）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import audit as audit_mod  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OMIYRA"


def load_cfg(root: Path) -> dict:
    cfg_file = root / "watchlist.json"
    if not cfg_file.exists():
        raise SystemExit(f"找不到清单：{cfg_file}")
    return json.loads(cfg_file.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="追更库体检（只读）")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="数据目录（默认是已安装的那份）")
    ap.add_argument("--out", default="", help="报告输出路径（默认 tools/library-audit-日期.md）")
    ap.add_argument("--no-probe", action="store_true", help="跳过 ffprobe 时长体检（快，但看不出缺段）")
    ap.add_argument("--rebuild-ledger", action="store_true",
                    help="先用这个数据目录里的 logs\\ 回填集级账本，再体检")
    ap.add_argument("--diff", action="store_true",
                    help="加一节「账本 ↔ 磁盘双向差集」（只读，三层证据口径）")
    ap.add_argument("--checksum-missing", action="store_true",
                    help="给 checksum 为空的 file_record 补算 SHA-256（写工作副本，不写装机库）")
    ap.add_argument("--limit", type=int, default=0,
                    help="--checksum-missing 最多补几条（0 = 不限；兼容旧参数）")
    ap.add_argument("--batch", type=int, default=0,
                    help="--checksum-missing 本次最多补几条（分批 + 断点续跑；0 = 不限）")
    ap.add_argument("--fresh-copy", action="store_true",
                    help="补算前重新从装机库 backup 一份工作副本（默认沿用已有副本续跑）")
    ap.add_argument("--evidence-out", default="",
                    help="把 L1/L2/L3 三层证据写成 JSON（不含账本改动）")
    args = ap.parse_args(argv)

    root = Path(args.root)
    # 账本在索引库里；`--root` 指哪份数据，就只读/只写哪份库。
    # 这一行以前只在 --rebuild-ledger 时设置，导致「不带 --rebuild-ledger 的体检」
    # 悄悄读了源码目录那份 library.db（装好的库 134/134，报告却写 32/134）。
    os.environ["OMIYRA_DB"] = str(root / "library.db")
    if args.rebuild_ledger:
        cfg0 = load_cfg(root)
        names = {str(i.get("name")): str(i.get("id")) for i in (cfg0.get("items") or []) if i.get("id")}
        from engine import episodes as ep_mod
        res_led = ep_mod.rebuild_from_logs(root / "logs", names)
        print(f"集级账本回填：{res_led['items']} 条，共 {res_led['episodes']} 行"
              + (f"，时长对不上 {len(res_led['drift'])} 条" if res_led.get("drift") else ""))
        for line in (res_led.get("drift") or [])[:5]:
            print(f"  ! {line}")
        print()

    tool_version = ""
    try:
        import brand
        tool_version = brand.VERSION
    except Exception:      # noqa: BLE001
        pass

    res = audit_mod.audit(load_cfg(root), probe=not args.no_probe, label=str(root))
    text = audit_mod.render(res)

    fill = None
    diff_res = None
    if args.checksum_missing:
        from engine import ledger_diff
        print("补算缺失 checksum（只补空值，已算过的绝不动；写入走 backup 工作副本）……")
        fill = ledger_diff.fill_missing_checksums(
            root, limit=args.limit, batch=args.batch, fresh_copy=args.fresh_copy)

    if args.diff:
        from engine import ledger_diff
        diff_res = ledger_diff.build_diff(root, load_cfg(root),
                                          probe=not args.no_probe,
                                          tool_version=tool_version)
        text = text + "\n" + ledger_diff.render_diff(diff_res)

    if fill is not None:
        head = (
            "## checksum 补算（SHA-256 · 工作副本）\n\n"
            f"- 本次补算 {fill['updated']} 条，共 {fill['bytes']/2**30:.2f} GB，用时 {fill['elapsed_sec']} s；"
            f"副本剩余空值 {fill['remaining']} 条\n"
            f"- 工作副本：`{fill['work_copy']}`（装机库 library.db 未被写入）\n"
            f"- 跳过：文件不存在 {fill['skipped_missing']}、大小异常/变动 {fill['skipped_changed']}、"
            f"读失败 {fill['skipped_error']}\n"
        )
        text = text + "\n" + head

    if args.evidence_out and diff_res is not None:
        evidence = {
            "metadata": diff_res["metadata"],
            "layers": diff_res["layers"],
            "evidence": diff_res["evidence"],
        }
        ev_path = Path(args.evidence_out)
        ev_path.parent.mkdir(parents=True, exist_ok=True)
        ev_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        text += f"\n- 机读证据 JSON：`{ev_path}`\n"

    out = Path(args.out) if args.out else (
        ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
