# -*- coding: utf-8 -*-
"""库体检的命令行壳。真正的检查逻辑在 `engine/audit.py`（界面上的按钮也调它）。

用法：
    python tools\\audit_library.py                  # 体检已安装的那份数据
    python tools\\audit_library.py --root <目录>     # 体检指定数据目录
    python tools\\audit_library.py --out 报告.md     # 指定输出
    python tools\\audit_library.py --no-probe        # 跳过 ffprobe 时长体检
    python tools\\audit_library.py --rebuild-ledger  # 先用合并日志回填集级账本，再体检
只读：不改清单、不动视频、不写库（--rebuild-ledger 例外：它只写 `episode` 表）。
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

    res = audit_mod.audit(load_cfg(root), probe=not args.no_probe, label=str(root))
    text = audit_mod.render(res)
    out = Path(args.out) if args.out else (
        ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
